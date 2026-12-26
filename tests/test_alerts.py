"""Cook alerts (#51), the pull and the steps after it: when they fire, once each, and when they re-arm."""
import re
from datetime import datetime, timedelta, timezone

import pytest

from roastcmd.alerts import Kitchen, ReadingRequests, first_reading_request, no_meat_reading, pull_alerts, step_alerts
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
    fired, alarms, out = set(), {}, []
    for x in lefts:
        p = pred(*x) if isinstance(x, tuple) else pred(x)
        out.append([(level, text) for level, text, _ in pull_alerts(p, phase, fired, alarms, 118.0)])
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


def below(m, read):
    """A prediction at minute m with a fresh reading below the pull."""
    p = pred(20, at=at(m))
    p.fitted_params["coolest_f"] = read
    return p


def due(m, read=None, est=None, read_min=0.0, pull=160.0, doubt=False):
    """A prediction at minute m: "PULL NOW" from a reading, or with only an estimate "CHECK NOW"."""
    reading = read is not None and read >= pull
    guess = not reading or read_min > 3
    notes = [f"PULL NOW: coolest meat probe reads {read:.0f} F (target {pull:.0f} F)"
             + (", but it jumped 40 F at 15:00 and may have moved. Check it." if doubt else ".")] if reading else ["CHECK NOW: x."]
    p = pred(0, notes, at(m))
    est = read if est is None else est
    p.fitted_params["coolest_f"] = read
    p.fitted_params["pull_due"] = {"reading": reading, "doubt": doubt,
                                   "read_at": None if read is None else at(m - read_min).isoformat(), "estimated": guess, "past_f": (est if guess else read) - pull,
                                   "estimate_f": est, "read_f": read, "read_min": None if read is None else read_min, "since": None}
    return p


class Pull:
    def __init__(self):
        self.fired, self.alarms = set(), {}

    def __call__(self, p, pull=160.0, phase=Phase.LOW_ROAST):
        return [(text, i) for level, text, i in pull_alerts(p, phase, self.fired, self.alarms, pull) if level == "alarm"]


@pytest.mark.scenario(173)
def test_a_missed_pull_alarm_repeats_with_the_reading_now():   # #196
    go = Pull()
    got = {m: a[0] for m in range(0, 16) if (a := go(due(m, 161 + m)))}
    assert list(got) == [0, 5, 10, 15]
    assert got[15][0].startswith("Pull the roast now. Now 176 F, 16 F past your pull.")
    assert len({i for _, i in got.values()}) == 1   # one id, so that silencing one silences the rest
    assert go(due(20, 181), phase=Phase.REST) == []


def test_a_silenced_pull_alarm_stays_silent_through_a_wobble_but_not_for_a_new_target():
    go = Pull()
    first = go(due(0, 160))[0][1]
    go.alarms["pull-now"].silenced = True
    assert not any(go(due(m, 160 + m)) for m in range(1, 30))
    assert go(pred(1, at=at(30))) == [] and go(due(32, 160)) == []   # the reading fell below the pull and came back
    go(pred(20, at=at(33)))
    again = go(due(34, 170, pull=170), pull=170)      # the cook chose a hotter pull, and the roast is there
    assert len(again) == 1 and again[0][1] != first
    go.alarms["pull-now"].silenced = True
    go(pred(20, at=at(35)))                           # well below the pull for a while, then really there
    assert len(go(due(50, 170, pull=170), pull=170)) == 1


@pytest.mark.parametrize("silenced", [False, True])
def test_a_pull_alarm_keeps_its_id_through_a_short_dip(silenced):
    """A view-only screen can only remember the id, so a reading that hovers at the pull must not make a new one."""
    go = Pull()
    first = go(due(0, 160))[0][1]
    go.alarms["pull-now"].silenced = silenced
    got = {m: a[0][1] for m in range(1, 40) if (a := go(below(m, 159) if m % 2 else due(m, 160)))}
    assert set(got.values()) == (set() if silenced else {first})
    if not silenced:
        assert list(got) == list(range(2, 40, 2))   # nobody told the server: it still sounds as soon as the pull is reached again


@pytest.mark.parametrize("dip", [[(1, 157.9)], [(m, 159) for m in range(1, 7)]])
def test_a_pull_alarm_after_a_real_dip_is_a_new_one(dip):
    """Clearly below the pull, or below it for 5 min: no screen has silenced the alarm that comes next."""
    go = Pull()
    first = go(due(0, 160))[0][1]
    assert not any(go(below(*x)) for x in dip)
    assert [i != first for _, i in go(due(dip[-1][0] + 1, 160))] == [True]


@pytest.mark.parametrize("silenced", [False, True])
@pytest.mark.parametrize("to", [122.0, 128.0])
def test_a_changed_pull_starts_a_new_alarm_while_the_old_one_still_holds(to, silenced):
    go = Pull()
    first = go(due(0, 131, pull=125), pull=125)[0][1]
    go.alarms["pull-now"].silenced = silenced
    assert go(due(1, 131, pull=126), pull=126) == []   # a small change is not a new alarm
    again = go(due(2, 131, pull=to), pull=to)
    assert len(again) == 1 and again[0][1] != first and f"reads 131 F (target {to:.0f} F)" in again[0][0]


def test_a_check_after_a_newer_reading_has_a_new_id_even_if_the_server_was_not_told_of_a_silence():
    """Else a view-only screen that silenced the first request would never sound for the later ones."""
    go = Pull()
    first = go(due(0, 113, est=119, read_min=5, pull=118), pull=118)[0][1]
    assert go(due(10, 113, est=120, read_min=15, pull=118), pull=118)[0][1] == first   # the same gap: the same request
    assert go(below(12, 113), pull=118) == []
    assert go(due(16, 113, est=119, read_min=4, pull=118), pull=118) == []              # never within 10 min of the last
    ids = [i for m in range(17, 41) for _, i in go(due(m, 113, est=119, read_min=m - 12, pull=118), pull=118)]
    assert len(ids) == 3 and len(set(ids)) == 1 and ids[0] != first


@pytest.mark.scenario(177)
@pytest.mark.parametrize("back", [2, 6, 12])
@pytest.mark.parametrize("silenced_at", [1, 30])
def test_a_silenced_check_asks_again_when_the_probe_comes_back_and_dies_again(back, silenced_at):
    """The silence is for the readings that were missing then, not for the rest of the roast."""
    go, got = Pull(), []
    for m in range(0, 120):
        start = silenced_at + 2
        if start <= m < start + back:
            got += [(m, x) for x in go(below(m, 113), pull=118)]
            continue
        last = -5 if m < start else start + back - 1
        # the engine calls a probe silent after 3 min
        p = below(m, 113) if last >= 0 and m - last <= 3 else due(m, 113, est=119 + m / 5, read_min=m - last, pull=118)
        got += [(m, x) for x in go(p, pull=118)]
        if m == silenced_at:
            go.alarms["check"].silenced = True
            silenced = go.alarms["check"].id
    after = [(m, i) for m, (_, i) in got if m > silenced_at]
    first = max(silenced_at + 2 + back + 3, ([m for m, _ in got if m <= silenced_at][-1]) + 10)
    assert after[0][0] == first and all(b[0] - a[0] == 10 for a, b in zip(after, after[1:])) and after[-1][0] > 105
    assert silenced not in {i for _, i in after}   # a new id: the browsers remember the silenced one


def test_a_silenced_check_stays_silent_while_the_estimate_wobbles_and_no_reading_comes():
    go = Pull()
    go(due(0, 113, est=118.1, read_min=5, pull=118), pull=118)
    go.alarms["check"].silenced = True
    for m in range(1, 60):
        assert go(below(m, 113) if m % 7 == 0 else due(m, 113, est=118.1, read_min=5 + m, pull=118), pull=118) == []


@pytest.mark.scenario(173)
def test_a_silenced_pull_alarm_sounds_again_after_a_clearly_lower_reading():
    """A cooler probe was silent, the cook silenced the early alarm, and that probe came back for a moment."""
    go = Pull()
    go(due(0, 161))
    go.alarms["pull-now"].silenced = True
    assert go(due(1, 162)) == [] and go(below(2, 159)) == [] and go(due(3, 161)) == []   # a wobble
    assert go(below(4, 150)) == []
    assert len(go(due(5, 162))) == 1


def test_silencing_a_doubtful_alarm_does_not_silence_the_real_one():
    go = Pull()
    text, doubtful = go(due(0, 170, est=100, doubt=True))[0]
    assert text.startswith("Time to pull?")
    go.alarms["pull-doubt"].silenced = True
    assert not any(go(due(m, 170, est=100 + m, doubt=True)) for m in range(1, 60))
    real = {m: a[0][1] for m in range(60, 71) if (a := go(due(m, 170, est=160 + (m % 2) * -1, doubt=True)))}
    assert list(real) == [60, 65, 70] and doubtful not in real.values()   # the estimate got there; its wobble changes nothing


def test_the_doubt_comes_from_the_flag_not_from_the_wording_of_the_note():   # #205
    go = Pull()
    p = due(0, 170, est=100, doubt=True)
    p.notes[0] = "PULL NOW: the coolest probe reads 170 F, check where its tip is."   # reworded: no "may have moved"
    text = go(p)[0][0]
    assert text.startswith("Time to pull?")
    plain = due(0, 170, est=170)    # a trusted probe: the same alarm is a plain pull now
    assert Pull()(plain)[0][0].startswith("Pull the roast now.")
    reworded = due(0, 170, est=170)
    reworded.notes[0] += " The probe may have moved, says the old text."   # the words alone do not make it doubtful
    assert Pull()(reworded)[0][0].startswith("Pull the roast now.")


def test_a_repeated_alarm_keeps_the_doubt_about_a_probe_that_may_have_moved():
    go = Pull()
    go(due(0, 161, doubt=True))
    text = go(due(5, 165, doubt=True))[0][0]
    assert text.startswith("Time to pull?") and "may have moved" in text and "before you pull" in text


def test_an_old_reading_is_never_called_the_reading_now():
    """A typed reading at the pull, or a probe that died just after it: repeated less often, and as the last reading."""
    go = Pull()
    got = {m: a[0][0] for m in range(0, 21) if (a := go(due(m, 161, est=161 + m, read_min=m)))}
    assert list(got) == [0, 10, 20]
    assert "last reading was 161 F, 20 min ago" in got[20] and "estimate it is probably at about 181 F" in got[20]
    assert "Now " not in got[20]


@pytest.mark.scenario(174, 177)
def test_a_check_is_asked_for_as_an_estimate_and_silencing_it_does_not_silence_the_pull():   # #195
    go = Pull()
    got = {m: a[0][0] for m in range(0, 21) if (a := go(due(m, 120, est=125 + m / 2, read_min=5 + m, pull=125)))}
    assert list(got) == [0, 10, 20]
    assert got[0].startswith("The roast is probably at about 125 F. Check it now") and "no meat reading for 5 min" in got[0]
    assert "This is an estimate" in got[0] and "safe" not in got[0].lower()
    go.alarms["check"].silenced = True
    assert go(due(40, 120, est=140, read_min=45, pull=125)) == []
    assert go(due(41, 126, pull=125))[0][0].startswith("Pull the roast now. The coolest meat probe reads 126 F")


def test_a_probe_that_comes_and_goes_does_not_ask_for_a_check_each_time():
    go, asked = Pull(), []
    for m in range(0, 30):
        # heard for one minute in every five
        asked += [m] * len(go(pred(2, at=at(m)) if m % 5 == 0 else due(m, 124, est=125.2, read_min=4, pull=125)))
    assert asked == [1, 11, 21]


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
    return [(m, level, text) for m in minutes for level, text, _ in step_alerts(eng, at(m), fired, kitchen)]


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
    assert note.startswith("Rest is over: ") and ready == 16 + 15 + 3
    assert ("heat the oven to 500 F now" if 16 in temps else "check the oven. If it is at 500 F, roast in now") in note[:90]
    assert "never marked" in steps(eng, [16])[0][2]


def test_an_oven_hot_from_the_roast_counts_until_it_has_cooled():
    eng = cook(rest=30)
    for m in range(0, 31):
        air(eng, m, 500 - 6 * m)         # roasted at 500 and switched off at the pull: below 485 after 2 min
    assert "roast in when the rest ends" in forecast(eng, 5)[0] and forecast(eng, 5)[1] == 33
    note, ready = forecast(eng, 30)
    assert "heat the oven to 500 F" in note and ready == 48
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


def requests(minutes, pull, lo=None, unread=lambda m: True, asks=None):
    """The minutes at which a first reading is asked for. ``pull`` and ``lo``: minute of the forecast, or a function of now."""
    asks = ReadingRequests() if asks is None else asks
    pull_at = pull if callable(pull) else lambda m: pull
    lo_at = lo if callable(lo) else lambda m: pull_at(m) - 20 if lo is None else lo
    return [m for m in minutes
            if first_reading_request(at(m), at(0), at(pull_at(m)), at(lo_at(m)), "None yet." if unread(m) else None, asks) is not None]


def test_a_first_reading_is_asked_for_halfway_and_before_the_early_end():   # #231
    assert requests(range(0, 100), 100) == [50, 65]
    assert requests(range(0, 600), 600, 500) == [300, 485]   # a long cook: still only two


@pytest.mark.parametrize("pull, asked", [(30, []), (45, []), (50, [20]), (60, [25]), (75, [38])])
def test_a_short_cook_is_asked_once_at_most_and_never_right_after_roast_in(pull, asked):
    assert requests(range(0, pull), pull) == asked


def test_a_forecast_that_moves_does_not_repeat_a_request():
    later = requests(range(0, 200), lambda m: 100 if m < 70 else 200)
    assert later == [50, 65]
    wobbling = requests(range(0, 100), lambda m: 100 + (12 if m % 2 else -12))
    assert len(wobbling) == 2 and wobbling[1] - wobbling[0] >= 15
    earlier = requests(range(0, 100), lambda m: 200 if m < 60 else 100)   # both moments are over at once
    assert earlier == [60]   # 25 min to the pull from 75 on: the warnings ask


def test_no_request_while_there_is_a_reading_nor_at_once_when_it_is_removed():
    assert requests(range(0, 100), 100, unread=lambda m: False) == []
    assert requests(range(0, 100), 100, unread=lambda m: not 40 <= m < 55) == [65]   # there at 50, removed at 55
    assert requests(range(0, 100), 100, unread=lambda m: not 40 <= m < 70) == []


def test_a_request_never_reads_like_a_measurement_or_says_the_food_is_safe():
    eng = cook()
    for typed in (False, True):
        if typed:
            eng.add_reading(Reading(at(-89), "manual-meat-1", ProbeRole.MEAT, 38, "manual"))
        text = first_reading_request(at(-40), at(-90), at(10), at(-10), no_meat_reading(eng, at(-40)), ReadingRequests())
        assert "thermometer" in text and "enter the reading" in text and "estimate" in text
        assert " F" not in text and "safe" not in text.lower()
        assert ("No meat temperature has been entered" in text) is not typed   # it would not be true
        assert ("entered only in the first 20 min" in text) is typed


def test_what_counts_as_a_meat_reading():
    eng = cook()                        # in at -90
    now = at(-20)
    eng.add_reading(Reading(at(-95), "manual-meat-1", ProbeRole.MEAT, 38, "manual"))   # the start temperature
    eng.add_reading(Reading(at(-30), "tp12-0", ProbeRole.AMBIENT, 250, "rtl_433"))
    assert no_meat_reading(eng, now).startswith("No meat temperature")
    eng.add_reading(Reading(at(-71), "manual-meat-1", ProbeRole.MEAT, 40, "manual"))   # typed 19 min in: still the start
    assert no_meat_reading(eng, now).startswith("A meat temperature has been entered only in the first 20 min")
    late = cook()
    late.add_reading(Reading(at(-70), "manual-meat-1", ProbeRole.MEAT, 45, "manual"))
    assert no_meat_reading(late, now) is None
    eng.add_reading(Reading(at(-89), "tp08s-1", ProbeRole.MEAT, 38, "rtl_433"))        # a probe counts from the start
    assert no_meat_reading(eng, now) is None


def test_the_pull_warnings_say_that_no_temperature_was_entered():
    for unread in ("No meat temperature has been entered.", None):
        fired = set()
        for left in (14, 4):
            (level, text, _), = pull_alerts(pred(left), Phase.LOW_ROAST, fired, {}, 118.0, unread)
            assert level == "warn" and f"{left} min to the pull" in text
            assert ("No meat temperature has been entered" in text) is (unread is not None)


def test_a_check_alarm_is_the_same_with_or_without_the_request():
    for unread in ("None yet.", None):
        (level, _, alarm), = pull_alerts(due(0, est=161), Phase.LOW_ROAST, set(), {}, 160.0, unread)
        assert level == "alarm" and alarm.startswith("check-")


# ---------------------------------------------------------------- what to do about the oven in the rest (#229, #233)
@pytest.mark.parametrize("temps, step", [({}, "check"), ({29: 250}, "heat"), ({2: 250}, "check"), ({29: 495}, "in")],
                         ids=["no probe", "low", "silent", "hot"])
def test_the_rest_note_after_the_rest_puts_the_action_first(temps, step):
    eng = cook(rest=30)
    for m, f in temps.items():
        air(eng, m, f)
    running = forecast(eng, 29.8)[0]
    assert running.startswith("Resting: 1 min left. ") and eng.rest_oven(at(29.8))["rest_over"] is False
    note = forecast(eng, 30)[0]
    assert eng.rest_oven(at(30))["step"] == step and eng.rest_oven(at(30))["rest_over"] is True
    assert note.startswith("Rest is over: ") and "min left" not in note and "during the rest" not in note
    # the event log cuts notes at 90 characters
    assert {"check": "check the oven. If it is at 500 F, roast in now; if not", "heat": "heat the oven to 500 F now",
            "in": "roast in now"}[step] in note[:90]
    assert no_warning_words(eng, 30) and ("250 F" in note) is (step == "heat")


def no_warning_words(eng, m):
    """The oven note must not count as a warning on the pages: util.js goes by the words hot and cold."""
    return not re.search(r"\b(hot|cold)", forecast(eng, m)[0])


def test_a_preheat_marked_before_the_pull():
    eng = cook(rest=20, pull=None)
    mark(eng, Phase.SEAR_PREHEAT, -2, 450)     # not the plan's 500
    mark(eng, Phase.REST, 0)
    assert eng.rest_oven(at(5)) == {"step": "heating", "rest_over": False, "marked": True, "target_f": 450, "oven_f": None}
    assert "Keep the oven heating to 450 F" in forecast(eng, 5)[0]
    note = forecast(eng, 20)[0]
    assert note.startswith("Rest is over: check the oven. If it is at 450 F, roast in now; if not, wait")
    assert "check that the oven is at 450 F" in steps(eng, [20])[0][2]
    air(eng, 21, 300)
    assert forecast(eng, 21)[0].startswith("Rest is over: keep the oven heating to 450 F") and "300 F" in forecast(eng, 21)[0]
    air(eng, 22, 440)
    assert "roast in now" in forecast(eng, 22)[0] and "the oven is hot" in steps(eng, [22])[0][2]


def test_rest_oven_also_answers_in_the_preheat_phase():   # #298
    eng = cook(rest=20, pull=None)
    mark(eng, Phase.REST, 0)
    mark(eng, Phase.SEAR_PREHEAT, 5, 450)
    assert eng.rest_oven(at(6)) == {"step": "heating", "rest_over": False, "marked": True, "target_f": 450, "oven_f": None}
    air(eng, 7, 445)
    assert eng.rest_oven(at(8))["step"] == "in" and eng.rest_oven(at(8))["target_f"] == 450
    assert eng.rest_oven(at(25))["rest_over"] is True
    mark(eng, Phase.SEAR, 26)
    assert eng.rest_oven(at(27)) is None


def test_no_oven_probe_keeps_heating_until_the_planned_preheat_is_over():   # #324: Mike's example
    eng = cook(rest=30, pull=None)
    mark(eng, Phase.REST, 0)
    mark(eng, Phase.SEAR_PREHEAT, 20, 500)
    assert eng.rest_oven(at(31))["step"] == "heating" and forecast(eng, 31)[0] == "Preheating for the sear."
    assert not steps(eng, [31, 34])
    assert eng.rest_oven(at(35))["step"] == "check" and forecast(eng, 35)[0].startswith("Check that the oven is at 500 F")
    assert "Roast in for the sear now" in steps(eng, [35])[0][2]


def test_an_oven_that_was_hot_and_has_cooled_is_to_be_heated():
    eng = cook()
    air(eng, 14, 495)
    assert eng.rest_oven(at(14))["step"] == "in"
    air(eng, 16, 300)
    assert eng.rest_oven(at(16))["step"] == "heat" and forecast(eng, 16)[0].startswith("Rest is over: heat the oven to 500 F now")


def test_rest_oven_is_only_for_the_rest_of_a_cook_with_a_sear():
    assert cook(sear=0).rest_oven(at(5)) is None and cook(pull=None).rest_oven(at(5)) is None
    eng = cook(cut="pork_loin")
    assert eng.rest_oven(at(5))["step"] == "heat" and any(n.startswith("NOT SAFE YET") for n in eng.predict(at(5)).notes)
    mark(eng, Phase.SEAR, 6)
    assert eng.rest_oven(at(7)) is None


def test_the_rest_oven_answer_agrees_with_the_alarm_at_every_minute():
    late = False
    for marked in (None, -2, 10, 20):   # not marked, before the pull, during the rest, after the rest (15 min)
        for temps in ({}, {m: 495 for m in range(40)}, {m: 250 for m in range(40)}, {m: 250 + 10 * m for m in range(40)}, {3: 495},
                      {m: min(250 + 20 * m, 470) for m in range(40)}):   # the last one levels off below 485
            eng, fired = cook(pull=None), {}
            if marked is not None:
                mark(eng, Phase.SEAR_PREHEAT, marked)
            mark(eng, Phase.REST, 0)
            for m, f in temps.items():
                air(eng, m, f)
            for m in range(40):
                ro = eng.rest_oven(at(m))
                if ro and not temps and marked is not None and ro["rest_over"]:   # no oven probe: go by the clock (Mike, #324)
                    heated = max(15, marked + 15)
                    assert (ro["step"] == "check") is (m >= heated)
                    if eng.phase_at(at(m)) == Phase.SEAR_PREHEAT:
                        assert forecast(eng, m)[0].startswith("Check that the oven is at") is (m >= heated)
                for *_, text in steps(eng, [m], fired):
                    if "Roast in for the sear now" in text:
                        assert ro["rest_over"] and ro["step"] == ("in" if "the oven is hot" in text else "check")
                    elif "Start the sear preheat" in text or "never marked" in text:
                        assert ro["step"] in ("heat", "check") and ro["rest_over"] is ("never marked" in text)
                    else:
                        assert "Sear now if it is as hot as it gets" in text and ro["step"] == "heating" and ro["rest_over"]
                        assert "or sear now if it has stopped climbing" in forecast(eng, m)[0][:90]
                        late = True
    assert late
