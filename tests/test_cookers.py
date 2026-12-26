"""Cookers in the shared contract: a cook can use more than one, and the plan keeps them."""
import json
from datetime import datetime, timezone

import pytest

from roastcmd.cookers import CookerExists, CookerStore
from roastcmd.limits import check_cook
from roastcmd.models import CookerKind, CookPlan, Phase, Roast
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


def test_a_new_cook_names_only_saved_cookers_and_phases_spent_in_one():
    check_cook(ROAST, CookPlan())
    check_cook(ROAST, CookPlan(cookers=SMOKER_THEN_OVEN), ["smoker", "kitchen-oven"])
    with pytest.raises(ValueError, match="no saved cooker 'kitchen-oven'"):
        check_cook(ROAST, CookPlan(cookers=SMOKER_THEN_OVEN), ["smoker"])
    with pytest.raises(ValueError, match="rest is not spent in a cooker"):
        check_cook(ROAST, CookPlan(cookers=((Phase.REST, "smoker"),)), ["smoker"])


def test_ovens_are_saved_and_listed_by_name(tmp_path):
    root = tmp_path / "cookers"
    ovens = CookerStore(root)
    assert ovens.list() == [] and not root.exists()   # looking makes no folder
    top, bottom = ovens.add_oven("  Top  oven "), ovens.add_oven("Bottom")
    assert (top.id, top.name, top.kind) == ("top-oven", "Top oven", CookerKind.OVEN)
    assert bottom.id == "bottom-oven"
    assert json.loads((root / "top-oven" / "cooker.json").read_text(encoding="utf-8"))["kind"] == "oven"
    assert CookerStore(root).list() == [bottom, top]


def test_oven_ids_stay_apart_and_are_safe_folder_names(tmp_path):
    ovens = CookerStore(tmp_path)
    assert [ovens.add_oven(n).id for n in ("Top", "Top!", "con", "\u7089", "..")] == [
        "top-oven", "top-oven-2", "con-oven", "oven", "oven-2"]
    assert len(ovens.list()) == 5


@pytest.mark.parametrize("name", [None, 5, "", "   ", "a\x00b", "x" * 41])
def test_a_bad_oven_name_is_refused(tmp_path, name):
    with pytest.raises(ValueError):
        CookerStore(tmp_path / "c").add_oven(name)
    assert not (tmp_path / "c").exists()


def test_the_same_oven_is_not_saved_twice(tmp_path):
    ovens = CookerStore(tmp_path)
    ovens.add_oven("Top oven")
    with pytest.raises(CookerExists, match="top OVEN"):
        ovens.add_oven("top OVEN")


def test_a_damaged_or_outside_record_is_not_a_cooker(tmp_path):
    ovens = CookerStore(tmp_path / "cookers")
    ovens.add_oven("Top")
    for name, text in (("half", '{"name": "Ha'), ("list", "[]"), ("odd", '{"name": "Odd", "kind": "kiln"}')):
        (tmp_path / "cookers" / name).mkdir()
        (tmp_path / "cookers" / name / "cooker.json").write_text(text, encoding="utf-8")
    (tmp_path / "cooker.json").write_text('{"name": "Outside"}', encoding="utf-8")
    assert [c.id for c in ovens.list()] == ["top-oven"]
    assert ovens.get("..") is None and ovens.get("../cookers/top-oven") is None and ovens.get(5) is None
    plan = ((Phase.LOW_ROAST, "top-oven"), (Phase.SEAR, "gone"))
    assert ovens.for_plan(plan) == {"top-oven": {"name": "Top", "kind": "oven"}}
