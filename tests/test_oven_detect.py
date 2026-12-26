"""Telling ovens apart from overshoot and cycle time (#135 spike)."""
import numpy as np

from roastcmd.cooker_profile import Climb, Command, Hold, Measures, Run, measure
from roastcmd.oven_detect import detect


def seen(*climbs, hold=None, cut=False):
    return Measures(climbs=[Climb(0, 70, sp, 30, 5, sp + over, over, 5, cut) for sp, over in climbs],
                    holds=[Hold(0, hold[0], 0, hold[1], 5, 5)] if hold else [])


OVENS = {"bottom": [seen((335, 106), (350, 84), hold=(350, 3.4))], "top": [seen((350, 18), (375, 12), hold=(350, 2.3))]}


def test_overshoot_names_the_oven():
    assert detect(seen((350, 90)), OVENS).oven == "bottom"
    assert detect(seen((350, 10)), OVENS).oven == "top"


def test_says_unknown_when_nothing_fits_or_nothing_was_seen():
    assert detect(seen((350, 250)), OVENS).oven is None
    assert detect(seen((350, 55)), OVENS).oven is None
    assert detect(seen(), OVENS).oven is None
    assert detect(seen((200, 10)), OVENS).oven is None        # no oven has been seen near 200 F


def test_a_climb_cut_short_by_a_door_does_not_name_the_other_oven():
    assert detect(seen((350, 28), cut=True), OVENS).oven != "top"


def test_cooling_quietly_after_a_lowered_set_point_is_recorded():
    m = np.arange(0, 12, 0.2)
    run = Run("x", None, m, 70 + 300 * np.exp(-m / 40), [Command(0.0, "setpoint", 325.0)])
    assert [(c.setpoint_f, c.overshoot_f) for c in measure(run).climbs] == [(325, 0)]
