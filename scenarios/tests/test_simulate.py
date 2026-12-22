"""Run with: py -3.14 -m pytest tests

Story 176 at 16:50 is marked as an expected failure. It is a finding about the story, not a bug: see `plausibility`
in its script. The mark is strict, so the test complains if the anchor is ever met.
"""
import math
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.optimize import brentq
from scipy.special import j0, j1

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import simulate as sim  # noqa: E402

SCRIPTS = sim.load_scripts()
COOKS = [(name, version) for name, s in SCRIPTS.items() for version in s["versions"]]
KNOWN_MISS = {("176-lights-out", "16:50")}
ANCHORS = [pytest.param(n, v, i, marks=[pytest.mark.xfail(strict=True, reason="the story's 93 F does not fit")]
                        if (n, a["at"]) in KNOWN_MISS else [])
           for n, v in COOKS for i, a in enumerate(SCRIPTS[n]["anchors"])]
_cache = {}


def cook(name, version):
    if (name, version) not in _cache:
        rows, events, ledger = sim.simulate(SCRIPTS[name], version)
        _cache[name, version] = rows, events, ledger, sim.evaluate(SCRIPTS[name], version, rows, events, ledger["fields"])
    return _cache[name, version]


# ---------------------------------------------------------------- the solver

R, L, K, RHO, CP, H = 0.05, 0.16, 0.45, 1050.0, 3300.0, 20.0


def exact_center(seconds):
    """Center of a finite cylinder in a steady air stream, 0 at the air temperature and 1 at the start.

    The product of the textbook series for a long cylinder and for a slab.
    """
    alpha, half = K / (RHO * CP), L / 2
    bi, total_r = H * R / K, 0.0
    zeros = [0.0] + [brentq(j1, (n + 0.25) * math.pi - 0.5, (n + 0.25) * math.pi + 0.5) for n in range(1, 12)]
    for a, b in zip(zeros, zeros[1:]):
        x = brentq(lambda y: y * j1(y) - bi * j0(y), a + 1e-9, b - 1e-9)
        total_r += 2 * j1(x) / (x * (j0(x) ** 2 + j1(x) ** 2)) * math.exp(-x * x * alpha * seconds / R ** 2)
    bi, total_z = H * half / K, 0.0
    for n in range(12):
        x = brentq(lambda y: y * math.sin(y) - bi * math.cos(y), n * math.pi + 1e-9, n * math.pi + math.pi / 2)
        total_z += 4 * math.sin(x) / (2 * x + math.sin(2 * x)) * math.exp(-x * x * alpha * seconds / half ** 2)
    return total_r * total_z


def solved_center(seconds, cell, dt):
    food = sim.Food(R, L, 5.0, K, RHO, CP, emissivity=0.0, cell=cell)
    assert dt <= food.max_step
    for _ in range(round(seconds / dt)):
        food.step(dt, 150.0, 150.0, H)
    # The cell nearest the center is half a cell off it, and the profile there is flat to second order.
    return food.t[0, 0]


@pytest.mark.parametrize("minutes", [30, 60, 120])
def test_matches_exact_solution(minutes):
    exact = 150 - 145 * exact_center(minutes * 60)
    assert solved_center(minutes * 60, 0.0025, 5.0) == pytest.approx(exact, abs=0.25)


def test_error_shrinks_with_the_grid():
    exact = 150 - 145 * exact_center(3600)
    coarse, fine = (abs(solved_center(3600, c, dt) - exact) for c, dt in ((0.01, 10.0), (0.005, 2.5)))
    assert fine < coarse / 2.5


def test_hollow_food_with_no_heating_inside_or_out_keeps_its_heat():
    food = sim.Food(0.07, 0.16, 5.0, K, RHO, CP, r_in=0.03, emissivity=0.0)
    food.t[:3] = 60.0
    before = food.stored_joules()
    for _ in range(500):
        food.step(5.0, 20.0, 20.0, 0.0)
    assert food.stored_joules() == pytest.approx(before, rel=1e-9)
    assert np.ptp(food.t) < 55


def test_evaporation_cools_a_wet_surface():
    dry, wet = (sim.Food(R, L, 60.0, K, RHO, CP, emissivity=0.0, wetness=w) for w in (0.0, 0.5))
    for _ in range(300):
        dry.step(5.0, 60.0, 60.0, 8.0)
        wet.step(5.0, 60.0, 60.0, 8.0)
    assert dry.surface_c() == pytest.approx(60.0)
    assert wet.surface_c() < 55


@pytest.mark.parametrize("name,version", COOKS)
def test_energy_adds_up(name, version):
    led = cook(name, version)[2]
    for i, before in led["food_start"].items():
        gained = led["food_end"][i] - before
        assert gained == pytest.approx(led["to_food"][i] - led["steam"][i], abs=2.0)
    spent = led["oven_end"] - led["oven_start"] + led["oven_lost"] + led["from_oven"]
    assert led["oven_in"] == pytest.approx(spent, abs=2.0)


@pytest.mark.parametrize("name,version", COOKS)
def test_finer_grid_gives_the_same_cook(name, version):
    script = SCRIPTS[name]
    food = script["food"][0]["id"]
    fine = sim.simulate(script, version, cell=0.002, max_dt=1.0)[2]["fields"][food]
    base = cook(name, version)[2]["fields"][food]
    assert sim.slowest_point_peak(base) == pytest.approx(sim.slowest_point_peak(fine), abs=1.0)


# ---------------------------------------------------------------- the cooks

@pytest.mark.parametrize("name,version,index", ANCHORS)
def test_anchor_met(name, version, index):
    a = cook(name, version)[3]["anchors"][index]
    assert a["passed"], f"{a['at']}: story {a['reads_f']} F, simulated {a['simulated_f']} F. {SCRIPTS[name]['plausibility']}"


@pytest.mark.parametrize("name,version", COOKS)
def test_checks_come_out_as_expected(name, version):
    for c in cook(name, version)[3]["checks"]:
        assert c["passed"] == c["expected"], f"{c['quote']}: {c['found']}"


@pytest.mark.parametrize("name,version", COOKS)
def test_cook_acts_only_on_what_the_display_shows(name, version):
    rows, events, _, _ = cook(name, version)
    by_time = {r["time"]: r for r in rows}
    for e in events:
        if "decided_by" in e:
            d = e["decided_by"]
            shown = by_time[e["at"]][f"{d['thermometer']}_reads_f"]
            assert shown != "", f"{e['at']}: nothing on the display"
            assert shown >= d.get("at_least_f", -math.inf) and shown < d.get("below_f", math.inf), e["at"]


@pytest.mark.parametrize("name", SCRIPTS)
def test_script_follows_the_story(name):
    script = SCRIPTS[name]
    story = " ".join((ROOT / "stories" / f"{name}.md").read_text(encoding="utf-8").split())
    keys = "id issue title start dinner wants food cooker thermometers timeline anchors versions checks assumptions plausibility"
    assert set(keys.split()) <= set(script)
    for item in script["anchors"] + script["checks"]:
        assert item["quote"] in story
    for food in script["food"]:
        area = math.pi / 4 * (food["diameter_in"] ** 2 - food.get("cavity_diameter_in", 0) ** 2)
        pounds = area * food["length_in"] * sim.INCH ** 3 * food["density_kg_m3"] / sim.POUND
        assert pounds == pytest.approx(food["weight_lb"], rel=0.03)


# ---------------------------------------------------------------- repeatable output

@pytest.mark.parametrize("name,version", COOKS)
def test_output_is_repeatable_and_current(name, version, tmp_path):
    rows, events, ledger = sim.simulate(SCRIPTS[name], version)
    sim.write_cook(tmp_path, rows, events, sim.evaluate(SCRIPTS[name], version, rows, events, ledger["fields"]))
    for file in ("temps.csv", "events.json", "result.json"):
        assert (tmp_path / file).read_bytes() == (ROOT / "cooks" / name / version / file).read_bytes()
    minutes = [r["minute"] for r in rows]
    assert minutes == list(range(len(rows)))


def test_noise_follows_the_seed_and_never_touches_the_food():
    name, version = COOKS[0]
    a, b, c = (sim.simulate(SCRIPTS[name], version, noise_f=2.0, seed=s)[0] for s in (1, 1, 2))
    assert a == b
    assert [r["probe_reads_f"] for r in a] != [r["probe_reads_f"] for r in c]
    assert [r["pork_coldest_f"] for r in a] == [r["pork_coldest_f"] for r in c]
