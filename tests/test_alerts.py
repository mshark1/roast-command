"""Pull alerts (#51): when they fire, once each, and when they re-arm."""
from datetime import datetime, timedelta, timezone

import pytest

from roastcmd.alerts import pull_alerts
from roastcmd.models import Phase, Prediction, Status

T0 = datetime(2026, 12, 24, 16, 0, tzinfo=timezone(timedelta(hours=-8)))


def pred(left_min, notes=(), at=T0):
    pull = None if left_min is None else at + timedelta(minutes=left_min)
    return Prediction(computed_at=at, status=Status.ON_TRACK,
                      pull_time=pull, pull_time_lo=pull, pull_time_hi=pull, dinner_ready_time=None,
                      minutes_vs_target=None, recommendation=None, notes=list(notes))


def run(lefts, phase=Phase.LOW_ROAST):
    fired, out = set(), []
    for x in lefts:
        p = pred(*x) if isinstance(x, tuple) else pred(x)
        out.append(pull_alerts(p, phase, fired))
    return out


def test_warns_at_15_then_5_minutes_once_each():
    out = run([40, 20, 14, 12, 6, 4.5, 3])
    assert [len(o) for o in out] == [0, 0, 1, 0, 0, 1, 0]
    assert out[2][0][0] == "warn" and "14 min to the pull" in out[2][0][1] and "4:14 PM" in out[2][0][1]
    assert "5 min to the pull" in out[5][0][1] or "4 min to the pull" in out[5][0][1]


def test_a_first_forecast_inside_5_minutes_gives_one_warning_not_two():
    out = run([3, 2])
    assert [len(o) for o in out] == [1, 0]


def test_pull_now_is_an_alarm_and_ends_the_warnings():
    out = run([20, (0, ["PULL NOW: coolest meat probe reads 118 F (target 118 F)."]), 0, 0])
    assert out[1] == [("alarm", "Pull the roast now. The coolest meat probe reads 118 F (target 118 F). "
                                "Check it with a thermometer you trust.")]
    assert out[2:] == [[], []]


def test_pull_now_that_goes_away_and_comes_back_sounds_again():
    """A silent cooler probe can raise PULL NOW early; when it is heard again the note goes, and the
    real PULL NOW must still sound."""
    now = (0, ["PULL NOW: coolest meat probe reads 118 F (target 118 F)."])
    out = run([30, now, now, 6, 3, now, now])
    assert [len(o) for o in out] == [0, 1, 0, 0, 0, 1, 0]
    assert out[1][0][0] == "alarm" and out[5][0][0] == "alarm"


def test_a_slipping_forecast_warns_again():
    out = run([14, 30, 14])
    assert [len(o) for o in out] == [1, 0, 1]


def test_small_wobbles_do_not_rewarn():
    out = run([14, 20, 13])  # 20 is inside 15 + REARM_MIN
    assert [len(o) for o in out] == [1, 0, 0]


@pytest.mark.parametrize("phase", [Phase.SETUP, Phase.REST, Phase.SEAR, Phase.DONE])
def test_only_during_the_low_roast(phase):
    assert run([14, (0, ["PULL NOW: x."])], phase) == [[], []]


def test_no_forecast_no_warning():
    assert run([None]) == [[]]
