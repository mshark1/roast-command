"""Run with: py -3.14 -m pytest tests
"""
import copy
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
ANCHORS = [(n, v, i) for n, v in COOKS for i in range(len(SCRIPTS[n]["anchors"]))]
LIGHTS_OUT = "176-lights-out"
_cache = {}


def cook(name, version):
    if (name, version) not in _cache:
        rows, events, ledger = sim.simulate(SCRIPTS[name], version)
        _cache[name, version] = rows, events, ledger, sim.evaluate(
            SCRIPTS[name], version, rows, events, ledger["fields"], ledger["unexplained_effects"])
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
        assert gained == pytest.approx(led["to_food"][i] - led["steam"][i] + led["unexplained"][i], abs=2.0)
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
    keys = "id issue title start dinner wants food cooker thermometers timeline anchors versions checks helper_questions assumptions plausibility"
    assert set(keys.split()) <= set(script)
    for item in script["anchors"] + script["checks"] + script["helper_questions"]:
        assert item["quote"] in story
    for food in script["food"]:
        area = math.pi / 4 * (food["diameter_in"] ** 2 - food.get("cavity_diameter_in", 0) ** 2)
        pounds = area * food["length_in"] * sim.INCH ** 3 * food["density_kg_m3"] / sim.POUND
        assert pounds == pytest.approx(food["weight_lb"], rel=0.03)


# ---------------------------------------------------------------- unexplained effects

def short_cook(reads_f=93, noise_f=0.0):
    """Story 176 cut off at 16:50, with another number on the thermometer."""
    script = copy.deepcopy(SCRIPTS[LIGHTS_OUT])
    script["anchors"][1]["reads_f"] = reads_f
    script["versions"] = {"cut": {"actions": [{"at": "16:50", "what": "", "effect": {"type": "serve", "food": "beef"}}]}}
    return sim.simulate(script, "cut", noise_f=noise_f)


def period(name=LIGHTS_OUT, version="does_nothing"):
    """The food and rows from the start to the end of the unexplained effect."""
    rows, _, led, _ = cook(name, version)
    a, b = (sim.to_minutes(led["unexplained_effects"][0][k]) - sim.to_minutes(rows[0]["time"]) for k in ("from", "until"))
    return led["fields"]["beef"][a:b + 1], rows[a:b + 1]


def test_hidden_shape_starts_and_ends_at_zero_and_averages_one():
    values = [sim.hidden_shape((n + 0.5) / 2000) for n in range(2000)]
    assert sim.hidden_shape(0) == pytest.approx(0) and sim.hidden_shape(1) == pytest.approx(0)
    assert np.mean(values) == pytest.approx(1, abs=1e-4)
    assert max(abs(np.diff(values))) < 1.01 * math.pi / 0.15 / 2000  # the steepest slope of the rise: no jumps


@pytest.mark.parametrize("name,version", COOKS)
def test_a_cook_with_an_unexplained_effect_says_so(name, version):
    _, events, led, result = cook(name, version)
    marked = [e for e in events if any(x["type"] == "unexplained" for x in sim.effects_of(e))]
    effects = result.get("unexplained", [])
    assert len(effects) == len(marked) and all(e["hidden"] for e in marked)
    text = SCRIPTS[name]["plausibility"]
    for effect in effects:
        assert effect["cause"] == "unknown"
        assert f"{abs(effect['heat_added_kj']):.0f} kJ" in text and f"{effect['physics_alone_reads_f']:.0f} F" in text
    for food, joules in led["unexplained"].items():
        # The total over the whole cook is the total up to the readings, so each effect really stops there.
        assert joules / 1000 == pytest.approx(sum(e["heat_added_kj"] for e in effects if e["food"] == food), abs=0.1)


def test_story_176_needs_an_unexplained_loss():
    effect, = cook(LIGHTS_OUT, "does_nothing")[3]["unexplained"]
    assert effect["heat_added_kj"] < 0 and effect["physics_alone_reads_f"] > 102


def test_unexplained_loss_leaves_believable_food():
    fields, rows = period()
    changes = np.diff(fields, axis=0)
    assert abs(changes).max() < 5  # F a minute, at any point
    assert abs(np.diff(changes, axis=0)).max() < 2  # and the rate does not jump
    assert np.min(fields) >= fields[0].min() - 1e-9  # nothing falls below the coldest point at the start
    assert np.min(fields) > SCRIPTS[LIGHTS_OUT]["kitchen"]["room_f"]
    middle = [f[0, 0] for f in fields]
    assert max(middle) < 94 and middle[-1] == pytest.approx(93, abs=0.02)
    for r in rows:  # the coldest that evaporation from a fully wet surface could make it, in kitchen air
        air, surface = sim.f_to_c(r["cooker_true_f"]), sim.f_to_c(r["beef_surface_f"])
        assert 7 * (air - surface) < sim.evaporation_w_m2(surface, 7, 1.0)


def test_cook_carries_on_smoothly_after_the_reading():
    fields = cook(LIGHTS_OUT, "does_nothing")[2]["fields"]["beef"]
    at = sim.to_minutes("16:50") - sim.to_minutes("13:30")
    before, after = fields[at] - fields[at - 1], fields[at + 1] - fields[at]
    assert abs(after - before)[:-3, :-3].max() < 0.3  # the outermost centimeter also feels the door open


def test_physics_only_shows_the_cook_without_the_effect():
    rows, _, led = sim.simulate(SCRIPTS[LIGHTS_OUT], "does_nothing", physics_only=True)
    real, _, _, result = cook(LIGHTS_OUT, "does_nothing")
    assert led["unexplained_effects"] == [] and led["unexplained"]["beef"] == 0
    assert rows[:130] == real[:130]
    assert rows[200]["instant_reads_f"] == pytest.approx(result["unexplained"][0]["physics_alone_reads_f"], abs=1)


def test_an_unexplained_gain_works_too():
    rows, _, led = short_cook(reads_f=126)
    assert rows[-1]["instant_reads_f"] == 126
    assert led["unexplained"]["beef"] > 0
    assert max(f.max() for f in led["fields"]["beef"][130:]) <= led["fields"]["beef"][130].max() + 1e-9


@pytest.mark.parametrize("reads_f,message", [(80, "no believable"), (119, "ordinary physics")])
def test_unexplained_effect_is_refused(reads_f, message):
    with pytest.raises(ValueError, match=message):
        short_cook(reads_f=reads_f)


# ---------------------------------------------------------------- questions for a helper

@pytest.mark.parametrize("name", SCRIPTS)
def test_helper_questions_are_complete(name):
    questions = SCRIPTS[name]["helper_questions"]
    start = sim.to_minutes(SCRIPTS[name]["start"])
    assert 2 <= len(questions) <= 4
    for q in questions:
        assert set(q) == {"quote", "question", "first_knowable", "useful_until", "good", "bad", "true_answer"}
        assert q["question"].endswith("?") and q["good"] and q["bad"] and q["useful_until"]["why"]
        known = q["first_knowable"]
        assert "cook_thermometer" in known and set(known) <= {"cook_thermometer", "left_in_thermometers"}
        times = [sim.to_minutes(k["at"]) for k in known.values()]
        assert all(k["evidence"] for k in known.values())
        assert start <= min(times)
        if len(times) == 2:  # given only where more thermometers help
            assert times[1] < times[0]
        assert min(times) <= sim.to_minutes(q["useful_until"]["at"])


def first_time(rows, fields, f):
    """When the slowest-heating point first reaches f."""
    return next(r["time"] for i, r in enumerate(rows) if sim.slowest_point_peak(fields[:i + 1]) >= f)


def test_true_answers_match_the_simulation():
    rows, _, led, _ = cook("168-suspicious-reading", "responds_well")
    at = {r["time"]: i for i, r in enumerate(rows)}
    questions = SCRIPTS["168-suspicious-reading"]["helper_questions"]
    assert led["fields"]["pork"][at["17:30"]][0, 0] == pytest.approx(125, abs=1)
    held = next(i for i in range(at["17:34"], len(rows)) if all(r["probe_reads_f"] >= 145 for r in rows[i:i + 4])) + 3
    assert rows[held]["time"] == questions[2]["true_answer"]["value"]
    assert sim.slowest_point_peak(cook("168-suspicious-reading", "does_nothing")[2]["fields"]["pork"]) < 145

    rows, _, led, _ = cook("169-ordinary-sunday", "does_nothing")
    answer = SCRIPTS["169-ordinary-sunday"]["helper_questions"][1]["true_answer"]["value"]
    assert first_time(rows, led["fields"]["chicken"], 165) == answer

    rows, events, led, _ = cook(LIGHTS_OUT, "responds_well")
    questions = SCRIPTS[LIGHTS_OUT]["helper_questions"]
    assert questions[1]["true_answer"]["value"].startswith(sim.to_clock(sim.when(events, "serve")))
    out = sim.to_clock(sim.when(events, "take_out"))
    reads = {r["time"]: r["instant_reads_f"] for r in rows}[out]
    assert questions[3]["true_answer"]["value"] == f"{out}, at {reads} F"


# ---------------------------------------------------------------- repeatable output

@pytest.mark.parametrize("name,version", COOKS)
def test_output_is_repeatable_and_current(name, version, tmp_path):
    rows, events, ledger = sim.simulate(SCRIPTS[name], version)
    sim.write_cook(tmp_path, rows, events, sim.evaluate(
        SCRIPTS[name], version, rows, events, ledger["fields"], ledger["unexplained_effects"]))
    for file in ("temps.csv", "events.json", "result.json"):
        assert (tmp_path / file).read_bytes() == (ROOT / "cooks" / name / version / file).read_bytes()
    minutes = [r["minute"] for r in rows]
    assert minutes == list(range(len(rows)))


def test_noise_follows_the_seed_and_never_touches_the_food():
    name, version = "168-suspicious-reading", "does_nothing"
    a, b, c = (sim.simulate(SCRIPTS[name], version, noise_f=2.0, seed=s)[0] for s in (1, 1, 2))
    assert a == b
    assert [r["probe_reads_f"] for r in a] != [r["probe_reads_f"] for r in c]
    assert [r["pork_coldest_f"] for r in a] == [r["pork_coldest_f"] for r in c]
