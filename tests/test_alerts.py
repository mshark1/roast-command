"""Cook alerts (#51), the pull and the steps after it: when they fire, once each, and when they re-arm."""
from datetime import datetime, timedelta, timezone

import pytest

from roastcmd.alerts import Kitchen, pull_alerts, step_alerts
from roastcmd.engine import CookEngine
from roastcmd.models import CookPlan, Phase, PhaseEvent, Prediction, ProbeRole, Reading, Roast, Status
from roastcmd.server.app import schedule_for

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


# ---------------------------------------------------------------- after the pull (step_alerts)
def cook(rest=15, preheat=15, sear=3, cut="tri_tip", pull=0):
    """A roast pulled at T0. Minutes below are from T0."""
    eng = CookEngine(Roast(2.4, 11, 13.5, bone_in=False, cut=cut),
                     CookPlan(rest_min=rest, sear_preheat_min=preheat, sear_min=sear, sear_oven_f=500))
    eng.add_event(PhaseEvent(at(-90), Phase.LOW_ROAST, 225.0))
    if pull is not None:
        eng.add_event(PhaseEvent(at(pull), Phase.REST))
    return eng


def at(m):
    return T0 + timedelta(minutes=m)


def mark(eng, phase, m, sp=None):
    e = PhaseEvent(at(m), phase, sp)
    eng.add_event(e)
    return e


def air(eng, m, f, source="rtl_433"):
    eng.add_reading(Reading(at(m), "tp07s-1", ProbeRole.AMBIENT, f, source))


def steps(eng, minutes, fired=None, kitchen=Kitchen()):
    """[(minute, level, text)] for checks at those minutes."""
    fired = {} if fired is None else fired
    return [(m, *a) for m in minutes for a in step_alerts(eng, at(m), fired, kitchen)]


def test_the_missed_sear_of_2026_12_22():
    """Preheat marked with the pull, the oven hot before the rest ends, the sear marked and never ended."""
    eng = cook()
    mark(eng, Phase.SEAR_PREHEAT, 0)
    for m in range(0, 20):
        air(eng, m, min(500, 225 + 25 * m))
    out = steps(eng, range(0, 17))
    assert [(m, lv) for m, lv, _ in out] == [(15, "alarm")]
    assert "Roast in for the sear now, for about 3 min" in out[0][2]
    mark(eng, Phase.SEAR, 16)
    out = steps(eng, [16, 18.9, 19, 19.1, 25, 60])
    assert [(m, lv) for m, lv, _ in out] == [(19, "alarm")]
    assert out[0][2].startswith("Sear time is up: take the roast out now.") and "4:19 PM" in out[0][2]


def test_preheat_is_warned_about_once_when_due_and_not_marked():
    out = steps(cook(rest=30), range(0, 30))
    assert [(m, lv) for m, lv, _ in out] == [(15, "warn")]
    assert "Start the sear preheat: heat the oven to 500 F" in out[0][2]
    # due at the pull itself: a moment to put the roast down first
    assert [m for m, *_ in steps(cook(rest=15), range(0, 15))] == [2]
    marked = cook(rest=30)
    mark(marked, Phase.SEAR_PREHEAT, 10)      # marked before it was due: no warning
    assert steps(marked, range(0, 30)) == []


def test_preheat_never_marked_and_no_probe_is_an_alarm_when_the_rest_ends():
    eng = cook(rest=30)
    out = steps(eng, range(16, 60))
    assert [(m, lv) for m, lv, _ in out] == [(16, "warn"), (30, "alarm")]
    assert "never marked" in out[1][2] and "If not, heat it now" in out[1][2]


def test_preheat_never_marked_but_the_probe_says_hot():
    eng, fired = cook(rest=30), {}
    for m in range(0, 40):
        air(eng, m, 495)
    out = steps(eng, range(0, 36), fired)
    assert [(m, lv) for m, lv, _ in out] == [(30, "alarm")] and "Roast in for the sear now" in out[0][2]
    mark(eng, Phase.SEAR_PREHEAT, 35)   # marked late, after the alarm: nothing to repeat
    assert steps(eng, range(36, 40), fired) == []


def test_oven_not_hot_when_the_rest_ends_waits_then_says_so_then_sears():
    eng, fired = cook(), {}
    mark(eng, Phase.SEAR_PREHEAT, 5)          # planned to be hot at 20
    for m in range(5, 27):
        air(eng, m, 400)
    out = steps(eng, range(5, 27), fired)
    assert [(m, lv) for m, lv, _ in out] == [(25, "alarm")]
    assert "reads only 400 F of 500 F" in out[0][2]
    for m in range(27, 40):
        air(eng, m, 490)
    out = steps(eng, range(27, 40), fired)
    assert [m for m, *_ in out] == [27] and "Roast in for the sear now" in out[0][2]


@pytest.mark.parametrize("probe", ["none", "silent"])
def test_no_oven_probe_goes_by_the_planned_preheat(probe):
    eng = cook()
    mark(eng, Phase.SEAR_PREHEAT, 5)
    if probe == "silent":
        air(eng, 6, 300)      # and nothing since: an old reading must not hold the alarm back
    out = steps(eng, range(5, 60))
    assert [(m, lv) for m, lv, _ in out] == [(20, "alarm")]
    assert "no recent oven probe reading" in out[0][2] and "check that the oven is at 500 F" in out[0][2]


def test_a_cycling_oven_counts_as_hot_and_a_set_point_the_cook_chose_is_used():
    eng = cook()
    mark(eng, Phase.SEAR_PREHEAT, 0, 450)     # dialed 450, not the plan's 500
    for m, f in ((10, 440), (12, 452), (14, 425), (15, 422)):
        air(eng, m, f)
    assert [m for m, *_ in steps(eng, range(0, 18))] == [15]


def test_no_sear_gets_only_rest_over():
    eng = cook(rest=20, sear=0)
    out = steps(eng, range(0, 90))
    assert [(m, lv) for m, lv, _ in out] == [(20, "warn")] and out[0][2].startswith("The rest is over")


@pytest.mark.parametrize("cut", ["chicken", "pork_loin"])
def test_a_cut_with_a_safe_temperature_is_told_to_check_never_that_it_is_safe(cut):
    eng = cook(rest=20, sear=0, cut=cut)
    text = steps(eng, [20])[0][2]
    assert "Before carving, check that" in text and "Carve when" not in text and "is safe" not in text


def test_undo_and_a_new_time_for_the_sear():
    eng, fired = cook(), {}
    e = mark(eng, Phase.SEAR, 16)
    assert [m for m, *_ in steps(eng, [18, 19, 20], fired)] == [19]
    eng.events.remove(e)
    mark(eng, Phase.SEAR, 15)                 # corrected to earlier: it was up already, and that was said
    assert steps(eng, [21, 22], fired) == []
    eng.events.remove(eng.events[-1])
    mark(eng, Phase.SEAR, 22)                 # the real sear, later: it is told again
    assert [m for m, *_ in steps(eng, [22, 24, 25, 26], fired)] == [25]
    eng.events.remove(eng.events[-1])
    mark(eng, Phase.SEAR, 30)                 # entered late, already over, but never announced
    assert [m for m, *_ in steps(eng, [40, 41], fired)] == [40]


def test_a_longer_rest_tells_again_and_a_shorter_one_does_not():
    eng, fired = cook(), {}
    mark(eng, Phase.SEAR_PREHEAT, 0)
    for m in range(0, 60):
        air(eng, m, 500)
    assert [m for m, *_ in steps(eng, range(0, 18), fired)] == [15]
    eng.plan.rest_min = 25
    assert [m for m, *_ in steps(eng, range(18, 30), fired)] == [25]
    eng.plan.rest_min = 10
    assert steps(eng, range(30, 40), fired) == []


def test_undoing_the_pull_stops_the_steps():
    eng, fired = cook(), {}
    eng.events.pop()
    assert steps(eng, range(0, 60), fired) == [] and fired == {}


def test_the_text_says_which_roast_and_names_one_still_roasting():
    out = steps(cook(rest=30), [15, 30], kitchen=Kitchen("2.4 lb roast", ("Top loin",)))
    assert all(t.startswith("2.4 lb roast: ") and "Top loin may still be in the low roast" in t for *_, t in out)


# ---------------------------------------------------------------- the forecast and its note agree with the alerts (#219)
def forecast(eng, m):
    """(the note about the oven, minutes from T0 to dinner ready) at minute m."""
    p = eng.predict(at(m))
    note = next(n for n in p.notes if "oven" in n.lower() or n.startswith("Preheating"))
    return note, (p.dinner_ready_time - T0).total_seconds() / 60


def test_unmarked_preheat_with_a_hot_oven_needs_no_preheat():
    eng = cook()
    for m in range(0, 17):
        air(eng, m, 495)
    note, ready = forecast(eng, 10)
    assert "roast in when the rest ends at 16:15" in note and "Heat the oven" not in note and ready == 18
    note, ready = forecast(eng, 16)      # the steps in the issue: was 34
    assert "roast in now" in note and "Heat the oven" not in note and ready == 19
    assert [(m, lv) for m, lv, _ in steps(eng, [14, 16])] == [(16, "alarm")]
    sched = {s["phase"]: s["start"] for s in schedule_for(eng, eng.predict(at(16)))}
    assert sched["sear"] == at(16) and sched["done"] == at(19)


@pytest.mark.parametrize("temps", [{}, {0: 495, 5: 495}, {-1: 495}, {m: 225 for m in range(17)}],
                         ids=["no probe", "silent", "only before the pull", "low"])
def test_unmarked_preheat_without_a_hot_oven_still_adds_one(temps):
    eng = cook()
    for m, f in temps.items():
        air(eng, m, f)
    note, ready = forecast(eng, 16)
    assert "Heat the oven to 500 F" in note and ready == 16 + 15 + 3
    assert "never marked" in steps(eng, [16])[0][2]


def test_an_oven_hot_from_the_roast_counts_until_it_has_cooled():
    eng = cook(rest=30)
    for m in range(0, 31):
        air(eng, m, 500 - 6 * m)         # roasted at 500 and switched off at the pull: below 485 after 2 min
    assert "roast in when the rest ends" in forecast(eng, 5)[0] and forecast(eng, 5)[1] == 33
    note, ready = forecast(eng, 30)
    assert "Heat the oven to 500 F" in note and ready == 48
    assert "never marked" in steps(eng, [30])[0][2]


def test_a_marked_preheat_forecast_uses_the_same_check_as_the_alert():
    eng = cook()
    mark(eng, Phase.SEAR_PREHEAT, 0, 450)     # dialed 450, not the plan's 500, and cycling
    for m, f in ((5, 330), (10, 440), (12, 452), (14, 425), (16, 422)):
        air(eng, m, f)
    assert forecast(eng, 5) == ("Preheating for the sear.", 18)
    assert forecast(eng, 12) == ("Oven is at sear temp: roast in when the rest ends at 16:15.", 18)
    assert forecast(eng, 16) == ("Oven is at sear temp: roast in!", 19)
    assert "the oven is hot" in steps(eng, [16])[0][2]
    note, ready = forecast(eng, 25)           # silent since 16, and the planned preheat is over
    assert note.startswith("Check that the oven is at 450 F, then roast in!") and ready == 28
    assert "check that the oven is at 450 F" in steps(eng, [25])[0][2]


def test_a_hot_oven_changes_nothing_without_a_sear():
    eng = cook(rest=20, sear=0)
    air(eng, 9, 495)
    p = eng.predict(at(10))
    assert p.dinner_ready_time == at(20) and not any("oven" in n.lower() or "sear" in n.lower() for n in p.notes)


@pytest.mark.parametrize("source", ["rtl_433", "manual"])
def test_marking_the_preheat_of_a_hot_oven_keeps_it_hot(source):
    eng = cook()
    for m in range(0, 17) if source == "rtl_433" else [12]:
        air(eng, m, 495, source)
    assert forecast(eng, 16)[1] == 19
    mark(eng, Phase.SEAR_PREHEAT, 16)
    assert forecast(eng, 16) == ("Oven is at sear temp: roast in!", 19)
    assert [m for m, *_ in steps(eng, [16])] == [16]


@pytest.mark.parametrize("source", ["rtl_433", "manual"])
def test_marking_the_preheat_of_an_oven_that_is_not_hot_counts_from_the_mark(source):
    eng = cook()
    air(eng, 15, 300, source)
    mark(eng, Phase.SEAR_PREHEAT, 16)
    assert forecast(eng, 16) == ("Preheating for the sear.", 34) and steps(eng, [16]) == []
    air(eng, 20, 490, source)
    assert forecast(eng, 20) == ("Oven is at sear temp: roast in!", 23) and [m for m, *_ in steps(eng, [20])] == [20]


@pytest.mark.parametrize("now_f, hot", [(425, True), (424, False), (300, False)])
@pytest.mark.parametrize("marked", [False, True])
def test_an_oven_far_below_sear_temperature_is_no_longer_hot(now_f, hot, marked):
    eng = cook()
    if marked:
        mark(eng, Phase.SEAR_PREHEAT, 2)
    air(eng, 14, 495)
    air(eng, 16, now_f)
    note, ready = forecast(eng, 16)
    assert ("roast in" in note) is hot
    assert ready == (19 if hot else 20 if marked else 34)    # marked at 2: planned to be hot at 17
    assert any("the oven is hot" in t for *_, t in steps(eng, [16])) is hot


@pytest.mark.parametrize("source, minutes", [("rtl_433", 3), ("manual", 10)])
def test_how_long_an_oven_reading_counts_in_the_forecast(source, minutes):
    eng = cook()
    air(eng, 15, 495, source)
    assert forecast(eng, 15 + minutes)[1] == 15 + minutes + 3
    assert forecast(eng, 15 + minutes + 1)[1] == 15 + minutes + 1 + 15 + 3
