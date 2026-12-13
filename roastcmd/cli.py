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
"""
from __future__ import annotations

import argparse
import re
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from . import planner
from .engine import CookEngine
from .models import CookPlan, Phase, PhaseEvent, Prediction, ProbeRole, Reading, Roast, Status
from .physics import roast_geometry
from .store import CookStore

PROBES = {
    "m": ("manual-meat-1", ProbeRole.MEAT), "m1": ("manual-meat-1", ProbeRole.MEAT),
    "m2": ("manual-meat-2", ProbeRole.MEAT),
    "o": ("manual-ambient-1", ProbeRole.AMBIENT), "a": ("manual-ambient-1", ProbeRole.AMBIENT),
}
DEFAULT_RTL433_EXE = r"C:\rtl_433\rtl_433.exe" if Path(r"C:\rtl_433\rtl_433.exe").exists() else "rtl_433"
PHASE_CMDS = {"in": Phase.LOW_ROAST, "pull": Phase.REST, "rest": Phase.REST,
              "preheat": Phase.SEAR_PREHEAT, "sear": Phase.SEAR, "done": Phase.DONE}


def now_local() -> datetime:
    return datetime.now().astimezone()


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
        return rest, now - timedelta(minutes=int(tok[1:]))
    t = parse_clock(tok, now)
    if t > now + timedelta(minutes=5):
        raise ValueError(f"{t:%H:%M} is in the future")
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


def fmt_t(t: datetime | None) -> str:
    return "--:--" if t is None else t.strftime("%H:%M")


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
        vs = f"  ({'+' if p.minutes_vs_target >= 0 else ''}{p.minutes_vs_target:.0f} min vs target incl. {plan.buffer_min:.0f} min buffer)"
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
    def __init__(self, store: CookStore, cid: str, eng: CookEngine):
        self.store, self.cid, self.eng = store, cid, eng
        self.undo_stack: list[tuple[str, object]] = []
        # The radio thread and the prompt both touch the engine and the store.
        self.lock = threading.RLock()
        self.radio = None  # Rtl433Source when --radio
        self.radio_started: datetime | None = None
        self.radio_last: dict[str, tuple[datetime, float]] = {}
        self.radio_expected: dict[str, str] = {}  # probe_id -> role, from the probe map
        self.radio_dropped: set[str] = set()
        self._stop = threading.Event()

    # ------------------------------------------------------------------ radio
    def notify(self, text: str) -> None:
        """Print from a background thread without losing the prompt."""
        print(f"\n  [radio] {text}\nroast> ", end="", flush=True)

    def add_radio_reading(self, r: Reading) -> None:
        with self.lock:
            self.eng.add_reading(r)
            self.store.append_reading(self.cid, r)
            self.radio_last[r.probe_id] = (r.t, r.temp_f)
            if r.probe_id in self.radio_dropped:
                self.radio_dropped.discard(r.probe_id)
                self.notify(f"{r.probe_id} is back: {r.temp_f:.1f} F")

    def start_radio(self, exe: str, probes_path: str, refresh_min: float, gain: float | None = None) -> bool:
        from .ingest.rtl433 import DEFAULT_ARGS, AutoRelinker, ProbeMap, Rtl433Source
        try:
            pm = ProbeMap.load(probes_path)
        except (OSError, ValueError, KeyError) as e:
            print(f"  ! radio: can't load probe map {probes_path}: {e}\n"
                  "    run: python -m roastcmd.ingest.rtl433 discover --exe C:\\rtl_433\\rtl_433.exe")
            return False
        if not len(pm):
            print(f"  ! radio: {probes_path} has no probes; run discover first")
            return False
        self.radio_expected = {a.probe_id: a.role.value for a in pm.assignments}

        def relinked(model: str, old: str, new: str) -> None:
            self.notify(f"{model} changed id {old} -> {new} (new batteries?). Following it; "
                        f"probe map updated.")

        relinker = AutoRelinker(pm, save_path=probes_path, on_relink=relinked,
                                on_warning=lambda t: self.notify(t))
        args = list(DEFAULT_ARGS)
        if gain is not None:
            args[args.index("-g") + 1] = f"{gain:g}"
        self.radio = Rtl433Source(pm, exe=exe, args=args, relinker=relinker,
                                  raw_log_path=self.store.path(self.cid) / "rtl433_raw.jsonl",
                                  on_unmapped=None)
        self.radio_started = now_local()
        self.radio.start(self.add_radio_reading)
        threading.Thread(target=self._radio_watch, args=(refresh_min,), daemon=True,
                         name="radio-watch").start()
        print(f"  radio on: {', '.join(f'{p} ({r})' for p, r in self.radio_expected.items())}. "
              f"Status reprints every {refresh_min:g} min; type 'radio' for live probe readings.")
        return True

    def _radio_watch(self, refresh_min: float) -> None:
        last_print = time.monotonic()
        while not self._stop.wait(20):
            now = now_local()
            thread = getattr(self.radio, "_thread", None)
            if thread is not None and not thread.is_alive():
                self.notify("radio stopped (rtl_433 missing or crashed?). Manual entry still works.")
                return
            for pid in self.radio_expected:
                last = self.radio_last.get(pid)
                since = last[0] if last else self.radio_started
                if since and (now - since) > timedelta(minutes=3) and pid not in self.radio_dropped:
                    self.radio_dropped.add(pid)
                    self.notify(f"nothing from {pid} for {(now - since).seconds // 60} min "
                                "(out of range, probe unplugged, or batteries?). "
                                "New batteries are picked up automatically.")
            if refresh_min > 0 and time.monotonic() - last_print >= refresh_min * 60:
                last_print = time.monotonic()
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
        for pid, role in self.radio_expected.items():
            last = self.radio_last.get(pid)
            if last:
                print(f"   {pid:10s} {role:8s} {last[1]:6.1f} F   {int((now - last[0]).total_seconds())} s ago")
            else:
                print(f"   {pid:10s} {role:8s}   (nothing yet)")

    def stop_radio(self) -> None:
        self._stop.set()
        if self.radio is not None:
            self.radio.stop(timeout=2)

    def current_phase(self, t: datetime) -> Phase:
        return self.eng.phase_at(t)

    def add_reading(self, key: str, val: float, t: datetime) -> str:
        pid, role = PROBES[key]
        if not (-20 <= val <= 700):
            raise ValueError(f"{val} F looks wrong")
        r = Reading(t=t, probe_id=pid, role=role, temp_f=val, source="manual")
        self.eng.add_reading(r)
        self.store.append_reading(self.cid, r)
        self.undo_stack.append(("reading", r))
        msg = ""
        prev = [x for x in self.eng.readings if x.probe_id == pid and x is not r and x.t <= t]
        if prev and abs(val - prev[-1].temp_f) > 25 and (t - prev[-1].t) <= timedelta(minutes=40):
            msg = f"(that's a {val - prev[-1].temp_f:+.0f} F jump from {prev[-1].temp_f:.0f} F: typo? type 'undo' to remove it)"
        if role == ProbeRole.MEAT and self.eng.phase_at(t) == Phase.SETUP:
            msg = "(roast not marked in the oven yet: this counts as the start temp. Type 'in' when it goes in.)"
        return msg

    def add_event(self, phase: Phase, t: datetime, sp: float | None = None, note: str = "") -> None:
        e = PhaseEvent(t=t, phase=phase, oven_setpoint_f=sp, note=note)
        self.eng.add_event(e)
        self.store.append_event(self.cid, e)
        self.undo_stack.append(("event", e))

    def undo(self) -> str:
        if not self.undo_stack:
            return "nothing to undo (this session)"
        kind, obj = self.undo_stack.pop()
        if kind == "reading":
            self.eng.readings.remove(obj)
            self.store.rewrite_readings(self.cid, self.eng.readings)
            return f"removed reading {obj.probe_id} {obj.temp_f:.0f} F @ {fmt_t(obj.t)}"
        self.eng.events.remove(obj)
        self.store.rewrite_events(self.cid, self.eng.events)
        self.eng._warm = None
        return f"removed event {obj.phase.value} {obj.note} @ {fmt_t(obj.t)}"

    def predict_and_show(self, now: datetime | None = None) -> Prediction:
        now = now or now_local()
        p = self.eng.predict(now)
        try:
            self.store.append_prediction(self.cid, p)
        except OSError as e:
            print(f"  (couldn't log prediction: {e})")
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
        print(f"   Roast: {roast.weight_lb} lb, {roast.ribs or '?'} ribs, {roast.length_in} in long, "
              f"girth {roast.girth_in} in. {roast_geometry(roast).describe()}")
        tgt = planner.target_pull_time(plan)
        print(f"   Pull {plan.pull_temp_f:.0f} F; rest {plan.rest_min:.0f} + preheat {plan.sear_preheat_min:.0f} "
              f"+ sear {plan.sear_min:.0f} min; buffer {plan.buffer_min:.0f} min. Target pull: {fmt_t(tgt)}")
        start_txt = "cold oven, from switch-on" if plan.cold_start else "preheated oven"
        print(f"   Uncalibrated (prior) cook time ({start_txt}):")
        for sp in range(int(plan.oven_min_f), int(plan.oven_max_f) + 1, 10):
            q = planner.prior_cook_minutes(roast, plan, float(sp))
            line = f"     {sp} F: {fmt_hm(q[1])} (80%: {fmt_hm(q[0])}-{fmt_hm(q[2])})"
            if tgt:
                put = tgt - timedelta(minutes=q[1] + 0.5 * (q[2] - q[1]))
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
                phase = PHASE_CMDS[cmd]
                sp = float(args[0]) if args else None
                if phase == Phase.LOW_ROAST and sp is None:
                    sp = self.eng.plan.low_oven_f
                if phase == Phase.SEAR_PREHEAT and sp is None:
                    sp = self.eng.plan.sear_oven_f
                self.add_event(phase, t, sp)
                print(f"  ok: {phase.value} at {fmt_t(t)}" + (f", oven {sp:.0f} F" if sp else ""))
                if phase == Phase.REST:
                    if self.eng.plan.cold_start:
                        print("  Rest UNCOVERED in a warm spot, probe left in to watch carryover. "
                              "Then crank the oven to max, pull the probe, sear ~10 min.")
                    else:
                        print("  Tent loosely with foil. Keep a probe in to watch carryover.")
            elif cmd in ("sp", "setpoint", "oven"):
                sp = float(args[0])
                ph = self.eng.phase_at(t)
                if ph == Phase.SETUP:
                    self.eng.plan.low_oven_f = sp
                    self.store.save_plan(self.cid, self.eng.plan)
                    print(f"  planned low-oven set point now {sp:.0f} F")
                else:
                    self.add_event(ph, t, sp, note="setpoint")
                    print(f"  ok: oven set to {sp:.0f} F at {fmt_t(t)}")
            elif cmd == "door":
                self.add_event(self.eng.phase_at(t), t, None, note="door")
                print(f"  ok: door opened at {fmt_t(t)}")
            elif cmd == "dinner":
                dt = parse_clock(" ".join(args), now)
                self.eng.plan.dinner_time = dt
                self.store.save_plan(self.cid, self.eng.plan)
                print(f"  dinner target {dt:%a %H:%M}")
            elif cmd in ("pulltemp", "pt"):
                self.eng.plan.pull_temp_f = float(args[0])
                self.store.save_plan(self.cid, self.eng.plan)
                print(f"  pull temp {self.eng.plan.pull_temp_f:.0f} F")
            elif cmd == "restmin" and args:
                self.eng.plan.rest_min = float(args[0])
                self.store.save_plan(self.cid, self.eng.plan)
            elif cmd == "undo":
                print("  " + self.undo())
            elif cmd in ("hist", "history"):
                self.show_history()
                return True
            elif cmd == "radio":
                self.show_radio()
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
        except (ValueError, IndexError) as e:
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


def method_plan(**kw) -> CookPlan:
    """CookPlan with the CLI's defaults for Alton Brown's current method (cold start at 250 F,
    planner may move 200-300 F, sear at 550 F for ~10 min). models.CookPlan defaults are
    left unchanged for other callers."""
    base = dict(pull_temp_f=118.0, low_oven_f=250.0, oven_min_f=200.0, oven_max_f=300.0,
                sear_oven_f=550.0, sear_min=10.0, cold_start=True)
    base.update(kw)
    return CookPlan(**base)


def create_interactive(store: CookStore) -> Session:
    now = now_local()
    print("\nNew cook. Press Enter to accept [defaults].")
    weight = ask("Weight (lb)", cast=float)
    ribs = ask("Number of ribs", default=max(1, round(weight / 2.3)), cast=int)
    length = ask("Length along the backbone (in)", cast=float)
    girth = ask("Girth: tape around the thickest part, bones included (in)", cast=float)
    bone_in = ask("Bone-in? (y/n)", default="y").lower().startswith("y")
    start = ask("Core temp when it goes in (F)", default=38.0, cast=float)
    pull = ask("Pull temp (F)", default=118.0, cast=float)
    cold = ask("Cold oven start (Alton Brown method)? (y/n)", default="y").lower().startswith("y")
    oven = ask("Low-oven set point (F)", default=250.0, cast=float)
    dinner_raw = ask("Dinner time (e.g. 18:30; blank = none)", optional=True)
    dinner = None
    if dinner_raw:
        dinner = parse_clock(dinner_raw, now)
        if dinner < now:
            print(f"    note: {dinner:%H:%M} is earlier than now; using tomorrow")
            dinner += timedelta(days=1)
    conv = ask("Convection fan on? (y/n)", default="n").lower().startswith("y")
    plan = method_plan(pull_temp_f=pull, dinner_time=dinner, low_oven_f=oven, convection=conv, cold_start=cold)
    if not ask(f"Rest {plan.rest_min:.0f} min, sear preheat {plan.sear_preheat_min:.0f} min, sear "
               f"{plan.sear_min:.0f} min, buffer {plan.buffer_min:.0f} min. OK? (y/n)", default="y").lower().startswith("y"):
        plan.rest_min = ask("Rest (min)", default=plan.rest_min, cast=float)
        plan.sear_preheat_min = ask("Sear preheat (min)", default=plan.sear_preheat_min, cast=float)
        plan.sear_min = ask("Sear (min)", default=plan.sear_min, cast=float)
        plan.buffer_min = ask("Buffer (min)", default=plan.buffer_min, cast=float)
    label = ask("Label (optional)", optional=True) or ""
    roast = Roast(weight_lb=weight, length_in=length, girth_in=girth, bone_in=bone_in, ribs=ribs,
                  start_temp_f=start)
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

    def run(s: Session) -> None:
        if a.radio and not s.start_radio(a.exe, a.probes, a.refresh, a.gain):
            print("  continuing with manual entry only")
        s.loop()
    store = CookStore(a.data)
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    cooks = store.list_cooks()
    if a.cmd == "list":
        for c in cooks:
            print(c)
        return 0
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
        print("\ncancelled")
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
