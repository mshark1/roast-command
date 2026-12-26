"""The physical oven model (#135 spike)."""
import numpy as np
import pytest

from roastcmd.cooker_profile import Command
from roastcmd.oven_model import Oven, simulate

PLAIN = Oven(power=34, element_lag=0.3, air_wall=10, wall_air=77, loss=39, wall_power=0.6, sensor_lag=0.5, band=1)
BOOSTED = Oven(**(vars(PLAIN) | {"boost": 20, "boost_hot": 80}))


def air(ovens, commands, minutes=60, **kw):
    kw = {"start_air": 70.0, "cold": True} | kw
    return simulate(ovens, commands, 0.0, minutes, **kw)


def test_holds_its_set_point_plus_the_offset():
    t, a = air([PLAIN, Oven(**(vars(PLAIN) | {"offset": 15.0}))], [Command(0, "setpoint", 300.0)], 120)
    hold = a[t > 60].mean(axis=0)
    assert hold[0] == pytest.approx(300, abs=8)          # a little high: it heats faster than it cools
    assert hold[1] - hold[0] == pytest.approx(15, abs=2)


def test_boost_grows_with_the_set_point():
    # Against the same oven without boost, which also coasts past the set point (its element and sensor lag).
    extra = [np.ptp(air([PLAIN, BOOSTED], [Command(0, "setpoint", sp)])[1].max(axis=0)) for sp in (200.0, 350.0)]
    assert extra == pytest.approx([17, 77], abs=6)


def test_a_boosting_oven_heats_even_when_the_set_point_is_lowered():
    """Seen twice in the real bottom oven, 2026-12-19 and 2026-12-20."""
    commands = [Command(0, "load", 375.0), Command(30, "setpoint", 350.0)]
    t, a = air([PLAIN, BOOSTED], commands, start_air=375.0, cold=False)
    after = a[(t > 31) & (t < 40)].max(axis=0)
    assert after[0] < 385 and after[1] > 415


def test_a_door_alone_does_not_boost():
    commands = [Command(0, "setpoint", 300.0), Command(60, "door", 300.0)]
    t, a = air([PLAIN, BOOSTED], commands, 80, dips=[(60.0, 250.0)])
    plain, boosted = a[t > 60].max(axis=0)
    assert boosted == pytest.approx(plain, abs=5)


def test_follows_the_readings_until_told_to_stop():
    m = np.arange(0, 61.0)
    t, a = air([PLAIN], [Command(0, "setpoint", 300.0)], seen=(m, 100 + m), seen_until=30.0)
    assert a[t <= 30][:, 0] == pytest.approx(100 + t[t <= 30])
    assert a[-1, 0] > 200


def test_cools_after_off():
    t, a = air([PLAIN], [Command(0, "load", 350.0), Command(5, "off")], start_air=350.0, cold=False)
    assert np.all(np.diff(a[t > 8, 0]) < 0)
