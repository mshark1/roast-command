"""Shoulder model: conservation, the physics it must show, and accuracy on published cooks."""
from dataclasses import replace

import numpy as np
import pytest

from roastcmd import shoulder_check
from roastcmd.shoulder import (C_RAW, PORK, SMOKERS, dew_point_f, forecast, held_water, humidity_ratio,
                               simulate, wet_surface_f)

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


def test_evaporation_slows_the_climb(cook):
    assert cook.rate_at(155) < 0.35 * cook.rate_at(85)
    dry = simulate(8, 235, KAMADO, meat=replace(PORK, perm=1e-20, diff=1e-14))   # water cannot reach the surface
    assert dry.hours_to(180) - dry.hours_to(145) < 0.7 * (cook.hours_to(180) - cook.hours_to(145))
    assert cook.reached and 0.25 < cook.water_loss < 0.45


@pytest.mark.xfail(strict=True, reason="known gap: shipped constants slow down but never recover; "
                                       "needs a continuous core trace to recalibrate (docs/STALL.md)")
def test_shipped_constants_stall_and_recover(cook):
    where, _ = cook.stall()
    assert 145 <= where <= 175


def test_equations_can_stall_and_recover():
    r = simulate(8, 235, KAMADO, meat=replace(PORK, perm=3 * PORK.perm, dry_exp=1.0))
    where, slowest = r.stall()
    assert 130 < where < 155 and slowest < 3
    assert max(r.rate_at(t) for t in (165, 175, 185)) > 3 * slowest


def test_easing_toward_the_pit_is_not_a_stall(cook):
    assert cook.stall() is None and cook.rate_at(195) < cook.rate_at(165)


def test_surface_never_passes_the_pit_and_losses_only_grow(cook):
    assert cook.surface_f.max() < 235 and cook.nodes_f.max() < 235
    assert np.diff(cook.evaporated).min() >= 0 and np.diff(cook.dripped).min() >= 0


def test_water_balance(cook):
    assert cook.water_left + cook.water_loss == pytest.approx(PORK.lean * C_RAW, abs=1e-6)


def test_heat_balance(cook):
    """The ledger is kept separately from the solve; what is left over is time-step error."""
    assert abs(cook.heat_error) < 0.016
    assert abs(simulate(8, 235, KAMADO, dt=15).heat_error) < 0.3 * abs(cook.heat_error)
    assert abs(simulate(8, 350, KAMADO).heat_error) < 0.05


def test_pit_too_hot_is_refused():
    for pit in (500, [(0, 225), (3, 500)]):
        with pytest.raises(ValueError):
            simulate(8, pit, KAMADO)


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


def test_baseline_is_reported_honestly():
    """The water physics has not earned its keep on these cooks. If this fails because the model got
    better, update docs/STALL.md."""
    cooks = shoulder_check.COOKS
    z = shoulder_check.fit_lag(cooks)
    lag = np.abs(np.concatenate([shoulder_check.lag_errors(c, z) for c in cooks])).mean()
    ours = np.abs(np.concatenate([shoulder_check.errors(c) for c in cooks])).mean()
    assert lag < ours


def test_forecast_allows_for_a_wrong_pit_reading():
    """Truth has a hotter pit than reported and constants the model does not ship with."""
    truth = simulate(8, 247, KAMADO, meat=replace(PORK, perm=2 * PORK.perm, dry_exp=1.6))
    seen = [(h, float(truth.core_at(h))) for h in range(1, 9)]
    f = forecast(8, 235, KAMADO, seen, target_f=195)
    # an 80% window may miss a given cook; ``shoulder_check --window`` measures how often it does
    assert f.early_h - 0.5 <= truth.hours_to(195) <= f.late_h + 0.5
    sure = forecast(8, 235, KAMADO, target_f=195, pit_sd_f=1.0)
    unsure = forecast(8, 235, KAMADO, target_f=195)
    assert unsure.late_h - unsure.early_h > sure.late_h - sure.early_h
    assert f.late_h - f.early_h < unsure.late_h - unsure.early_h
