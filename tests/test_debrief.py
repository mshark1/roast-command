"""Post-cook debrief: the numbers from a saved cook, checked by hand, and the past-cooks endpoints."""
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from statistics import median

import pytest
from fastapi.testclient import TestClient

from roastcmd import debrief as db
from roastcmd.models import Phase, PhaseEvent, ProbeRole, Reading, Roast
from roastcmd.oven import door_recovery
from roastcmd.profiles import plan_for
from roastcmd.server.app import Hub, create_app, jsonable
from roastcmd.session import CookSession, RealClock
from roastcmd.store import CookStore

TZ = timezone(timedelta(hours=-8))
T0 = datetime(2026, 3, 1, 12, 0, tzinfo=TZ)   # roast in
KEY = "k3y"
H = {"X-Roast-Key": KEY}


def at(m):
    return T0 + timedelta(minutes=m)


def ev(m, phase, sp=None, note=""):
    return PhaseEvent(at(m), phase, sp, note)


def meat(m, f, pid="tp08s-1", source="rtl_433"):
    return Reading(at(m), pid, ProbeRole.MEAT, f, source)


def oven(m, f, source="rtl_433"):
    return Reading(at(m), "tp07s-1", ProbeRole.AMBIENT, f, source)


def forecast(m, pull_m, half=10, phase="low_roast", peak=None):
    """A predictions.jsonl record made at minute m that says the pull is at minute pull_m, +/- half."""
    return {"computed_at": at(m).isoformat(), "pull_time": at(pull_m).isoformat(),
            "pull_time_lo": at(pull_m - half).isoformat(), "pull_time_hi": at(pull_m + half).isoformat(),
            "fitted_params": {"phase": phase, "peak_temp_f": peak}}


# in at 0, pull at 200, sear preheat at 202, sear at 230, done at 240
EVENTS = [ev(0, Phase.LOW_ROAST, 250), ev(200, Phase.REST), ev(202, Phase.SEAR_PREHEAT, 550),
          ev(230, Phase.SEAR), ev(240, Phase.DONE)]
FORECASTS = [forecast(-5, 190, phase="setup"), forecast(0, 180), forecast(50, 230), forecast(95, 212, 15),
             forecast(105, 205), forecast(150, 198), forecast(199, 200, 0, peak=125.0),
             forecast(200, 200, 0, phase="rest"), forecast(210, 200, 0, phase="sear_preheat")]


def save(store, events=EVENTS, readings=(), predictions=FORECASTS, plan=None, roast=None, label="t", when=T0):
    cid = store.create(roast or Roast(9, 9, 19, ribs=4), plan or plan_for(), when, label)
    for e in events:
        store.append_event(cid, e)
    for r in readings:
        store.append_reading(cid, r)
    for p in predictions:
        store._append(cid, "predictions.jsonl", p)
    return cid


@pytest.fixture
def store(tmp_path):
    return CookStore(tmp_path / "cooks")


# ------------------------------------------------------------------ forecast against actual

def test_headline_is_the_last_forecast_at_or_before_halfway(store):
    a = db.debrief(store, save(store))["accuracy"]
    assert a["halfway"] == at(100)
    assert a["forecast"]["computed_at"] == at(95)         # not the one at 105
    assert a["error_min"] == 12.0                         # said 212, pulled at 200: too late
    assert a["in_window"] is True and a["why"] is None    # 197 to 227


def test_forecast_made_exactly_halfway_counts(store):
    a = db.debrief(store, save(store, predictions=[forecast(10, 150), forecast(100, 188)]))["accuracy"]
    assert a["error_min"] == -12.0 and a["in_window"] is False  # 178 to 198


def test_only_forecasts_between_in_and_pull_count(store):
    f = db.debrief(store, save(store))["forecast"]
    assert [p["computed_at"] for p in f["points"]] == [at(m) for m in (0, 50, 95, 105, 150, 199)]
    assert [(c["fraction"], c["computed_at"], c["error_min"]) for c in f["checkpoints"]] == [
        (0.0, at(0), -20.0), (0.25, at(50), 30.0), (0.5, at(95), 12.0), (0.75, at(150), -2.0), (1.0, at(199), 0.0)]


def test_backdated_pull_drops_the_forecasts_made_after_it(store):
    # pulled at 200, but the button was pressed at 212 and backdated: the app was still forecasting
    late = [forecast(m, m + 5) for m in (200, 205, 211)]
    f = db.debrief(store, save(store, predictions=FORECASTS[:7] + late))["forecast"]
    assert f["points"][-1]["computed_at"] == at(199)


def test_forecasts_made_while_a_wrong_button_was_in_effect_do_not_count(store):
    # pull pressed at 90 by mistake and undone at 97: those "forecasts" are just the logged time
    wrong = [forecast(m, 90, 0, phase="rest") for m in (90, 96)]
    # and an `in` pressed an hour early and undone: forecasts of a cook that had not started
    early = [forecast(-60, 130), forecast(-59, 131)]
    a = db.debrief(store, save(store, predictions=early + FORECASTS[:3] + wrong + FORECASTS[4:]))
    assert a["accuracy"]["forecast"]["computed_at"] == at(50) and a["accuracy"]["error_min"] == 30.0
    assert a["forecast"]["points"][0]["computed_at"] == at(0)


def test_session_undo_is_what_the_debrief_sees(store):
    cid = save(store, events=EVENTS[:1], predictions=FORECASTS[:3])
    s = CookSession(store, cid, store.load_engine(cid))
    s.add_event(Phase.REST, at(60))
    s.undo()
    s.add_event(Phase.REST, at(200))
    assert db.debrief(store, cid)["pull"]["t"] == at(200)


def test_chart_has_at_most_one_point_per_five_minutes_and_keeps_the_checkpoints(store):
    many = [forecast(m / 2, 200) for m in range(0, 400)]
    f = db.debrief(store, save(store, predictions=many))["forecast"]
    times = [p["computed_at"] for p in f["points"]]
    assert len(times) <= 200 / 5 + 5 and times == sorted(times)
    assert {c["computed_at"] for c in f["checkpoints"]} <= set(times)


def test_damaged_forecast_records_are_skipped(store):
    naive = {**forecast(90, 200), "computed_at": "2026-03-01T13:30:00"}
    bad = [7, {}, {"fitted_params": 3}, {**forecast(80, 1), "pull_time": None}, {**forecast(81, 1), "pull_time": "x"}, naive]
    cid = save(store, predictions=bad + FORECASTS)
    with open(store.path(cid) / "predictions.jsonl", "a", encoding="utf-8") as f:
        f.write('{"computed_at": "2026-')   # torn last line
    assert db.debrief(store, cid)["accuracy"]["error_min"] == 12.0
    (store.path(cid) / "predictions.jsonl").write_bytes(b"\xff\xfe\x00")
    d = db.debrief(store, cid)
    assert d["accuracy"]["error_min"] is None and d["problems"] and d["pull"]["t"] == at(200)


# ------------------------------------------------------------------ on time, phases

def test_pull_dinner_and_phases(store):
    plan = plan_for(dinner_time=at(270), buffer_min=20)  # rest 30, sear 10, buffer 20: planned pull at 210
    d = db.debrief(store, save(store, plan=plan))
    assert d["pull"]["target"] == at(210) and d["pull"]["late_min"] == -10.0
    assert d["dinner"]["t"] == at(240) and d["dinner"]["late_min"] == -30.0
    assert [(p["phase"], p["minutes"]) for p in d["phases"]] == [
        ("low_roast", 200.0), ("rest", 2.0), ("sear_preheat", 28.0), ("sear", 10.0)]
    assert d["rest"] == {"minutes": 30.0, "planned_min": 30.0}
    assert d["finished"] is True


def test_door_and_setpoint_events_are_not_phase_changes(store):
    extra = [ev(60, Phase.LOW_ROAST, 225, "setpoint"), ev(70, Phase.LOW_ROAST, note="door"),
             ev(205, Phase.SEAR_PREHEAT, note="door")]
    d = db.debrief(store, save(store, events=EVENTS + extra))
    assert [p["minutes"] for p in d["phases"]] == [200.0, 2.0, 28.0, 10.0]
    assert d["door_openings"] == 2 and d["start"] == at(0)


def test_probe_reaching_pull_temperature(store):
    # both probes must be there; the cooler one gets to 118 at 186
    rs = [meat(179, 109), meat(180, 119, "tp08s-2"), meat(181, 110), meat(183, 121, "tp08s-2"), meat(184, 117), meat(186, 118)]
    p = db.debrief(store, save(store, readings=rs))["pull"]
    assert p["reached"] == at(186) and p["reached_why"] is None
    # one typed-in reading from early on does not hold it back
    p = db.debrief(store, save(store, readings=[meat(20, 50, "manual-meat-1", "manual"), *rs]))["pull"]
    assert p["reached"] == at(186)
    # a cooler probe silent for more than 3 min is not waited for, as in the engine
    p = db.debrief(store, save(store, readings=[meat(180, 110), meat(183, 119, "tp08s-2"), meat(184, 120, "tp08s-2")]))["pull"]
    assert p["reached"] == at(184)
    p = db.debrief(store, save(store, readings=[meat(199, 112), meat(205, 119)]))["pull"]
    assert p["reached"] is None and "118" in p["reached_why"]


# ------------------------------------------------------------------ temperatures

def test_carryover_is_the_observed_rise_and_leaves_out_the_sear(store):
    rs = [meat(199, 118.5), meat(210, 123), meat(220, 125.5), meat(229, 124), meat(232, 140), meat(241, 70)]
    t = db.debrief(store, save(store, readings=rs))["temps"]
    (p,) = t["probes"]
    assert (p["at_pull_f"], p["peak_f"], p["peak_t"], p["carryover_f"]) == (118.5, 125.5, at(220), 7.0)
    assert p["still_rising"] is False
    assert t["forecast_peak_f"] == 125.0   # from the last forecast before the pull, kept apart


def test_peak_cut_short_by_the_sear_says_so(store):
    (p,) = db.debrief(store, save(store, readings=[meat(199, 118), meat(215, 121), meat(229, 124)]))["temps"]["probes"]
    assert p["peak_f"] == 124 and p["still_rising"] is True


def test_probe_without_readings_around_the_pull_or_in_the_rest(store):
    # typed in: radio readings this far apart and this different would be dropped as spikes (spikes.py)
    rs = [meat(150, 100, "manual-meat-1", "manual"), meat(210, 122, "manual-meat-1", "manual"),
          meat(199, 119, "manual-meat-2", "manual"), meat(235, 180, "manual-meat-2", "manual")]
    a, b = db.debrief(store, save(store, readings=rs))["temps"]["probes"]
    assert a["at_pull_f"] is None and a["carryover_f"] is None and a["peak_f"] == 122 and a["why"]
    assert b["at_pull_f"] == 119 and b["peak_f"] is None and b["carryover_f"] is None and b["why"]


def chicken(store, peak, **kw):
    events = [ev(0, Phase.LOW_ROAST, 425), ev(70, Phase.REST), ev(85, Phase.DONE)]
    return db.debrief(store, save(store, events=events, plan=plan_for("roast-chicken"),
                                  roast=Roast(4.5, 8, 17, bone_in=False, cut="chicken"),
                                  readings=[meat(69, 160), meat(80, peak), meat(90, 190)],
                                  predictions=[forecast(30, 75)], **kw))


def test_cook_without_a_sear(store):
    d = chicken(store, 166)
    assert [p["phase"] for p in d["phases"]] == ["low_roast", "rest"] and d["rest"]["minutes"] == 15.0
    assert d["accuracy"]["error_min"] == 5.0
    assert d["temps"]["probes"][0]["peak_f"] == 166     # the one after done does not count
    assert d["temps"]["forecast_peak_f"] is None
    assert d["temps"]["reached_safe"] is True and d["temps"]["safe_temp_f"] == 165
    assert d["oven"]["sear_setpoint_f"] is None
    assert chicken(store, 164)["temps"]["reached_safe"] is False


def typed(m, f):
    return meat(m, f, "manual-meat-1", "manual")


def radio(m0, m1, f, pid="tp08s-1"):
    """A reading a minute from m0 to m1, rising 0.5 F a minute from f."""
    return [meat(m, f + (m - m0) / 2, pid) for m in range(m0, m1 + 1)]


def chicken_temps(store, readings):
    """In at 0, pulled at 70, done at 85. Safe is 165 F."""
    events = [ev(0, Phase.LOW_ROAST, 425), ev(70, Phase.REST), ev(85, Phase.DONE)]
    rs = sorted(readings, key=lambda r: r.t)
    return db.debrief(store, save(store, events=events, plan=plan_for("roast-chicken"), readings=rs,
                                  roast=Roast(4.5, 8, 17, bone_in=False, cut="chicken")))["temps"]


def test_hand_check_before_the_pull_need_not_be_repeated_in_the_rest(store):
    # the radio probe reads 160 at the pull and 167 in the rest (#224)
    t = chicken_temps(store, [*radio(60, 84, 155), typed(68, 161)])
    assert t["reached_safe"] is True and t["safe_why"] is None
    hand = next(p for p in t["probes"] if p["manual"])
    assert (hand["at_pull_f"], hand["peak_f"], hand["why"]) == (161, None, "No readings in the rest.")
    assert t["safe_skipped_f"] == [161]


@pytest.mark.parametrize("f,safe", [(140, False), (156.9, False), (157, True)])
def test_hand_check_that_read_lower_than_the_probe_still_counts(store, f, safe):
    # the probe reads 159 at that time: a lower check may have found a colder spot, such as the thigh
    t = chicken_temps(store, [*radio(60, 84, 155), typed(68, f)])
    assert (t["reached_safe"], t["safe_skipped_f"]) == (safe, [f] if safe else [])


@pytest.mark.parametrize("m,safe", [(69, True), (70, False)])
def test_hand_check_at_the_pull_itself_counts_as_on_the_live_page(store, m, safe):
    assert chicken_temps(store, [*radio(60, 84, 155), typed(m, 161)])["reached_safe"] is safe


@pytest.mark.parametrize("first,safe", [(140, False), (157, True)])
def test_a_low_hand_check_is_not_undone_by_a_later_one_in_line(store, first, safe):
    # the probe reads 157 at 64 and 159 at 68
    t = chicken_temps(store, [*radio(60, 84, 155), typed(64, first), typed(68, 158)])
    assert (t["reached_safe"], t["safe_skipped_f"]) == (safe, [158] if safe else [])


@pytest.mark.parametrize("f,safe", [(153, False), (163, True)])
def test_hand_check_while_the_probe_was_silent_is_compared_with_its_next_reading_too(store, f, safe):
    # 155 at 52, then nothing until 164.5 at 71: it was warmer than 155 at the check
    assert chicken_temps(store, [meat(52, 155), *radio(71, 84, 164.5), typed(61, f)])["reached_safe"] is safe


def test_hand_check_in_line_with_one_of_two_probes_is_enough(store):
    # 159 and 169 at the check, and both reach 165 in the rest
    t = chicken_temps(store, [*radio(60, 84, 155), *radio(60, 84, 165, "tp08s-2"), typed(68, 161)])
    assert (t["reached_safe"], t["safe_skipped_f"]) == (True, [161])


@pytest.mark.parametrize("f,safe", [(145, False), (156, True)])
def test_hand_check_while_the_probe_was_partly_out_is_compared_with_what_it_read_before(store, f, safe):
    # 154.5 at 61, 137 for three minutes, then back: a check during the dip that is only in line with the dip counts
    dip = [meat(m, 137) for m in (62, 63, 64)]
    t = chicken_temps(store, [*radio(40, 61, 144), *dip, *radio(65, 84, 156.5), typed(63, f)])
    assert (t["reached_safe"], t["safe_skipped_f"]) == (safe, [f] if safe else [])


@pytest.mark.parametrize("m,safe", [(37, True), (38, False)])
def test_what_the_probe_read_over_half_an_hour_before_the_check_does_not_matter(store, m, safe):
    assert chicken_temps(store, [meat(m, 168), *radio(50, 84, 150), typed(68, 161)])["reached_safe"] is safe


def test_probe_that_jumped_after_a_hand_check_does_not_confirm_its_spot(store):
    # 155 at the check, 170 a minute later; another thermometer agrees with where the probe is now
    t = chicken_temps(store, [*radio(60, 68, 151), *radio(69, 84, 170), typed(68, 156), meat(71, 171, "manual-meat-2", "manual")])
    assert (t["reached_safe"], t["safe_skipped_f"]) == (False, [])


def test_reading_from_partway_through_a_slip_does_not_confirm(store):
    # 160 at 74, then 165 and 172 as it slips out: the jump only shows at 172
    slip = [*radio(60, 74, 153), meat(75, 165), *radio(76, 84, 172)]
    t = chicken_temps(store, [*slip, typed(68, 156)])
    # the probe is found to have moved, so 165 F does not count and nothing says the meat is safe (#239)
    assert (t["reached_safe"], t["safe_skipped_f"]) == (None, [])
    assert "may have moved" in t["safe_why"]


def test_probe_that_jumped_only_after_it_reached_safe_still_confirms(store):
    t = chicken_temps(store, [*radio(60, 80, 157), *radio(81, 84, 190), typed(68, 160)])   # 167 at 80
    assert (t["reached_safe"], t["safe_skipped_f"]) == (True, [160])


@pytest.mark.parametrize("m,safe", [(59, True), (60, False)])
def test_only_hand_checks_in_the_ten_minutes_before_the_pull_matter(store, m, safe):
    assert chicken_temps(store, [*radio(50, 84, 150), typed(m, 140), typed(68, 161)])["reached_safe"] is safe


def test_nothing_is_said_about_a_check_that_was_safe_repeated_or_absent(store):
    assert chicken_temps(store, [*radio(60, 84, 155), typed(68, 166)])["safe_skipped_f"] == []
    assert chicken_temps(store, radio(60, 84, 155))["safe_skipped_f"] == []
    # repeated in the rest: nothing was left out
    t = chicken_temps(store, [*radio(60, 84, 155), typed(68, 161), typed(80, 166)])
    assert (t["reached_safe"], t["safe_skipped_f"]) == (True, [])


@pytest.mark.parametrize("readings", [
    pytest.param([*radio(60, 84, 155), typed(68, 161), typed(80, 162)], id="low hand check in the rest"),
    pytest.param([*radio(60, 84, 155), *radio(60, 69, 154, "tp08s-2"), typed(68, 161)], id="radio probe dropped out"),
    pytest.param([*radio(60, 84, 150), typed(68, 161)], id="other probe stays below in the rest"),
    pytest.param([*radio(60, 69, 162), typed(68, 161)], id="safe only at the pull, nothing in the rest"),
    pytest.param([typed(68, 161)], id="only the hand check"),
    pytest.param([*radio(60, 70, 161), *radio(71, 84, 150), typed(68, 164)], id="other probe safe at the pull, below it in the rest"),
    pytest.param([*radio(80, 84, 166), typed(68, 164)], id="no probe reading near the check"),
])
def test_hand_check_before_the_pull_does_not_hide_an_unsafe_cook(store, readings):
    assert chicken_temps(store, readings)["reached_safe"] is False


def test_probe_that_may_have_moved_still_needs_a_hand_check_that_agrees(store):
    good = radio(60, 84, 155)
    slipped = [*radio(60, 64, 140, "tp08s-2"), *radio(65, 84, 170, "tp08s-2")]
    # the only hand check is from before the slip: nothing has checked the probe since
    t = chicken_temps(store, [*good, *slipped, typed(62, 141)])
    assert t["reached_safe"] is None and "tp08s-2 jumped" in t["safe_why"]
    # one after the slip, still before the pull, disagreed with it: go by the check
    assert chicken_temps(store, [*good, *slipped, typed(68, 145)])["reached_safe"] is False


# ------------------------------------------------------------------ oven

def test_oven_against_the_set_point(store):
    rs = [oven(m, 235) for m in range(0, 15)] + [oven(m, 260) for m in range(15, 100)]     # set to 250
    rs += [oven(m, 250) for m in range(100, 115)] + [oven(m, 233) for m in range(115, 200)]  # set to 225
    rs += [oven(m, 480 + m - 210) for m in range(210, 240)] + [oven(250, 600)]
    events = EVENTS + [ev(100, Phase.LOW_ROAST, 225, "setpoint")]
    o = db.debrief(store, save(store, events=events, readings=rs, plan=plan_for(cold_start=False)))["oven"]
    assert [(p["setpoint_f"], p["start"], p["end"], p["read_f"]) for p in o["periods"]] == [
        (250, at(0), at(100), 260), (225, at(100), at(200), 233)]
    assert o["offset_f"] == 9.0    # 85 readings 10 over, 85 readings 8 over
    assert o["cold_start"] is False and o["heatup_min"] is None and o["heatup_why"] is None
    assert o["sear_setpoint_f"] == 550 and o["sear_highest_f"] == 509


def door_dips(doors, dip, over, end=200):
    """An oven holding 250 F that falls by `dip` at each opening and climbs back in a straight line over `over` min."""
    rs = []
    for m in range(end):
        since = min((m - d for d in doors if d <= m), default=over)
        rs.append(oven(m, 250 - dip * max(0.0, 1 - since / over)))
    return rs


def oven_with(store, doors, readings, events=EVENTS, plan=None):
    marks = [ev(m, Phase.LOW_ROAST, note="door") for m in doors]
    return db.debrief(store, save(store, events=events + marks, readings=readings,
                                  plan=plan or plan_for(cold_start=False)))["oven"]


def test_door_openings_do_not_make_the_oven_look_cooler(store):
    doors = range(20, 200, 6)     # with the recoveries left in, the middle reading is well below 250
    o = oven_with(store, doors, door_dips(doors, 54, 4.5))
    assert [(p["read_f"], p["why"]) for p in o["periods"]] == [(250.0, None)]
    assert o["offset_f"] == 0.0


def test_without_door_events_every_settled_reading_counts(store):
    # the same dips with no door logged: nothing says why the oven was low
    readings = door_dips(range(20, 200, 6), 54, 4.5)
    o = oven_with(store, [], readings)
    middle = median(r.temp_f for r in readings if r.t >= at(15))
    assert middle < 240
    assert o["periods"][0]["read_f"] == round(middle, 1) and o["offset_f"] == round(middle - 250, 1)


def test_only_the_recovery_after_the_door_is_left_out(store):
    # 4.5 min at 250 F: the readings at 100 (the opening) to 104 are left out, 99 and 105 are not
    rs = [oven(99, 251)] + [oven(m, 230) for m in range(100, 105)] + [oven(105, 253)]
    o = oven_with(store, [100], rs)
    assert o["periods"][0]["read_f"] == 252.0 and o["offset_f"] == 2.0


@pytest.mark.parametrize("sp, minutes", [(70, 0), (250, 4.5), (500, 10.75)])
def test_a_hotter_oven_takes_longer_to_recover_from_the_door(sp, minutes):
    assert door_recovery(sp) / timedelta(minutes=1) == pytest.approx(minutes)


def test_door_openings_with_no_settled_reading_between_them(store):
    doors = range(15, 200, 4)
    o = oven_with(store, doors, door_dips(doors, 54, 4.5))
    assert o["periods"][0]["read_f"] is None and o["offset_f"] is None
    assert o["periods"][0]["why"] == "Every settled oven reading was just after a door opening."


def test_door_openings_around_a_set_point_change(store):
    # one just before the change, one just before the oven counts as settled again (115)
    events = [EVENTS[0], ev(100, Phase.LOW_ROAST, 225, "setpoint"), *EVENTS[1:]]
    rs = [oven(m, 250) for m in range(15, 98)] + [oven(m, 200) for m in range(98, 118)] + [oven(118, 225)]
    o = oven_with(store, [98, 114], rs, events)
    assert [(p["read_f"], p["why"]) for p in o["periods"]] == [(250.0, None), (225.0, None)]


def test_door_openings_do_not_change_the_heat_up_time_or_the_sear(store):
    rs = [oven(-1, 70)] + [oven(m, min(250, 70 + 12 * m)) for m in range(0, 200)]
    rs += [oven(m, 480 + m - 210) for m in range(210, 240)]
    a = oven_with(store, [], rs, plan=plan_for())
    b = oven_with(store, [5, 14, 212, 235], rs, plan=plan_for())
    assert a == b and a["heatup_min"] == 15.0 and a["sear_highest_f"] == 509


def test_cold_start_heat_up_time(store):
    rs = [oven(-1, 70)] + [oven(m, 70 + 12 * m) for m in range(0, 30)]
    o = db.debrief(store, save(store, readings=rs))["oven"]
    assert o["heatup_min"] == 15.0 and o["heatup_setpoint_f"] == 250     # 70 + 12 * 15 = 250; 14 gives 238


@pytest.mark.parametrize("rs, why", [
    ([], "No oven probe"), ([oven(m, 200) for m in range(0, 190)], "never read"),
    # the reading at 91 confirms the jump at 90, which spikes.py would otherwise drop
    ([oven(90, 250)], "while it heated"), ([oven(2, 80), oven(90, 250), oven(91, 251)], "while it heated"),
    ([oven(-1, 250), oven(0, 250)], "already hot")])
def test_cold_start_without_the_readings_to_tell(store, rs, why):
    o = db.debrief(store, save(store, readings=rs))["oven"]
    assert o["heatup_min"] is None and why in o["heatup_why"]


# ------------------------------------------------------------------ probes

def test_probe_gaps(store):
    rs = [meat(m, 60) for m in range(-2, 230) if not 50 < m < 60]         # silent 50 to 60
    rs += [oven(m, 250) for m in range(4, 241) if not (m in (101, 102) or m > 236)]   # 0-4, 100-103 (exactly 3), 236-240
    rs += [meat(30, 80, "manual-meat-1", "manual"), meat(120, 90, "manual-meat-1", "manual")]
    d = db.debrief(store, save(store, readings=rs))
    assert [(g["probe_id"], g["start"], g["end"], g["minutes"]) for g in d["gaps"]] == [
        ("tp07s-1", at(0), at(4), 4.0), ("tp08s-1", at(50), at(60), 10.0), ("tp07s-1", at(236), at(240), 4.0)]
    assert d["manual_readings"] == 2 and d["radio_probes"] == 2


def test_gap_after_a_jump_ends_at_the_first_good_reading(store):
    # CookStore.load drops radio spikes (spikes.py). After a silence the meat may really have moved on:
    # the first reading back is kept once the next one confirms it, so the gap still ends there.
    rs = [meat(m, 60 + m / 2) for m in range(0, 51)] + [meat(m, 90 + m / 2) for m in range(60, 100)]
    assert db.debrief(store, save(store, readings=rs))["gaps"][0]["end"] == at(60)
    # a bad packet as the first reading back is dropped: the silence lasted until the next good one
    rs = [meat(m, 60 + m / 2) for m in range(0, 51)] + [meat(60, 400)] + [meat(m, 60 + m / 2) for m in range(61, 100)]
    (g,) = db.debrief(store, save(store, readings=rs))["gaps"][:1]
    assert (g["start"], g["end"]) == (at(50), at(61))


# ------------------------------------------------------------------ incomplete cooks

def test_empty_cook(store):
    d = db.debrief(store, save(store, events=[], predictions=[forecast(0, 180, phase="setup")]))
    assert d["phase"] == "setup" and d["finished"] is False and d["start"] is None
    assert d["accuracy"]["error_min"] is None and d["accuracy"]["why"]
    assert d["forecast"]["points"] == [] and d["phases"] == [] and d["gaps"] == []
    json.dumps(jsonable(d))


def test_abandoned_cook(store):
    # opened again two days later: the server forecasts again, and that must not stretch the chart
    # the reading at 81 confirms the jump at 80, which spikes.py would otherwise drop
    cid = save(store, events=EVENTS[:1], readings=[meat(0, 40), meat(80, 70), meat(81, 70.2)],
               predictions=[forecast(0, 180), forecast(80, 190), forecast(2900, 3000)])
    d = db.debrief(store, cid)
    assert [p["computed_at"] for p in d["forecast"]["points"]] == [at(0), at(80)]
    assert d["forecast"]["points"][0]["error_min"] is None and d["forecast"]["checkpoints"] == []
    assert d["accuracy"]["error_min"] is None and "No pull" in d["accuracy"]["why"]
    assert d["phases"] == [{"phase": "low_roast", "start": at(0), "end": None, "minutes": None}]
    assert d["temps"]["why"] and d["dinner"]["late_min"] is None
    assert d["gaps"] == [{"probe_id": "tp08s-1", "start": at(0), "end": at(80), "minutes": 80.0}]


def test_abandoned_cook_ends_at_its_last_entry_of_any_kind(store):
    # the oven probe only reported before roast in; typed-in meat readings went on for two hours
    rs = [oven(-5, 250), oven(-1, 250)] + [meat(m, 40 + m / 4, "manual-meat-1", "manual") for m in (30, 60, 120)]
    d = db.debrief(store, save(store, events=EVENTS[:1], readings=rs, predictions=[]))
    assert d["gaps"] == [{"probe_id": "tp07s-1", "start": at(0), "end": at(120), "minutes": 120.0}]


def test_cook_with_nothing_after_roast_in(store):
    d = db.debrief(store, save(store, events=EVENTS[:1], predictions=[]))
    assert d["oven"]["why"] == "Nothing was recorded after the roast went in."
    assert d["phase"] == "low_roast" and d["gaps"] == []


def test_pull_logged_before_the_roast_went_in(store):
    d = db.debrief(store, save(store, events=[ev(0, Phase.LOW_ROAST, 250), ev(-10, Phase.REST)]))
    assert d["accuracy"]["error_min"] is None and "before" in d["accuracy"]["why"]
    json.dumps(jsonable(d))


def test_label_comes_from_the_cook_id():
    assert db.cook_label("20261224-1340-xmas-eve") == "xmas eve"
    assert db.cook_label("20261224-1340") is None
    assert db.cook_label("20261224-1340-2") is None   # the second unlabeled cook of that minute


def test_created_is_the_clock_time_in_the_id_as_utc():
    # the same on any server, whatever its time zone
    assert db._created("20261224-1340-xmas") == datetime(2026, 12, 24, 13, 40, tzinfo=timezone.utc)
    assert db._created("stray") is None


# ------------------------------------------------------------------ list

def test_list_is_newest_first_and_survives_damaged_cooks(store):
    old = save(store, label="old")
    new = save(store, events=[replace(e, t=e.t + timedelta(days=1)) for e in EVENTS[:1]], predictions=[],
               label="new", when=T0 + timedelta(days=1))
    for i, (name, text) in enumerate((("roast.json", "{"), ("plan.json", "[]"), ("events.jsonl", '{"t": 1}\n'))):
        cid = save(store, label=f"bad{i}", when=T0 - timedelta(days=i + 1))
        (store.path(cid) / name).write_text(text, encoding="utf-8")
    (store.root / "stray").mkdir()
    cooks = db.list_cooks(store)
    assert [c["id"] for c in cooks[:2]] == [new, old] and len(cooks) == 5
    assert cooks[1]["error_min"] == 12.0 and cooks[1]["finished"] is True and cooks[1]["problem"] is None
    assert cooks[0]["finished"] is False and cooks[0]["error_min"] is None
    assert all(c["problem"] for c in cooks[2:])


def test_list_reuses_entries_until_a_cook_changes(store, monkeypatch):
    # #138: the list is not rebuilt, or the forecasts re-read, for a cook whose files have not changed
    a, b = save(store, label="a"), save(store, label="b", when=T0 + timedelta(days=1))
    reads = []
    real = store.load_predictions
    monkeypatch.setattr(store, "load_predictions", lambda cid: reads.append(cid) or real(cid))
    first = db.list_cooks(store)
    assert sorted(reads) == sorted([a, b])
    reads.clear()
    assert db.list_cooks(store) == first and reads == []
    # changing one cook's files rebuilds that entry only
    path = store.path(a) / "predictions.jsonl"
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    again = db.list_cooks(store)
    assert reads == [a] and again == first
    # an entry handed out is a copy: changing it does not change the next list
    again[0]["label"] = "changed"
    assert db.list_cooks(store)[0]["label"] != "changed"


def test_list_follows_a_cook_that_is_damaged_and_then_removed(store):
    cid = save(store, label="x")
    assert db.list_cooks(store)[0]["problem"] is None
    (store.path(cid) / "plan.json").write_text("[]", encoding="utf-8")
    assert db.list_cooks(store)[0]["problem"]            # the cached good entry is not served for changed files
    import shutil
    shutil.rmtree(store.path(cid))
    assert db.list_cooks(store) == []


def test_list_and_debrief_agree(store):
    cid = save(store)
    assert db.list_cooks(store)[0]["error_min"] == db.debrief(store, cid)["accuracy"]["error_min"]


# ------------------------------------------------------------------ endpoints

@pytest.fixture
def client(store, tmp_path):
    (tmp_path / "web").mkdir()
    hub = Hub(store, key=KEY, clock=RealClock())
    with TestClient(create_app(hub, web_dir=tmp_path / "web", assets_dir=tmp_path / "assets")) as c:
        yield c


def test_endpoints_read_without_a_key(client, store):
    cid = save(store)
    assert [c["id"] for c in client.get("/api/cooks").json()["cooks"]] == [cid]
    d = client.get(f"/api/cooks/{cid}/debrief").json()
    assert d["accuracy"]["error_min"] == 12.0 and d["can_control"] is False
    assert client.get(f"/api/cooks/{cid}/debrief", headers=H).json()["can_control"] is True


def test_notes_need_the_key_and_are_saved_with_the_cook(client, store):
    cid = save(store)
    url = f"/api/cooks/{cid}/notes"
    r = client.post(url, json={"text": "x"})
    assert r.status_code == 403 and r.json()["ok"] is False
    assert not (store.path(cid) / "notes.txt").exists()
    text = "oven runs hot <b>\r\npulled 2 °F early"
    r = client.post(url, json={"text": text}, headers=H)
    assert r.json() == {"ok": True, "message": "notes saved", "notes": "oven runs hot <b>\npulled 2 °F early"}
    assert client.get(f"/api/cooks/{cid}/debrief").json()["notes"] == "oven runs hot <b>\npulled 2 °F early"
    assert client.post(url, json={"text": ""}, headers=H).json()["ok"]
    assert client.get(f"/api/cooks/{cid}/debrief").json()["notes"] == ""
    assert sorted(p.name for p in store.path(cid).iterdir()) == [
        "events.jsonl", "notes.txt", "plan.json", "predictions.jsonl", "readings.jsonl", "roast.json"]


@pytest.mark.parametrize("content, status", [
    (b"", 400), (b"[]", 400), (b'{"text": 5}', 400), (b'{"text": "\\ud800"}', 400), (b"\xff", 400),
    (json.dumps({"text": "a" * 10_001}).encode(), 400), (b" " * 70_000, 413)])
def test_notes_that_cannot_be_saved(client, store, content, status):
    cid = save(store)
    (store.path(cid) / "notes.txt").write_text("keep me", encoding="utf-8")
    r = client.post(f"/api/cooks/{cid}/notes", content=content, headers=H)
    assert r.status_code == status and r.json()["ok"] is False and r.json()["message"]
    assert db.read_notes(store.path(cid)) == "keep me"


def test_failed_save_keeps_the_old_note(client, store, monkeypatch):
    cid = save(store)
    db.write_notes(store.path(cid), "keep me")

    def fail(*a):
        raise PermissionError(13, "in use")
    monkeypatch.setattr(db.os, "replace", fail)
    r = client.post(f"/api/cooks/{cid}/notes", json={"text": "new"}, headers=H)
    assert r.status_code == 500 and r.json()["ok"] is False
    assert db.read_notes(store.path(cid)) == "keep me"
    assert not list(store.path(cid).glob("*.tmp"))


def test_cook_id_cannot_leave_the_cooks_folder(client, store, tmp_path):
    cid = save(store)
    outside = tmp_path / "outside"
    store.path(cid).rename(outside)      # a whole, valid cook, next to the cooks folder
    for bad in ("..%5Coutside", "%2E%2E%2Foutside", "..", "%2E%2E", "C:%5C", "C:", str(outside).replace("\\", "%5C").replace("/", "%2F"),
                "nope", "%00", "."):
        r = client.get(f"/api/cooks/{bad}/debrief")
        assert r.status_code == 404, bad
        r = client.post(f"/api/cooks/{bad}/notes", json={"text": "x"}, headers=H)
        assert r.status_code in (404, 405), bad
    assert not (outside / "notes.txt").exists() and not (tmp_path / "notes.txt").exists()


def test_damaged_cook_is_an_error_message_not_a_crash(client, store):
    cid = save(store)
    (store.path(cid) / "plan.json").write_text("{", encoding="utf-8")
    r = client.get(f"/api/cooks/{cid}/debrief")
    assert r.status_code == 400 and r.json()["ok"] is False
    assert client.get("/api/cooks").json()["cooks"][0]["problem"]
    # a missing file is damage too, as the list says, not "no cook"
    (store.path(cid) / "plan.json").unlink()
    r = client.get(f"/api/cooks/{cid}/debrief")
    assert r.status_code == 400 and "plan.json is missing" in r.json()["message"]
    assert client.get("/api/cooks").json()["cooks"][0]["problem"]


# ------------------------------------------------------------------ the live page and the debrief agree (#235)

def both_say(store, readings):
    """(live safety note at 84.5 min, the debrief's reached_safe) for the cook chicken_temps builds."""
    events = [ev(0, Phase.LOW_ROAST, 425), ev(70, Phase.REST), ev(85, Phase.DONE)]
    cid = save(store, events=events, plan=plan_for("roast-chicken"), readings=sorted(readings, key=lambda r: r.t),
               roast=Roast(4.5, 8, 17, bone_in=False, cut="chicken"))
    notes = store.load_engine(cid).predict(at(84.5)).notes
    return next(n for n in notes if "SAFE YET" in n or n.startswith("Reached")), db.debrief(store, cid)["temps"]["reached_safe"]


@pytest.mark.parametrize("readings", [
    pytest.param([*radio(60, 84, 158), typed(68, 140)], id="the issue: low check before the pull, safe in the rest"),
    pytest.param([*radio(60, 84, 155), typed(68, 161), typed(80, 162)], id="low hand check in the rest"),
    pytest.param([*radio(60, 84, 150), typed(68, 161)], id="other probe stays below in the rest"),
    pytest.param([*radio(60, 69, 162), typed(68, 161)], id="safe only at the pull, nothing in the rest"),
    pytest.param([*radio(60, 70, 161), *radio(71, 84, 150), typed(68, 164)], id="other probe safe at the pull, below it in the rest"),
    pytest.param([*radio(80, 84, 166), typed(68, 164)], id="no probe reading near the check"),
    pytest.param([*radio(60, 84, 155), typed(68, 161)], id="check in line with the probe"),
    pytest.param([*radio(60, 84, 155), typed(68, 161), typed(80, 166)], id="check repeated in the rest"),
    pytest.param([*radio(60, 84, 155), typed(68, 166)], id="check that was safe"),
    pytest.param([*radio(60, 80, 157), *radio(81, 84, 190), typed(68, 160)], id="jumped only after it was safe"),
    pytest.param([*radio(60, 74, 153), meat(75, 165), *radio(76, 84, 172), typed(68, 156)], id="slip with a check before"),
])
def test_the_live_page_and_the_debrief_say_the_same(store, readings):
    note, reached = both_say(store, readings)
    assert note.startswith("Reached") is bool(reached), (note, reached)


def test_a_low_check_before_the_pull_asks_for_that_spot_again(store):
    note, reached = both_say(store, [*radio(60, 84, 158), typed(68, 140)])
    assert (reached, note) == (False, "NOT SAFE YET: your hand check read 140 F at 13:08, needs 165 F. "
                                      "Check the thickest breast and thigh again and enter it as Meat 1."), note


def live_notes(store, readings, minutes, events=None):
    """The safe note at each of these minutes, for one cook (chicken, safe at 165 F, pulled at 70 unless `events` says otherwise)."""
    events = events or [ev(0, Phase.LOW_ROAST, 425), ev(70, Phase.REST), ev(85, Phase.DONE)]
    cid = save(store, events=events, plan=plan_for("roast-chicken"), readings=sorted(readings, key=lambda r: r.t),
               roast=Roast(4.5, 8, 17, bone_in=False, cut="chicken"))
    eng = store.load_engine(cid)
    return [next(n for n in eng.predict(at(m)).notes if "SAFE YET" in n or n.startswith("Reached")) for m in minutes], db.debrief(store, cid)["temps"]["reached_safe"]


def test_an_early_safe_check_does_not_hide_a_low_one_in_the_rest(store):
    """#247 review: m 166 two minutes before the pull, then m 141 in the rest. The last reading of that spot decides."""
    notes, reached = live_notes(store, [typed(68, 166), typed(75, 141)], [70.5, 74, 76, 80, 84.5])
    assert [n.startswith("Reached") for n in notes] == [True, True, False, False, False], notes   # at the pull the early one counts
    assert reached is False
    assert "your hand check read 141 F at 13:15" in notes[-1] and notes[-1].endswith("enter it as Meat 1.")


def test_a_safe_check_in_the_rest_clears_a_low_one_before_the_pull_and_stays_clear(store):
    notes, reached = live_notes(store, [typed(68, 160), typed(75, 166)], [70.5, 74, 76, 80, 84.5])
    assert [n.startswith("Reached") for n in notes] == [False, False, True, True, True], notes
    assert reached is True


def test_marked_done_without_a_pull_does_not_flip_back_after_ten_minutes(store):
    events = [ev(0, Phase.LOW_ROAST, 425), ev(85, Phase.DONE)]   # no rest event: nothing says when it was pulled
    notes, _ = live_notes(store, [typed(80, 166)], [85.5, 90, 100, 120], events)
    assert [n.startswith("Reached") for n in notes] == [True, True, True, True], notes
