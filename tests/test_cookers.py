"""Cookers in the shared contract: a cook can use more than one, and the plan keeps them."""
import json
from datetime import datetime, timezone

import pytest

from roastcmd.limits import check_cook
from roastcmd.models import CookPlan, Phase, Roast
from roastcmd.store import CookStore, plan_from_dict, plan_to_dict

T0 = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)
ROAST = Roast(weight_lb=9, length_in=9, girth_in=19, ribs=4, start_temp_f=38)
SMOKER_THEN_OVEN = ((Phase.LOW_ROAST, "smoker"), (Phase.SEAR, "kitchen-oven"))


def test_a_cook_with_two_cookers_survives_save_and_load(tmp_path):
    store = CookStore(tmp_path)
    plan = CookPlan(cookers=SMOKER_THEN_OVEN)
    cid = store.create(ROAST, plan, T0)
    saved = json.loads((store.path(cid) / "plan.json").read_text(encoding="utf-8"))
    assert saved["cookers"] == {"low_roast": "smoker", "sear": "kitchen-oven"}
    loaded = store.load(cid)[1]
    assert loaded == plan
    store.save_plan(cid, loaded)  # a dinner or pull-temp change rewrites the file
    assert store.load(cid)[1] == plan


def test_a_cook_without_cookers_is_saved_and_loaded_as_before():
    d = plan_to_dict(CookPlan())
    assert "cookers" not in d
    assert plan_from_dict(d) == CookPlan()


def test_a_new_cook_cannot_name_cookers_yet():
    check_cook(ROAST, CookPlan())
    with pytest.raises(ValueError, match="cookers"):
        check_cook(ROAST, CookPlan(cookers=SMOKER_THEN_OVEN))
