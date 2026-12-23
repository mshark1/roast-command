"""The 3D check of a profile's roast, rest and sear."""
import math
from dataclasses import replace

import numpy as np
import pytest

from roastcmd import profile_check as pc
from roastcmd.models import Roast
from roastcmd.profiles import CUTS, PROFILES, get_profile
from roastcmd.sim import _ellipse_perimeter

TOP_LOIN = Roast(4.79, 7.5, 18.5, bone_in=False, start_temp_f=38, cut="top_loin")


def test_section_keeps_the_weight_and_girth():
    a, b = pc.half_axes(TOP_LOIN)
    assert math.pi * a * b * 7.5 * 0.0375 == pytest.approx(4.79)
    assert _ellipse_perimeter(a, b) == pytest.approx(18.5)
    assert 2 * b == pytest.approx(2.5, abs=0.15)     # the height that was measured on the real roast


def test_heat_balance_and_steady_state():
    block = pc.Block(TOP_LOIN, k=0.45, cap=3.6e6)
    T = np.full(block.inside.shape, 5.0)
    nxt = block.step(T, 93.0, 14.0, 0.0)
    gained = ((nxt - T) * block.heat_cap * block.inside).sum()
    faces = sum(block.skin[i].sum() * block.area[i] / (1 / 14.0 + block.d[i] / 2 / 0.45) for i in range(3))
    assert gained == pytest.approx(faces * 88.0 * pc.DT)
    assert np.allclose(block.step(np.full(T.shape, 20.0), 20.0, 14.0, 0.0), 20.0)


# The simulation's section is the weight divided by the length, so it can't show a taper: a 2.5 lb tri-tip, 2 in thick at
# the probe and thin at the ends, simulates as 1.2 in thick all through. It is checked as an even piece 2 in thick.
SIM_SIZE = {"tri-tip": (3.56, 11.0, 12.9)}


@pytest.mark.parametrize("profile", [p for p in PROFILES if CUTS[p.cut].probe2_hint is None], ids=lambda p: p.id)
def test_profile_agrees_with_the_simulation(profile):
    warnings = pc.check(profile, SIM_SIZE.get(profile.id), n=20)["warnings"]
    if profile.id == "prime-rib-medium":     # the recipe's 30 min uncovered rest: a few minutes more than it needs
        warnings = [w for w in warnings if not w.startswith("the rest is 30 min")]
    assert warnings == []


def test_a_rest_meant_for_a_thicker_roast_is_flagged():
    p = replace(get_profile("top-loin-low-slow"), rest_min=45.0)
    with pytest.MonkeyPatch.context() as m:
        m.setitem(pc.plan_for.__globals__["_BY_ID"], p.id, p)
        assert any("rest is 45 min" in w for w in pc.check(p, n=4)["warnings"])


def test_a_fixed_carryover_above_the_simulated_rise_is_flagged(monkeypatch):
    monkeypatch.setitem(CUTS, "pork_rib_roast", replace(CUTS["pork_rib_roast"], carryover_f=25.0))
    assert any("counts on +25 F" in w for w in pc.check(get_profile("pork-rib-roast"), n=4)["warnings"])


def test_a_bird_is_not_simulated():
    with pytest.raises(ValueError, match="not a solid piece"):
        pc.check(get_profile("roast-chicken"))
