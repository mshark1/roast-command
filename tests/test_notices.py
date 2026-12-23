"""Kept alerts (#203): roastcmd/notices.py, the two endpoints, the debrief's `alerts`, and the write in the server loop."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from roastcmd import debrief, notices
from roastcmd.models import Roast
from roastcmd.profiles import plan_for
from roastcmd.server.app import Hub, create_app
from roastcmd.store import CookStore

T = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)


def note(i=1, level="warn", text="Pull in 15 minutes", cook="", name="Prime rib", t=T):
    return {"type": "notice", "id": f"{cook or 'h'}/n{i}", "level": level, "text": text, "t": t, "cook_id": cook or None,
            "cook_name": name if cook else None}


@pytest.fixture
def store(tmp_path):
    return CookStore(tmp_path / "cooks")


@pytest.fixture
def cid(store):
    return store.create(Roast(9, 9, 19, ribs=4), plan_for(), T, "t")


def test_a_cooks_notice_is_kept_in_its_own_folder_and_read_back(store, cid):
    assert notices.record(store, note(1, cook=cid)) and notices.record(store, note(2, "alarm", "PULL NOW", cook=cid))
    got = notices.read_cook(store.path(cid))
    assert [(n["level"], n["text"]) for n in got] == [("warn", "Pull in 15 minutes"), ("alarm", "PULL NOW")]
    assert got[0]["t"] == T.isoformat() and got[0]["cook_id"] == cid and got[0]["cook_name"] == "Prime rib"


def test_a_notice_with_no_cook_goes_to_the_app_file(store, cid):
    assert notices.record(store, note(1, "alarm", "radio stopped"))
    assert (store.root / notices.APP_FILE).exists() and notices.read_cook(store.path(cid)) == []
    assert [n["text"] for n in notices.read_all(store)["app"]] == ["radio stopped"]


def test_a_cook_with_no_folder_keeps_its_notice_in_the_app_file_still_named_for_the_cook(store):
    notices.record(store, note(1, cook="gone"))
    r = notices.read_all(store)
    assert r["app"] == [] and [n["cook_id"] for n in r["cooks"]] == ["gone"]


@pytest.mark.parametrize("bad", [{"level": "debug"}, {"text": ""}, {"text": "   "}])
def test_a_notice_that_is_not_one_is_not_kept(store, bad):
    assert notices.record(store, {**note(1), **bad}) is False
    assert not (store.root / notices.APP_FILE).exists()


def test_long_text_is_cut(store, cid):
    notices.record(store, note(1, text="x" * 5000, cook=cid))
    assert len(notices.read_cook(store.path(cid))[0]["text"]) == notices.MAX_TEXT


def test_a_damaged_line_is_skipped_and_the_rest_is_read(store, cid):
    notices.record(store, note(1, cook=cid))
    with open(store.path(cid) / notices.NOTICES_FILE, "a", encoding="utf-8") as fh:
        fh.write("{not json\n[1, 2]\n" + json.dumps({"level": "nope", "text": "x"}) + "\n")
    notices.record(store, note(2, text="after", cook=cid))
    assert [n["text"] for n in notices.read_cook(store.path(cid))] == ["Pull in 15 minutes", "after"]


def test_a_file_past_the_cap_stops_growing(store, cid, monkeypatch):
    monkeypatch.setattr(notices, "MAX_BYTES", 300)
    results = [notices.record(store, note(i, cook=cid)) for i in range(10)]
    assert results[0] is True and results[-1] is False
    assert (store.path(cid) / notices.NOTICES_FILE).stat().st_size < 300 + 400


def test_a_write_that_fails_never_raises(store, cid, monkeypatch):
    def boom(*a, **k):
        raise PermissionError("read-only disk")
    monkeypatch.setattr("builtins.open", boom)
    assert notices.record(store, note(1, cook=cid)) is False


def test_read_all_is_newest_first_across_cooks(store, cid):
    other = store.create(Roast(9, 9, 19, ribs=4), plan_for(), T, "u")
    notices.record(store, note(1, text="old", cook=cid, t=T))
    notices.record(store, note(2, text="new", cook=other, t=T.replace(hour=18)))
    assert [n["text"] for n in notices.read_all(store)["cooks"]] == ["new", "old"]
    assert notices.read_all(store, limit=1)["truncated"] is True


def test_a_cook_from_before_this_has_no_alerts(store, cid):
    assert debrief.debrief(store, cid)["alerts"] == []


def test_the_debrief_lists_the_cooks_alerts(store, cid):
    notices.record(store, note(1, cook=cid))
    assert [a["text"] for a in debrief.debrief(store, cid)["alerts"]] == ["Pull in 15 minutes"]


@pytest.fixture
def api(tmp_path):
    (tmp_path / "web").mkdir()
    hub = Hub(CookStore(tmp_path / "cooks"), mode="live", key="k")
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        yield c, hub


def test_endpoints(api):
    c, hub = api
    cid = hub.store.create(Roast(9, 9, 19, ribs=4), plan_for(), T, "t")
    notices.record(hub.store, note(1, cook=cid))
    notices.record(hub.store, note(2, "alarm", "radio stopped"))
    r = c.get("/api/notices").json()
    assert [n["text"] for n in r["cooks"]] == ["Pull in 15 minutes"] and [n["text"] for n in r["app"]] == ["radio stopped"]
    assert c.get(f"/api/cooks/{cid}/notices").json()["notices"][0]["level"] == "warn"
    assert c.get("/api/cooks/nope/notices").status_code == 404
    assert c.get("/api/cooks/..%2f..%2fetc/notices").status_code == 404
    assert c.get("/api/notices?limit=0").status_code == 422


def test_the_server_keeps_each_notice_when_it_sends_it(api):
    c, hub = api
    cid = hub.store.create(Roast(9, 9, 19, ribs=4), plan_for(), T, "t")
    with hub._mx:
        hub._notices.append(note(1, "alarm", "PULL NOW", cook=cid))
        hub._notices.append(note(2, "warn", "radio quiet"))
    hub._tick()
    assert [n["text"] for n in notices.read_cook(hub.store.path(cid))] == ["PULL NOW"]
    assert [n["text"] for n in notices.read_all(hub.store)["app"]] == ["radio quiet"]
