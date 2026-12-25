"""The Bluetooth bridge: the TP930 frame decoder, the lines it prints, those lines through the radio's own probe map, the
connect/reconnect loop on a fake Bluetooth library, and pass-through of another program's lines."""
from __future__ import annotations

import asyncio
import io
import json
import sys
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from roastcmd import ble_bridge as bb
from roastcmd.ingest import ble_tp930 as tp
from roastcmd.ingest.rtl433 import ProbeAssignment, ProbeMap, Rtl433Source, parse_message

# real frames from a TP930: room air with probe 4 unplugged, and probe 1 in warm water
ROOM = bytes.fromhex("300f5d0f00021902340212ffffffffffff0a0140")
FFF0 = tp.SERVICE
UPDATE, UPDATE_CHAR = "0000fe59-0000-1000-8000-00805f9b34fb", "8ec90003-f315-4f60-9fb8-838830daea50"
T = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


def with_sum(body: bytes) -> bytes:
    return body + bytes([sum(body) & 0xFF]) + b"\x01\x40"


# ------------------------------------------------------------------ the decoder

def test_a_real_frame_decodes_to_four_temperatures_and_an_unplugged_probe():
    assert tp.decode_frame(ROOM) == tp.Frame((21.9, 23.4, 21.2, None), 93)


def test_the_checksum_is_the_sum_of_the_first_17_bytes():
    assert sum(ROOM[:17]) & 0xFF == ROOM[17]
    bad = bytearray(ROOM)
    bad[7] ^= 0x01
    assert tp.decode_frame(bytes(bad)) is None


@pytest.mark.parametrize("data", [b"", ROOM[:19], ROOM + b"\x00", b"\x01\x02\x0a\x04" + bytes(16)])
def test_a_frame_of_the_wrong_size_or_kind_is_ignored(data):
    assert tp.decode_frame(data) is None


def test_a_slot_that_is_not_digits_is_a_bad_frame_not_a_temperature():
    body = bytes.fromhex("300f5d0f00") + bytes.fromhex("0a07") + bytes.fromhex("ffff" * 5)   # 0x0a is not a digit
    assert tp.decode_frame(with_sum(body[:17])) is None


def test_an_empty_socket_is_none_and_prints_as_the_unplugged_value():
    f = tp.decode_frame(ROOM)
    obj = json.loads(tp.to_line("1", f, T))
    assert obj["temperature_4_C"] == tp.UNPLUGGED_C == 320.0
    assert (obj["model"], obj["id"], obj["temperature_1_C"]) == ("TP930", "1", 21.9)
    assert "rssi" not in obj and "snr" not in obj


# ------------------------------------------------------------------ through the radio's own pipeline

PM = ProbeMap([ProbeAssignment("TP930", "1", n, f"tp930-{n}", "meat" if n < 3 else "ambient") for n in (1, 2, 3, 4)])


def c(r):
    return (r.temp_f - 32) * 5 / 9


def readings(lines, probe_map=PM):
    src = Rtl433Source(probe_map, input_stream=io.StringIO("\n".join(lines) + "\n"), dedupe_window_s=0)
    return list(src)


def test_the_lines_become_readings_for_each_mapped_probe():
    rs = readings([tp.to_line("1", tp.decode_frame(ROOM), T)])
    got = {r.probe_id: c(r) for r in rs}
    assert got["tp930-1"] == pytest.approx(21.9) and got["tp930-3"] == pytest.approx(21.2)


def test_an_unplugged_probe_is_not_a_reading():
    rs = readings([tp.to_line("1", tp.decode_frame(ROOM), T)])
    assert {r.probe_id for r in rs} >= {"tp930-1", "tp930-2", "tp930-3"}
    assert all(c(r) < 300 for r in rs if r.probe_id == "tp930-4")   # whatever it does with 320 C, it is never a real 608 F


def test_the_parser_sees_the_device_and_four_probes():
    msg = parse_message(tp.to_line("1", tp.decode_frame(ROOM), T))
    assert (msg.model, msg.id) == ("TP930", "1") and set(msg.temps_c) == {1, 2, 3, 4}


def test_two_thermometers_with_their_own_ids_do_not_mix():
    pm = ProbeMap([ProbeAssignment("TP930", "1", 1, "a", "meat"), ProbeAssignment("TP930", "2", 1, "b", "meat")])
    f = tp.decode_frame(ROOM)
    other = tp.Frame((50.0, None, None, None), 93)
    rs = readings([tp.to_line("1", f, T), tp.to_line("2", other, T)], pm)
    assert {r.probe_id: round(c(r), 1) for r in rs} == {"a": 21.9, "b": 50.0}


# ------------------------------------------------------------------ the options

def test_ble_names_and_ids():
    assert bb.parse_ble(["TP930=1", "TP930-B"]) == [("TP930", "1"), ("TP930-B", "TP930-B")]


@pytest.mark.parametrize("bad", [["="], ["TP930="], ["A=1", "B=1"]])
def test_a_bad_ble_option_is_refused(bad):
    with pytest.raises(ValueError):
        bb.parse_ble(bad)


def test_the_program_wants_something_to_do(capsys):
    with pytest.raises(SystemExit):
        bb.main([])
    assert "nothing to do" in capsys.readouterr().err


def test_arguments_for_rtl433_need_rtl433(capsys):
    with pytest.raises(SystemExit):
        bb.main(["--sim", "1", "--", "-f", "433.92M"])
    assert "--rtl433" in capsys.readouterr().err


# ------------------------------------------------------------------ the connection, on a fake Bluetooth library

def services():
    return [NS(uuid=UPDATE, characteristics=[NS(uuid=UPDATE_CHAR, properties=["write", "indicate"])]),
            NS(uuid=FFF0, characteristics=[NS(uuid=tp.WRITE, properties=["read", "write"]), NS(uuid=tp.NOTIFY, properties=["read", "notify"])])]


class World:
    """One fake thermometer. `plans` is a list of what each connection does: ('frames', n) then drop, or 'fail'."""
    def __init__(self, plans):
        self.plans, self.log, self.found = list(plans), [], True


def make_bleak(world):
    class Client:
        def __init__(self, dev, timeout=None, disconnected_callback=None):
            self.services, self.cb, self.plan = services(), disconnected_callback, world.plans.pop(0) if world.plans else "hold"

        async def __aenter__(self):
            if self.plan == "fail":
                raise OSError("connection failed")
            world.log.append("connect")
            return self

        async def __aexit__(self, *a):
            world.log.append("disconnect")

        async def start_notify(self, c, cb):
            world.log.append(("subscribe", c.uuid))
            self.notify = cb

        async def write_gatt_char(self, c, data, response=True):
            world.log.append(("write", c.uuid, bytes(data)))
            if isinstance(self.plan, tuple):
                for _ in range(self.plan[1]):
                    self.notify(None, bytearray(ROOM))
                self.cb(self)   # then the link drops

    class Scanner:
        @staticmethod
        async def find_device_by_name(name, timeout=None):
            return NS(name=name) if world.found else None

        @staticmethod
        async def find_device_by_address(a, timeout=None):
            return None
    return NS(BleakClient=Client, BleakScanner=Scanner)


def run_device(world, until=0):
    out, logs, stop = [], [], asyncio.Event()

    async def go():
        task = asyncio.create_task(bb.run_device("TP930", "1", out.append, make_bleak(world), stop, logs.append, backoff=(0.01,)))
        for _ in range(200):
            await asyncio.sleep(0.01)
            if world.plans == [] and len(world.log) >= until:
                break
        stop.set()
        await asyncio.wait_for(task, 5)
    asyncio.run(go())
    return out, logs


def test_it_sends_the_handshake_to_the_one_characteristic_and_prints_what_arrives():
    world = World([("frames", 2)])
    out, logs = run_device(world, until=4)
    writes = [e for e in world.log if isinstance(e, tuple) and e[0] == "write"]
    assert writes == [("write", tp.WRITE, tp.HANDSHAKE)]
    assert world.log.index(("subscribe", tp.NOTIFY)) < world.log.index(writes[0])   # listen first, then ask
    assert len(out) == 2 and json.loads(out[0])["temperature_1_C"] == 21.9


def test_nothing_is_ever_written_to_the_update_service():
    world = World([("frames", 1), ("frames", 1), "fail", ("frames", 1)])
    run_device(world, until=12)
    assert all(e[1] != UPDATE_CHAR for e in world.log if isinstance(e, tuple) and e[0] == "write")


def test_it_connects_again_after_a_drop_and_after_a_failure():
    world = World([("frames", 1), "fail", ("frames", 1)])
    out, logs = run_device(world, until=9)
    assert world.log.count("connect") >= 2 and len(out) == 2   # the third connection just holds
    assert any("OSError" in s for s in logs) and any("reconnecting" in s for s in logs)


def test_a_thermometer_that_is_off_prints_nothing_and_says_so():
    world = World([])
    world.found = False
    out, logs = run_device(world)
    assert out == [] and any("not found" in s for s in logs)


def test_a_device_without_the_temperature_service_is_not_written_to():
    world = World([("frames", 1)])
    bleak = make_bleak(world)

    class Odd(bleak.BleakClient):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.services = [NS(uuid=UPDATE, characteristics=[NS(uuid=UPDATE_CHAR, properties=["write"])])]
    bleak.BleakClient = Odd
    out, logs, stop = [], [], asyncio.Event()

    async def go():
        t = asyncio.create_task(bb.run_device("TP930", "1", out.append, bleak, stop, logs.append, backoff=(0.01,)))
        await asyncio.sleep(0.1)
        stop.set()
        await asyncio.wait_for(t, 5)
    asyncio.run(go())
    assert not [e for e in world.log if isinstance(e, tuple) and e[0] == "write"] and any("not a TP930" in s for s in logs)


# ------------------------------------------------------------------ the simulator and pass-through

def test_the_simulator_prints_lines_the_radio_can_read_with_probe_4_unplugged():
    out, stop = [], asyncio.Event()

    async def go():
        t = asyncio.create_task(bb.run_sim("1", out.append, "rise", 50, stop))
        await asyncio.sleep(0.2)
        stop.set()
        await t
    asyncio.run(go())
    assert out and all(parse_message(l).temps_c.get(4) is None for l in out)   # the parser takes 320 C as unplugged
    assert readings(out[:3])


def test_the_dropout_scenario_goes_silent_in_the_middle():
    out, stop = [], asyncio.Event()

    async def go():
        t = asyncio.create_task(bb.run_sim("1", out.append, "dropout", 1000, stop))
        await asyncio.sleep(0.5)
        n1 = len(out)
        await asyncio.sleep(0.5)
        stop.set()
        await t
        return n1
    n1 = asyncio.run(go())   # at speed 1000, 0.5 s is 500 s of simulated time: the gap is 120 s to 420 s
    assert 0 < n1 < len(out)   # lines before the gap and after it, none for a while in between


def test_another_programs_lines_are_passed_through(capfd):
    out, stop = [], __import__("threading").Event()
    p = bb.pass_through([sys.executable, "-c", "print('{\"model\":\"X\",\"id\":1}'); print('second')"], out.append, stop)
    p.wait(5)
    for _ in range(100):
        if len(out) == 2:
            break
        asyncio.run(asyncio.sleep(0.02))
    assert out == ['{"model":"X","id":1}', "second"]


def test_when_rtl433_ends_it_is_started_again_and_nothing_else_stops(tmp_path):
    runs = tmp_path / "runs"
    script = tmp_path / "r.py"
    script.write_text(f"import pathlib; p = pathlib.Path({str(runs)!r}); p.write_text(p.read_text() + 'x' if p.exists() else 'x'); print('{{\"model\":\"X\",\"id\":1}}', flush=True)")
    out, logs, stop = [], [], asyncio.Event()

    async def go():
        t = asyncio.create_task(bb.keep_child([sys.executable, str(script)], out.append, stop, logs.append, wait=(0.05, 0.05)))
        for _ in range(200):
            await asyncio.sleep(0.05)
            if len(out) >= 3:
                break
        stop.set()
        await asyncio.wait_for(t, 5)
    asyncio.run(go())
    assert len(out) >= 3 and len(runs.read_text()) >= 3 and any("starting it again" in s for s in logs)


def test_a_missing_rtl433_is_said_and_tried_again_not_fatal():
    out, logs, stop = [], [], asyncio.Event()

    async def go():
        t = asyncio.create_task(bb.keep_child(["/nonexistent/rtl_433"], out.append, stop, logs.append, wait=(0.05, 0.05)))
        await asyncio.sleep(0.4)
        stop.set()
        await asyncio.wait_for(t, 5)
    asyncio.run(go())
    assert len([s for s in logs if "cannot start" in s]) >= 2 and out == []


def test_the_bridge_keeps_its_thermometer_when_rtl433_is_missing():
    out = []

    async def go():
        ns = NS(rtl433="/nonexistent/rtl_433", ble=[], sim=["1"], sim_scenario="rise", sim_speed=50)
        t = asyncio.create_task(bb._main(ns, [], out.append))
        await asyncio.sleep(1.0)
        n = len(out)
        await asyncio.sleep(0.5)
        assert len(out) > n                      # still printing: the simulated thermometer was not stopped by the missing program
        t.cancel()
    asyncio.run(go())


# ---------------------------------------------------------------- the bridge's own watch on rtl_433 (#266 review)
def test_a_hung_rtl433_is_ended_and_started_again_though_bluetooth_lines_keep_coming(tmp_path):
    """The server's watchdog sees only lines, and our Bluetooth lines would keep it quiet: the bridge must notice."""
    runs = tmp_path / "runs"
    script = tmp_path / "hang.py"
    script.write_text(f"import pathlib, time; p = pathlib.Path({str(runs)!r}); p.write_text(p.read_text() + 'x' if p.exists() else 'x'); "
                      "print('{\"model\":\"X\",\"id\":1}', flush=True); time.sleep(60)")
    out, logs, stop = [], [], asyncio.Event()

    async def go():
        t = asyncio.create_task(bb.keep_child([sys.executable, str(script)], out.append, stop, logs.append, wait=(0.05, 0.05), silence_s=1.0))
        for _ in range(200):
            await asyncio.sleep(0.1)
            if runs.exists() and len(runs.read_text()) >= 2:
                break
        stop.set()
        await asyncio.wait_for(t, 15)
    asyncio.run(go())
    assert len(runs.read_text()) >= 2 and any("printed nothing for 1 s" in s for s in logs)
    assert out.count('{"model":"X","id":1}') >= 2


def test_a_quiet_rtl433_that_is_not_hung_is_left_alone_while_lines_keep_coming(tmp_path):
    script = tmp_path / "chatty.py"
    script.write_text("import time\nfor _ in range(40):\n    print('{\"model\":\"X\",\"id\":1}', flush=True); time.sleep(0.2)")
    out, logs, stop = [], [], asyncio.Event()

    async def go():
        t = asyncio.create_task(bb.keep_child([sys.executable, str(script)], out.append, stop, logs.append, wait=(0.05, 0.05), silence_s=1.0))
        await asyncio.sleep(3.0)
        stop.set()
        await asyncio.wait_for(t, 15)
    asyncio.run(go())
    assert not any("printed nothing" in s for s in logs) and len(out) >= 10


def test_rtl433_is_stopped_with_the_bridge(tmp_path):
    script = tmp_path / "idle.py"
    script.write_text("import time; print('{}', flush=True); time.sleep(60)")
    out, logs, stop = [], [], asyncio.Event()
    procs = []
    real = bb.pass_through

    def spy(*a, **k):
        procs.append(real(*a, **k))
        return procs[-1]

    async def go():
        t = asyncio.create_task(bb.keep_child([sys.executable, str(script)], out.append, stop, logs.append, silence_s=None))
        await asyncio.sleep(0.8)
        stop.set()
        await asyncio.wait_for(t, 15)
    import pytest as _p
    mp = _p.MonkeyPatch()
    mp.setattr(bb, "pass_through", spy)
    try:
        asyncio.run(go())
    finally:
        mp.undo()
    assert procs and procs[0].poll() is not None            # ended, not left behind


# ---------------------------------------------------------------- a child that ends with the bridge (childguard)
class FakeKernel32:
    def __init__(self, job=123, set_ok=1, assign_ok=1):
        self.job, self.set_ok, self.assign_ok, self.calls, self.flags = job, set_ok, assign_ok, [], None

    def CreateJobObjectW(self, attrs, name):
        self.calls.append("create")
        return self.job

    def SetInformationJobObject(self, job, klass, info, size):
        self.calls.append(("set", job, klass))
        self.flags = info._obj.Basic.LimitFlags
        return self.set_ok

    def AssignProcessToJobObject(self, job, handle):
        self.calls.append(("assign", job, handle))
        return self.assign_ok

    def CloseHandle(self, h):
        self.calls.append(("close", h))


def test_on_windows_the_child_is_put_in_a_job_that_kills_it_when_the_bridge_ends(monkeypatch):
    from roastcmd import childguard
    monkeypatch.setattr(childguard, "_JOB", None)
    k = FakeKernel32()
    assert childguard.tie_to_parent(NS(_handle=456), k) is True
    assert k.flags == 0x2000                                  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    assert k.calls == ["create", ("set", 123, 9), ("assign", 123, 456)]
    childguard.tie_to_parent(NS(_handle=789), k)               # a second child reuses the one job
    assert k.calls[3:] == [("assign", 123, 789)]


@pytest.mark.parametrize("kernel32", [FakeKernel32(job=0), FakeKernel32(set_ok=0), FakeKernel32(assign_ok=0)])
def test_a_job_the_system_refuses_leaves_the_child_untied_not_broken(monkeypatch, kernel32):
    from roastcmd import childguard
    monkeypatch.setattr(childguard, "_JOB", None)
    assert childguard.tie_to_parent(NS(_handle=1), kernel32) is False


def test_off_windows_the_guard_does_nothing(monkeypatch):
    from roastcmd import childguard
    monkeypatch.setattr(childguard.sys, "platform", "darwin")
    assert childguard.tie_to_parent(NS(_handle=1)) is False


def test_an_rtl433_that_never_prints_is_not_called_hung(tmp_path):
    """Like the server's watch: rtl_433 prints nothing until a transmitter is on. That is idle, not hung."""
    script = tmp_path / "idle.py"
    script.write_text("import time; time.sleep(60)")
    out, logs, stop = [], [], asyncio.Event()

    async def go():
        t = asyncio.create_task(bb.keep_child([sys.executable, str(script)], out.append, stop, logs.append, wait=(0.05, 0.05), silence_s=0.5))
        await asyncio.sleep(2.5)
        stop.set()
        await asyncio.wait_for(t, 15)
    asyncio.run(go())
    assert not any("printed nothing" in s or "starting it again" in s for s in logs) and out == []
