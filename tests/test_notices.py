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


def test_repeats_of_one_pull_alarm_keep_its_id_and_other_alerts_have_none(store, cid):
    for i, alarm in ((1, "pull-now-1"), (2, "pull-now-1"), (3, "pull-now-2")):
        notices.record(store, {**note(i, "alarm", "Pull the roast now", cook=cid), "pull_alarm": alarm})
    notices.record(store, note(4, cook=cid))
    got = notices.read_cook(store.path(cid))
    assert [n.get("pull_alarm") for n in got] == ["pull-now-1", "pull-now-1", "pull-now-2", None]
    assert "pull_alarm" not in got[3]                         # as in the live notice
    with open(store.path(cid) / notices.NOTICES_FILE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({**got[0], "pull_alarm": 7}) + "\n")
    assert "pull_alarm" not in notices.read_cook(store.path(cid))[4]


def test_long_text_is_cut(store, cid):
    notices.record(store, note(1, text="x" * 5000, cook=cid))
    assert len(notices.read_cook(store.path(cid))[0]["text"]) == notices.MAX_TEXT


def test_a_damaged_line_is_skipped_and_the_rest_is_read(store, cid):
    notices.record(store, note(1, cook=cid))
    with open(store.path(cid) / notices.NOTICES_FILE, "a", encoding="utf-8") as fh:
        fh.write("{not json\n[1, 2]\n" + json.dumps({"level": "nope", "text": "x"}) + "\n")
    notices.record(store, note(2, text="after", cook=cid))
    assert [n["text"] for n in notices.read_cook(store.path(cid))] == ["Pull in 15 minutes", "after"]


def test_the_app_file_past_its_cap_drops_its_oldest_alerts_and_says_so(store, monkeypatch, caplog):
    monkeypatch.setattr(notices, "MAX_BYTES", 1500)
    for i in range(40):
        notices.record(store, note(i, text=f"question {i}"))
    texts = [n["text"] for n in notices._read(store.root / notices.APP_FILE)]
    assert texts[-1] == "question 39" and "question 0" not in texts      # the newest stay, the oldest went
    assert (store.root / notices.APP_FILE).stat().st_size < 1500 + 400
    assert "dropped its" in caplog.text


def test_a_cooks_own_file_is_kept_whole_past_the_app_cap(store, cid, monkeypatch):
    monkeypatch.setattr(notices, "MAX_BYTES", 300)
    for i in range(10):
        assert notices.record(store, note(i, text=f"alert {i}", cook=cid))
    assert len(notices.read_cook(store.path(cid))) == 10


def test_a_cooks_file_past_the_ceiling_refuses_and_logs(store, cid, monkeypatch, caplog):
    monkeypatch.setattr(notices, "COOK_MAX_BYTES", 300)
    results = [notices.record(store, note(i, cook=cid)) for i in range(10)]
    assert results[0] is True and results[-1] is False and "not kept" in caplog.text


def test_a_half_written_line_does_not_swallow_the_next_alert(store, cid):
    notices.record(store, note(1, cook=cid))
    with open(store.path(cid) / notices.NOTICES_FILE, "ab") as fh:
        fh.write(b'{"level": "warn", "te')                    # power outage mid-write: no newline
    notices.record(store, note(2, text="after", cook=cid))
    assert [n["text"] for n in notices.read_cook(store.path(cid))] == ["Pull in 15 minutes", "after"]


def test_a_line_that_is_not_utf8_or_has_a_numeric_time_is_skipped_everywhere(store, cid):
    notices.record(store, note(1, cook=cid))
    with open(store.path(cid) / notices.NOTICES_FILE, "ab") as fh:
        fh.write(b'{"level": "warn", "text": "\xff\xfe"}\n')
        fh.write(json.dumps({"level": "warn", "text": "number time", "t": 12345}).encode() + b"\n")
    notices.record(store, note(2, text="after", cook=cid))
    assert [n["text"] for n in notices.read_cook(store.path(cid))] == ["Pull in 15 minutes", "after"]
    assert len(notices.read_all(store)["cooks"]) == 2          # the sort does not trip on either
    assert len(debrief.debrief(store, cid)["alerts"]) == 2


def test_hidden_info_messages_do_not_use_up_the_limit(store, cid):
    notices.record(store, note(1, "warn", "the one that matters", cook=cid, t=T))
    for i in range(5):
        notices.record(store, note(10 + i, "info", f"chatter {i}", cook=cid, t=T.replace(hour=18, minute=i)))
    assert [n["text"] for n in notices.read_all(store, limit=1)["cooks"]] == ["chatter 4"]
    assert [n["text"] for n in notices.read_all(store, limit=1, info=False)["cooks"]] == ["the one that matters"]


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
    assert hub._notice_writer.flush()
    assert [n["text"] for n in notices.read_cook(hub.store.path(cid))] == ["PULL NOW"]
    assert [n["text"] for n in notices.read_all(hub.store)["app"]] == ["radio quiet"]


def test_a_repeated_pull_alarm_is_kept_with_its_id_and_its_end_is_not_an_alert(api):   # #196
    c, hub = api
    cid = hub.store.create(Roast(9, 9, 19, ribs=4), plan_for(), T, "t")
    for i in (1, 2):
        with hub._mx:
            hub._notices.append({**note(i, "alarm", f"Now 16{i} F", cook=cid), "pull_alarm": "pull-now-1"})
    with hub._mx:
        hub._notices.append({"type": "alarm_over", "pull_alarm": "pull-now-1", "cook_id": cid})
    submitted, submit = [], hub._notice_writer.submit
    hub._notice_writer.submit = lambda n: (submitted.append(n["type"]), submit(n))[1]
    hub._tick()
    assert hub._notice_writer.flush() and submitted == ["notice", "notice"]
    want = [("Now 161 F", "pull-now-1"), ("Now 162 F", "pull-now-1")]
    assert [(n["text"], n["pull_alarm"]) for n in c.get(f"/api/cooks/{cid}/notices").json()["notices"]] == want
    assert [n["pull_alarm"] for n in c.get("/api/notices").json()["cooks"]] == ["pull-now-1"] * 2
    assert [n["pull_alarm"] for n in debrief.debrief(hub.store, cid)["alerts"]] == ["pull-now-1"] * 2


def test_a_slow_disk_does_not_delay_the_alarm_going_out(api, monkeypatch):
    import threading
    import time
    c, hub = api
    gate = threading.Event()
    monkeypatch.setattr(notices, "record", lambda store, n: gate.wait(5))     # a write that takes seconds
    sent = []
    hub.broadcast = lambda msgs, everyone=False: sent.append(msgs)
    with hub._mx:
        hub._notices.append(note(1, "alarm", "PULL NOW"))
    t0 = time.monotonic()
    hub._tick()
    took = time.monotonic() - t0
    gate.set()
    assert sent and took < 0.5, took                                          # the alarm was sent without waiting for the disk
    assert hub._notice_writer.flush()


def test_a_full_queue_drops_new_alerts_instead_of_waiting(store, monkeypatch, caplog):
    import threading
    gate = threading.Event()
    monkeypatch.setattr(notices, "record", lambda s, n: gate.wait(5))
    w = notices.NoticeWriter(store, maxsize=2)
    results = [w.submit(note(i)) for i in range(8)]
    gate.set()
    assert False in results and "not being saved fast enough" in caplog.text
    assert w.flush()


def test_a_trim_that_fails_still_keeps_the_new_alert_and_trims_next_time(store, monkeypatch, caplog):
    """Windows refuses the replace while a page is reading the file (#213 review)."""
    monkeypatch.setattr(notices, "MAX_BYTES", 1500)
    real = notices._drop_oldest
    monkeypatch.setattr(notices, "_drop_oldest", lambda p: (_ for _ in ()).throw(PermissionError("in use")))
    for i in range(30):                                     # every trim fails: the file keeps growing past its cap
        assert notices.record(store, note(i, text=f"question {i}"))
    assert (store.root / notices.APP_FILE).stat().st_size > 1500 and "trimmed next time" in caplog.text
    assert [n["text"] for n in notices._read(store.root / notices.APP_FILE)][-1] == "question 29"
    monkeypatch.setattr(notices, "_drop_oldest", real)
    notices.record(store, note(99, text="after"))
    texts = [n["text"] for n in notices._read(store.root / notices.APP_FILE)]
    assert texts[-1] == "after" and "question 0" not in texts and (store.root / notices.APP_FILE).stat().st_size < 1500 + 400
