"""Is the oven what the plan assumes before the roast goes in (#49)?"""
import math
import re
from datetime import datetime, timedelta, timezone

import pytest

from roastcmd.models import Phase, ProbeRole, Reading, Roast
from roastcmd.oven import COOL_TAU_MIN, oven_check
from roastcmd.profiles import plan_for
from roastcmd.session import CookSession
from roastcmd.store import CookStore

T0 = datetime(2026, 12, 24, 12, 0, tzinfo=timezone(timedelta(hours=-8)))
HOT = plan_for("prime-rib-preheated", low_oven_f=200.0)
COLD = plan_for("prime-rib-preheated", low_oven_f=200.0, cold_start=True)
# noteLevel() in web/js/util.js: the words that make the pages show a note as a warning
WARN = re.compile(r"^NOT SAFE|off-center|\bhot(ter)?\b|\bcold(er)?\b(?!\s*(oven|start))", re.I)


def at(m):
    return T0 + timedelta(minutes=m)


def air(temp, until, start=0.0, every=0.2, source="rtl_433"):
    """Oven readings from `start` to `until` minutes. `temp` is a number or a function of the minute."""
    n = round((until - start) / every)
    return [Reading(at(start + k * every), "oven", ProbeRole.AMBIENT,
                    float(temp(start + k * every) if callable(temp) else temp), source) for k in range(n + 1)]


def preheat(m, sp=200.0, rate=17.0, swing=14.0, period=14.0):
    """Climbs at the first real oven's rate, then cycles around the set point as its thermostat does."""
    reach = (sp - 70) / rate
    return 70 + rate * m if m < reach else sp + swing * math.sin(2 * math.pi * (m - reach) / period)


def state(plan, readings, m):
    return oven_check(plan, readings, at(m))[0]


def test_a_climbing_oven_is_not_ready_when_it_passes_the_set_point():
    reach = (200 - 70) / 17
    assert state(HOT, air(preheat, reach), reach) == "heating"
    through = air(lambda m: 70 + 17 * m, 12)   # never stops climbing
    assert all(state(HOT, through, m / 2) == "heating" for m in range(1, 25))


def test_air_up_first_then_ready_once_the_walls_have_had_time_and_it_stays_ready_while_the_thermostat_cycles():
    rs = air(preheat, 60)
    warming = next(m for m in range(61) if state(HOT, rs, m) == "warming")
    first = next(m for m in range(61) if state(HOT, rs, m) == "ready")
    assert 11 <= warming <= 13 and 21 <= first <= 23
    assert all(state(HOT, rs, m) == "warming" for m in range(warming, first))
    assert all(state(HOT, rs, m) == "ready" for m in range(first, 61))
    s, text = oven_check(HOT, rs, at(warming))
    assert "walls" in text and "more min" in text and not WARN.search(text)


def test_no_note_before_the_roast_goes_in_reads_as_a_warning_unless_it_needs_action():
    rs = air(preheat, 60)
    for m in range(61):
        s, text = oven_check(HOT, rs, at(m))
        assert s in ("heating", "warming", "ready") and not WARN.search(text), (m, text)


@pytest.mark.parametrize("rate", [1.0, 2.0, 2.5, 3.0])
def test_a_slow_climb_is_not_called_off_target(rate):
    """A lagging probe, or a slow or low oven, climbing from 100 F towards 200 F."""
    rs = air(lambda m: min(200.0, 100 + rate * m), 120)
    states = [state(HOT, rs, m) for m in range(121)]
    assert "off_target" not in states
    assert states[-1] == "ready"


def test_an_oven_cooling_to_a_lower_set_point_is_not_called_off_target():
    """Door shut, cooling from 260 F as nominal_air does (COOL_TAU_MIN), then holding at 200 F."""
    rs = air(lambda m: max(200.0, 70 + 190 * math.exp(-m / COOL_TAU_MIN)), 60)
    states = [state(HOT, rs, m) for m in range(61)]
    assert "off_target" not in states
    assert states[-1] == "ready"


@pytest.mark.parametrize("swing, period", [(4, 10), (8, 14), (10, 14), (8, 20)])
def test_an_oven_cycling_away_from_the_set_point_warns(swing, period):
    rs = air(lambda m: 160 + swing * math.sin(2 * math.pi * m / period), 60)
    assert all(state(HOT, rs, m) == "off_target" for m in range(20, 61))


def test_holding_off_target_with_a_slight_drift_still_warns():
    s, text = oven_check(HOT, air(lambda m: 160 + 0.2 * m, 12), at(12))
    assert s == "off_target" and "set point in the app" in text and WARN.search(text)


@pytest.mark.parametrize("temp, word", [(160, "colder"), (245, "hotter")])
def test_holding_away_from_the_set_point_is_a_warning(temp, word):
    rs = air(temp, 12)
    s, text = oven_check(HOT, rs, at(12))
    assert s == "off_target" and word in text and WARN.search(text)


def test_an_oven_that_is_off_is_not_called_off_target():
    assert state(HOT, air(70, 30), 30) == "heating"


def test_cold_start_confirms_a_cool_oven_and_warns_about_a_warm_one():
    s, text = oven_check(COLD, air(67, 2), at(2))
    assert s == "cold" and not WARN.search(text)
    s, text = oven_check(COLD, air(150, 2), at(2))
    assert s == "warm" and WARN.search(text)


@pytest.mark.parametrize("plan", [HOT, COLD])
def test_no_recent_reading_asks_for_a_check_by_hand(plan):
    for rs in ([], air(200, 2)):
        s, text = oven_check(plan, rs, at(10))
        assert s == "unknown" and "by hand" in text and not WARN.search(text)


def test_readings_typed_in_by_hand_can_show_it_is_ready():
    rs = air(198, 6, every=6, source="manual")
    assert state(HOT, rs[:1], 0) == "heating"   # one reading can't show that it is holding
    assert state(HOT, rs, 14) == "warming"      # and it counts for 10 min
    assert state(HOT, rs, 17) == "unknown"
    rs = air(198, 18, every=6, source="manual")
    assert state(HOT, rs, 18) == "ready"


def _session(tmp_path, plan):
    class Clock:
        speed, t = 1.0, T0

        def now(self):
            return self.t

    store, clock = CookStore(tmp_path), Clock()
    cid = store.create(Roast(9.6, 9.5, 23, ribs=4, start_temp_f=38), plan, T0)
    s, heard = CookSession(store, cid, store.load_engine(cid), clock), []
    s.listeners.append(lambda e: heard.append((e["level"], e["text"])) if e["type"] == "notice" else None)
    return s, clock, heard


def _play(s, clock, readings, since, until):
    for m in range(since, until + 1):
        for r in readings:
            if at(m - 1) < r.t <= at(m):
                s.eng.add_reading(r)
        clock.t = at(m)
        s.predict(log=False)


def test_every_screen_hears_once_that_the_oven_is_ready(tmp_path):
    s, clock, heard = _session(tmp_path, HOT)
    _play(s, clock, air(preheat, 40), 0, 40)
    assert [lv for lv, _ in heard] == ["warn"] and heard[0][1].startswith("Oven ready")
    assert s.prediction.notes[-1].startswith("Oven ready")


def test_a_new_set_point_is_announced_again(tmp_path):
    s, clock, heard = _session(tmp_path, HOT)
    _play(s, clock, air(preheat, 30), 0, 30)
    s.set_setpoint(250, at(30))
    _play(s, clock, air(250, 50, start=31), 31, 50)
    assert len(heard) == 2 and "250 F" in heard[1][1]


def test_nothing_is_announced_for_a_cold_start_or_after_the_roast_is_in(tmp_path):
    s, clock, heard = _session(tmp_path / "a", COLD)
    _play(s, clock, air(68, 20), 0, 20)
    assert heard == []
    s, clock, heard = _session(tmp_path / "b", HOT)
    s.phase_change(Phase.LOW_ROAST, at(0))
    _play(s, clock, air(200, 20), 0, 20)
    assert heard == [] and not any("Oven ready" in n for n in s.prediction.notes)
