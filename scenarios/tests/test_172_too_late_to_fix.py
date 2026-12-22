"""Tests that only story 172 needs. Run with: py -3.14 -m pytest tests
"""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import simulate as sim  # noqa: E402

SCRIPT = sim.load_scripts()["172-too-late-to-fix"]
QUESTIONS = SCRIPT["helper_questions"]


def run(version):
    rows, events, ledger = sim.simulate(SCRIPT, version)
    return {r["time"]: r for r in rows}, events, sim.slowest_point_peak(ledger["fields"]["pork"])


def taken_out_at(clock):
    """The reading at take-out, and the peak, if the pork came out at another time and rested uncovered."""
    script = copy.deepcopy(SCRIPT)
    for e in script["timeline"]:
        if any(x["type"] == "take_out" for x in sim.effects_of(e)):
            e["at"] = clock
    script["versions"] = {"early": {"actions": [{"at": "18:15", "what": "", "effect": {"type": "serve", "food": "pork"}}]}}
    rows, _, ledger = sim.simulate(script, "early")
    return {r["time"]: r for r in rows}[clock]["probe_reads_f"], sim.slowest_point_peak(ledger["fields"]["pork"])


def test_kept_warm_looks_at_every_minute_until_serving():
    rows = [{"time": f"18:0{m}", "pork_coldest_f": f} for m, f in enumerate([120, 141, 139, 145, 100])]
    events = [{"at": "18:03", "effect": {"type": "serve", "food": "pork"}}]

    def passed(after, f):
        return sim.check_rule({"type": "kept_warm", "food": "pork", "f": f, "after": after}, rows, events, None)[0]

    assert not passed("18:00", 139)  # too cold at the start
    assert not passed("18:01", 140)  # a dip in the middle counts
    assert passed("18:01", 139)  # 18:04 is after serving
    assert passed("18:03", 145)


def test_the_time_to_take_it_out_matches_the_true_answer():
    clock = QUESTIONS[0]["true_answer"]["value"][:5]
    reads, peak = taken_out_at(clock)
    assert QUESTIONS[0]["true_answer"]["value"] == f"{clock}, at {reads} F"
    assert peak == pytest.approx(145, abs=0.5)


def test_her_own_plan_would_have_overshot():
    reads, peak = taken_out_at("16:50")
    assert reads == 140 and peak == pytest.approx(156, abs=1)


def test_holding_keeps_it_warm_without_cooking_it_more():
    rows, events, peak = run("responds_well")
    back = next(e["at"] for e in events if e["at"] > "17:05" and any(x["type"] == "put_in" for x in sim.effects_of(e)))
    assert QUESTIONS[2]["true_answer"]["value"].startswith(f"Back in at {back}")
    assert peak == pytest.approx(169, abs=1)
    assert max(r["probe_reads_f"] for t, r in rows.items() if t > back) <= rows[back]["probe_reads_f"] + 1  # noise
    assert rows["18:15"]["probe_reads_f"] == 155


def test_foil_makes_little_difference_to_the_peak_but_the_outside_cools():
    rows, _, peak = run("does_nothing")
    assert 0 < peak - run("responds_well")[2] < 2
    assert rows["18:15"]["pork_coldest_f"] == pytest.approx(108, abs=1)
