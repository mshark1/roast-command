"""Roast Command manual-entry CLI.

    python -m roastcmd.cli              # start a new cook (or pick one to resume)
    python -m roastcmd.cli new
    python -m roastcmd.cli resume [cook_id]   # default: most recent cook
    python -m roastcmd.cli list
    add --radio to new/resume to read the ThermoPro probes live (see docs/RADIO_SETUP.md)

Inside a cook, type `help` for commands. Quick reference:
    m 87        meat probe 1 reads 87 F           m2 84    meat probe 2
    o 205       oven (ambient probe) reads 205 F
    ... @14:35  backdate any entry to 14:35       ... @-10  10 minutes ago
    in [250]    roast goes into the oven [at set point]. Cold start (Alton Brown):
                type `in` when you TURN THE OVEN ON with the roast already inside
    sp 225      you changed the oven set point    door     you opened the oven door
    pull | preheat | sear | done                 phase changes
    dinner 18:30 | pulltemp 120                  change the plan
    <Enter>     reprint the prediction           undo | hist | plan | help | q
    radio       live probe readings (with --radio; probe readings then arrive on their own)
    relink yes | relink no [id]   answer "a new transmitter ... Is it yours?" after a battery change
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import planner
from .archive import own_cooks
from .limits import check_when
from .engine import CookEngine
from .models import Phase, Prediction, ProbeRole, Reading, Roast, Status
from .physics import roast_geometry
from .profiles import CUTS, DEFAULT_PROFILE, PROFILES, Profile, display_info, plan_for
from .session import PROBES, CookSession, RadioError, fmt_t, now_local
from .store import CookStore
from .ingest.rtl433 import setup_logging

DEFAULT_RTL433_EXE = r"C:\rtl_433\rtl_433.exe" if Path(r"C:\rtl_433\rtl_433.exe").exists() else "rtl_433"
PHASE_CMDS = {"in": Phase.LOW_ROAST, "pull": Phase.REST, "rest": Phase.REST,
              "preheat": Phase.SEAR_PREHEAT, "sear": Phase.SEAR, "done": Phase.DONE}


# ------------------------------------------------------------------ parsing helpers

def parse_clock(s: str, ref: datetime) -> datetime:
    """'14:35', '2:35pm', '1435', '2026-12-25 17:00' -> aware datetime on ref's date."""
    s = s.strip().lower().replace(" ", "")
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[t_]?(\d{1,2}):?(\d{2})", s)
    if m:
        d = datetime.fromisoformat(m.group(1))
        return ref.replace(year=d.year, month=d.month, day=d.day, hour=int(m.group(2)),
                           minute=int(m.group(3)), second=0, microsecond=0)
    m = re.fullmatch(r"(\d{1,2})(?::?(\d{2}))?(am|pm|a|p)?", s)
    if not m:
        raise ValueError(f"can't read time {s!r} (try 14:35 or 2:35pm)")
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap:
        if h == 12:
            h = 0
        if ap.startswith("p"):
            h += 12
    if not (0 <= h < 24 and 0 <= mi < 60):
        raise ValueError(f"bad time {s!r}")
    return ref.replace(hour=h, minute=mi, second=0, microsecond=0)


def split_when(line: str, now: datetime) -> tuple[str, datetime]:
    """Pull an '@14:35' / '@-10' token out of a command line."""
    m = re.search(r"@\s*(\S+)", line)
    if not m:
        return line.strip(), now
    tok = m.group(1)
    rest = (line[:m.start()] + line[m.end():]).strip()
    if re.fullmatch(r"-\d+", tok):
        try:
            t = now - timedelta(minutes=int(tok[1:]))
        except OverflowError:
            raise ValueError(f"{tok} minutes is too long ago") from None
    else:
        t = parse_clock(tok, now)
    check_when(t, now)
    return rest, t


def ask(prompt: str, default=None, cast=str, optional: bool = False):
    while True:
        d = "" if default is None else f" [{default}]"
        raw = input(f"  {prompt}{d}: ").strip()
        if not raw:
            if default is not None:
                return cast(default)
            if optional:
                return None
            print("    (required)")
            continue
        try:
            return cast(raw)
        except (ValueError, TypeError) as e:
            print(f"    didn't understand that: {e}")


def ask_yes(prompt: str, default: bool) -> bool:
    return ask(f"{prompt} (y/n)", default="y" if default else "n").lower().startswith("y")


def ask_profile() -> Profile:
    if len(PROFILES) == 1:
        return PROFILES[0]

    def pick(raw) -> Profile:
        n = int(raw)
        if not 1 <= n <= len(PROFILES):
            raise ValueError(f"enter a number from 1 to {len(PROFILES)}")
        return PROFILES[n - 1]
    for i, p in enumerate(PROFILES, 1):
        print(f"  {i}. {p.name}: {p.description}")
    return ask("Profile", default=PROFILES.index(DEFAULT_PROFILE) + 1, cast=pick)


def fmt_hm(minutes: float) -> str:
    sign = "-" if minutes < 0 else ""
    m = int(round(abs(minutes)))
    return f"{sign}{m // 60}h{m % 60:02d}m" if m >= 60 else f"{sign}{m} min"


# ------------------------------------------------------------------ printing

def format_prediction(p: Prediction, eng: CookEngine, now: datetime) -> str:
    plan = eng.plan
    phase = eng.phase_at(now)
    L = []
    bar = "-" * 64
    L.append(bar)
    L.append(f" {now:%H:%M}  phase: {phase.value.upper().replace('_', ' ')}")
    meat = {}
    amb = None
    for r in eng.readings:
        if r.t <= now:
            if r.role == ProbeRole.MEAT:
                meat[r.probe_id] = r
            else:
                amb = r
    if meat or amb:
        parts = [f"{pid.replace('manual-', '')} {r.temp_f:.0f} F ({fmt_t(r.t)})" for pid, r in meat.items()]
        if amb:
            parts.append(f"oven {amb.temp_f:.0f} F ({fmt_t(amb.t)})")
        L.append(" last: " + ",  ".join(parts))
    if phase in (Phase.SETUP, Phase.LOW_ROAST) and p.pull_time:
        left = (p.pull_time - now).total_seconds() / 60
        L.append(f" PULL at {plan.pull_temp_f:.0f} F:  ~{fmt_t(p.pull_time)}  (in {fmt_hm(left)})   "
                 f"80% range {fmt_t(p.pull_time_lo)} - {fmt_t(p.pull_time_hi)}"
                 + ("   [if put in now]" if phase == Phase.SETUP else ""))
    elif p.pull_time:
        L.append(f" Pulled at {fmt_t(p.pull_time)}")
    if p.dinner_ready_time:
        tgt = f"   dinner target {fmt_t(plan.dinner_time)}" if plan.dinner_time else ""
        L.append(f" Dinner ready: ~{fmt_t(p.dinner_ready_time)}{tgt}")
    st = {Status.AHEAD: "AHEAD", Status.BEHIND: "BEHIND", Status.ON_TRACK: "ON TRACK",
          Status.INSUFFICIENT_DATA: "EARLY (not enough data yet)"}[p.status]
    vs = ""
    if p.minutes_vs_target is not None:
        # the engine counts the buffer only until the pull
        buffer = f" incl. {plan.buffer_min:.0f} min buffer" if plan.buffer_min and phase in (Phase.SETUP, Phase.LOW_ROAST) else ""
        vs = f"  ({'+' if p.minutes_vs_target >= 0 else ''}{p.minutes_vs_target:.0f} min vs target{buffer})"
    due = p.fitted_params.get("pull_due")
    if due and due["well_past"]:
        guess = due["estimated"] or due["doubt"]
        st = f"PAST THE PULL by {'about ' if guess else ''}{due['past_f']:.0f} F{' (estimate)' if guess else ''}"
    elif due and due["doubt"]:
        st = "CHECK THE PROBE (it may have moved)"
    L.append(f" Status: {st}{vs}")
    if p.recommendation:
        r = p.recommendation
        L.append(f" >> {r.action}")
        L.append(f"    {r.reason}")
        if r.gray_band_note:
            L.append(f"    {r.gray_band_note}")
    for n in p.notes:
        L.append(f"  * {n}")
    if p.core_forecast and phase == Phase.LOW_ROAST:
        pts = p.core_forecast[::max(1, len(p.core_forecast) // 6)]
        L.append("  core forecast: " + "  ".join(f"{fmt_t(t)} {v:.0f}" for t, v in pts))
    L.append(bar)
    return "\n".join(L)


HELP = __doc__.split("Quick reference:")[1]


# ------------------------------------------------------------------ session

class Session:
    """Terminal UI over a shared CookSession (roastcmd.session)."""

    def __init__(self, store: CookStore, cid: str, eng: CookEngine):
        self.core = CookSession(store, cid, eng)
        self.core.add_listener(self._on_event)
        self._stop = threading.Event()
        self.radio = None  # radio.RadioService, with --radio

    store = property(lambda self: self.core.store)
    cid = property(lambda self: self.core.cid)
    eng = property(lambda self: self.core.eng)
    lock = property(lambda self: self.core.lock)
    undo_stack = property(lambda self: self.core.undo_stack)

    # ------------------------------------------------------------------ radio
    def notify(self, text: str) -> None:
        """Print from a background thread without losing the prompt."""
        print(f"\n  [radio] {text}\nroast> ", end="", flush=True)

    def _on_event(self, ev: dict) -> None:
        if ev["type"] == "notice":
            self.notify(ev["text"])

    def add_radio_reading(self, r: Reading) -> None:
        self.core.ingest_reading(r)

    def start_radio(self, exe: str, probes_path: str, refresh_min: float, gain: float | None = None) -> bool:
        from .radio import RadioService, radio_dir
        radio = RadioService(exe, probes_path, gain, folder=radio_dir(self.store),
                             notice=lambda text, level, **_: self.core.notice(text, level))
        roles, labels = radio.roles(), radio.labels()   # the CLI's one cook holds every probe
        try:
            def watch() -> None:
                radio.check_silence(self.core.radio_started)   # None until the cook holds probes
                self.core.check_probes()
                self.core.check_steps()
            probes = radio.start(self.core.ingest_reading, on_watch=watch)
        except RadioError as e:
            print(f"  ! radio: {e}")
            return False
        self.radio = radio
        self.core.expect_probes(roles, labels, radio.started)
        threading.Thread(target=self._refresh, args=(refresh_min,), daemon=True,
                         name="radio-refresh").start()
        print(f"  radio on: {', '.join(f'{p} ({r})' for p, r in probes)}. "
              f"Status reprints every {refresh_min:g} min; type 'radio' for live probe readings.")
        return True

    def _refresh(self, refresh_min: float) -> None:
        last_print = time.monotonic()
        while not self._stop.wait(20):
            if not self.radio.running:
                return
            if refresh_min > 0 and time.monotonic() - last_print >= refresh_min * 60:
                last_print = time.monotonic()
                now = now_local()
                if self.eng.phase_at(now) not in (Phase.SETUP, Phase.DONE):
                    with self.lock:
                        print()
                        self.predict_and_show(now)
                    print("roast> ", end="", flush=True)

    def show_radio(self) -> None:
        if self.radio is None:
            print("  radio is off (start with --radio)")
            return
        now = now_local()
        for pid, role in self.core.radio_expected.items():
            last = self.core.probe_last.get(pid)
            if last:
                print(f"   {pid:10s} {role:8s} {last.temp_f:6.1f} F   {int((now - last.t).total_seconds())} s ago")
            else:
                print(f"   {pid:10s} {role:8s}   (nothing yet)")

    def stop_radio(self) -> None:
        self._stop.set()
        if self.radio is not None:
            self.radio.stop()

    def current_phase(self, t: datetime) -> Phase:
        return self.eng.phase_at(t)

    def add_reading(self, key: str, val: float, t: datetime) -> str:
        return self.core.add_reading(key, val, t)

    def add_event(self, phase: Phase, t: datetime, sp: float | None = None, note: str = "") -> None:
        self.core.add_event(phase, t, sp, note)

    def undo(self) -> str:
        return self.core.undo()

    def predict_and_show(self, now: datetime | None = None) -> Prediction:
        now = now or now_local()
        p = self.core.predict(now)
        print(format_prediction(p, self.eng, now))
        return p

    def show_history(self) -> None:
        items = [(r.t, f"{r.probe_id:18s} {r.temp_f:6.1f} F") for r in self.eng.readings]
        items += [(e.t, f"EVENT {e.phase.value}{' sp=' + str(e.oven_setpoint_f) if e.oven_setpoint_f else ''} {e.note}")
                  for e in self.eng.events]
        for t, s in sorted(items, key=lambda x: x[0]):
            print(f"   {t:%H:%M}  {s}")

    def show_plan(self, now: datetime) -> None:
        roast, plan = self.eng.roast, self.eng.plan
        name = display_info(roast, plan)["name"]
        if name:
            print(f"   Profile: {name}")
        cut = CUTS.get(roast.cut)
        ribs = f"{roast.ribs or '?'} ribs, " if roast.ribs or (cut and cut.has_ribs) else ""
        print(f"   Roast: {roast.weight_lb} lb, {ribs}{roast.length_in} in long, "
              f"girth {roast.girth_in} in. {roast_geometry(roast).describe()}")
        tgt = planner.target_pull_time(plan)
        after = (f"(sear preheat {plan.sear_preheat_min:.0f} during it) + sear {plan.sear_min:.0f} min"
                 if planner.has_sear(plan) else "min, no sear")
        print(f"   Pull {plan.pull_temp_f:.0f} F; rest {plan.rest_min:.0f} {after}; buffer {plan.buffer_min:.0f} min. Target pull: {fmt_t(tgt)}")
        start_txt = "cold oven, from switch-on" if plan.cold_start else "preheated oven"
        print(f"   Uncalibrated (prior) cook time ({start_txt}{"; the ranges assume you follow the oven advice" if tgt else ""}):")
        for sp in range(int(plan.oven_min_f), int(plan.oven_max_f) + 1, 10):
            q = planner.prior_cook_minutes(roast, plan, float(sp))
            lo, hi = planner.setup_range_minutes(roast, plan, float(sp), q, tgt is not None)
            line = f"     {sp} F: {fmt_hm(q[1])} (80%: {fmt_hm(lo)}-{fmt_hm(hi)})"
            if tgt:
                put = tgt - timedelta(minutes=planner.slow_side_minutes(q[1], q[2]))
                line += f"   {'roast in + oven on' if plan.cold_start else 'put in'} by {fmt_t(put)}"
            print(line)

    def handle(self, line: str) -> bool:
        """Process one command. Returns False to quit."""
        now = now_local()
        line = line.strip()
        if line.lower() in ("q", "quit", "exit"):
            return False
        if line in ("", "p", "s", "status"):
            self.predict_and_show(now)
            return True
        try:
            body, t = split_when(line, now)
        except ValueError as e:
            print(f"  ! {e}")
            return True
        toks = body.split()
        cmd = toks[0].lower() if toks else ""
        args = toks[1:]
        try:
            if cmd in PROBES or re.fullmatch(r"(m1?|m2|o|a)\d+(\.\d+)?", cmd):
                m = None if cmd in PROBES else re.fullmatch(r"(m1?|m2|o|a)(\d+(?:\.\d+)?)", cmd)
                if m:  # "m87"
                    cmd, args = m.group(1), [m.group(2)]
                if not args:
                    raise ValueError(f"usage: {cmd} <temp F>")
                msg = self.add_reading(cmd, float(args[0]), t)
                if msg:
                    print("  " + msg)
            elif cmd in PHASE_CMDS:
                sp = float(args[0]) if args else None
                for ln in self.core.phase_change(PHASE_CMDS[cmd], t, sp):
                    print("  " + ln)
            elif cmd in ("sp", "setpoint", "oven"):
                print("  " + self.core.set_setpoint(float(args[0]), t))
            elif cmd == "door":
                print("  " + self.core.door(t))
            elif cmd == "dinner":
                print("  " + self.core.set_dinner(parse_clock(" ".join(args), now)))
            elif cmd in ("pulltemp", "pt"):
                print("  " + self.core.set_pull_temp(float(args[0])))
            elif cmd == "restmin" and args:
                self.core.set_rest_min(float(args[0]))
            elif cmd == "undo":
                print("  " + self.undo())
            elif cmd in ("hist", "history"):
                self.show_history()
                return True
            elif cmd == "radio":
                self.show_radio()
                return True
            elif cmd == "relink":
                answer = args[0].lower() if args else ""
                if answer not in ("yes", "y", "no", "n"):
                    raise ValueError("usage: relink yes | relink no [new id]")
                new_id = args[1] if len(args) > 1 else None
                if self.radio is None:
                    raise LookupError("the radio is off (start with --radio)")
                print("  " + self.radio.answer_relink(answer.startswith("y"), new_id=new_id))
                return True
            elif cmd == "plan":
                self.show_plan(now)
                return True
            elif cmd in ("help", "h", "?"):
                print(HELP)
                return True
            else:
                print(f"  ? unknown command {cmd!r} (type help)")
                return True
        except (ValueError, LookupError) as e:
            print(f"  ! {e}")
            return True
        self.predict_and_show(now)
        return True

    def loop(self) -> None:
        print(f"\nCook {self.cid}  (data in {self.store.path(self.cid)})")
        print("Type 'help' for commands, Enter to refresh, 'q' to quit (you can resume later).")
        self.predict_and_show()
        while True:
            try:
                line = input("roast> ")
            except (EOFError, KeyboardInterrupt):
                print()
                break
            try:
                with self.lock:
                    if not self.handle(line):
                        break
            except Exception as e:  # never lose the session to a bug mid-cook
                print(f"  ! error: {type(e).__name__}: {e} (entry was saved if it said ok)")
        self.stop_radio()
        radio = " --radio" if self.radio is not None else ""
        print(f"Bye. Resume with:  python -m roastcmd.cli resume {self.cid}{radio}")


def create_interactive(store: CookStore) -> Session:
    now = now_local()
    print("\nNew cook. Press Enter to accept [defaults].")
    profile = ask_profile()
    has_ribs = CUTS[profile.cut].has_ribs
    ribs, bone_in = None, profile.bone_in
    weight = ask("Weight (lb)", cast=float)
    if has_ribs:
        ribs = ask("Number of ribs", default=max(1, round(weight / 2.3)), cast=int)
    cut = CUTS[profile.cut]
    length = ask("Length along the backbone (in)" if has_ribs else
                 f"Length: {cut.length_hint} (in)" if cut.length_hint else "Length (in)", cast=float)
    girth = ask(f"Girth: {cut.girth_hint or 'tape around the thickest part, any bones included'} (in)", cast=float)
    if has_ribs:
        bone_in = ask_yes("Bone-in?", profile.bone_in)
    print(f"  Probe: {CUTS[profile.cut].probe_hint}.")
    if CUTS[profile.cut].probe2_hint:
        print(f"  Second probe: {CUTS[profile.cut].probe2_hint}.")
    start = ask("Core temp when it goes in (F)", default=38.0, cast=float)
    pull = ask("Pull temp (F)", default=profile.pull_temp_f, cast=float)
    cold = ask_yes("Cold oven start?", profile.cold_start)
    sear = profile.sear_min > 0
    oven = ask("Low-oven set point (F)" if sear else "Oven set point (F)", default=profile.low_oven_f, cast=float)
    dinner_raw = ask("Dinner time (e.g. 18:30; blank = none)", optional=True)
    dinner = None
    if dinner_raw:
        dinner = parse_clock(dinner_raw, now)
        if dinner < now:
            print(f"    note: {dinner:%H:%M} is earlier than now; using tomorrow")
            dinner += timedelta(days=1)
    conv = ask_yes("Convection fan on?", profile.convection)
    uncovered = ask_yes("Rest uncovered (no foil)?", profile.rest_uncovered)
    plan = plan_for(profile.id, pull_temp_f=pull, dinner_time=dinner, low_oven_f=oven, convection=conv,
                    cold_start=cold, rest_uncovered=uncovered)
    sear_txt = f"sear preheat {plan.sear_preheat_min:.0f} min, sear {plan.sear_min:.0f} min" if sear else "no sear"
    if not ask_yes(f"Rest {plan.rest_min:.0f} min, {sear_txt}, buffer {plan.buffer_min:.0f} min. OK?", True):
        plan.rest_min = ask("Rest (min)", default=plan.rest_min, cast=float)
        if sear:
            plan.sear_preheat_min = ask("Sear preheat (min)", default=plan.sear_preheat_min, cast=float)
            plan.sear_min = ask("Sear (min)", default=plan.sear_min, cast=float)
        plan.buffer_min = ask("Buffer (min)", default=plan.buffer_min, cast=float)
    label = ask("Label (optional)", optional=True) or ""
    roast = Roast(weight_lb=weight, length_in=length, girth_in=girth, bone_in=bone_in, ribs=ribs,
                  start_temp_f=start, cut=profile.cut)
    cid = store.create(roast, plan, now, label)
    eng = CookEngine(roast, plan)
    s = Session(store, cid, eng)
    s.show_plan(now)
    return s


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m roastcmd.cli", description="Roast Command manual entry")
    ap.add_argument("cmd", nargs="?", default="", choices=["", "new", "resume", "list"])
    ap.add_argument("cook_id", nargs="?")
    ap.add_argument("--data", help="cooks directory (default: data/cooks)")
    ap.add_argument("--radio", action="store_true",
                    help="read the ThermoPro probes live via rtl_433 (see docs/RADIO_SETUP.md)")
    ap.add_argument("--exe", default=DEFAULT_RTL433_EXE, help="path to rtl_433.exe")
    ap.add_argument("--probes", default="data/probes.json", help="probe map from `discover`")
    ap.add_argument("--gain", type=float, help="radio tuner gain (default 30; try 49.6 if readings drop out)")
    ap.add_argument("--refresh", type=float, default=5.0,
                    help="with --radio, reprint the prediction every N minutes (0 = never)")
    a = ap.parse_args(argv)
    # Radio warnings (rtl_433 restarts, a dongle failing) with the time, as in the server (#143).
    setup_logging(logging.INFO, logger="roastcmd")

    def run(s: Session) -> None:
        if a.radio and not s.start_radio(a.exe, a.probes, a.refresh, a.gain):
            print("  continuing with manual entry only")
        s.loop()
    store = CookStore(a.data)
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    if a.cmd == "list":
        for c in store.list_cooks():
            print(c)
        return 0
    cooks = own_cooks(store)
    if a.cmd == "resume" or (a.cmd == "" and cooks and
                             input(f"Resume most recent cook {cooks[-1]}? (y/n) [n]: ").strip().lower().startswith("y")):
        cid = a.cook_id or (cooks[-1] if cooks else None)
        if not cid:
            print("No cooks to resume.")
            return 1
        try:
            eng = store.load_engine(cid)
        except FileNotFoundError as e:
            print(e)
            return 1
        run(Session(store, cid, eng))
        return 0
    try:
        s = create_interactive(store)
    except (EOFError, KeyboardInterrupt):
        print("\ncanceled")
        return 1
    if s.eng.plan.cold_start:
        print("\nRoast (probe in) goes into the COLD oven, bottom third. When you TURN THE OVEN ON, type:  in"
              "\n(or 'in @13:05' to backdate)")
    else:
        print("\nWhen the roast goes in, type:  in      (or 'in 225' for another set point, 'in @13:05' to backdate)")
    if a.radio:
        print("Radio: put the meat probes in the roast first; meat readings before 'in' count as the "
              "starting temperature.")
    run(s)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
