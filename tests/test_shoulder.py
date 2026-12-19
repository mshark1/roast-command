"""Shoulder model: conservation, the physics it must show, and accuracy on published cooks."""
from dataclasses import replace

import numpy as np
import pytest

from roastcmd import shoulder_check
from roastcmd.shoulder import (C_RAW, CW, FAT_CP, PORK, SMOKERS, SOLID_CP, dew_point_f, f2c, forecast,
                               held_water, humidity_ratio, latent_heat, simulate, surface_flux, wet_surface_f)

KAMADO = SMOKERS["kamado"]


@pytest.fixture(scope="module")
def cook():
    return simulate(8, 235, KAMADO)


def test_held_water_matches_measured_shoulder_losses():
    # 24 h at each temperature: 25, 28, 33, 35 % lost, about 3 points of it fat and gelatin
    for c, loss in ((57, .25), (60, .28), (68, .33), (74, .35)):
        x = held_water(c) / (1 - held_water(c))
        assert PORK.lean * (1 - C_RAW) * (3 - x) == pytest.approx(loss - 0.03, abs=0.015)


def test_wet_surface_is_far_below_the_stall():
    # why "the stall is the wet-bulb temperature" is not enough
    assert wet_surface_f(KAMADO, 225, 60) < 125
    assert wet_surface_f(KAMADO, 225, 60, wet=0.2) > wet_surface_f(KAMADO, 225, 60) + 30
    assert wet_surface_f(KAMADO, 225, 130) > wet_surface_f(KAMADO, 225, 60)


def test_dew_point_round_trip():
    assert dew_point_f(humidity_ratio(97.0)) == pytest.approx(97.0, abs=1e-6)


def test_stall_emerges_then_ends(cook):
    rate = lambda a, b: (b - a) / (cook.hours_to(b) - cook.hours_to(a))
    assert rate(145, 165) < 0.35 * rate(60, 110)
    nodry = simulate(8, 235, KAMADO, meat=replace(PORK, perm=1e-20, diff=1e-14))   # water cannot reach the surface
    assert nodry.hours_to(180) - nodry.hours_to(145) < 0.7 * (cook.hours_to(180) - cook.hours_to(145))
    assert cook.reached and 0.25 < cook.water_loss < 0.45


def test_surface_never_passes_the_pit_and_losses_only_grow(cook):
    assert cook.surface_f.max() < 235 and cook.nodes_f.max() < 235
    assert np.diff(cook.evaporated).min() >= 0 and np.diff(cook.dripped).min() >= 0


def test_water_balance(cook):
    assert cook.water_left + cook.water_loss == pytest.approx(PORK.lean * C_RAW, abs=1e-6)


def test_heat_balance():
    """Heat from the pit = heat stored in the meat + heat leaving with the water."""
    n, dt, h = 24, 10.0, 8.0
    r = simulate(8, 235, KAMADO, stop_f=999, max_h=h, n=n, dt=dt)
    edge = 1 - (1 - np.linspace(0, 1, n + 1)) ** 2
    share = np.diff(edge ** 3)                                # mass share of each shell
    T = f2c(r.nodes_f)
    dry_cap = (1 - PORK.lean) * FAT_CP + PORK.lean * (1 - C_RAW) * SOLID_CP
    water0 = PORK.lean * C_RAW
    # bounds on stored heat: all the lost water gone from the start / none of it gone
    rise = float((share * (T[-1] - T[0])).sum())
    lo, hi = (dry_cap + (water0 - r.water_loss) * CW) * rise, (dry_cap + water0 * CW) * rise
    ts = f2c(r.surface_f[1:])
    from roastcmd.shoulder import radius_m
    R = radius_m(8)
    lost = r.evaporated[:-1] + r.dripped[:-1]
    area = 3 / R / PORK.rho * (1 - PORK.shrink * PORK.rho / 1000 * lost) ** (2 / 3)   # m2 per raw kg
    q = np.array([surface_flux(KAMADO, f2c(235), 0.01, float(t), 1.0)[0] for t in ts])
    heat_in = float((q * area).sum() * dt)
    steam = float((np.diff(r.evaporated) * latent_heat(ts)).sum())
    assert 0.95 * lo < heat_in - steam < 1.08 * hi + 0.05 * heat_in


def test_result_does_not_depend_on_the_grid(cook):
    assert simulate(8, 235, KAMADO, n=48).hours_to(195) == pytest.approx(cook.hours_to(195), abs=0.25)
    assert simulate(8, 235, KAMADO, dt=15).hours_to(195) == pytest.approx(cook.hours_to(195), abs=0.4)


def test_smooth_in_parameters():
    a, b, c = (simulate(8, 235, KAMADO, meat=replace(PORK, perm=PORK.perm * f)).hours_to(195) for f in (1, 1.01, 1.02))
    assert abs((c - b) - (b - a)) < 0.02


def test_hotter_breezier_smaller_is_faster(cook):
    base = cook.hours_to(195)
    assert simulate(8, 275, KAMADO).hours_to(195) < base - 4
    assert simulate(8, 235, SMOKERS["pellet"]).hours_to(195) < base - 1
    assert simulate(4, 235, KAMADO).hours_to(195) < base - 1


@pytest.mark.parametrize("smoker", SMOKERS.values(), ids=lambda s: s.id)
def test_every_smoker_finishes(smoker):
    assert simulate(8, 250, smoker).reached


def test_bad_input():
    with pytest.raises(ValueError):
        simulate(0, 225, KAMADO)


def test_published_cooks():
    e = np.concatenate([shoulder_check.errors(c) for c in shoulder_check.COOKS])
    assert np.abs(e).mean() < 9 and abs(e.mean()) < 5


def test_forecast_learns_from_readings():
    truth = simulate(8, 235, replace(KAMADO, h_conv=6.0), meat=replace(PORK, shape=0.85, perm=3e-16))
    real = truth.hours_to(203)
    before = forecast(8, 235, KAMADO, samples=20)
    after = forecast(8, 235, KAMADO, [(h, float(truth.core_at(h))) for h in range(1, 10)], samples=20)
    assert after.early_h - 0.5 <= real <= after.late_h + 0.5
    assert after.late_h - after.early_h < before.late_h - before.early_h
