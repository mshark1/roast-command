"""Checks that only story 173 needs: its helper answers and times match the simulation."""
import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import simulate as sim  # noqa: E402

SCRIPT = json.loads((ROOT / "scripts" / "173-the-beep-nobody-heard.json").read_text(encoding="utf-8"))
QUESTIONS = SCRIPT["helper_questions"]


@pytest.fixture(scope="module")
def good():
    rows, _, ledger = sim.simulate(SCRIPT, "responds_well")
    return {r["time"]: r for r in rows}, ledger["fields"]["chicken"]


def peak_if_out_at(clock):
    """The late version, with the chicken taken out at another time."""
    script = copy.deepcopy(SCRIPT)
    action, = [a for a in script["versions"]["does_nothing"]["actions"] if sim.when([a], "take_out") is not None]
    action["at"] = clock
    return sim.slowest_point_peak(sim.simulate(script, "does_nothing")[2]["fields"]["chicken"])


def test_times_and_readings_in_the_questions(good):
    rows, fields = good
    done = next(t for i, t in enumerate(rows) if sim.slowest_point_peak(fields[:i + 1]) >= 165)
    assert QUESTIONS[2]["true_answer"]["value"] == done
    assert QUESTIONS[2]["first_knowable"]["left_in_thermometers"]["at"] == done
    for question, clock in ((1, "17:02"), (2, "17:11")):
        known = QUESTIONS[question]["first_knowable"]["cook_thermometer"]
        assert known["at"] == clock and f"{rows[clock]['instant_reads_f']} F" in known["evidence"]
    assert f"{rows['17:00']['chicken_coldest_f']:.0f} F at 17:00" in QUESTIONS[1]["true_answer"]["value"]


def test_latest_useful_time_is_the_last_that_is_not_dry():
    latest = QUESTIONS[2]["useful_until"]["at"]
    assert peak_if_out_at(latest) <= 185 < peak_if_out_at(sim.to_clock(sim.to_minutes(latest) + 1))


def test_arthur_never_uses_a_number_he_cannot_read():
    assert all(r["instant_reads_f"] == "" for r in sim.simulate(SCRIPT, "does_nothing")[0])


def test_missed_timer_is_hidden():
    beep, = [e for e in SCRIPT["timeline"] if e["who"] == "Kitchen timer"]
    assert beep["at"] == "16:45" and beep["hidden"]
