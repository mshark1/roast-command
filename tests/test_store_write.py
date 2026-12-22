"""plan.json and roast.json are replaced whole, so a crash mid-save cannot leave a cook that will not load."""
from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from roastcmd import store as store_mod
from roastcmd.models import Roast
from roastcmd.store import CookStore
from tests.test_archive import plan_for

T0 = datetime(2030, 1, 1, 12, 0).astimezone()


def _cook(tmp_path):
    st = CookStore(tmp_path / "c")
    cid = st.create(Roast(9, 9, 22, ribs=4, start_temp_f=38), plan_for(dinner_time=T0 + timedelta(hours=3)), T0, "x")
    return st, cid


def test_a_save_that_fails_leaves_the_old_plan_and_no_stray_file(tmp_path, monkeypatch):
    st, cid = _cook(tmp_path)
    old = st.load(cid)[1]
    path = st.path(cid) / "plan.json"
    before = path.read_bytes()
    monkeypatch.setattr(store_mod.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("disk went away")))
    with pytest.raises(OSError):
        st.save_plan(cid, replace(old, pull_temp_f=old.pull_temp_f + 3))
    assert path.read_bytes() == before                    # the old plan is whole, not cut short
    assert sorted(p.name for p in st.path(cid).glob("plan.json*")) == ["plan.json"]
    assert st.load(cid)[1].pull_temp_f == old.pull_temp_f


def test_saved_plan_and_roast_load_back(tmp_path):
    st, cid = _cook(tmp_path)
    plan = replace(st.load(cid)[1], pull_temp_f=121.5)
    st.save_plan(cid, plan)
    st.save_roast(cid, Roast(8, 9, 20, ribs=3, start_temp_f=40))
    roast, loaded = st.load(cid)[:2]
    assert loaded.pull_temp_f == 121.5 and roast.weight_lb == 8
    assert os.listdir(st.path(cid)).count("plan.json.tmp") == 0


def test_a_save_survives_a_reader_holding_the_file_for_a_moment(tmp_path, monkeypatch):
    """Windows refuses to replace a file that is open; the save tries again instead of failing (#184 review)."""
    st, cid = _cook(tmp_path)
    real, refused = os.replace, []

    def replace(src, dst):
        if len(refused) < 3:
            refused.append(1)
            raise PermissionError(13, "in use")
        real(src, dst)
    monkeypatch.setattr(store_mod.os, "replace", replace)
    st.save_plan(cid, replace_plan(st.load(cid)[1], 130.0))
    assert len(refused) == 3 and st.load(cid)[1].pull_temp_f == 130.0


def test_a_reader_that_never_lets_go_still_raises(tmp_path, monkeypatch):
    st, cid = _cook(tmp_path)
    monkeypatch.setattr(store_mod.os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError(13, "in use")))
    monkeypatch.setattr(store_mod.time, "sleep", lambda s: None)
    before = (st.path(cid) / "plan.json").read_bytes()
    with pytest.raises(PermissionError):
        st.save_plan(cid, replace_plan(st.load(cid)[1], 130.0))
    assert (st.path(cid) / "plan.json").read_bytes() == before
    assert sorted(p.name for p in st.path(cid).glob("plan.json*")) == ["plan.json"]


def replace_plan(plan, pull):
    return replace(plan, pull_temp_f=pull)


def test_export_reads_a_plan_that_is_being_swapped_in(tmp_path, monkeypatch):
    from pathlib import Path

    from roastcmd import archive
    st, cid = _cook(tmp_path)
    path = st.path(cid) / "plan.json"
    real, seen = Path.read_bytes, []

    def read_bytes(self):
        if self == path and len(seen) < 2:
            seen.append(1)
            raise PermissionError(13, "being replaced")
        return real(self)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert archive._read_object(path) == real(path) and len(seen) == 2
