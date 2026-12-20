"""Shoulder model: conservation, the physics it must show, and accuracy on published cooks."""
from dataclasses import replace

import numpy as np
import pytest

from roastcmd import shoulder_check
from roastcmd.shoulder import (C_RAW, P_ATM, PORK, SMOKERS, boiling_f, dew_point_f, forecast, held_water,
                               humidity_ratio, pressure_pa, simulate, wet_surface_f)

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
    dry = simulate(8, 235, KAMADO, meat=replace(PORK, perm=1e-20, diff=1e-14, weep=0))   # water cannot reach the surface
    assert dry.hours_to(180) - dry.hours_to(145) < 0.7 * (cook.hours_to(180) - cook.hours_to(145))
    assert cook.reached and 0.25 < cook.water_loss < 0.45


@pytest.mark.parametrize("pit", (225, 235, 250))
def test_center_stalls_and_recovers(pit):
    r = simulate(8, pit, KAMADO)
    where, slowest = r.stall(1.05)
    assert 150 <= where <= 170 and slowest < 0.4 * r.rate_at(135)


def test_freed_juice_is_what_ends_the_stall(cook):
    assert cook.stall(1.05)
    assert simulate(8, 235, KAMADO, meat=replace(PORK, weep=0)).stall(1.05) is None


def test_hotter_pit_stalls_higher_and_less():
    a, b = (simulate(8, pit, KAMADO).stall(1.05) for pit in (225, 250))
    assert b[0] > a[0] and b[1] > a[1]


@pytest.mark.xfail(strict=True, reason="known gap: the logged 275 F butt crawled at 2 F/h; the model only eases off")
def test_hot_pit_stall_is_deep_enough():
    c = next(c for c in shoulder_check.TRACES if c.id == "thermo-bare")
    model, measured = shoulder_check.rates(c)[1]
    assert model < measured + 2


def test_bark_forms_outside_in(cook):
    assert 0.05 < cook.bark_in[-1] < 0.5 and cook.bark_in[0] == 0
    assert cook.hours_to(203) > 5 and np.interp(1, cook.t_h, cook.bark_in) < 0.05


def test_foil_skips_the_stall_and_keeps_water(cook):
    foil = simulate(8, 235, KAMADO, wrap=(6, "foil"))
    assert foil.hours_to(203) < cook.hours_to(203) - 4 and foil.water_loss < cook.water_loss - 0.1


def test_probe_depth(cook):
    assert cook.at_depth(0) == pytest.approx(cook.core_f) and cook.at_depth(1) == pytest.approx(cook.surface_f)
    assert (cook.at_depth(0.6)[5:] >= cook.core_f[5:]).all()


def test_surface_never_passes_the_pit_and_losses_only_grow(cook):
    assert cook.surface_f.max() < 235 and cook.nodes_f.max() < 235
    assert np.diff(cook.evaporated).min() >= 0 and np.diff(cook.dripped).min() >= 0


def test_water_balance(cook):
    assert cook.water_left + cook.water_loss == pytest.approx(PORK.lean * C_RAW, abs=1e-6)


@pytest.mark.parametrize("pit", (225, 350))
@pytest.mark.parametrize("wrap", (None, (4, "foil")))
def test_heat_balance(pit, wrap):
    """The ledger is kept separately from the solve."""
    r = simulate(8, pit, SMOKERS["bullet"], wrap=wrap)
    assert abs(r.heat_error) < 1e-8 and r.water_left + r.water_loss == pytest.approx(PORK.lean * C_RAW, abs=1e-8)


def test_pit_too_hot_is_refused():
    for pit in (500, [(0, 225), (3, 500)]):
        with pytest.raises(ValueError):
            simulate(8, pit, KAMADO)


def test_result_does_not_depend_on_the_grid(cook):
    assert simulate(8, 235, KAMADO, n=48).hours_to(195) == pytest.approx(cook.hours_to(195), abs=0.25)
    assert simulate(8, 235, KAMADO, dt=60).hours_to(195) == pytest.approx(cook.hours_to(195), abs=0.25)


def test_smooth_in_parameters():
    a, b, c = (simulate(8, 235, KAMADO, meat=replace(PORK, perm=PORK.perm * f)).hours_to(195) for f in (1, 1.01, 1.02))
    assert abs((c - b) - (b - a)) < 0.02


def test_hotter_breezier_smaller_is_faster(cook):
    base = cook.hours_to(195)
    assert simulate(8, 275, KAMADO).hours_to(195) < base - 4
    assert simulate(8, 235, SMOKERS["offset"]).hours_to(195) < base - 1
    assert simulate(4, 235, KAMADO).hours_to(195) < base - 1


@pytest.mark.parametrize("smoker", SMOKERS.values(), ids=lambda s: s.id)
def test_every_smoker_finishes(smoker):
    assert simulate(8, 250, smoker).reached


@pytest.mark.parametrize("args, kw", [
    ((0, 225), {}),
    ((8, -50), {}),
    ((8, [(0, 225), (3, -10)]), {}),
    ((8, [(3, 250), (0, 225)]), {}),
    ((8, []), {}),
    ((8, 225), {"wrap": (6, "Foil")}),
], ids=["no weight", "negative pit", "negative in schedule", "hours out of order", "empty schedule", "unknown wrap"])
def test_bad_input(args, kw):
    with pytest.raises(ValueError):
        simulate(*args, KAMADO, **kw)


def test_pit_schedule_may_step():
    """A repeated hour is a step change, which is allowed."""
    assert simulate(8, [(0, 250), (6, 250), (6, 150)], KAMADO, max_h=8).t_h[-1] == pytest.approx(8)


@pytest.mark.parametrize("start_f", [120, 125, 130, 150, 190, 200])
def test_stall_when_the_meat_starts_warm(start_f):
    """It used to divide by zero once the center started at about 125 F or hotter."""
    r = simulate(8, 235, KAMADO, start_f=start_f)
    found = r.stall(1.05)
    assert found is None or start_f < found[0] < 203
    if r.core_f.min() > start_f - 5:              # never as cold as start_f - 5: no rate there
        assert r.rate_at(start_f) is None


def test_rate_counts_from_the_last_climb_past_the_low_end():
    """A warm center first dips as the surface cools; the rate is taken over its final climb."""
    r = simulate(8, 235, KAMADO, start_f=150)
    assert r.core_f.min() < 150
    assert 0 < r.rate_at(155) < 10


def test_forecast_past_the_target_stays_inside_its_window(cook):
    seen = [(h, float(cook.core_at(h))) for h in np.arange(1.0, cook.t_h[-1], 1.0)]
    seen.append((float(cook.t_h[-1]), float(cook.core_f[-1])))
    now = seen[-1][0]
    f = forecast(8, 235, KAMADO, seen, target_f=195)
    assert f.early_h <= f.median_h <= f.late_h
    assert f.median_h >= now and f.early_h >= now


def test_logged_curves():
    for c in shoulder_check.TRACES:
        assert np.abs(shoulder_check.errors(c)).mean() < (3.5 if not c.wrap else 6), c.id


def test_published_cooks():
    e = np.concatenate([shoulder_check.errors(c) for c in shoulder_check.COOKS])
    assert np.abs(e).mean() < 9 and abs(e.mean()) < 5


def test_beats_a_model_without_water():
    """On the curves that show a stall. If this fails, update docs/STALL.md."""
    check = shoulder_check
    bare = [c for c in (*check.TRACES, *check.COOKS) if not getattr(c, "wrap", None)]
    z = check.fit_lag(bare)
    for c in bare[:2]:
        assert np.abs(check.errors(c)).mean() < 0.6 * np.abs(check.lag_errors(c, z)).mean()


def test_forecast_allows_for_a_wrong_pit_reading():
    """Truth has a hotter pit than reported and constants the model does not ship with."""
    truth = simulate(8, 247, KAMADO, meat=replace(PORK, perm=2 * PORK.perm, weep=2 * PORK.weep))
    seen = [(h, float(truth.core_at(h))) for h in range(1, 9)]
    f = forecast(8, 235, KAMADO, seen, target_f=195)
    # an 80% window may miss a given cook; ``shoulder_check --window`` measures how often it does
    assert f.early_h - 0.5 <= truth.hours_to(195) <= f.late_h + 0.5
    sure = forecast(8, 235, KAMADO, target_f=195, pit_sd_f=1.0)
    unsure = forecast(8, 235, KAMADO, target_f=195)
    assert unsure.late_h - unsure.early_h > sure.late_h - sure.early_h
    assert f.late_h - f.early_h < unsure.late_h - unsure.early_h


def test_air_pressure_and_boiling_point_fall_with_elevation():
    assert pressure_pa(0) == P_ATM
    assert pressure_pa(5280) == pytest.approx(83.4e3, rel=0.005)       # Denver, standard atmosphere
    assert boiling_f(0) - boiling_f(5280) == pytest.approx(9.6, abs=0.5)  # 212 F -> 202.4 F
    for bad in (-2000, 12000):
        with pytest.raises(ValueError):
            simulate(8, 235, KAMADO, elevation_ft=bad)


def test_thin_air_holds_more_water_per_dew_point():
    p = pressure_pa(8000)
    assert humidity_ratio(60, p) > 1.2 * humidity_ratio(60)
    assert dew_point_f(humidity_ratio(60, p), p) == pytest.approx(60, abs=1e-6)
    assert wet_surface_f(KAMADO, 225, 60, elevation_ft=8000) < wet_surface_f(KAMADO, 225, 60) - 4


def test_sea_level_is_the_default(cook):
    assert np.array_equal(simulate(8, 235, KAMADO, elevation_ft=0).core_f, cook.core_f)


def test_higher_is_slower_and_drier(cook):
    denver, high = (simulate(8, 235, KAMADO, elevation_ft=a) for a in (5280, 8000))
    assert cook.hours_to(195) + 0.5 < denver.hours_to(195) < high.hours_to(195)
    assert cook.water_loss < denver.water_loss < high.water_loss
    assert denver.stall(1.05)


def test_forecast_warns_past_boiling():
    with pytest.warns(UserWarning, match="boils"):
        forecast(8, 235, KAMADO, target_f=203, elevation_ft=8000, samples=4)
