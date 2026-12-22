"""What only the handoff story needs."""
import copy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import simulate as sim  # noqa: E402

SCRIPT = sim.load_scripts()["177-the-handoff"]
QUESTIONS = SCRIPT["helper_questions"]


def run(version, take_out=None):
    script = copy.deepcopy(SCRIPT)
    if take_out:
        for a in script["versions"][version]["actions"]:
            if any(x["type"] == "take_out" for x in sim.effects_of(a)):
                a["at"] = take_out
    rows, _, ledger = sim.simulate(script, version)
    fields = ledger["fields"]["beef"]
    return {r["time"]: r for r in rows}, {r["time"]: f[0, 0] for r, f in zip(rows, fields)}, fields


@pytest.fixture(scope="module", params=["does_nothing", "responds_well"])
def either(request):
    return run(request.param)


def test_roast_is_at_124_when_greg_comes_back(either):
    """The story's hidden truth. The screen is blank, so it cannot be an anchor."""
    rows, middle, _ = either
    assert middle["17:10"] == pytest.approx(124, abs=1)
    assert rows["17:10"]["probe_reads_f"] == ""


def test_screen_is_blank_only_after_the_last_reading(either):
    rows, _, _ = either
    assert all(rows[t]["probe_reads_f"] != "" for t in ("16:55", "17:01"))
    assert all(rows[t]["probe_reads_f"] == "" for t in ("17:02", "17:12"))


def test_true_answers():
    rows, middle, _ = run("responds_well")
    assert next(t for t, f in middle.items() if f >= 125) == QUESTIONS[1]["true_answer"]["value"]
    assert rows["17:13"]["probe_reads_f"] == pytest.approx(126, abs=1)
    assert rows["18:00"]["probe_reads_f"] != ""
    assert middle["16:30"] == pytest.approx(100, abs=1)
    assert middle["16:30"] - middle["16:20"] == pytest.approx(8, abs=0.7)


def test_useful_until_is_the_last_good_take_out():
    last = QUESTIONS[1]["useful_until"]["at"]
    after = sim.to_clock(sim.to_minutes(last) + 2)
    assert sim.slowest_point_peak(run("responds_well", last)[2]) <= 140
    assert sim.slowest_point_peak(run("responds_well", after)[2]) > 140


def test_a_lower_take_out_would_give_medium_rare():
    """Plausibility: about 115 to 120 F, not 125 F, ends at 130 to 135 F."""
    for clock, low, high in (("16:53", 114, 117), ("17:01", 118, 121)):
        _, middle, fields = run("responds_well", clock)
        assert low <= middle[clock] <= high
        assert 129.5 <= sim.slowest_point_peak(fields) <= 135.5
