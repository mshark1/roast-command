"""Practice cooks for the setup page (roastcmd/presim.py)."""
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from roastcmd import planner, presim, profiles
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
    for bad in ({"n": "0"}, {"n": "9999"}, {"serve_temp_f": "130"}):
        with pytest.raises(ValueError):
            practice_cooks({**FORM, **bad}, now)
