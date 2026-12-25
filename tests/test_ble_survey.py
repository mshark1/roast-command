"""ble_survey: the safety rules for writing, labels instead of addresses, and the scan and watch loops on a fake Bluetooth library."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from roastcmd import ble_survey as bs

FFF0 = "1086fff0-3343-4817-8bb2-b32206336ce8"
FFF1, FFF2 = "1086fff1-3343-4817-8bb2-b32206336ce8", "1086fff2-3343-4817-8bb2-b32206336ce8"
FFF3 = "1086fff3-3343-4817-8bb2-b32206336ce8"
UPDATE, UPDATE_CHAR = "0000fe59-0000-1000-8000-00805f9b34fb", "8ec90003-f315-4f60-9fb8-838830daea50"
ADDR = "AA:BB:CC:DD:EE:FF"


def services():
    """The layout of a real TP930: an update service whose characteristic is listed FIRST, then the temperature service."""
    return [NS(uuid=UPDATE, characteristics=[NS(uuid=UPDATE_CHAR, properties=["write", "indicate"])]),
            NS(uuid=FFF0, characteristics=[NS(uuid=FFF1, properties=["read", "write"]), NS(uuid=FFF2, properties=["read", "notify"])])]


class FakeClient:
    """Stands in for bleak.BleakClient. `log` records what the program did, in order."""
    log: list = []
    frames: list = []
    refuse: set = set()      # characteristic UUIDs that refuse notifications
    drop_after_frames = False   # the link drops once the frames were sent
    fail_on_exit: Exception | None = None   # the link fails while closing
    extra_notify = False     # one more characteristic that notifies
    callback_on_close = False   # like bleak: closing the link ourselves calls the disconnect callback too

    def __init__(self, dev, timeout=None, disconnected_callback=None):
        self.services = services()
        self.on_drop = disconnected_callback
        if FakeClient.extra_notify:
            self.services[1].characteristics.append(NS(uuid=FFF3, properties=["read", "notify"]))

    async def __aenter__(self):
        FakeClient.log.append("connect")
        return self

    async def __aexit__(self, *a):
        FakeClient.log.append("disconnect")
        if FakeClient.callback_on_close and self.on_drop:
            self.on_drop(self)
        if FakeClient.fail_on_exit:
            raise FakeClient.fail_on_exit

    async def start_notify(self, c, cb):
        FakeClient.log.append(("subscribe", c.uuid))
        if c.uuid in FakeClient.refuse:
            raise OSError(f"refused {ADDR}")
        if c.uuid != FFF2 and FakeClient.extra_notify:
            return
        for data in FakeClient.frames:
            cb(c, bytearray(data))
        if FakeClient.drop_after_frames and self.on_drop:
            self.on_drop(self)

    async def write_gatt_char(self, c, data, response=True):
        FakeClient.log.append(("write", c.uuid, bytes(data)))


class FakeScanner:
    devices = [(NS(name="TP930", address=ADDR), NS(local_name=None, rssi=-45, service_uuids=[FFF0.upper()], manufacturer_data={0xFFFF: b"\x15\x3a"})),
               (NS(name="Neighbor TV", address="11:22:33:44:55:66"), NS(local_name=None, rssi=-80, service_uuids=[], manufacturer_data={}))]

    def __init__(self, cb):
        self.cb = cb

    async def __aenter__(self):
        for d, a in FakeScanner.devices:
            self.cb(d, a)

    async def __aexit__(self, *a):
        pass

    @staticmethod
    async def find_device_by_name(name, timeout=None):
        return FakeScanner.devices[0][0] if name == "TP930" else None

    @staticmethod
    async def find_device_by_address(address, timeout=None):
        return None


@pytest.fixture
def fake():
    FakeClient.log, FakeClient.frames = [], [bytes.fromhex("300f5d0f00020702070196020400")]
    FakeClient.refuse, FakeClient.drop_after_frames, FakeClient.fail_on_exit, FakeClient.extra_notify = set(), False, None, False
    FakeClient.callback_on_close = False
    return NS(BleakScanner=FakeScanner, BleakClient=FakeClient)


# ------------------------------------------------------------------ the rules for writing

def test_a_write_to_the_update_service_is_refused_even_if_it_is_listed_first_and_writable():
    with pytest.raises(ValueError, match="firmware update"):
        bs.pick_write_target(services(), UPDATE_CHAR)


def test_the_write_target_is_the_named_characteristic_and_no_other():
    assert bs.pick_write_target(services(), FFF1.upper()).uuid == FFF1


@pytest.mark.parametrize("want,why", [("1086ffff-3343-4817-8bb2-b32206336ce8", "no characteristic"), (FFF2, "cannot be written")])
def test_a_missing_or_read_only_target_is_not_written(want, why):
    with pytest.raises(ValueError, match=why):
        bs.pick_write_target(services(), want)


def test_watch_writes_nothing_unless_told_to(fake):
    asyncio.run(bs.watch("TP930", 0, bs.Labels(), bleak=fake, say=lambda *_: None))
    assert not [x for x in FakeClient.log if isinstance(x, tuple) and x[0] == "write"]


def test_watch_writes_once_to_the_named_characteristic_after_subscribing(fake):
    asyncio.run(bs.watch("TP930", 0, bs.Labels(), write_to=FFF1, handshake=b"\x01\x09", bleak=fake, say=lambda *_: None))
    writes = [x for x in FakeClient.log if isinstance(x, tuple) and x[0] == "write"]
    assert writes == [("write", FFF1, b"\x01\x09")]
    assert FakeClient.log.index(("subscribe", FFF2)) < FakeClient.log.index(writes[0])   # listening first, so the reply is not missed


def test_watch_refuses_the_update_service_and_writes_nothing(fake):
    with pytest.raises(ValueError, match="firmware update"):
        asyncio.run(bs.watch("TP930", 0, bs.Labels(), write_to=UPDATE_CHAR, handshake=b"\x01", bleak=fake, say=lambda *_: None))
    assert not [x for x in FakeClient.log if isinstance(x, tuple) and x[0] == "write"]


@pytest.mark.parametrize("args", [["--write-to", FFF1], ["--handshake", "01 09"]])
def test_one_of_write_to_and_handshake_alone_is_a_usage_error(args, capsys):
    assert bs.main(["watch", "TP930", *args]) == 2
    assert "go together" in capsys.readouterr().err


# ------------------------------------------------------------------ labels, hex, records

def test_a_label_is_stable_in_a_run_and_does_not_contain_the_address():
    a, b = bs.Labels(salt=b"x"), bs.Labels(salt=b"y")
    assert a(ADDR) == a(ADDR.lower()) and a(ADDR) != a("11:22:33:44:55:66") and a(ADDR) != b(ADDR)
    assert ADDR.replace(":", "").lower() not in a(ADDR) and ADDR not in a(ADDR) and a(ADDR).startswith("dev-")
    assert bs.Labels(show=True)(ADDR) == ADDR


@pytest.mark.parametrize("text,out", [("01 09 8A", b"\x01\x09\x8a"), ("01098a", b"\x01\x09\x8a"), ("0x01, 0x09", b"\x01\x09"), ("01:09", b"\x01\x09")])
def test_hex_is_read_in_the_usual_spellings(text, out):
    assert bs.parse_hex(text) == out


@pytest.mark.parametrize("text", ["", "0", "01 0", "zz", "01 9g"])
def test_hex_that_is_not_whole_bytes_is_an_error(text):
    with pytest.raises(ValueError):
        bs.parse_hex(text)


def test_the_summary_says_how_often_and_whether_the_payload_changes():
    recs = [bs.note_record(t, "dev-1", FFF2, bytes([n])) for t, n in ((0.0, 1), (1.5, 1), (3.0, 2))]
    (line,) = bs.summarize_notes(recs)
    assert "3 notifications" in line and "1.5 s apart" in line and "2 different payloads" in line
    assert "nothing was sent" in bs.summarize_notes([])[0]


# ------------------------------------------------------------------ scan and watch on the fake

def test_scan_logs_labels_not_addresses_and_filters_by_name(fake):
    recs = asyncio.run(bs.scan(0, "tp9", bs.Labels(salt=b"s"), bleak=fake))
    assert len(recs) == 1 and recs[0]["name"] == "TP930" and recs[0]["services"] == [FFF0]
    assert recs[0]["manufacturer"] == {"0xffff": "153a"} and ADDR not in json.dumps(recs)


def test_watch_logs_the_frames_it_gets(fake):
    recs = asyncio.run(bs.watch("TP930", 0, bs.Labels(), bleak=fake, say=lambda *_: None))
    assert [r["hex"] for r in recs if r["char"] == FFF2] == ["300f5d0f00020702070196020400"]


def test_watch_says_when_the_device_is_not_found(fake):
    with pytest.raises(ValueError, match="not found"):
        asyncio.run(bs.watch("Nothing", 0, bs.Labels(), bleak=fake, say=lambda *_: None))


def test_main_scan_writes_the_file_and_never_the_address(fake, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(bs, "_bleak", lambda: fake)
    out = tmp_path / "scan.jsonl"
    assert bs.main(["scan", "--seconds", "0.01", "--out", str(out)]) == 0
    assert ADDR not in out.read_text() and ADDR not in capsys.readouterr().out
    assert len(out.read_text().splitlines()) == 2


def test_without_bleak_installed_it_says_how_to_install_it(monkeypatch, capsys):
    monkeypatch.setitem(__import__("sys").modules, "bleak", None)   # makes `import bleak` fail
    assert bs.main(["scan", "--seconds", "0.01"]) == 2
    assert "requirements-ble.txt" in capsys.readouterr().err


# ------------------------------------------------------------------ review of #267: subscribing, early checks, errors

def test_watch_never_subscribes_to_the_update_service(fake):
    asyncio.run(bs.watch("TP930", 0, bs.Labels(), bleak=fake, say=lambda *_: None))
    subscribed = [x[1] for x in FakeClient.log if isinstance(x, tuple) and x[0] == "subscribe"]
    assert subscribed == [FFF2] and UPDATE_CHAR not in subscribed   # the update characteristic can indicate, and is left alone


def test_watch_says_it_skipped_the_update_service(fake):
    said = []
    asyncio.run(bs.watch("TP930", 0, bs.Labels(), bleak=fake, say=said.append))
    assert any("not subscribing" in x and UPDATE_CHAR in x for x in said)


def test_the_update_characteristic_is_refused_by_its_uuid_even_under_another_service():
    odd = [NS(uuid=FFF0, characteristics=[NS(uuid=UPDATE_CHAR, properties=["write"])])]
    with pytest.raises(ValueError, match="firmware update"):
        bs.pick_write_target(odd, UPDATE_CHAR)


def test_the_update_characteristic_is_refused_before_anything_connects(fake, monkeypatch, capsys):
    monkeypatch.setattr(bs, "_bleak", lambda: fake)
    assert bs.main(["watch", "TP930", "--write-to", UPDATE_CHAR, "--handshake", "01"]) == 2
    assert FakeClient.log == [] and "firmware update" in capsys.readouterr().err


def test_an_empty_handshake_is_a_usage_error_not_a_crash(fake, monkeypatch, capsys):
    monkeypatch.setattr(bs, "_bleak", lambda: fake)
    assert bs.main(["watch", "TP930", "--write-to", FFF1, "--handshake", ""]) == 2
    assert FakeClient.log == [] and "hex" in capsys.readouterr().err


@pytest.mark.parametrize("seconds", ["nan", "inf", "-1", "0"])
def test_seconds_must_be_a_real_number_above_zero(seconds, capsys):
    assert bs.main(["scan", "--seconds", seconds]) == 2
    assert "above 0" in capsys.readouterr().err


def test_a_bluetooth_failure_prints_its_kind_and_never_the_address(fake, monkeypatch, capsys):
    class Boom(FakeClient):
        async def __aenter__(self):
            raise OSError(f"could not connect to {ADDR}")
    fake.BleakClient = Boom
    monkeypatch.setattr(bs, "_bleak", lambda: fake)
    assert bs.main(["watch", "TP930", "--seconds", "0.01"]) == 1
    err = capsys.readouterr().err
    assert "OSError" in err and ADDR not in err


def test_what_was_heard_is_kept_when_watch_is_cut_short(fake):
    kept: list = []

    async def go():
        t = asyncio.create_task(bs.watch("TP930", 60, bs.Labels(), bleak=fake, say=lambda *_: None, records=kept))
        await asyncio.sleep(0.2)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
    asyncio.run(go())
    assert [r["hex"] for r in kept if r["char"] == FFF2] == ["300f5d0f00020702070196020400"]


def test_a_name_the_console_cannot_show_is_replaced_not_a_crash():
    import io
    buf = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    bs.say_safely("Kitchen \u2603 probe", buf)
    buf.flush()
    assert buf.buffer.getvalue().decode("cp1252").strip() == "Kitchen ? probe"


# ------------------------------------------------------------------ review of #267 by the maintainer: keep the log

def test_a_characteristic_that_refuses_notifications_is_skipped_and_the_others_are_heard(fake):
    FakeClient.extra_notify, FakeClient.refuse = True, {FFF3}
    said = []
    recs = asyncio.run(bs.watch("TP930", 0, bs.Labels(), bleak=fake, say=said.append))
    assert [r["hex"] for r in recs if r["kind"] == "notify"] == ["300f5d0f00020702070196020400"]
    assert any("skipped" in x and FFF3 in x and "OSError" in x for x in said)


def test_the_log_is_saved_when_the_link_fails_while_closing(fake, monkeypatch, tmp_path, capsys):
    FakeClient.fail_on_exit = OSError(f"could not close {ADDR}")
    monkeypatch.setattr(bs, "_bleak", lambda: fake)
    out = tmp_path / "w.jsonl"
    assert bs.main(["watch", "TP930", "--seconds", "0.05", "--out", str(out)]) == 1
    saved = [json.loads(line) for line in out.read_text().splitlines()]
    assert [r["hex"] for r in saved if r["kind"] == "notify"] == ["300f5d0f00020702070196020400"]
    cap = capsys.readouterr()
    assert "OSError" in cap.err and "saved" in cap.err and ADDR not in cap.err + cap.out + out.read_text()


def test_the_log_is_saved_when_every_subscription_is_refused(fake, monkeypatch, tmp_path):
    FakeClient.refuse = {FFF2}
    monkeypatch.setattr(bs, "_bleak", lambda: fake)
    out = tmp_path / "w.jsonl"
    assert bs.main(["watch", "TP930", "--seconds", "0.05", "--out", str(out)]) == 1   # nothing heard
    assert out.exists() and out.read_text() == ""


def test_a_dropped_link_is_logged_with_its_time_and_ends_the_wait(fake):
    FakeClient.drop_after_frames = True
    said = []

    async def go():
        return await asyncio.wait_for(bs.watch("TP930", 60, bs.Labels(), bleak=fake, say=said.append), 5)   # not the full 60 s
    recs = asyncio.run(go())
    (drop,) = [r for r in recs if r["kind"] == "disconnect"]
    assert drop["t"] >= 0 and drop["device"].startswith("dev-") and any("disconnected after" in x for x in said)


def test_closing_the_link_ourselves_is_not_logged_as_a_drop(fake):
    FakeClient.callback_on_close = True
    said = []
    recs = asyncio.run(bs.watch("TP930", 0.2, bs.Labels(), bleak=fake, say=said.append))
    assert not [r for r in recs if r["kind"] == "disconnect"]
    assert not any("disconnected after" in x for x in said)


def test_a_disconnect_record_does_not_break_the_summary_or_the_count(fake, monkeypatch, tmp_path, capsys):
    FakeClient.drop_after_frames = True
    monkeypatch.setattr(bs, "_bleak", lambda: fake)
    assert bs.main(["watch", "TP930", "--seconds", "30", "--out", str(tmp_path / "w.jsonl")]) == 0
    out = capsys.readouterr().out
    assert "1 notification(s)" in out and "1 notifications" in out
