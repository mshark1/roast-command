"""Practice cooks for the setup page (roastcmd/presim.py)."""
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from roastcmd import planner, presim, presim_stories, profiles
from roastcmd.models import Roast
from roastcmd.server.app import practice_cooks

DINNER = datetime(2026, 12, 25, 18, 0, tzinfo=timezone.utc)
ROAST = Roast(9.6, 9.5, 23.0, ribs=4, start_temp_f=38.0)
FORM = {"weight_lb": "9.6", "length_in": "9.5", "girth_in": "23", "start_temp_f": "38"}


def _plan(**kw):
    return profiles.plan_for("prime-rib-cold-start", **kw)


def test_the_same_seed_is_the_same_cook():
    plan = _plan(dinner_time=DINNER)
    a, b = (presim.practice_cook(ROAST, plan, DINNER - timedelta(hours=5), 4) for _ in range(2))
    assert a == b
    assert plan == _plan(dinner_time=DINNER)


def test_a_cook_that_starts_late_raises_the_oven_and_gains_time():
    plan = _plan(dinner_time=DINNER)
    start = planner.put_in_time(ROAST, plan)["put_in_at"] + timedelta(minutes=70)
    c = presim.practice_cook(ROAST, plan, start, 1)
    assert c["fixed"]["sets"] == [[0.0, plan.low_oven_f]]
    assert c["steered"]["sets"][-1][1] > plan.low_oven_f
    assert c["steered"]["early_min"] > c["fixed"]["early_min"]


def test_without_a_dinner_time_the_oven_is_left_alone():
    c = presim.practice_cook(ROAST, _plan(), DINNER, 1)
    assert c["steered"] is None and c["fixed"]["early_min"] is None and c["fixed"]["pull_min"] > 60


def test_a_roast_that_never_gets_there_has_no_pull():
    c = presim.practice_cook(ROAST, replace(_plan(), low_oven_f=110.0), DINNER, 1)
    assert c["fixed"]["pull_min"] is None


def test_the_server_gives_the_shared_plan_and_every_cook():
    now = DINNER - timedelta(hours=9)
    head, cooks = practice_cooks({**FORM, "dinner_time": DINNER.isoformat(), "n": "3"}, now)
    cooks = list(cooks)
    assert sorted(c["seed"] for c in cooks) == [0, 1, 2] and not head["starts_now"]
    json.dumps(cooks)
    head, _ = practice_cooks({**FORM, "dinner_time": DINNER.isoformat(), "n": "1"}, DINNER - timedelta(hours=2))
    assert head["starts_now"] and head["t_in"] == DINNER - timedelta(hours=2)
    for bad in ({"n": "0"}, {"n": "9999"}, {"serve_temp_f": "130"}, {"stories": "1"}):
        with pytest.raises(ValueError):
            practice_cooks({**FORM, **bad}, now)


def _story(sid, seed=0):
    plan = _plan(dinner_time=DINNER)
    return presim.practice_cook(ROAST, plan, planner.put_in_time(ROAST, plan)["put_in_at"], seed, sid)


def test_every_story_is_cooked_or_says_why_not_and_keeps_its_words():
    files = {f.stem: f.read_text(encoding="utf-8") for f in presim_stories.STORY_DIR.glob("*.md")}
    got = {s["id"]: s for s in presim_stories.stories()}
    assert set(got) == set(files)
    for sid, s in got.items():
        assert bool(s["yours"]) != bool(s["not_cooked"])
        for p in s["story"] + s["good_outcome"] + s["behind"]:
            assert p in files[sid]


def test_a_slipped_probe_ruins_the_roast_only_without_the_app():
    c = _story("168-suspicious-reading")
    assert c["fixed"]["pull_f"] < 100
    assert [k for _, k, _ in c["steered"]["did"] if k in ("slip", "check")] == ["slip", "check"]
    assert abs(c["steered"]["pull_f"] - 118) < 2


def test_a_power_cut_cools_the_oven_and_costs_time():
    plan = _plan(dinner_time=DINNER)
    d = presim._draw(ROAST, plan, 0)
    cut, plain = (presim._Oven(ROAST, plan, d, DINNER, t, 200) for t in (presim.TWISTS["176-lights-out"], presim.PLAIN))
    assert cut.out == [84, 129, 154]
    assert cut.air[150] < 160 < 220 < plain.air[150] and cut.air[190] > 220
    cut.set(140.0, 300.0)       # somebody turns the dial once the power is back
    assert cut.out[2] == 140 and cut.air[185] > 270
    assert _story("176-lights-out")["fixed"]["pull_min"] > presim.practice_cook(
        ROAST, plan, planner.put_in_time(ROAST, plan)["put_in_at"], 0)["fixed"]["pull_min"]


def test_a_dinner_that_moves_is_judged_against_its_last_time():
    c = _story("163-the-late-guests")
    assert datetime.fromisoformat(c["dinner"]) == DINNER + timedelta(minutes=45)
    assert ["dinner", 45] in [e[1:] for e in c["steered"]["did"]]


def test_a_dead_probe_leads_to_a_check_before_the_roast_comes_out():
    c = _story("177-the-handoff", 2)
    assert c["steered"]["did"][-1][1] == "check" and abs(c["steered"]["pull_f"] - 118) < 5
