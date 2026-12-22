"""Tests that only story 174 needs. Run with: py -3.14 -m pytest tests
"""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import simulate as sim  # noqa: E402

SCRIPT = sim.load_scripts()["174-the-recital"]
QUESTIONS = SCRIPT["helper_questions"]


def run(version="responds_well", take_out=None):
    """One cook as in cooks/, or with the roast taken out at another time and the oven turned off a minute later."""
    script = copy.deepcopy(SCRIPT)
    if take_out:
        for a in script["versions"][version]["actions"]:
            if any(x["type"] == "take_out" for x in sim.effects_of(a)):
                a["at"] = take_out
            elif any(x["type"] == "oven_off" for x in sim.effects_of(a)):
                a["at"] = sim.to_clock(sim.to_minutes(take_out) + 1)
    rows, events, ledger = sim.simulate(script, version)
    return {r["time"]: r for r in rows}, events, sim.slowest_point_peak(ledger["fields"]["pork"])


def test_eli_is_told_before_he_acts():
    events = run()[1]
    texted = next(sim.to_minutes(e["at"]) for e in events if e["who"] == "Eli" and "Texts Omar" in e["what"])
    assert texted <= sim.when(events, tag="tells_eli") < sim.when(events, "take_out")


@pytest.mark.parametrize("version", SCRIPT["versions"])
def test_omar_does_nothing_at_home_before_he_is_back(version):
    events = run(version)[1]
    home = next(sim.to_minutes(e["at"]) for e in events if "Gets home" in e["what"])
    assert home >= sim.to_minutes("16:45") + 25  # the recital runs at least 25 minutes late
    assert sim.when(events, tag="sees_her_play") < home
    for e in events:
        if e["who"] == "Omar" and sim.to_minutes("15:00") < sim.to_minutes(e["at"]) < home:
            assert all(x["type"] == "mark" for x in sim.effects_of(e)), e["at"]


def test_138_is_enough_to_take_it_out_but_not_to_eat():
    rows, events, peak = run()
    out = sim.to_clock(sim.when(events, "take_out"))
    assert rows[out]["probe_reads_f"] < 145 <= peak
    assert QUESTIONS[0]["true_answer"]["value"] == f"{out}, at {rows[out]['probe_reads_f']} F"


def test_the_time_to_take_it_out_is_as_the_questions_say():
    first = QUESTIONS[0]["first_knowable"]["left_in_thermometers"]["at"]
    last = QUESTIONS[0]["useful_until"]["at"]
    assert 145 <= run(take_out=first)[2] <= 160
    assert run(take_out=last)[2] <= 160
    assert run(take_out=sim.to_clock(sim.to_minutes(last) + 1))[2] > 160


def test_when_the_pork_is_safe_matches_the_true_answer():
    rows = list(run()[0].values())
    held = next(i for i in range(len(rows)) if all(r["probe_reads_f"] >= 145 for r in rows[i:i + 4])) + 3
    assert rows[held]["time"] == QUESTIONS[2]["true_answer"]["value"]


def test_waiting_for_omar_is_safe_but_dry():
    assert run("does_nothing")[2] > 165
