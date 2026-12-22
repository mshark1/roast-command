"""What only story 163 needs: food that waits in the fridge, an oven that starts cold, and beef that is still warm."""
import copy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import simulate as sim  # noqa: E402

SCRIPT = sim.load_scripts()["163-the-late-guests"]
QUESTIONS = SCRIPT["helper_questions"]


@pytest.fixture(scope="module")
def cooks():
    return {v: sim.simulate(SCRIPT, v) for v in SCRIPT["versions"]}


def at(rows, clock):
    return next(r for r in rows if r["time"] == clock)


def variant(change, version="responds_well"):
    """The peak of the slowest-heating point after a change to a copy of the script."""
    script = copy.deepcopy(SCRIPT)
    change(script)
    for a in script["versions"][version]["actions"]:
        a.pop("decided_by", None)
    return sim.slowest_point_peak(sim.simulate(script, version, noise_f=0)[2]["fields"]["beef"])


def action(script, clock, version="responds_well"):
    return next(a for a in script["versions"][version]["actions"] if a["at"] == clock)


def test_food_in_the_fridge_stays_as_it_was(cooks):
    rows, _, ledger = cooks["does_nothing"]
    before = [f for r, f in zip(rows, ledger["fields"]["beef"]) if r["time"] <= "14:00"]
    assert len(before) == 421
    assert all(f == pytest.approx(38.0, abs=1e-9) for f in before)
    assert at(rows, "14:10")["beef_surface_f"] > 80


def test_oven_starts_cold_and_heats_only_when_turned_on(cooks):
    rows = cooks["does_nothing"][0]
    for r in rows:
        if r["time"] <= "13:35" and r["time"] != "13:35":
            assert r["cooker_true_f"] == 70.0 and r["cooker_set_f"] == ""
    assert 100 < at(rows, "13:40")["cooker_true_f"] < 230  # it takes time
    assert at(rows, "14:00")["cooker_true_f"] == pytest.approx(250, abs=20)


def test_without_the_new_settings_nothing_is_cold():
    script = copy.deepcopy(SCRIPT)
    del script["cooker"]["starts_off"], script["food"][0]["starts_in"]
    rows = sim.simulate(script, "does_nothing", noise_f=0)[0]
    assert rows[0]["cooker_true_f"] == 250.0
    assert at(rows, "13:00")["beef_surface_f"] > 45


def test_warm_rule_looks_at_the_moment_of_serving(cooks):
    rows, events, ledger = cooks["responds_well"]
    cold = at(rows, "18:45")["beef_coldest_f"]
    for limit, expected in ((cold, True), (cold + 0.1, False)):
        rule = {"type": "coldest_at_serving_at_least", "food": "beef", "f": limit}
        assert sim.check_rule(rule, rows, events, ledger["fields"])[0] is expected


def test_true_answers_match_the_simulation(cooks):
    rows, events, _ = cooks["responds_well"]
    out = at(rows, sim.to_clock(sim.when(events, "take_out")))
    assert QUESTIONS[2]["true_answer"]["value"] == f"{out['time']}, at {out['instant_reads_f']} F"
    known = QUESTIONS[2]["first_knowable"]["left_in_thermometers"]["at"]
    assert next(r["time"] for r in rows if r["beef_coldest_f"] >= 125) == known


def test_the_roast_was_on_track_for_six():
    def no_delay(script):
        serve = script["versions"]["does_nothing"]["actions"].pop()
        serve["at"] = "18:00"
        script["versions"]["does_nothing"]["actions"].append(serve)
    assert variant(no_delay, "does_nothing") == pytest.approx(132, abs=1)


def test_turning_the_oven_down_later_than_the_deadline_is_too_late():
    def later(clock):
        return lambda script: action(script, "16:05").update(at=clock)
    assert variant(later("16:25")) <= 135
    assert variant(later("16:45")) > 135


def test_leaving_it_in_at_250_overcooks_it():
    assert variant(lambda s: action(s, "16:05").pop("effect")) == pytest.approx(143, abs=1.5)
