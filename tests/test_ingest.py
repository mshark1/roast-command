"""Tests for roastcmd.ingest.rtl433.

Fixture lines use the exact field names emitted by rtl_433's thermopro_tp12.c
("Thermopro-TP12", id, temperature_1_C, temperature_2_C, mic) and thermopro_tp11.c
("Thermopro-TP11", id, temperature_C, mic). Id 56 / 3508 come from the rtl_433_tests samples.
"""
from __future__ import annotations

import io
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from roastcmd.ingest import rtl433
from roastcmd.ingest.rtl433 import (
    Deduper,
    DiscoveryTable,
    ProbeAssignment,
    ProbeMap,
    Rtl433NotFound,
    Rtl433Source,
    build_probe_map,
    c_to_f,
    parse_line,
    parse_message,
    parse_time,
)
from roastcmd.models import ProbeRole, Reading

FIX = Path(__file__).parent / "fixtures"
SESSION = FIX / "rtl433_session.jsonl"

TP12_LINE = ('{"time" : "2026-12-24 14:00:01", "model" : "Thermopro-TP12", "id" : 56, '
             '"temperature_1_C" : 43.400, "temperature_2_C" : 24.300, "mic" : "CRC"}')
TP11_LINE = ('{"time" : "2026-12-24 14:00:03", "model" : "Thermopro-TP11", "id" : 3508, '
             '"temperature_C" : 14.300, "mic" : "CRC"}')


@pytest.fixture
def pm() -> ProbeMap:
    return ProbeMap.load(FIX / "probes.json")


# ---------------------------------------------------------------- parsing


def test_tp12_two_probes_to_fahrenheit(pm):
    rs = parse_line(TP12_LINE, pm)
    assert [r.probe_id for r in rs] == ["tp08s-1", "tp08s-2"]
    assert rs[0].temp_f == pytest.approx(110.12)
    assert rs[1].temp_f == pytest.approx(75.74)
    assert all(r.role is ProbeRole.MEAT and r.source == "rtl_433" for r in rs)
    assert all(isinstance(r, Reading) for r in rs)


def test_tp11_single_probe_ambient(pm):
    (r,) = parse_line(TP11_LINE, pm)
    assert r.probe_id == "tp07s-1"
    assert r.role is ProbeRole.AMBIENT
    assert r.temp_f == pytest.approx(57.74)


def test_timestamp_from_packet_is_aware(pm):
    (r, _) = parse_line(TP12_LINE, pm)
    assert r.t.tzinfo is not None
    assert r.t.replace(tzinfo=None) == datetime(2026, 12, 24, 14, 0, 1)


def test_relative_time_falls_back_to_received_at(pm):
    line = ('{"time" : "@0.211640s", "model" : "Thermopro-TP12", "id" : 56, '
            '"temperature_1_C" : 43.400, "temperature_2_C" : 24.300, "mic" : "CRC"}')
    recv = datetime(2026, 12, 24, 15, 0, tzinfo=timezone.utc)
    rs = parse_line(line, pm, received_at=recv)
    assert rs and all(r.t == recv for r in rs)


@pytest.mark.parametrize("value, expected_utc", [
    (1798120801.5, datetime(2026, 12, 24, 14, 0, 1, 500000, tzinfo=timezone.utc)),
    ("1798120801.500000", datetime(2026, 12, 24, 14, 0, 1, 500000, tzinfo=timezone.utc)),
    ("2026-12-24T14:00:01+0000", datetime(2026, 12, 24, 14, 0, 1, tzinfo=timezone.utc)),
    ("2026-12-24 08:00:01.000123-0600",
     datetime(2026, 12, 24, 14, 0, 1, 123, tzinfo=timezone.utc)),
])
def test_parse_time_formats(value, expected_utc):
    assert parse_time(value) == expected_utc


@pytest.mark.parametrize("value", [None, "@0.27s", "", "garbage", True])
def test_parse_time_none(value):
    assert parse_time(value) is None


@pytest.mark.parametrize("sentinel", [-20.0, 320.0, 389.5, -40.0, 500.0])
def test_unplugged_probe_dropped(pm, sentinel):
    line = json.dumps({"time": "2026-12-24 14:00:01", "model": "Thermopro-TP12", "id": 56,
                       "temperature_1_C": 50.0, "temperature_2_C": sentinel, "mic": "CRC"})
    rs = parse_line(line, pm)
    assert [r.probe_id for r in rs] == ["tp08s-1"]
    msg = parse_message(line)
    assert msg is not None and msg.temps_c == {1: 50.0, 2: None}


def test_customary_units_accepted(pm):
    # rtl_433 -C customary renames keys to *_F
    line = json.dumps({"model": "Thermopro-TP12", "id": 56,
                       "temperature_1_F": 110.12, "temperature_2_F": 75.74, "mic": "CRC"})
    rs = parse_line(line, pm, received_at=datetime.now(timezone.utc))
    assert [round(r.temp_f, 1) for r in rs] == [110.1, 75.7]


@pytest.mark.parametrize("line", [
    "",
    "\n",
    "rtl_433 version 25.12 branch master",
    "{not json",
    '{"time" : "2026-12-24 14:00:30", "enabled" : 2, "frames" : {"count" : 1}}',
    '{"model" : "Acurite-Tower", "id" : 2345, "channel" : "A", "temperature_C" : 3.4}',
    '{"model" : "LaCrosse-TX141THBv2", "id" : 91, "channel" : 0, "temperature_C" : 2.1}',
    '{"model" : "Schrader", "id" : "ABC123", "pressure_kPa" : 220}',
    # same model as the user's TP-08S but someone else's (different id)
    '{"model" : "Thermopro-TP12", "id" : 201, "temperature_1_C" : 61.2, "temperature_2_C" : 110.0}',
    "[1, 2, 3]",
])
def test_ignored_lines(pm, line):
    assert parse_line(line, pm) == []


def test_unmapped_probe_index_ignored():
    pm = ProbeMap([ProbeAssignment("Thermopro-TP12", "56", 2, "only-two", ProbeRole.AMBIENT)])
    rs = parse_line(TP12_LINE, pm)
    assert [r.probe_id for r in rs] == ["only-two"]


def test_wildcard_id_and_exact_precedence():
    pm = ProbeMap([
        ProbeAssignment("Thermopro-TP11", None, 1, "any-tp11", ProbeRole.AMBIENT),
        ProbeAssignment("Thermopro-TP11", "3508", 1, "exact-tp11", ProbeRole.MEAT),
    ])
    (r,) = parse_line(TP11_LINE, pm)
    assert r.probe_id == "exact-tp11"
    other = TP11_LINE.replace("3508", "77")
    (r,) = parse_line(other, pm)
    assert r.probe_id == "any-tp11"


def test_channel_matching():
    pm = ProbeMap([ProbeAssignment("Acurite-Tower", "2345", 1, "patio", ProbeRole.AMBIENT,
                                   channel="A")])
    line_a = '{"model":"Acurite-Tower","id":2345,"channel":"A","temperature_C":3.4}'
    line_b = '{"model":"Acurite-Tower","id":2345,"channel":"B","temperature_C":3.4}'
    assert len(parse_line(line_a, pm)) == 1
    assert parse_line(line_b, pm) == []


def test_c_to_f():
    assert c_to_f(0) == 32
    assert c_to_f(100) == 212
    assert c_to_f(47.8) == pytest.approx(118.04)


# ---------------------------------------------------------------- dedupe


def test_dedupe_within_window(pm):
    d = Deduper(window_s=4)
    assert len(parse_line(TP12_LINE, pm, deduper=d)) == 2
    assert parse_line(TP12_LINE, pm, deduper=d) == []


def test_dedupe_changed_value_not_dropped(pm):
    d = Deduper(window_s=4)
    parse_line(TP12_LINE, pm, deduper=d)
    changed = TP12_LINE.replace("43.400", "43.500")
    assert len(parse_line(changed, pm, deduper=d)) == 2


def test_dedupe_after_window_kept(pm):
    d = Deduper(window_s=4)
    t0 = datetime(2026, 12, 24, 14, 0, tzinfo=timezone.utc)
    line = TP12_LINE.replace('"time" : "2026-12-24 14:00:01", ', "")
    assert parse_line(line, pm, deduper=d, received_at=t0)
    assert parse_line(line, pm, deduper=d, received_at=t0 + timedelta(seconds=2)) == []
    # identical temp 12 s later is a genuine new reading (temps plateau)
    assert parse_line(line, pm, deduper=d, received_at=t0 + timedelta(seconds=14))


def test_dedupe_is_per_device(pm):
    d = Deduper(window_s=4)
    assert parse_line(TP12_LINE, pm, deduper=d)
    assert parse_line(TP11_LINE, pm, deduper=d)


# ---------------------------------------------------------------- probe map I/O


def test_probe_map_roundtrip(tmp_path, pm):
    out = tmp_path / "sub" / "probes.json"
    pm.save(out)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["probes"][0]["id"] == 56  # stored as int, like rtl_433 emits it
    again = ProbeMap.load(out)
    assert again.assignments == pm.assignments


def test_probe_map_merge(pm):
    newer = ProbeMap([ProbeAssignment("Thermopro-TP12", "99", 1, "tp08s-1", ProbeRole.MEAT)])
    merged = pm.merged_with(newer)
    ids = {a.probe_id: a.id for a in merged.assignments}
    assert ids == {"tp08s-1": "99", "tp08s-2": "56", "tp07s-1": "3508"}


# ---------------------------------------------------------------- source (replay)


def test_replay_session_file(pm):
    rs = list(Rtl433Source(pm, input_path=SESSION))
    got = [(r.t.strftime("%H:%M:%S"), r.probe_id, round(r.temp_f, 2)) for r in rs]
    assert got == [
        ("14:00:01", "tp08s-1", 39.74),
        ("14:00:01", "tp08s-2", 199.94),
        ("14:00:03", "tp07s-1", 201.92),
        ("14:00:13", "tp08s-1", 39.92),
        ("14:00:13", "tp08s-2", 199.94),
        ("14:00:15", "tp07s-1", 201.92),   # same value but 12 s later: kept
        ("14:00:25", "tp08s-1", 40.1),     # probe 2 unplugged (-20.0 C)
        ("14:00:37", "tp08s-1", 40.28),    # probe 2 open (389.5 C)
    ]


def test_replay_stream_and_callback(pm):
    stream = io.StringIO(SESSION.read_text(encoding="utf-8"))
    src = Rtl433Source(pm, input_stream=stream)
    got: list[Reading] = []
    src.run(got.append)
    assert len(got) == 8


def test_callback_exception_does_not_stop_loop(pm):
    src = Rtl433Source(pm, input_path=SESSION)
    calls = []

    def bad(r):
        calls.append(r)
        raise ValueError("boom")

    src.run(bad)
    assert len(calls) == 8


def test_unmapped_thermopro_reported(pm):
    seen = []
    list(Rtl433Source(pm, input_path=SESSION, on_unmapped=seen.append))
    assert {(m.model, m.id) for m in seen} == {("Thermopro-TP12", "201")}


def test_raw_log_written(tmp_path, pm):
    raw = tmp_path / "cook" / "rtl433_raw.jsonl"
    list(Rtl433Source(pm, input_path=SESSION, raw_log_path=raw))
    lines = raw.read_text(encoding="utf-8").splitlines()
    assert all(line.lstrip().startswith("{") for line in lines)
    assert len(lines) == 12  # every JSON line, including neighbors and stats


# ---------------------------------------------------------------- source (subprocess)


def _fake(exit_code: int = 0) -> dict:
    return dict(exe=sys.executable,
                args=[str(FIX / "fake_rtl433.py"), str(SESSION), str(exit_code)])


def test_subprocess_source(pm):
    src = Rtl433Source(pm, max_restarts=0, **_fake())
    rs = list(src)
    # Live mode stamps with receive time; the fake dumps the whole file in one instant, so the
    # TP11's identical 14:00:15 repeat lands inside the dedupe window and is dropped (8 -> 7).
    assert len(rs) == 7
    assert all(r.t.tzinfo is not None for r in rs)


def test_subprocess_restarts_after_exit(pm):
    src = Rtl433Source(pm, max_restarts=2, restart_delay_s=0, **_fake(exit_code=3))
    msgs = list(src.iter_messages())
    assert src.restarts == 2
    per_run = sum(1 for line in SESSION.read_text().splitlines() if '"model"' in line)
    assert len(msgs) == 3 * per_run


def test_subprocess_missing_exe(pm):
    src = Rtl433Source(pm, exe="definitely-not-rtl_433-xyz")
    with pytest.raises(Rtl433NotFound):
        list(src)


def test_start_stop_background(pm):
    src = Rtl433Source(pm, max_restarts=None, restart_delay_s=0.05, **_fake())
    got: list[Reading] = []
    th = src.start(got.append)
    deadline = datetime.now() + timedelta(seconds=20)
    while len(got) < 7 and datetime.now() < deadline:
        th.join(0.05)
    src.stop(timeout=10)
    assert not th.is_alive()
    assert len(got) >= 7


# ---------------------------------------------------------------- discover


def _table() -> DiscoveryTable:
    table = DiscoveryTable()
    for msg, t in Rtl433Source(ProbeMap(), input_path=SESSION).iter_messages():
        table.add(msg, t)
    return table


def test_discovery_table_only_thermopro():
    table = _table()
    assert set(table.devices) == {("Thermopro-TP12", "56", None),
                                  ("Thermopro-TP12", "201", None),
                                  ("Thermopro-TP11", "3508", None)}
    text = table.render()
    assert "unplugged" in text  # id 56 probe 2's latest packet is the 389.5 C sentinel
    assert "Thermopro-TP11" in text and "3508" in text


def test_build_probe_map_auto():
    table = DiscoveryTable()
    src = Rtl433Source(ProbeMap(), input_stream=io.StringIO(TP12_LINE + "\n" + TP11_LINE + "\n"))
    for msg, t in src.iter_messages():
        table.add(msg, t)
    pm = build_probe_map(table, interactive=False)
    got = {(a.model, a.id, a.probe): (a.probe_id, a.role) for a in pm.assignments}
    assert got == {
        ("Thermopro-TP11", "3508", 1): ("tp07s-1", ProbeRole.AMBIENT),
        ("Thermopro-TP12", "56", 1): ("tp08s-1", ProbeRole.MEAT),
        ("Thermopro-TP12", "56", 2): ("tp08s-2", ProbeRole.MEAT),
    }


def test_build_probe_map_interactive():
    table = DiscoveryTable()
    src = Rtl433Source(ProbeMap(), input_stream=io.StringIO(TP12_LINE + "\n" + TP11_LINE + "\n"))
    for msg, t in src.iter_messages():
        table.add(msg, t)
    # devices are visited sorted by (model, id): TP11 3508, then TP12 56 probe 1, probe 2
    answers = iter([
        "", "", "oven air",            # TP11: accept defaults
        "skip",                        # TP12 probe 1: skip
        "deep", "meat", "center",      # TP12 probe 2
    ])
    pm = build_probe_map(table, interactive=True, ask=lambda _: next(answers), say=lambda _: None)
    got = [(a.probe_id, a.role, a.probe, a.label) for a in pm.assignments]
    assert got == [("tp07s-1", ProbeRole.AMBIENT, 1, "oven air"),
                   ("deep", ProbeRole.MEAT, 2, "center")]


def test_build_probe_map_asks_again_for_a_name_already_used():
    """Two transmitters of one model (two ovens): typing rib-1 twice must not save two rib-1s."""
    table = DiscoveryTable()
    src = Rtl433Source(ProbeMap(), input_stream=io.StringIO(TP12_LINE + "\n" + TP11_LINE + "\n"))
    for msg, t in src.iter_messages():
        table.add(msg, t)
    said = []
    answers = iter([
        "air-rib", "", "oven air",     # TP11
        "rib-1", "", "",               # TP12 probe 1
        "rib-1", "air-rib", "rib-2", "", "",   # TP12 probe 2: two names already used, then a new one
    ])
    pm = build_probe_map(table, interactive=True, ask=lambda _: next(answers), say=said.append)
    assert [a.probe_id for a in pm.assignments] == ["air-rib", "rib-1", "rib-2"]
    assert sum("already used" in x for x in said) == 2


def test_probe_map_with_a_name_used_twice_is_refused(tmp_path, pm):
    d = pm.to_dict()
    d["probes"][1]["probe_id"] = d["probes"][0]["probe_id"]
    f = tmp_path / "probes.json"
    f.write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(ValueError, match="'tp08s-1' is used twice"):
        ProbeMap.load(f)


def test_discover_cli_replay_auto(tmp_path, capsys):
    out = tmp_path / "probes.json"
    rc = rtl433.main(["discover", "--input", str(SESSION), "--auto", "--seconds", "5",
                      "--print-every", "100", "--out", str(out)])
    assert rc == 0
    pm = ProbeMap.load(out)
    # the neighbor's TP-08 (id 201) is heard too; auto mode maps everything it hears, so the
    # user must confirm in the printed table. Our own devices are present:
    keys = {(a.model, a.id, a.probe) for a in pm.assignments}
    assert {("Thermopro-TP12", "56", 1), ("Thermopro-TP12", "56", 2),
            ("Thermopro-TP11", "3508", 1)} <= keys
    assert "Wrote" in capsys.readouterr().out


def test_replay_cli(capsys):
    rc = rtl433.main(["replay", "--input", str(SESSION), "--map", str(FIX / "probes.json")])
    assert rc == 0
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    assert len(lines) == 8 and lines[0]["probe_id"] == "tp08s-1"


# ---------------------------------------------------------------- battery-change auto-relink
import json as _json
from datetime import datetime as _dt, timedelta as _td

from roastcmd.ingest.rtl433 import AutoRelinker, ProbeMap as _PM, Rtl433Source as _Src


def _relink_map():
    return _PM.from_dict({"version": 1, "probes": [
        {"model": "Thermopro-TP12", "id": 53, "probe": 1, "probe_id": "tp08s-1", "role": "meat"},
        {"model": "Thermopro-TP12", "id": 53, "probe": 2, "probe_id": "tp08s-2", "role": "meat"},
        {"model": "Thermopro-TP11", "id": 1912, "probe": 1, "probe_id": "tp07s-1", "role": "ambient"},
    ]})


def _tp12(t, dev_id, t1, t2):
    return _json.dumps({"time": t.strftime("%Y-%m-%dT%H:%M:%S.000000"), "model": "Thermopro-TP12",
                        "id": dev_id, "temperature_1_C": t1, "temperature_2_C": t2, "mic": "CRC"})


def _tp11(t, dev_id, c):
    return _json.dumps({"time": t.strftime("%Y-%m-%dT%H:%M:%S.000000"), "model": "Thermopro-TP11",
                        "id": dev_id, "temperature_C": c, "mic": "CRC"})


def _run(lines, pm, tmp_path=None, **kw):
    import io
    events = []
    rl = AutoRelinker(pm, save_path=(tmp_path / "probes.json") if tmp_path else None,
                      on_relink=lambda m, o, n: events.append((m, o, n)), **kw)
    src = _Src(pm, input_stream=io.StringIO("\n".join(lines) + "\n"), relinker=rl)
    return list(src), events


T0 = _dt(2026, 12, 13, 14, 0, 0)


def test_relink_after_battery_change_mid_cook(tmp_path):
    pm = _relink_map()
    lines = [_tp12(T0 + _td(seconds=12 * i), 53, 40.0, 41.0) for i in range(5)]
    # batteries swapped: silent 3 min, then a new id with continuous temperatures
    lines += [_tp12(T0 + _td(minutes=4, seconds=12 * i), 118, 40.5, 41.5) for i in range(4)]
    readings, events = _run(lines, pm, tmp_path)
    assert events == [("Thermopro-TP12", "53", "118")]
    assert sum(r.probe_id == "tp08s-1" for r in readings) >= 5 + 3
    saved = _json.loads((tmp_path / "probes.json").read_text())
    assert {p["id"] for p in saved["probes"] if p["model"] == "Thermopro-TP12"} == {118}
    assert {p["id"] for p in saved["probes"] if p["model"] == "Thermopro-TP11"} == {1912}


def test_no_relink_while_ours_is_still_transmitting():
    pm = _relink_map()
    lines = []
    for i in range(20):  # ours and a neighbor's, interleaved for 4 minutes
        lines.append(_tp12(T0 + _td(seconds=12 * i), 53, 40.0, 41.0))
        lines.append(_tp12(T0 + _td(seconds=12 * i + 3), 200, 90.0, 95.0))
    readings, events = _run(lines, pm)
    assert events == []
    assert all(r.temp_f < 110 for r in readings)


def test_no_relink_when_temperature_would_jump():
    pm = _relink_map()
    lines = [_tp12(T0 + _td(seconds=12 * i), 53, 45.0, 45.0) for i in range(5)]
    # ours dies; a neighbor's smoker probe at 100 C shows up
    lines += [_tp12(T0 + _td(minutes=4, seconds=12 * i), 77, 100.0, 120.0) for i in range(5)]
    readings, events = _run(lines, pm)
    assert events == []


def test_no_relink_when_two_unknown_transmitters():
    pm = _relink_map()
    lines = []
    for i in range(15):  # stale map at startup, two unknown TP12s on the air
        lines.append(_tp12(T0 + _td(seconds=12 * i), 118, 21.0, 21.0))
        lines.append(_tp12(T0 + _td(seconds=12 * i + 4), 119, 22.0, 22.0))
    readings, events = _run(lines, pm)
    assert events == [] and readings == []


def test_relink_at_startup_with_stale_map_needs_silence_and_two_packets():
    pm = _relink_map()
    lines = [_tp11(T0 + _td(seconds=15 * i), 700, 21.0) for i in range(12)]  # 0..165 s
    readings, events = _run(lines, pm)
    assert events == [("Thermopro-TP11", "1912", "700")]
    first = min(r.t for r in readings)
    assert first >= T0.astimezone() + _td(seconds=120)


def test_one_burst_counts_as_one_transmission():
    pm = _relink_map()
    t = T0 + _td(minutes=5)
    lines = [_tp11(T0, 1912, 21.0)] + [_tp11(t, 701, 21.0)] * 3  # one burst, 3 events
    readings, events = _run(lines, pm)
    assert events == []


# --------------------------------------------------------------------------------------
# Signal level (-M level, #48)
# --------------------------------------------------------------------------------------

def _tp12_line(**extra):
    return {"time": "2026-12-24T14:00:00.000000-08:00", "model": "Thermopro-TP12", "id": 35,
            "temperature_1_C": 21.0, "temperature_2_C": 22.5, **extra}


def test_default_args_ask_for_signal_level():
    args = list(rtl433.DEFAULT_ARGS)
    assert any(a == "-M" and b == "level" for a, b in zip(args, args[1:]))


def test_signal_level_is_parsed_when_present():
    msg = parse_message(_tp12_line(rssi=-9.1, snr=22.4, noise=-31.5, mod="ASK"))
    assert msg.signal == rtl433.Signal(scale="dbfs", rssi_db=-9.1, snr_db=22.4, noise_db=-31.5)


@pytest.mark.parametrize("extra", [{}, {"rssi": "strong"}, {"rssi": True}, {"rssi": float("nan")}])
def test_no_usable_signal_level_means_none(extra):
    msg = parse_message(_tp12_line(**extra))
    assert msg is not None and msg.signal is None


def test_partial_signal_level_keeps_what_is_there():
    assert parse_message(_tp12_line(snr=12)).signal == rtl433.Signal(scale="dbfs", snr_db=12.0)


def test_readings_carry_the_signal_and_dedupe_ignores_it():
    pm = ProbeMap([ProbeAssignment("Thermopro-TP12", "35", 1, "tp08s-1", ProbeRole.MEAT),
                   ProbeAssignment("Thermopro-TP12", "35", 2, "tp08s-2", ProbeRole.MEAT)])
    t = datetime(2026, 12, 24, 22, tzinfo=timezone.utc)
    msg = parse_message(_tp12_line(rssi=-9.1, snr=22.4, noise=-31.5))
    rs = rtl433.message_to_readings(msg, pm, t)
    assert [r.signal.rssi_db for r in rs] == [-9.1, -9.1]
    d = Deduper()
    assert not d.is_duplicate(msg, t)
    weaker = parse_message(_tp12_line(rssi=-20.0, snr=8.0, noise=-28.0))
    assert d.is_duplicate(weaker, t + timedelta(seconds=1))  # same payload, other levels


# --------------------------------------------------------------------------------------
# TP-829B (915 MHz, 4 probes) and band hopping
# --------------------------------------------------------------------------------------

from roastcmd import spikes as _spikes
from roastcmd.engine import STALE_AFTER as _STALE_AFTER
from roastcmd.oven import CHECK_STALE_DEFAULT_MIN as _CHECK_STALE_MIN

# Heard from a real TP-829B on 2026-12-20 (rtl_433 25.12, -R 259 -M level).
TP829B_LINE = ('{"time":"2026-12-20T15:00:50","model":"ThermoPro-TP829b","id":5,"display_u":"Fahrenheit",'
               '"temperature_1_C":21.2,"temperature_2_C":21.5,"temperature_3_C":21.3,"temperature_4_C":21.3,'
               '"flags":15,"mic":"CHECKSUM","mod":"FSK","freq1":914.972,"freq2":915.028,"rssi":0.814,'
               '"snr":42.1,"noise":-42.1}')


def _tp829b_map(dev_id="5"):
    return ProbeMap([ProbeAssignment(rtl433.MODEL_TP829B, dev_id, p, f"tp829b-{p}", ProbeRole.MEAT)
                     for p in range(1, 5)])


def _hop_map():
    return ProbeMap(_tp829b_map().assignments + [
        ProbeAssignment("Thermopro-TP12", "53", 1, "tp08s-1", ProbeRole.MEAT),
        ProbeAssignment("Thermopro-TP11", "1912", 1, "tp07s-1", ProbeRole.AMBIENT),
    ])


def test_tp829b_four_probes():
    rs = parse_line(TP829B_LINE, _tp829b_map())
    assert [(r.probe_id, r.temp_f) for r in rs] == [
        ("tp829b-1", c_to_f(21.2)), ("tp829b-2", c_to_f(21.5)),
        ("tp829b-3", c_to_f(21.3)), ("tp829b-4", c_to_f(21.3))]
    assert all(r.t.tzinfo is not None and r.signal.snr_db == 42.1 for r in rs)
    assert parse_message(TP829B_LINE).is_thermopro


def test_tp829b_unplugged_probe_is_left_out_by_rtl_433():
    # thermopro_tp82xb.c omits temperature_N_C when the raw value is 0xedd (no probe)
    line = json.loads(TP829B_LINE)
    del line["temperature_2_C"], line["temperature_4_C"]
    msg = parse_message(line)
    assert msg.temps_c == {1: 21.2, 2: None, 3: 21.3, 4: None}
    assert [r.probe_id for r in parse_line(line, _tp829b_map())] == ["tp829b-1", "tp829b-3"]


def test_tp829b_all_unplugged_still_heard():
    line = {k: v for k, v in json.loads(TP829B_LINE).items() if not k.startswith("temperature")}
    msg = parse_message(line)
    assert msg is not None and msg.temps_c == {1: None, 2: None, 3: None, 4: None}
    assert parse_line(line, _tp829b_map()) == []


@pytest.mark.parametrize("bad_c", [330.5, 359.5, -50.0, 320.0])
def test_tp829b_out_of_range_dropped(bad_c):
    line = json.loads(TP829B_LINE) | {"temperature_3_C": bad_c}
    assert "tp829b-3" not in [r.probe_id for r in parse_line(line, _tp829b_map())]


def test_tp829b_discover_and_map():
    line = json.loads(TP829B_LINE)
    del line["temperature_4_C"]
    table = DiscoveryTable()
    src = Rtl433Source(ProbeMap(), input_stream=io.StringIO(json.dumps(line) + "\n" + TP12_LINE + "\n"))
    for msg, t in src.iter_messages():
        table.add(msg, t)
    text = table.render()
    assert "ThermoPro-TP829b" in text and text.count("unplugged") >= 1
    auto = build_probe_map(table, interactive=False)
    assert [(a.model, a.probe, a.probe_id, a.role) for a in auto.assignments if a.model == rtl433.MODEL_TP829B] == [
        (rtl433.MODEL_TP829B, p, f"tp829b-{p}", ProbeRole.MEAT) for p in (1, 2, 3)]  # 4 never plugged in
    answers = iter(["", "", ""] * 4 + ["skip"] * 2)
    asked = build_probe_map(table, interactive=True, ask=lambda _: next(answers), say=lambda _: None)
    assert [a.probe for a in asked.assignments if a.model == rtl433.MODEL_TP829B] == [1, 2, 3, 4]


def test_probe_map_roundtrip_tp829b(tmp_path):
    pm = _hop_map()
    pm.save(tmp_path / "p.json")
    back = ProbeMap.load(tmp_path / "p.json")
    assert back.assignments == pm.assignments
    assert len(parse_line(TP829B_LINE, back)) == 4


# ---------------------------------------------------------------- rtl_433 arguments


def _pairs(args):
    return list(zip(args, args[1:]))


def test_single_band_433_map_keeps_todays_args(pm):
    assert rtl433.radio_args(pm) == list(rtl433.DEFAULT_ARGS)
    assert rtl433.radio_args(pm, gain=49.6) == [*rtl433.DEFAULT_ARGS[:-1], "49.6"]
    assert rtl433.hop_cycle_s(rtl433.radio_args(pm)) == 0
    assert rtl433.relink_silence_s(rtl433.radio_args(pm)) == 120.0
    assert rtl433.radio_args(ProbeMap()) == list(rtl433.DEFAULT_ARGS)


def _s_after_last_f(args):
    """rtl_433 25.12 resets a 250k rate to 1 MS/s at each -f above 800 MHz read after it."""
    return args.index("-s") > max(i for i, a in enumerate(args) if a == "-f")


def test_single_band_915_map():
    args = rtl433.radio_args(_tp829b_map())
    assert args == list(rtl433.ARGS_915) and _s_after_last_f(args)
    assert ("-f", "915M") in _pairs(args) and ("-s", "250k") in _pairs(args) and "-H" not in args
    assert ("-R", "259") in _pairs(args) and ("-M", "level") in _pairs(args)
    assert ("-M", "time:iso:usec") in _pairs(args)


def test_both_bands_hop_with_915_first_and_longer():
    args = rtl433.radio_args(_hop_map())
    assert args[:10] == ["-f", "915M", "-f", "433.92M", "-H", "45", "-H", "15", "-s", "250k"]
    p = _pairs(args)
    for want in [("-s", "250k"), ("-R", "84"), ("-R", "97"), ("-R", "259"), ("-F", "json"),
                 ("-M", "time:iso:usec"), ("-M", "level"), ("-g", rtl433.HOP_GAIN)]:
        assert want in p
    assert args.count("-s") == 1 and args.count("-g") == 1 and _s_after_last_f(args)
    assert rtl433.hop_cycle_s(args) == 60
    assert rtl433.relink_silence_s(args) == 180


def test_hop_dwell_and_gain_configurable():
    args = rtl433.radio_args(_hop_map(), dwell_s=rtl433.parse_dwell("915:50, 433:20"), gain=35)
    assert args[4:8] == ["-H", "50", "-H", "20"] and ("-g", "35") in _pairs(args)
    assert rtl433.hop_cycle_s(args) == 70
    assert rtl433.parse_dwell("433:14") == {"433.92M": 14.0}
    for bad in ("915=45", "868:10", "915:0", "915:x"):
        with pytest.raises(ValueError):
            rtl433.parse_dwell(bad)


def test_hop_cycle_follows_rtl_433_rules():
    assert rtl433.hop_cycle_s(["-f", "915M", "-f", "433.92M", "-H", "30"]) == 60  # last -H reused
    assert rtl433.hop_cycle_s(["-f", "915M", "-f", "433.92M"]) == 1200  # rtl_433 default 600 s


def test_radio_service_hops_when_map_has_both_bands(tmp_path, monkeypatch):
    from roastcmd.radio import RadioService
    pfile = tmp_path / "probes.json"
    _hop_map().save(pfile)
    started = {}
    monkeypatch.setattr(Rtl433Source, "start", lambda self, cb: started.update(args=self.args))
    svc = RadioService("rtl_433", str(pfile), dwell_s={"915M": 40.0})
    try:
        svc.start(lambda r: None, watch_every_s=3600)
    finally:
        svc.stop()
    assert started["args"][:8] == ["-f", "915M", "-f", "433.92M", "-H", "40", "-H", "15"]
    assert svc.gain == float(rtl433.HOP_GAIN)
    assert svc.source.relinker.silence_s == 3 * 55


def test_discover_band_option(tmp_path):
    ns = type("NS", (), {"rtl_args": None, "band": "both", "hop": None, "input": "x", "exe": "rtl_433",
                         "no_relink": True})()
    args = rtl433._make_source(ns, ProbeMap()).args
    assert args[:4] == ["-f", "915M", "-f", "433.92M"]
    ns.band = "433"
    assert rtl433._make_source(ns, ProbeMap()).args == list(rtl433.DEFAULT_ARGS)
    ns.band = "915"
    assert rtl433._make_source(ns, ProbeMap()).args == list(rtl433.ARGS_915)


# ---------------------------------------------------------------- dedupe (#111)


def test_dedupe_lets_a_steady_fast_probe_through():
    """#111: a steady value repeated every 3 s used to be dropped for good."""
    d = Deduper(window_s=4)
    t0 = datetime(2026, 12, 20, 15, tzinfo=timezone.utc)
    msg = parse_message(TP11_LINE)
    kept = [i * 3 for i in range(100) if not d.is_duplicate(msg, t0 + timedelta(seconds=3 * i))]
    assert len(kept) == 50 and max(b - a for a, b in zip(kept, kept[1:])) == 6


def test_dedupe_tp829b_every_4_s_keeps_a_reading_every_8_s_or_better():
    pm = _tp829b_map()
    lines = [json.loads(TP829B_LINE) | {"time": f"2026-12-20T15:{i * 3.9 // 60:02.0f}:{i * 3.9 % 60:09.6f}"}
             for i in range(60)]
    src = Rtl433Source(pm, input_stream=io.StringIO("".join(json.dumps(x) + "\n" for x in lines)))
    ts = [r.t for r in src if r.probe_id == "tp829b-1"]
    assert len(ts) >= 30
    assert max((b - a).total_seconds() for a, b in zip(ts, ts[1:])) < 8


def test_dedupe_still_drops_a_split_burst():
    d = Deduper()
    t0 = datetime(2026, 12, 20, 15, tzinfo=timezone.utc)
    msg = parse_message(TP829B_LINE)
    assert not d.is_duplicate(msg, t0)
    assert d.is_duplicate(msg, t0 + timedelta(seconds=0.3))
    assert d.is_duplicate(msg, t0 + timedelta(seconds=1.2))


# ---------------------------------------------------------------- gaps from hopping


def _hop_traffic(minutes=20, lost_433_cycles=(5, 6), neighbor=False):
    """rtl_433 lines as heard while hopping 45 s on 915 MHz, then 15 s on 433 MHz.

    TP-829B id 5 every 4 s, TP-08S id 53 and TP-07S id 1912 every 12 s; only what falls in
    the matching dwell is heard. The 433 MHz packets of `lost_433_cycles` are lost too (bad luck
    twice in a row). `neighbor`: someone else's TP-08S reading like ours, heard in every dwell.
    """
    t0 = datetime(2026, 12, 20, 16, 0, 0)
    out = []
    for i in range(minutes * 60 * 10):  # 0.1 s steps
        s = i / 10
        cycle, phase = divmod(s, 60)
        on_915 = phase < 45
        stamp = (t0 + timedelta(seconds=s)).strftime("%Y-%m-%dT%H:%M:%S.%f")
        meat_c = 5.0 + s / 120  # slowly rising roast
        if on_915 and i % 40 == 0:
            out.append({"time": stamp, "model": "ThermoPro-TP829b", "id": 5,
                        **{f"temperature_{p}_C": round(meat_c + p / 10, 1) for p in range(1, 5)}})
        if not on_915 and int(cycle) not in lost_433_cycles:
            if i % 120 == 7:
                out.append({"time": stamp, "model": "Thermopro-TP12", "id": 53,
                            "temperature_1_C": round(meat_c, 1), "temperature_2_C": 320.0})
            if i % 120 == 61:
                out.append({"time": stamp, "model": "Thermopro-TP11", "id": 1912, "temperature_C": 107.0})
        if not on_915 and neighbor and i % 120 == 31:  # stronger than ours (closed oven): never lost
            out.append({"time": stamp, "model": "Thermopro-TP12", "id": 200,
                        "temperature_1_C": round(meat_c, 1), "temperature_2_C": 320.0})
    return "".join(json.dumps(x) + "\n" for x in out)


def test_hop_gaps_stay_inside_the_stale_and_spike_limits():
    """One 433 MHz dwell lost: about 2 min without that probe, inside the 3 min stale limits.
    (Two lost in a row reach 3 min: see docs/RADIO_SETUP.md.)"""
    pm = _hop_map()
    args = rtl433.radio_args(pm)
    rl = rtl433.AutoRelinker(pm, silence_s=rtl433.relink_silence_s(args))
    src = Rtl433Source(pm, input_stream=io.StringIO(_hop_traffic(lost_433_cycles=(5,))), relinker=rl)
    readings = list(src)
    f = _spikes.SpikeFilter()
    kept, dropped = [], []
    for r in readings:
        use, spike = f.push(r)
        kept += use
        dropped += [spike] if spike else []
    assert dropped == []
    by_probe = {}
    for r in kept:
        by_probe.setdefault(r.probe_id, []).append(r.t)
    assert set(by_probe) == {"tp829b-1", "tp829b-2", "tp829b-3", "tp829b-4", "tp08s-1", "tp07s-1"}
    limit = min(_STALE_AFTER, timedelta(minutes=_CHECK_STALE_MIN))
    for pid, ts in by_probe.items():
        worst = max(b - a for a, b in zip(ts, ts[1:]))
        assert worst < limit, (pid, worst)
        if pid.startswith("tp829b"):
            assert worst <= timedelta(seconds=20), (pid, worst)


def test_hop_gap_is_not_a_battery_change():
    """Ours lost in two 433 MHz dwells (a 2+ min gap) while a neighbor's TP-08S is on the air:
    the hop-aware silence keeps the relinker from taking the neighbor's."""
    pm = _hop_map()
    args = rtl433.radio_args(pm)
    events = []
    rl = rtl433.AutoRelinker(pm, silence_s=rtl433.relink_silence_s(args),
                             on_relink=lambda *e: events.append(e))
    src = Rtl433Source(pm, input_stream=io.StringIO(_hop_traffic(neighbor=True)), relinker=rl)
    list(src)
    assert events == []
    # the old fixed 2 min silence would have adopted it
    pm2 = _hop_map()
    rl2 = rtl433.AutoRelinker(pm2, on_relink=lambda *e: events.append(e))
    list(Rtl433Source(pm2, input_stream=io.StringIO(_hop_traffic(neighbor=True)), relinker=rl2))
    assert events == [("Thermopro-TP12", "53", "200")]
