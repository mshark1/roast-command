"""Play the simulated cooks through Roast Command and log what it says next to what is really happening.

    py -3.14 -m scenarios.run_app [--story 176] [--kit own|app] [--every 1] [--out scenarios/out]

This is the only file here that knows the app. The scripts and simulate.py must never import it or be
changed to suit it. If a story does not fit the app, that is a finding for the report.

Each cook runs with two kits:
  own   the thermometer in the story, typed in by hand only when the cook looks at it
  app   a leave-in probe in the center and an oven air probe, read every minute. They are marked as radio
        readings, so the app's filter for sudden jumps applies as it would to real probes

The app is told only what a cook would enter: the roast, the plan, in, out, a new oven setting, served.
Hidden events never reach it. Neither do power outages and door openings the cook knows about: the log
notes where that matters.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import re
import tempfile
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from roastcmd.engine import CookEngine
from roastcmd.limits import check_cook
from roastcmd.models import Phase, ProbeRole, Reading, Roast
from roastcmd.profiles import PROFILES, plan_for
from roastcmd.session import CookSession
from roastcmd.spikes import RADIO_SOURCE
from roastcmd.store import CookStore

from . import simulate as sim

HERE = Path(__file__).resolve().parent
KITS = ("own", "app")
DAY = datetime(2026, 1, 4, tzinfo=timezone(timedelta(hours=-8)))  # a fixed zone, so runs repeat anywhere
CENTER, AIR = "app-center", "app-air"


class StepClock:
    speed = 1.0

    def __init__(self, t: datetime):
        self.t = t

    def now(self) -> datetime:
        return self.t


def at(clock: str) -> datetime:
    return DAY + timedelta(minutes=sim.to_minutes(clock))


def setup(name: str) -> dict:
    """How this cook would set the app up, from app_setup/, or why the app cannot be run on it (`not_run`)."""
    return json.loads((HERE / "app_setup" / f"{name}.json").read_text(encoding="utf-8"))


def make_cook(name: str, script: dict):
    """The roast and plan as the cook would enter them. No story so far has a sear, so sear_min is 0.
    `bone_in` in app_setup/ answers the app's bone-in question; left out, it is boneless."""
    if len(script["food"]) != 1:
        raise ValueError(f"{name} has {len(script['food'])} foods, and this adapter runs one cook at a time")
    s, food = setup(name), script["food"][0]
    plan = plan_for(s["profile"], pull_temp_f=float(s["pull_f"]), low_oven_f=float(script["cooker"]["set_f"]),
                    dinner_time=at(script["dinner"]), sear_min=0.0, sear_preheat_min=0.0,
                    rest_uncovered=False, cold_start=False)
    cut = next(p.cut for p in PROFILES if p.id == s["profile"])
    roast = Roast(weight_lb=food["weight_lb"], length_in=food["length_in"],
                  girth_in=round(math.pi * food["diameter_in"], 1), bone_in=s.get("bone_in", False), cut=cut)
    check_cook(roast, plan)
    return roast, plan


def with_app_probes(script: dict) -> dict:
    """A copy of the script with a leave-in center probe, unless the cook already has a leave-in one."""
    s = copy.deepcopy(script)
    if not any(t["in_use_from_start"] for t in s["thermometers"]):
        first = s["thermometers"][0]
        s["thermometers"].append(dict(first, id=CENTER, where="added for the app", lag_s=20,
                                      in_use_from_start=True))
    return s


def looks(script: dict, events: list[dict]) -> set[tuple[str, str]]:
    """(time, thermometer) each time the cook reads the center. A check the cook knows is elsewhere, such as the
    outer meat, is left out: the app has no place for it. A probe that slipped unnoticed still counts."""
    out = {(e["at"], x["thermometer"]) for e in events for x in sim.effects_of(e) if x["type"] == "spot_check"}
    out |= {(e["at"], e["decided_by"]["thermometer"]) for e in events if "decided_by" in e}
    near = {(sim.to_minutes(t), i) for t, i in out}
    for a in script["anchors"]:  # an anchor just after a look is the same look
        m = sim.to_minutes(a["at"])
        if not any(i == a["thermometer"] and 0 <= m - n <= 2 for n, i in near):
            out.add((a["at"], a["thermometer"]))
    center = {t["id"]: t["depth_in"] for t in script["thermometers"]}
    for e in events:
        for x in sim.effects_of(e):
            if x["type"] == "move_thermometer" and not e["hidden"] and x["depth_in"] != center[x["thermometer"]]:
                out.discard((e["at"], x["thermometer"]))
    return out


def app_entries(events: list[dict]) -> list[tuple[str, str, float | None]]:
    """What the cook enters in the app. Hidden events are dropped here. The food goes in once and comes out once: covering
    it later, or putting it back only to keep warm, is not a new start or pull."""
    out, roasting = [], False
    for e in events:
        if e["hidden"]:
            continue
        for x in sim.effects_of(e):
            if x["type"] == "put_in" and not any(what == "in" for _, what, _ in out):
                roasting = True
                out.append((e["at"], "in", None))
            elif x["type"] == "take_out" and roasting:
                roasting = False
                out.append((e["at"], "out", None))
            elif x["type"] == "serve":
                out.append((e["at"], "served", None))
            elif x["type"] == "oven_on" and roasting:  # later settings are for other food
                out.append((e["at"], "set", float(x["set_f"])))
            elif x["type"] == "mark" and "dinner" in x:
                out.append((e["at"], "dinner", at(x["dinner"])))
    return out


def shape(text: str) -> str:
    """A message without its numbers, so one that only counts down is not repeated in the log."""
    return re.sub(r"[-+]?\d+(:\d+)?(\.\d+)?( [AP]M)?", "#", text)


def middle_of(fields: list, put_in: int) -> tuple:
    """The point that is coldest an hour after the food goes in (at minute `put_in`), while the oven is still steady (check
    that for a new story). Not the coldest point at each minute: once the oven is off or the meat rests, that is a
    corner, not the middle. And not an hour after the start: the food can still be in the fridge, the same all through."""
    at_hour = fields[min(put_in + 60, len(fields) - 1)]
    return np.unravel_index(int(at_hour.argmin()), at_hour.shape)


def run(name: str, version: str, kit: str, every: int = 1) -> dict:
    script = sim.load_scripts()[name]
    rows, events, ledger = sim.simulate(with_app_probes(script) if kit == "app" else script, version)
    entries, reads = app_entries(events), looks(script, events)
    leave_in = [k[:-len("_reads_f")] for k in rows[0] if k.endswith("_reads_f") and rows[0][k] != ""]
    food = script["food"][0]["id"]
    put_in = next(sim.to_minutes(t) for t, what, _ in entries if what == "in") - sim.to_minutes(script["start"])
    fields = ledger["fields"][food]
    middle = middle_of(fields, put_in)
    log: list[dict] = []
    sent = 0

    with tempfile.TemporaryDirectory() as folder:
        roast, plan = make_cook(name, script)
        clock = StepClock(at(script["start"]))
        store = CookStore(Path(folder))
        s = CookSession(store, store.create(roast, plan, clock.t, name), CookEngine(roast, plan), clock=clock)

        def say(who: str, text: str, **extra) -> None:
            log.append({"at": f"{clock.t:%H:%M}", "who": who, "text": text, **extra})

        s.add_listener(lambda ev: say("app", ev["text"], kind=ev["level"]) if ev["type"] == "notice" else None)
        if kit == "app":  # so check_probes, which the server runs for radio probes, can say when one goes silent
            s.expect_probes({**{i: ProbeRole.MEAT for i in leave_in}, AIR: ProbeRole.AMBIENT}, {},
                            at(script["start"]) + timedelta(minutes=put_in))
        seen, last_action, last_pull = set(), None, None
        for row in rows:
            clock.t = at(row["time"])
            if kit == "app" and row["minute"] >= put_in:  # the probes go in with the food
                for i in leave_in:
                    if row[f"{i}_reads_f"] != "":
                        s.ingest_reading(Reading(clock.t, i, ProbeRole.MEAT, float(row[f"{i}_reads_f"]),
                                                 RADIO_SOURCE))
                        sent += 1
                s.ingest_reading(Reading(clock.t, AIR, ProbeRole.AMBIENT, round(row["cooker_true_f"]), RADIO_SOURCE))
                sent += 1
                s.check_probes(clock.t)
            for e in (e for e in events if e["at"] == row["time"]):
                say("hidden" if e["hidden"] else e["who"], e["what"])
            if kit == "own":
                shown = [(i, row[f"{i}_reads_f"]) for t, i in sorted(reads)
                         if t == row["time"] and row[f"{i}_reads_f"] != ""]
                if shown:  # one center reading a minute: every thermometer here is pushed to the same spot
                    warning = s.add_reading("m", float(shown[0][1]), clock.t)
                    sent += 1
                    say("entered", f"{shown[0][0]} reads {shown[0][1]} F")
                    if warning:
                        say("app", warning, kind="reply")
            for t, what, value in entries:
                if t != row["time"]:
                    continue
                if what == "set":
                    s.set_setpoint(value, clock.t)
                elif what == "dinner":
                    s.set_dinner(value)
                else:
                    phase = {"in": Phase.LOW_ROAST, "out": Phase.REST, "served": Phase.DONE}[what]
                    for line in s.phase_change(phase, clock.t)[1:]:
                        say("app", line, kind="reply")
            if row["minute"] % every and row is not rows[-1]:
                continue
            p = s.predict(clock.t)
            for n in p.notes:
                if shape(n) not in seen:
                    say("app", n, kind="note")
            seen = {shape(n) for n in p.notes}
            action = p.recommendation.action if p.recommendation else None
            if action != last_action and action:
                say("app", f"{action} ({p.recommendation.reason})", kind="advice")
            last_action = action
            moved = p.pull_time and (last_pull is None or abs(p.pull_time - last_pull) >= timedelta(minutes=10))
            if moved:
                ready = f", dinner ready {p.dinner_ready_time:%H:%M}" if p.dinner_ready_time else ""
                say("app", f"take out at {p.pull_time:%H:%M}{ready}", kind="forecast")
                last_pull = p.pull_time
            for x in log:
                if "true_f" not in x:
                    x.update(true_f=round(float(fields[row["minute"]][middle]), 1), oven_f=row["cooker_true_f"])
    return {"story": name, "title": script["title"], "stand_in": setup(name).get("stand_in"), "version": version,
            "kit": kit, "readings": sent, "questions": script["helper_questions"], "log": log}


def markdown(r: dict) -> str:
    out = [f"# {r['title']}: {r['version']}, {r['kit']} kit", "",
           f"{r['readings']} readings reached the app. Meat is the true temperature in the middle.", "",
           *([f"**Stand-in profile:** {r['stand_in']}", ""] if r["stand_in"] else []),
           "| Time | Meat | Oven | Who | What |", "|---|---|---|---|---|"]
    for x in r["log"]:
        who = f"**app** {x['kind']}" if x["who"] == "app" else x["who"]
        out.append(f"| {x['at']} | {x['true_f']:.0f} | {x['oven_f']:.0f} | {who} | {x['text'].replace('|', '/')} |")
    out += ["", "## Questions to judge the app by", "", "From the story, written without knowing the app. A person answers "
            "them from the log above.", ""]
    for q in r["questions"]:
        known = q["first_knowable"]
        first = known.get("left_in_thermometers" if r["kit"] == "app" else "cook_thermometer", known["cook_thermometer"])
        out.append(f"- **{q['question']}** Knowable from {first['at']}, useful until {q['useful_until']['at']}. "
                   f"Good: {q['good']} True answer: {(q['true_answer'] or {'value': 'none, a person judges'})['value']}")
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description="Play the simulated cooks through Roast Command.")
    ap.add_argument("--story", default="", help="only stories whose name contains this")
    ap.add_argument("--kit", choices=KITS, help="only this kit (default: both)")
    ap.add_argument("--every", type=int, default=1, help="minutes between forecasts")
    ap.add_argument("--out", type=Path, default=HERE / "out")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    scripts = {n: s for n, s in sim.load_scripts().items() if args.story in n}
    for name in [n for n in scripts if "not_run" in setup(n)]:
        print(f"{name} not run: {setup(name)['not_run']}")
        del scripts[name]
    jobs = [(name, version, kit, args.every) for name, script in scripts.items()
            for version in script["versions"] for kit in ([args.kit] if args.kit else KITS)]
    with ProcessPoolExecutor(max_workers=min(4, len(jobs) or 1)) as pool:
        for r in pool.map(run, *zip(*jobs)) if jobs else ():
            path = args.out / f"{r['story']}-{r['version']}-{r['kit']}"
            path.with_suffix(".json").write_text(json.dumps(r, indent=1), encoding="utf-8")
            path.with_suffix(".md").write_text(markdown(r), encoding="utf-8")
            print(f"{path.with_suffix('.md')}: {sum(x['who'] == 'app' for x in r['log'])} app messages")


if __name__ == "__main__":
    main()
