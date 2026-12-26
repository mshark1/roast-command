"""Cook zips: round trip, hostile zips, id collisions, the control key, and leaving the live cook alone."""
import io
import json
import stat
import threading
import warnings
import zipfile
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from roastcmd import archive, cli, debrief, notices
from roastcmd.archive import ArchiveError, TooLarge, export_cook, import_cook, is_imported, own_cooks
from roastcmd.models import Phase, PhaseEvent, ProbeRole, Reading, Roast
from roastcmd.profiles import plan_for
from roastcmd.server.app import Hub, create_app
from roastcmd.server.demo import replay_timeline
from roastcmd.server.launch import unfinished_cook
from roastcmd.session import CookSession
from roastcmd.store import CookStore

KEY = "k3y"
AUTH = {"X-Roast-Key": KEY}
NOW = datetime.now().astimezone()
T0 = NOW - timedelta(hours=3)
RAW_LINE = '{"time": "2026-12-19 12:00:00", "model": "Thermopro-TP08S", "id": 99}\n'


def make_cook(store, when=T0, label="xmas"):
    """A cook with every file, its forecasts made by the real engine."""
    cid = store.create(Roast(9, 9, 22, ribs=4, start_temp_f=38), plan_for(dinner_time=NOW + timedelta(hours=3)),
                       when, label)
    store.append_event(cid, PhaseEvent(when, Phase.LOW_ROAST, 250, "café"))
    for m in range(0, 120, 10):
        store.append_reading(cid, Reading(when + timedelta(minutes=m), "tp08s-1", ProbeRole.MEAT, 38 + m / 4, "rtl_433"))
    s = CookSession(store, cid, store.load_engine(cid))
    s.predict(when + timedelta(minutes=110))
    (store.path(cid) / archive.RAW).write_text(RAW_LINE, encoding="utf-8")
    return cid


def alert(cid, text="Pull in 15 minutes", level="warn", t=T0, **kw):
    """A notice as the server hands it over to be kept."""
    return {"type": "notice", "id": f"{cid}/n1", "level": level, "text": text, "t": t, "cook_id": cid,
            "cook_name": "Prime rib", **kw}


@pytest.fixture(scope="module")
def good(tmp_path_factory):
    """(files, zip) of one exported cook. Tests copy `files` before changing it."""
    store = CookStore(tmp_path_factory.mktemp("src"))
    cid = make_cook(store)
    assert notices.record(store, alert(cid))
    data = export_cook(store, cid, raw=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist()}, data


def zipped(files, **kw):
    buf = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, **kw) as z:
        warnings.simplefilter("ignore")   # duplicate names
        for name, data in files.items() if isinstance(files, dict) else files:
            z.writestr(name, data)
    return buf.getvalue()


def refused(tmp_path, data, match, kind=ArchiveError):
    """The import fails with this message and leaves nothing on disk, in the store or next to it."""
    root = tmp_path / "data" / "cooks"
    store = CookStore(root)
    with pytest.raises(kind, match=match):
        import_cook(store, data)
    assert list(root.iterdir()) == []
    assert [p.name for p in tmp_path.rglob("*")] == ["data", "cooks"]


# ---------------------------------------------------------------------- round trip

def test_round_trip(tmp_path):
    src, dst = CookStore(tmp_path / "a"), CookStore(tmp_path / "b")
    cid = make_cook(src)
    done = import_cook(dst, export_cook(src, cid), now=NOW)
    assert (done.cook_id, done.original_id, done.message) == (cid, cid, f"imported cook {cid}")
    assert dst.list_cooks() == [cid] and [p.name for p in dst.root.iterdir()] == [cid]
    assert dst.load(cid) == src.load(cid)
    assert dst.load_predictions(cid) == src.load_predictions(cid) != []
    assert json.loads((dst.path(cid) / "imported.json").read_text(encoding="utf-8")) == {
        "original_id": cid, "imported_at": NOW.isoformat()}
    assert is_imported(dst, cid) and not is_imported(src, cid)
    assert replay_timeline(dst, cid) == replay_timeline(src, cid)
    # and an imported cook can be passed on
    assert import_cook(CookStore(tmp_path / "c"), export_cook(dst, cid)).cook_id == cid


def test_raw_radio_log_only_on_request(tmp_path):
    src, dst = CookStore(tmp_path / "a"), CookStore(tmp_path / "b")
    cid = make_cook(src)
    assert archive.RAW not in zipfile.ZipFile(io.BytesIO(export_cook(src, cid))).namelist()
    import_cook(dst, export_cook(src, cid, raw=True))
    assert (dst.path(cid) / archive.RAW).read_bytes().decode() == RAW_LINE


def test_raw_radio_log_too_big_stops_reading(tmp_path, monkeypatch):
    store = CookStore(tmp_path / "a")
    cid = make_cook(store)
    (store.path(cid) / archive.RAW).unlink(missing_ok=True)   # a cook without its own copy reads the shared log
    monkeypatch.setitem(archive.MAX_FILE, archive.RAW, 100)
    read = []

    def lines(*_):
        for i in range(1000):
            read.append(i)
            yield "x" * 40 + "\n"

    import roastcmd.radio as radio
    monkeypatch.setattr(radio, "raw_lines_between", lines)
    with pytest.raises(TooLarge, match="raw radio log"):
        export_cook(store, cid, raw=True)
    assert len(read) < 10   # gave up early, did not read the whole log


def test_fields_this_version_does_not_know_survive(tmp_path, good):
    files = dict(good[0])
    line = {"t": T0.isoformat(), "probe_id": "p", "role": "meat", "temp_f": 40, "source": "rtl_433", "later": {"a": 1}}
    files["readings.jsonl"] = json.dumps(line).encode()
    store = CookStore(tmp_path)
    cid = import_cook(store, zipped(files)).cook_id
    assert json.loads((store.path(cid) / "readings.jsonl").read_bytes()) == line


def test_half_written_lines_and_nan_are_cleaned(tmp_path):
    src, dst = CookStore(tmp_path / "a"), CookStore(tmp_path / "b")
    cid = make_cook(src)
    d = src.path(cid)
    with open(d / "readings.jsonl", "a", encoding="utf-8") as f:
        f.write('{"t": "2026-12-19T12:0')
    p = {**src.load_predictions(cid)[0], "minutes_vs_target": float("nan")}
    (d / "predictions.jsonl").write_text(json.dumps(p) + "\n", encoding="utf-8")
    import_cook(dst, export_cook(src, cid))
    assert dst.load(cid) == src.load(cid)
    assert dst.load_predictions(cid) == [{**p, "minutes_vs_target": None}]


def test_notes_travel_with_the_cook(tmp_path):
    src = CookStore(tmp_path / "a")
    cid = make_cook(src)
    assert archive.NOTES == debrief.NOTES_FILE
    assert archive.NOTES not in zipfile.ZipFile(io.BytesIO(export_cook(src, cid))).namelist()   # none written yet
    debrief.write_notes(src.path(cid), "oven runs hot\npulled 2 °F early")
    dst = CookStore(tmp_path / "b")
    import_cook(dst, export_cook(src, cid))
    assert debrief.debrief(dst, cid)["notes"] == "oven runs hot\npulled 2 °F early"
    # a note edited by hand in another encoding still exports, as the debrief shows it
    (src.path(cid) / archive.NOTES).write_bytes(b"caf\xe9")
    cid2 = import_cook(dst, export_cook(src, cid)).cook_id
    assert debrief.read_notes(dst.path(cid2)) == debrief.read_notes(src.path(cid)) == "caf\ufffd"


def test_notes_that_are_not_text_are_refused(tmp_path, good):
    refused(tmp_path, zipped({**good[0], archive.NOTES: b"\xff"}), "notes.txt")


# ---------------------------------------------------------------------- kept alerts (#220)

def test_alerts_travel_with_the_cook(tmp_path):
    src, dst = CookStore(tmp_path / "a"), CookStore(tmp_path / "b")
    cid = make_cook(src)
    assert archive.ALERTS not in zipfile.ZipFile(io.BytesIO(export_cook(src, cid))).namelist()   # none kept yet
    for n in (alert(cid), alert(cid, "PULL NOW\u2028120 °F", "alarm", pull_alarm="pull-now-1"),
              {**alert(cid, "x" * 900, "info"), "cook_name": None}):
        assert notices.record(src, n)
    import_cook(dst, export_cook(src, cid))
    kept = notices.read_cook(src.path(cid))
    assert len(kept) == 3 and kept[1]["pull_alarm"] == "pull-now-1" and "\u2028" in kept[1]["text"]
    assert notices.read_cook(dst.path(cid)) == debrief.debrief(dst, cid)["alerts"] == kept
    assert notices.read_all(dst) == notices.read_all(src)
    assert import_cook(CookStore(tmp_path / "c"), export_cook(dst, cid)).cook_id == cid   # and can be passed on


def test_alerts_of_a_cook_that_got_a_new_id_are_that_cooks(tmp_path):
    """Its lines hold the old id, which is another cook here: listed under it, they would open the wrong debrief."""
    store = CookStore(tmp_path)
    cid = make_cook(store)
    notices.record(store, alert(cid))
    new = import_cook(store, export_cook(store, cid)).cook_id
    assert new != cid
    assert [a["cook_id"] for a in debrief.debrief(store, new)["alerts"]] == [new]
    assert sorted(n["cook_id"] for n in notices.read_all(store)["cooks"]) == [cid, new]


def test_a_zip_without_alerts_has_none(tmp_path, good):
    store = CookStore(tmp_path)
    cid = import_cook(store, zipped({k: v for k, v in good[0].items() if k != archive.ALERTS})).cook_id
    assert debrief.debrief(store, cid)["alerts"] == [] and not (store.path(cid) / archive.ALERTS).exists()


def test_damaged_alerts_do_not_stop_the_export(tmp_path):
    src, dst = CookStore(tmp_path / "a"), CookStore(tmp_path / "b")
    cid = make_cook(src)
    notices.record(src, alert(cid))
    good_line = (src.path(cid) / archive.ALERTS).read_bytes()
    with open(src.path(cid) / archive.ALERTS, "ab") as f:
        f.write(b'\n[1]\n{"level": "warn", "text": "no time"}\n' + good_line.replace(b"warn", b"loud")
                + good_line.replace(b"Pull", b"\xff") + b'{"level": "warn", "te')
    import_cook(dst, export_cook(src, cid))
    assert (dst.path(cid) / archive.ALERTS).read_bytes() == good_line


def test_alert_times_are_not_part_of_the_cook(tmp_path, good):
    """An alert can come long after the cook, when it is opened again, or before its first reading."""
    line = json.loads(good[0][archive.ALERTS])
    files = {k: v for k, v in good[0].items() if k != archive.MANIFEST}   # so that the id comes from when it began
    files[archive.ALERTS] = b"".join(json.dumps({**line, "t": (T0 + timedelta(days=d)).isoformat()}).encode() + b"\n"
                                     for d in (-30, 0))
    store = CookStore(tmp_path)
    cid = import_cook(store, zipped(files), now=NOW).cook_id
    assert cid == T0.strftime("%Y%m%d-%H%M-imported") and len(debrief.debrief(store, cid)["alerts"]) == 2


def test_a_cooks_alerts_at_their_ceiling_still_export(tmp_path):
    assert archive.MAX_FILE[archive.ALERTS] > notices.COOK_MAX_BYTES + 10_000   # the last line may go past it


def test_export_waits_for_an_alert_being_written(tmp_path):
    store = CookStore(tmp_path)
    cid = make_cook(store)
    notices.record(store, alert(cid))
    got = []
    with notices._lock:
        t = threading.Thread(target=lambda: got.append(export_cook(store, cid)))
        t.start()
        t.join(0.5)
        assert got == []
    t.join(20)
    assert len(got) == 1


def test_export_while_the_cook_is_being_logged(tmp_path):
    src = CookStore(tmp_path / "a")
    cid = make_cook(src)
    stop = threading.Event()

    def log():
        i = 0
        while not stop.is_set():
            src.append_reading(cid, Reading(T0 + timedelta(seconds=i), "tp08s-1", ProbeRole.MEAT, 60, "rtl_433"))
            i += 1
    t = threading.Thread(target=log)
    t.start()
    try:
        for i in range(10):
            import_cook(CookStore(tmp_path / f"b{i}"), export_cook(src, cid))
    finally:
        stop.set()
        t.join()


def test_cook_without_the_optional_files(tmp_path):
    src, dst = CookStore(tmp_path / "a"), CookStore(tmp_path / "b")
    cid = make_cook(src)
    for n in (*archive.LOGS, archive.RAW):
        (src.path(cid) / n).unlink()
    import_cook(dst, export_cook(src, cid, raw=True))
    assert dst.load(cid) == src.load(cid)
    assert (dst.path(cid) / "readings.jsonl").read_bytes() == b""
    (src.path(cid) / "plan.json").unlink()
    with pytest.raises(ArchiveError, match="no plan.json"):
        export_cook(src, cid)


def test_folder_renamed_by_hand_still_exports(tmp_path):
    src, dst = CookStore(tmp_path / "a"), CookStore(tmp_path / "b")
    src.path(make_cook(src)).rename(src.path("Xmas é 2026."[:-1]))
    assert import_cook(dst, export_cook(src, "Xmas é 2026")).cook_id == "Xmas-2026"


def test_zip_made_by_hand_gets_an_id_from_its_times(tmp_path, good):
    files = {k: v for k, v in good[0].items() if k != archive.MANIFEST}
    done = import_cook(CookStore(tmp_path), zipped(files))
    assert done.cook_id == T0.strftime("%Y%m%d-%H%M-imported") and done.original_id is None


def test_same_id_gets_a_new_one_and_nothing_is_overwritten(tmp_path):
    store = CookStore(tmp_path)
    cid = make_cook(store)
    data = export_cook(store, cid)
    before = {p.name: p.read_bytes() for p in store.path(cid).iterdir()}
    first, second = import_cook(store, data), import_cook(store, data)
    assert [first.cook_id, second.cook_id] == [f"{cid}-2", f"{cid}-3"]
    assert first.original_id == cid and "already a cook" in first.message
    assert {p.name: p.read_bytes() for p in store.path(cid).iterdir()} == before


def test_id_taken_at_the_last_moment(tmp_path, good, monkeypatch):
    store = CookStore(tmp_path)
    rename, made = archive.os.rename, []

    def race(src, dst):
        if not made:
            made.append(dst)
            dst.mkdir()
            (dst / "roast.json").write_text("theirs")
        rename(src, dst)
    monkeypatch.setattr(archive.os, "rename", race)
    cid = import_cook(store, good[1]).cook_id
    assert cid == made[0].name + "-2" and (made[0] / "roast.json").read_text() == "theirs"


def test_failed_write_leaves_nothing(tmp_path, good, monkeypatch):
    def fail(src, dst):
        raise PermissionError("no")
    monkeypatch.setattr(archive.os, "rename", fail)
    monkeypatch.setattr(archive.time, "sleep", lambda s: None)
    refused(tmp_path, good[1], "no", PermissionError)


def test_half_imported_cook_is_not_listed(tmp_path, good, monkeypatch):
    store, seen = CookStore(tmp_path), []
    rename = archive.os.rename

    def look(src, dst):
        seen.append((src / "roast.json").exists() and store.list_cooks())
        rename(src, dst)
    monkeypatch.setattr(archive.os, "rename", look)
    import_cook(store, good[1])
    assert seen == [[]]


# ---------------------------------------------------------------------- hostile zips

@pytest.mark.parametrize("name", [
    "../roast.json", "..\\roast.json", "/roast.json", "\\roast.json", "C:\\roast.json", "C:roast.json", "cook/roast.json",
    "cook/", "./roast.json", "ROAST.JSON", "roast.json:x", "roast.json ", "roast.json\x00.exe", "extra.txt",
    "imported.json", ""])
def test_unexpected_names(tmp_path, good, name):
    data = zipped({**good[0], "QQ": b"{}"})
    if name in ("", "roast.json\x00.exe") or "\\" in name:   # zipfile would tidy these, so patch the bytes
        data = zipped({**good[0], "Q" * max(len(name), 1): b"{}"}).replace(b"Q" * max(len(name), 1), name.encode() or b"\x00")
    else:
        data = zipped({**good[0], name: b"{}"})
    refused(tmp_path, data, "unexpected file")


def test_duplicate_symlink_encrypted_and_odd_compression(tmp_path, good):
    files = good[0]
    refused(tmp_path, zipped([*files.items(), ("roast.json", files["roast.json"])]), "twice")
    for mode in (stat.S_IFLNK, stat.S_IFDIR):
        link = zipfile.ZipInfo("plan.json")
        link.external_attr = (mode | 0o777) << 16
        refused(tmp_path, zipped([("roast.json", files["roast.json"]), (link, b"/etc/passwd")]), "not a plain file")
    data = bytearray(zipped(files))
    at = data.index(b"PK\x01\x02")
    data[at + 8] |= 1
    refused(tmp_path, bytes(data), "encrypted")
    lzma = zipfile.ZipInfo("plan.json")
    lzma.compress_type = zipfile.ZIP_LZMA
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("roast.json", files["roast.json"])
        z.writestr(lzma, files["plan.json"])
    refused(tmp_path, buf.getvalue(), "unsupported compression")


def test_not_a_zip_or_damaged(tmp_path, good):
    data = good[1]
    for bad in (b"", b"hello", data[:-30], data[: len(data) // 2]):
        refused(tmp_path, bad, "not a usable zip")
    broken = bytearray(data)
    broken[60] ^= 0xFF   # inside the first file's data
    refused(tmp_path, bytes(broken), "not a usable zip")


def test_missing_required_file(tmp_path, good):
    for name in archive.REQUIRED:
        refused(tmp_path, zipped({k: v for k, v in good[0].items() if k != name}), f"{name} is missing")
    refused(tmp_path, zipped({}), "is missing")


def test_size_caps(tmp_path, good, monkeypatch):
    files = good[0]
    refused(tmp_path, zipped({**files, "plan.json": b" " * (archive.MAX_FILE["plan.json"] + 1)}),
            "plan.json is too large", TooLarge)
    monkeypatch.setattr(archive, "MAX_TOTAL", 2000)
    refused(tmp_path, zipped(files), "too large", TooLarge)
    monkeypatch.setattr(archive, "MAX_ZIP", 100)
    refused(tmp_path, zipped(files), "larger than", TooLarge)


def test_bomb_with_a_lying_header_is_not_unpacked(tmp_path, good):
    """Headers that claim 10 bytes for 20 MB: what is read decides, not what is claimed."""
    size = 20 * archive.MB
    data = zipped({**good[0], "events.jsonl": b" " * size})
    lying = data.replace(size.to_bytes(4, "little"), (10).to_bytes(4, "little"))
    assert lying != data
    refused(tmp_path, data, "events.jsonl is too large", TooLarge)
    refused(tmp_path, lying, "not a usable zip|too large")


def test_too_many_entries(tmp_path):
    refused(tmp_path, zipped([(f"f{i}", b"") for i in range(1001)]), "too many files")


def change(files, name, **kw):
    """files with keys of a JSON file, or of the first line of a log, changed (None for a kw drops the key)."""
    lines = files[name].decode().splitlines() if name.endswith("l") else [files[name].decode()]
    d = json.loads(lines[0])
    d.update(kw)
    lines[0] = json.dumps({k: v for k, v in d.items() if v is not ...})
    return {**files, name: "\n".join(lines).encode()}


NAIVE = "2026-12-19T12:00:00"


@pytest.mark.parametrize("name, kw, match", [
    ("roast.json", {"weight_lb": float("nan")}, "NaN"),
    ("roast.json", {"weight_lb": float("inf")}, "Infinity"),
    ("roast.json", {"weight_lb": 10 ** 30}, "not a usable number"),
    ("roast.json", {"weight_lb": 5000}, "weight_lb 5000 looks wrong"),
    ("roast.json", {"weight_lb": "9"}, "weight_lb must be a number"),
    ("roast.json", {"weight_lb": ...}, "weight_lb"),
    ("roast.json", {"cut": "../x"}, "unknown cut"),
    ("plan.json", {"dinner_time": NAIVE}, "dinner_time has no time zone"),
    ("plan.json", {"dinner_time": 5}, "plan.json"),
    ("plan.json", {"pull_temp_f": 900}, "pull_temp_f"),
    ("plan.json", {"profile": ["x"]}, "profile"),
    ("plan.json", {"cookers": {"nowhere": "x"}}, "nowhere"),
    ("plan.json", {"cookers": {"sear": 5}}, "sear"),
    ("plan.json", {"cookers": [1]}, "plan.json"),
    ("readings.jsonl", {"t": NAIVE}, "readings.jsonl line 1: t has no time zone"),
    ("readings.jsonl", {"t": "0001-01-01T00:00:00+05:00"}, "year 1"),
    ("readings.jsonl", {"t": "2099-01-01T00:00:00+00:00"}, "in the future"),
    ("readings.jsonl", {"t": (T0 - timedelta(days=30)).isoformat()}, "longer than 7 days"),
    ("readings.jsonl", {"t": ...}, "'t' is missing"),
    ("readings.jsonl", {"temp_f": float("nan")}, "NaN"),
    ("readings.jsonl", {"temp_f": "nan"}, "temp_f must be a number"),
    ("readings.jsonl", {"temp_f": 5000}, "temp_f 5000 looks wrong"),
    ("readings.jsonl", {"role": "spoon"}, "spoon"),
    ("readings.jsonl", {"probe_id": {"a": 1}}, "probe_id"),
    ("readings.jsonl", {"source": "x" * 2000}, "source"),
    ("events.jsonl", {"t": NAIVE}, "no time zone"),
    ("events.jsonl", {"phase": "boil"}, "boil"),
    ("events.jsonl", {"oven_setpoint_f": 9000}, "oven_setpoint_f"),
    ("events.jsonl", {"note": 5}, "note"),
    ("predictions.jsonl", {"computed_at": NAIVE}, "no time zone"),
    ("predictions.jsonl", {"pull_time": NAIVE}, "pull_time has no time zone"),
    ("predictions.jsonl", {"minutes_vs_target": float("-inf")}, "Infinity"),
    ("predictions.jsonl", {"fitted_params": [1]}, "fitted_params"),
    ("predictions.jsonl", {"status": "burnt"}, "burnt"),
    ("export.json", {"cook_id": "../../x"}, "not a cook id"),
    ("export.json", {"cook_id": "..\\x"}, "not a cook id"),
    ("export.json", {"cook_id": "C:x"}, "not a cook id"),
    ("export.json", {"cook_id": "/etc"}, "not a cook id"),
    ("export.json", {"cook_id": ".import-x"}, "not a cook id"),
    ("export.json", {"cook_id": "NUL"}, "not a cook id"),
    ("export.json", {"cook_id": "x\n"}, "not a cook id"),
    ("export.json", {"cook_id": "x" * 65}, "not a cook id"),
    ("export.json", {"cook_id": 5}, "not a cook id"),
    ("rtl433_raw.jsonl", {"id": float("nan")}, "NaN"),
    ("notices.jsonl", {"level": "loud"}, "notices.jsonl line 1: level must be"),
    ("notices.jsonl", {"level": ["warn"]}, "level must be"),
    ("notices.jsonl", {"level": ...}, "'level' is missing"),
    ("notices.jsonl", {"text": ...}, "'text' is missing"),
    ("notices.jsonl", {"text": " "}, "text must be"),
    ("notices.jsonl", {"text": 5}, "text must be"),
    ("notices.jsonl", {"text": "x" * 501}, "text must be"),
    ("notices.jsonl", {"t": ...}, "'t' is missing"),
    ("notices.jsonl", {"t": None}, "notices.jsonl line 1"),
    ("notices.jsonl", {"t": 5}, "notices.jsonl line 1"),
    ("notices.jsonl", {"t": "<b>now</b>"}, "notices.jsonl line 1"),
    ("notices.jsonl", {"t": NAIVE}, "no time zone"),
    ("notices.jsonl", {"t": "2099-01-01T00:00:00+00:00"}, "in the future"),
    ("notices.jsonl", {"id": {"a": 1}}, "id must be"),
    ("notices.jsonl", {"cook_id": 5}, "cook_id must be"),
    ("notices.jsonl", {"cook_name": "x" * 2000}, "cook_name must be"),
    ("notices.jsonl", {"pull_alarm": [1]}, "pull_alarm must be"),
    ("notices.jsonl", {"extra": float("nan")}, "NaN"),
])
def test_bad_contents(tmp_path, good, name, kw, match):
    refused(tmp_path, zipped(change(good[0], name, **kw)), match)


@pytest.mark.parametrize("name", ["roast.json", "plan.json", "readings.jsonl", "events.jsonl", "predictions.jsonl",
                                  "rtl433_raw.jsonl", "export.json", "notices.jsonl"])
@pytest.mark.parametrize("data", [b"[1]", b"5", b"{", b"\xff\xfe{}", b'{"a": 1e999}', b'{"a":' + b"[" * 30000],
                         ids=["list", "number", "torn", "not-utf8", "overflow", "deep"])
def test_bad_json_in_any_file(tmp_path, good, name, data):
    refused(tmp_path, zipped({**good[0], name: data}), name)


# ---------------------------------------------------------------------- resume skips imports

def test_resume_latest_skips_imported_cooks(tmp_path, capsys, monkeypatch):
    other, store = CookStore(tmp_path / "a"), CookStore(tmp_path / "b")
    newer = make_cook(other, T0 + timedelta(minutes=5), "newer")
    import_cook(store, export_cook(other, newer))
    hub = Hub(store, key=KEY)
    with pytest.raises(ValueError, match="no cooks to resume"):
        hub.resume(None)
    assert unfinished_cook(store, NOW) is None
    assert cli.main(["resume", "--data", str(store.root)]) == 1 and "No cooks" in capsys.readouterr().out

    mine = make_cook(store)
    assert store.list_cooks() == [mine, newer] and own_cooks(store) == [mine]
    assert hub.resume(None) == mine
    assert unfinished_cook(store, NOW) == mine
    ran = []
    monkeypatch.setattr(cli.Session, "loop", lambda self: ran.append(self.cid))
    assert cli.main(["resume", "--data", str(store.root)]) == 0 and ran == [mine]
    assert hub.resume(newer) == newer    # only when asked for by name


# ---------------------------------------------------------------------- HTTP

@pytest.fixture
def live(tmp_path):
    hub = Hub(CookStore(tmp_path / "cooks"), mode="live", key=KEY)
    (tmp_path / "web").mkdir()
    with TestClient(create_app(hub, web_dir=tmp_path / "web", assets_dir=tmp_path / "assets")) as c:
        yield c, hub


def test_http_export_and_import(live, tmp_path):
    c, hub = live
    cid = make_cook(hub.store)
    r = c.get(f"/api/cooks/{cid}/export", headers=AUTH)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert r.headers["content-disposition"] == f'attachment; filename="cook-{cid}.zip"'
    assert r.headers["cache-control"] == "no-store"
    assert archive.RAW not in zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    raw = c.get(f"/api/cooks/{cid}/export?raw=1&key={KEY}")
    assert archive.RAW in zipfile.ZipFile(io.BytesIO(raw.content)).namelist()
    r = c.post("/api/cooks/import", content=r.content, headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"ok": True, "message": f"imported as {cid}-2, because there is already a cook {cid}",
                        "cook_id": f"{cid}-2", "original_id": cid}


def test_http_needs_the_key(live, good):
    c, hub = live
    cid = make_cook(hub.store)
    for h in ({}, {"X-Roast-Key": "wrong"}):
        for r in (c.get(f"/api/cooks/{cid}/export", headers=h), c.get("/api/cooks/nope/export", headers=h),
                  c.post("/api/cooks/import", content=good[1], headers=h)):
            assert r.status_code == 403 and r.json() == {"ok": False, "message": "control key required"}
    assert hub.store.list_cooks() == [cid]


@pytest.mark.parametrize("cid", ["nope", "..%5Csecret", "..%2Fsecret", "%2E%2E", "C:", "C:%5CWindows", ".", "x%00"])
def test_http_export_stays_in_the_cooks_folder(live, cid):
    c, hub = live
    make_cook(hub.store)
    make_cook(CookStore(hub.store.root.parent)) # a cook one level up
    hub.store.root.parent.joinpath("secret").mkdir()
    r = c.get(f"/api/cooks/{cid}/export", headers=AUTH)
    assert r.status_code == 404


def test_export_rejects_paths(tmp_path, capsys):
    outside = CookStore(tmp_path)
    cid = make_cook(outside)
    store = CookStore(tmp_path / "cooks")
    for bad in (f"../{cid}", f"..\\{cid}", str(outside.path(cid)), "", ".", ".."):
        with pytest.raises(FileNotFoundError):
            export_cook(store, bad)
        assert archive.main(["export", bad, "--data", str(store.root)]) == 1
    assert "no cook" in capsys.readouterr().err


def test_http_bad_and_oversized_bodies(live, monkeypatch):
    c, hub = live
    r = c.post("/api/cooks/import", content=b"nope", headers=AUTH)
    assert r.status_code == 400 and r.json()["ok"] is False and "zip" in r.json()["message"]
    monkeypatch.setattr("roastcmd.server.archive_routes.MAX_ZIP", 10 * 1024)
    sent = []

    def endless():
        for _ in range(1000):
            sent.append(1)
            yield b"x" * 1024
    for body in (b"x" * 10 * 1024 + b"x", endless()):
        r = c.post("/api/cooks/import", content=body, headers=AUTH)
        assert r.status_code == 413 and r.json()["ok"] is False
    assert list(hub.store.root.iterdir()) == []


def test_import_leaves_the_live_cook_alone(live, good):
    c, hub = live
    cid = make_cook(hub.store)
    assert c.post("/api/cook/resume", json={}, headers=AUTH).json()["cook_id"] == cid
    s, before = hub.session, hub.store.load(cid)
    data = c.get(f"/api/cooks/{cid}/export", headers=AUTH).content
    for body in (data, good[1]):
        assert c.post("/api/cooks/import", content=body, headers=AUTH).status_code == 200
    assert hub.session is s and hub.store.load(cid) == before
    assert c.get("/api/state").json()["cook_id"] == cid
    assert c.post("/api/cook/resume", json={}, headers=AUTH).json()["cook_id"] == cid


def test_importing_alerts_sends_and_sounds_nothing(live, good):
    c, hub = live
    cid = make_cook(hub.store)
    hub.resume(cid)
    queued = list(hub._notices)   # what the next tick sends to the pages, and keeps
    new = c.post("/api/cooks/import", content=good[1], headers=AUTH).json()["cook_id"]
    assert hub._notices == queued and hub.slots[cid].attention is None
    r = c.get("/api/notices").json()
    assert [(n["cook_id"], n["text"]) for n in r["cooks"]] == [(new, "Pull in 15 minutes")] and r["app"] == []
    assert [n["cook_id"] for n in c.get(f"/api/cooks/{new}/notices").json()["notices"]] == [new]


def test_live_export_waits_for_the_session(live):
    """An undo rewrites the log, so the live cook's files are read under its lock."""
    c, hub = live
    cid = make_cook(hub.store)
    hub.resume(cid)
    got = []
    with hub.session.lock:
        t = threading.Thread(target=lambda: got.append(c.get(f"/api/cooks/{cid}/export", headers=AUTH).status_code))
        t.start()
        t.join(0.5)
        assert got == []
    t.join(20)
    assert got == [200]


# ---------------------------------------------------------------------- command line

def test_command_line(tmp_path, capsys):
    src = CookStore(tmp_path / "a")
    cid, out = make_cook(src), str(tmp_path / "x.zip")
    assert archive.main(["export", cid, "-o", out, "--data", str(src.root)]) == 0
    assert archive.main(["export", cid, "-o", out, "--data", str(src.root)]) == 1   # never replaces a file
    assert archive.main(["import", out, "--data", str(tmp_path / "b")]) == 0
    assert f"imported cook {cid}" in capsys.readouterr().out
    assert CookStore(tmp_path / "b").list_cooks() == [cid]
    (tmp_path / "bad.zip").write_bytes(b"no")
    assert archive.main(["import", str(tmp_path / "bad.zip"), "--data", str(tmp_path / "b")]) == 1
    assert archive.main(["import", str(tmp_path / "none.zip"), "--data", str(tmp_path / "b")]) == 1
