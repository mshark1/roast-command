"""Tests for roastcmd.ingest.rtl433.

Fixture lines use the exact field names emitted by rtl_433's thermopro_tp12.c
("Thermopro-TP12", id, temperature_1_C, temperature_2_C, mic) and thermopro_tp11.c
("Thermopro-TP11", id, temperature_C, mic). Id 56 / 3508 come from the rtl_433_tests samples.
"""
from __future__ import annotations

import io
import json
import logging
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
    setup_logging,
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


def test_dedupe_steady_value_faster_than_window_still_gets_through(pm):
    # Issue #111: a steady value repeated every 3 s must not be dropped forever.
    d = Deduper(window_s=4)
    t0 = datetime(2026, 12, 24, 14, 0, tzinfo=timezone.utc)
    line = TP12_LINE.replace('"time" : "2026-12-24 14:00:01", ', "")
    kept = [s for s in range(0, 180, 3)
            if parse_line(line, pm, deduper=d, received_at=t0 + timedelta(seconds=s))]
    assert kept == list(range(0, 180, 6))  # one reading per window: 0, 6, 12, ...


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


def test_a_silent_rtl433_is_killed_and_restarted(pm, caplog):
    # #142: the dongle failed on USB and rtl_433 kept running without printing; nothing noticed for 24 minutes
    src = Rtl433Source(pm, max_restarts=1, restart_delay_s=0, silence_timeout_s=1.0,
                       **_fake(exit_code=0) | {"args": _fake()["args"] + ["hang"]})
    with caplog.at_level("WARNING", logger="roastcmd.ingest.rtl433"):
        msgs = list(src.iter_messages())
    per_run = sum(1 for line in SESSION.read_text().splitlines() if '"model"' in line)
    assert len(msgs) == 2 * per_run       # readings resumed after the restart
    assert src.restarts == 1              # the watchdog counts towards max_restarts
    assert src.watchdog_restarts == 2     # told apart from a crash, for the radio's notice (#144); the fake hangs on both runs
    assert any("printed nothing" in r.getMessage() for r in caplog.records)


def test_rtl433_that_keeps_printing_is_never_restarted(pm):
    # a line every 0.15 s for about 2 s, with a 1 s limit: while lines keep coming, no restart
    src = Rtl433Source(pm, max_restarts=0, restart_delay_s=0, silence_timeout_s=1.0,
                       **_fake() | {"args": _fake()["args"] + ["drip"]})
    msgs = list(src.iter_messages())
    per_run = sum(1 for line in SESSION.read_text().splitlines() if '"model"' in line)
    assert len(msgs) == per_run
    assert src.restarts == 0 and src.watchdog_restarts == 0


def test_a_radio_that_has_printed_nothing_yet_is_left_alone(pm, caplog):
    # the server starts the radio before any probe is on; with only the ThermoPro decoders, silence is normal then
    src = Rtl433Source(pm, max_restarts=0, restart_delay_s=0, silence_timeout_s=0.5,
                       **_fake() | {"args": _fake()["args"] + ["quiet"]})
    with caplog.at_level("WARNING", logger="roastcmd.ingest.rtl433"):
        assert list(src.iter_messages()) == []
    assert not any("printed nothing" in r.getMessage() for r in caplog.records)   # it ran its 2 s and exited by itself


def test_the_silence_watchdog_can_be_turned_off(pm):
    src = Rtl433Source(pm, silence_timeout_s=None, max_restarts=0, **_fake())
    assert len(list(src.iter_messages())) > 0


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


# ---------------------------------------------------------------- log lines (#143)


def _first_word_time(line: str) -> datetime:
    t = datetime.fromisoformat(line.split(" ", 1)[0])
    assert t.tzinfo is not None, line
    return t


@pytest.fixture
def timestamped_log():
    """A buffer the `roastcmd` loggers write to; conftest puts the logger back afterwards."""
    buf = io.StringIO()
    setup_logging(logging.INFO, logger="roastcmd", stream=buf)
    return buf


def test_log_lines_start_with_a_timezone_aware_time(timestamped_log):
    before = datetime.now(timezone.utc)
    logging.getLogger("roastcmd.ingest.rtl433").warning("rtl_433 exited with code %s", 3)
    line = timestamped_log.getvalue().strip()
    assert " WARNING rtl_433 exited with code 3" in line
    assert abs((_first_word_time(line) - before).total_seconds()) < 5


def test_setup_logging_twice_does_not_double_lines(timestamped_log):
    setup_logging(logging.INFO, logger="roastcmd", stream=timestamped_log)
    logging.getLogger("roastcmd.ingest.rtl433").info("once")
    assert timestamped_log.getvalue().count("once") == 1


def test_restart_warnings_carry_the_time(pm, timestamped_log):
    src = Rtl433Source(pm, max_restarts=1, restart_delay_s=0, **_fake(exit_code=3))
    list(src.iter_messages())
    lines = timestamped_log.getvalue().splitlines()
    started = [x for x in lines if " INFO started rtl_433" in x]
    exited = [x for x in lines if " WARNING rtl_433 exited with code 3" in x]
    assert len(started) == 2 and len(exited) == 2
    assert all(_first_word_time(x) for x in started + exited)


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


def _run(lines, pm, tmp_path=None, answer=None, **kw):
    """Replay ``lines``. Returns (readings, proposals as (model, old id, new id)). ``answer``
    "yes" / "no" answers each proposal at once, as a person tapping Accept / Not mine would."""
    import io
    events = []

    def propose(m, o, n, detail):
        events.append((m, o, n))
        if answer is not None:
            (rl.accept if answer == "yes" else rl.reject)(m, o, n)

    rl = AutoRelinker(pm, save_path=(tmp_path / "probes.json") if tmp_path else None,
                      on_propose=propose, **kw)
    src = _Src(pm, input_stream=io.StringIO("\n".join(lines) + "\n"), relinker=rl)
    return list(src), events


T0 = _dt(2026, 12, 13, 14, 0, 0)


def test_relink_after_battery_change_mid_cook(tmp_path):
    pm = _relink_map()
    warnings = []
    lines = [_tp12(T0 + _td(seconds=12 * i), 53, 40.0, 41.0) for i in range(5)]
    # batteries swapped: a new id with continuous temperatures from 4 min on; it is adopted once
    # the old id has been silent for 10 min and the new one has sent 6 transmissions
    lines += [_tp12(T0 + _td(minutes=4, seconds=12 * i), 118, 40.5, 41.5) for i in range(60)]
    readings, events = _run(lines, pm, tmp_path, answer="yes", on_warning=warnings.append)
    assert events == [("Thermopro-TP12", "53", "118")] and warnings == []
    assert sum(r.probe_id == "tp08s-1" for r in readings) >= 5 + 3
    assert all(r.t >= T0.astimezone() + _td(seconds=48 + 600) for r in readings
               if r.probe_id == "tp08s-1" and r.temp_f > 104.5)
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


def test_no_relink_at_startup_when_the_mapped_id_was_never_heard():
    # #102 review: with nothing to check temperatures against, a stale map is not followed
    pm = _relink_map()
    warnings = []
    lines = [_tp11(T0 + _td(seconds=15 * i), 700, 21.0) for i in range(60)]  # 15 min
    readings, events = _run(lines, pm, on_warning=warnings.append)
    assert events == [] and readings == []
    assert len(warnings) == 1 and "hasn't been heard since startup" in warnings[0]


def test_one_burst_counts_as_one_transmission():
    pm = _relink_map()
    t = T0 + _td(minutes=5)
    lines = [_tp11(T0, 1912, 21.0)] + [_tp11(t, 701, 21.0)] * 3  # one burst, 3 events
    readings, events = _run(lines, pm)
    assert events == []


# ---------------------------------------------------- several transmitters of one model (#99)

def _six_probe_map():
    """Two TP-08S (two meat probes each) and two TP-07S (one air probe each)."""
    return _PM.from_dict({"version": 1, "probes": [
        {"model": "Thermopro-TP12", "id": 53, "probe": 1, "probe_id": "rib-1", "role": "meat"},
        {"model": "Thermopro-TP12", "id": 53, "probe": 2, "probe_id": "rib-2", "role": "meat"},
        {"model": "Thermopro-TP12", "id": 54, "probe": 1, "probe_id": "loin-1", "role": "meat"},
        {"model": "Thermopro-TP12", "id": 54, "probe": 2, "probe_id": "loin-2", "role": "meat"},
        {"model": "Thermopro-TP11", "id": 1912, "probe": 1, "probe_id": "oven-a", "role": "ambient"},
        {"model": "Thermopro-TP11", "id": 1913, "probe": 1, "probe_id": "oven-b", "role": "ambient"},
    ]})


def _ids(pm, model):
    return {a.probe_id: a.id for a in pm.assignments if a.model == model}


def _at(seconds):
    return T0 + _td(seconds=seconds)


def test_two_tp08s_one_swaps_batteries_mid_cook(tmp_path):
    pm = _six_probe_map()
    lines = []
    for i in range(10):  # both roasts on the air: rib about 40 C, loin about 50 C
        lines.append(_tp12(_at(12 * i), 53, 40.0, 41.0))
        lines.append(_tp12(_at(12 * i + 5), 54, 50.0, 51.0))
    # the rib's transmitter goes quiet for new batteries; the loin's keeps transmitting
    for i in range(10, 90):
        lines.append(_tp12(_at(12 * i + 5), 54, 50.5, 51.5))
        if i >= 25:  # back 3 min later under a new id, carrying on from 40/41 C
            lines.append(_tp12(_at(12 * i), 118, 40.5, 41.5))
    readings, events = _run(lines, pm, tmp_path, answer="yes")
    assert events == [("Thermopro-TP12", "53", "118")]
    assert _ids(pm, "Thermopro-TP12") == {"rib-1": "118", "rib-2": "118", "loin-1": "54", "loin-2": "54"}
    assert sum(r.probe_id == "rib-1" and r.temp_f > 104.5 for r in readings) >= 8
    saved = _json.loads((tmp_path / "probes.json").read_text())
    assert {p["probe_id"]: p["id"] for p in saved["probes"]} == {
        "rib-1": 118, "rib-2": 118, "loin-1": 54, "loin-2": 54, "oven-a": 1912, "oven-b": 1913}


def test_two_tp08s_both_silent_and_newcomer_fits_either_is_not_adopted():
    pm = _six_probe_map()
    warnings = []
    lines = []
    for i in range(10):  # two roasts only 5 F apart: the newcomer fits both, at any margin
        lines.append(_tp12(_at(12 * i), 53, 40.0, 41.0))
        lines.append(_tp12(_at(12 * i + 5), 54, 43.0, 44.0))
    lines += [_tp12(_at(300 + 12 * i), 118, 41.5, 42.5) for i in range(60)]
    readings, events = _run(lines, pm, on_warning=warnings.append)
    assert events == []
    assert len(warnings) == 1 and "118" in warnings[0] and "could carry on from ids 53, 54" in warnings[0]
    assert _ids(pm, "Thermopro-TP12")["rib-1"] == "53"
    assert all(r.t < T0.astimezone() + _td(minutes=5) for r in readings)


def _both_silent(loin_c, newcomer_c, **kw):
    """Rib's transmitter last read 40 C (104 F), loin's ``loin_c``; both go quiet, then 3 min
    later a new id reads ``newcomer_c`` on both probes. Returns (events, warnings, probe map)."""
    pm = _six_probe_map()
    warnings = []
    lines = []
    for i in range(10):
        lines.append(_tp12(_at(12 * i), 53, 40.0, 40.0))
        lines.append(_tp12(_at(12 * i + 5), 54, loin_c, loin_c))
    lines += [_tp12(_at(300 + 12 * i), 118, newcomer_c, newcomer_c) for i in range(60)]
    _, events = _run(lines, pm, answer="yes", on_warning=warnings.append, **kw)
    return events, warnings, pm


def test_two_tp08s_both_silent_adopted_only_onto_the_clear_fit():
    # newcomer 125.6 F: 14.0 F from the loin (fits), 21.6 F from the rib (misses the 20 F limit
    # by 1.6 F, 7.6 F more than the loin's miss). Clear at the 5 F margin, not at a 10 F one.
    events, warnings, pm = _both_silent(44.2, 52.0)
    assert events == [("Thermopro-TP12", "54", "118")] and warnings == []
    assert _ids(pm, "Thermopro-TP12") == {"rib-1": "53", "rib-2": "53", "loin-1": "118", "loin-2": "118"}
    events, warnings, pm = _both_silent(44.2, 52.0, match_margin=0.5)
    assert events == [] and len(warnings) == 1


@pytest.mark.parametrize("loin_c, adopted", [
    (43.0, True),   # loin 16.2 F away, rib 21.6 F: the rib misses by 5.4 F more (just inside 5 F)
    (42.6, False),  # loin 16.9 F away, rib 21.6 F: the rib misses by 4.7 F more (just outside 5 F)
])
def test_both_silent_meat_margin_is_5_f(loin_c, adopted):
    events, warnings, _ = _both_silent(loin_c, 52.0)
    if adopted:
        assert events == [("Thermopro-TP12", "54", "118")] and warnings == []
    else:
        assert events == [] and len(warnings) == 1 and "too close to call" in warnings[0]


def test_two_silent_one_never_heard_is_not_guessed():
    pm = _six_probe_map()
    warnings = []
    # only the rib's transmitter was ever heard; the loin's never since startup
    lines = [_tp12(_at(12 * i), 53, 40.0, 41.0) for i in range(5)]
    lines += [_tp12(_at(300 + 12 * i), 118, 40.5, 41.5) for i in range(60)]
    readings, events = _run(lines, pm, on_warning=warnings.append)
    assert events == []
    assert len(warnings) == 1 and "id 54 hasn't been heard since startup" in warnings[0]


def test_neighbours_tp08s_not_adopted_while_both_of_ours_are_on_the_air():
    pm = _six_probe_map()
    lines = []
    for i in range(20):
        lines.append(_tp12(_at(12 * i), 53, 40.0, 41.0))
        lines.append(_tp12(_at(12 * i + 4), 54, 50.0, 51.0))
        lines.append(_tp12(_at(12 * i + 8), 200, 40.2, 41.2))  # neighbour, similar temps
    readings, events = _run(lines, pm)
    assert events == []
    assert _ids(pm, "Thermopro-TP12") == {"rib-1": "53", "rib-2": "53", "loin-1": "54", "loin-2": "54"}
    assert len(readings) == 20 * 4


def test_one_of_two_tp07s_air_probes_swaps_batteries(tmp_path):
    pm = _six_probe_map()
    lines = []
    for i in range(10):  # oven A at 225 F (107.2 C), oven B at 450 F (232.2 C)
        lines.append(_tp11(_at(12 * i), 1912, 107.2))
        lines.append(_tp11(_at(12 * i + 6), 1913, 232.2))
    for i in range(10, 90):
        lines.append(_tp11(_at(12 * i + 6), 1913, 230.0))
        if i >= 25:  # oven A's probe is back under a new id; the door was opened (about 50 F lower)
            lines.append(_tp11(_at(12 * i), 3001, 80.0))
    readings, events = _run(lines, pm, tmp_path, answer="yes")
    assert events == [("Thermopro-TP11", "1912", "3001")]
    assert _ids(pm, "Thermopro-TP11") == {"oven-a": "3001", "oven-b": "1913"}
    saved = _json.loads((tmp_path / "probes.json").read_text())
    assert {p["probe_id"]: p["id"] for p in saved["probes"] if p["model"] == "Thermopro-TP11"} == {
        "oven-a": 3001, "oven-b": 1913}


# Replays from the #102 review: each re-pointed a probe at the wrong transmitter on dea16b4.

def test_review_both_silent_with_stale_readings_is_not_adopted():
    # rib 104 F and loin 122 F both go quiet; 25 min later a new id reads the rib's true
    # temperature, 129 F, after a 1 F/min rise. Against the old readings it looks like the loin.
    pm = _six_probe_map()
    warnings = []
    lines = []
    for i in range(10):
        lines.append(_tp12(_at(12 * i), 53, 40.0, 40.0))
        lines.append(_tp12(_at(12 * i + 5), 54, 50.0, 50.0))
    lines += [_tp12(_at(1500 + 12 * i), 118, 53.9, 53.9) for i in range(60)]
    readings, events = _run(lines, pm, on_warning=warnings.append)
    assert events == []
    assert _ids(pm, "Thermopro-TP12") == {"rib-1": "53", "rib-2": "53", "loin-1": "54", "loin-2": "54"}
    assert len(warnings) == 1 and "too long ago to compare" in warnings[0]


def test_review_never_heard_transmitter_is_not_adopted_onto_a_neighbour():
    # the second cook's TP-08S (54) isn't switched on; a neighbour's smoker reads 194 F
    pm = _six_probe_map()
    warnings = []
    lines = []
    for i in range(75):  # 15 min
        lines.append(_tp12(_at(12 * i), 53, 40.5, 40.5))
        if i >= 5:
            lines.append(_tp12(_at(12 * i + 6), 200, 90.0, 90.0))
    readings, events = _run(lines, pm, on_warning=warnings.append)
    assert events == []
    assert not any(r.probe_id.startswith("loin") for r in readings)
    assert len(warnings) == 1 and "id 54 hasn't been heard since startup" in warnings[0]


def test_review_short_dropout_with_a_neighbour_near_its_last_value_is_not_adopted():
    # 54 drops out for 5 min while 53 keeps transmitting; a neighbour 1.4 F off 54's last
    # reading shows up during the dropout; then 54 comes back
    pm = _six_probe_map()
    lines = []
    for i in range(100):  # 20 min
        lines.append(_tp12(_at(12 * i), 53, 40.0, 40.0))
        if not 120 <= 12 * i + 5 < 420:
            lines.append(_tp12(_at(12 * i + 5), 54, 50.0, 50.0))
        if 12 * i + 8 >= 150:
            lines.append(_tp12(_at(12 * i + 8), 200, 50.8, 50.8))
    readings, events = _run(lines, pm)
    assert events == []
    assert _ids(pm, "Thermopro-TP12")["loin-1"] == "54"
    loin = [r for r in readings if r.probe_id == "loin-1"]
    assert all(r.temp_f == 122.0 for r in loin)
    assert sum(r.t > T0.astimezone() + _td(seconds=420) for r in loin) > 50


def test_review_old_id_returning_links_its_probes_back(tmp_path):
    # 53 is out of range for 12 min; a neighbour near its last value is adopted after 10 min.
    # When 53 is heard again, the rib probes go back to it and the neighbour is ignored.
    pm = _six_probe_map()
    warnings = []
    lines = []
    for i in range(120):  # 24 min
        if not 120 <= 12 * i < 840:
            lines.append(_tp12(_at(12 * i), 53, 41.0, 41.0))   # 105.8 F
        lines.append(_tp12(_at(12 * i + 4), 54, 50.0, 50.0))
        if 12 * i + 8 >= 200:
            lines.append(_tp12(_at(12 * i + 8), 118, 40.5, 40.5))  # 104.9 F
    readings, events = _run(lines, pm, tmp_path, answer="yes", on_warning=warnings.append)
    assert events == [("Thermopro-TP12", "53", "118")]
    assert len(warnings) == 1 and "id=53 is back on the air" in warnings[0]
    assert _ids(pm, "Thermopro-TP12") == {"rib-1": "53", "rib-2": "53", "loin-1": "54", "loin-2": "54"}
    after = [r for r in readings if r.probe_id == "rib-1" and r.t >= T0.astimezone() + _td(seconds=840)]
    assert after and all(r.temp_f == 105.8 for r in after)
    saved = _json.loads((tmp_path / "probes.json").read_text())
    assert {p["probe_id"]: p["id"] for p in saved["probes"] if p["model"] == "Thermopro-TP12"} == {
        "rib-1": 53, "rib-2": 53, "loin-1": 54, "loin-2": 54}

# ------------------------------------- ask before switching (decided by mshark1 on #102)

def _asking(pm, tmp_path=None, **kw):
    props, warnings = [], []
    rl = AutoRelinker(pm, save_path=(tmp_path / "probes.json") if tmp_path else None,
                      on_propose=lambda m, o, n, d: props.append((m, o, n, d)),
                      on_warning=warnings.append, **kw)
    return rl, props, warnings


def _feed(rl, pm, lines):
    import io
    return list(_Src(pm, input_stream=io.StringIO("\n".join(lines) + "\n"), relinker=rl))


def _rib_swap(start_s, end_s, rib_back_from=None):
    """Rib's TP-08S (53, 40/41 C) goes quiet at 108 s; a new id 118 (40.5/41.5 C) transmits from
    300 s; the loin's (54) transmits throughout. ``rib_back_from``: 53 is heard again from then."""
    lines = []
    for s in range(start_s, end_s, 12):
        if s < 120 or (rib_back_from is not None and s >= rib_back_from):
            lines.append(_tp12(_at(s), 53, 40.0, 41.0))
        if s >= 300:
            lines.append(_tp12(_at(s + 1), 118, 40.5, 41.5))
        lines.append(_tp12(_at(s + 5), 54, 50.0, 51.0))
    return lines


def test_battery_change_is_asked_about_and_its_readings_held():
    pm = _six_probe_map()
    rl, props, warnings = _asking(pm)
    readings = _feed(rl, pm, _rib_swap(0, 1200))
    assert [p[:3] for p in props] == [("Thermopro-TP12", "53", "118")]
    detail = props[0][3]
    assert detail["probe_ids"] == ["rib-1", "rib-2"]
    assert detail["silent_s"] >= 600 and detail["new_f"] == {"rib-1": 104.9, "rib-2": 106.7}
    assert detail["last_f"] == {"rib-1": 104.0, "rib-2": 105.8}
    assert _ids(pm, "Thermopro-TP12")["rib-1"] == "53"  # not switched on its own
    assert not any(r.probe_id.startswith("rib") and r.t > T0.astimezone() + _td(seconds=120) for r in readings)
    assert [p["new_id"] for p in rl.pending()] == ["118"] and warnings == []


def test_without_a_proposal_handler_it_only_warns():
    pm = _six_probe_map()
    warnings = []
    rl = AutoRelinker(pm, on_warning=warnings.append)
    readings = _feed(rl, pm, _rib_swap(0, 1200))
    assert len(warnings) == 1 and "Not switching on its own" in warnings[0] and "id 53" in warnings[0]
    assert _ids(pm, "Thermopro-TP12")["rib-1"] == "53"
    assert not any(r.probe_id == "rib-1" and r.temp_f > 104.5 for r in readings)


def test_accept_switches_and_releases_the_held_readings(tmp_path):
    pm = _six_probe_map()
    relinked = []
    rl, props, _ = _asking(pm, tmp_path, on_relink=lambda m, o, n: relinked.append((m, o, n)))
    _feed(rl, pm, _rib_swap(0, 1200))
    n = rl.accept("Thermopro-TP12", "53", "118")
    assert n == 2 * len(range(708, 1200, 12))  # both probes, from the question on
    assert relinked == [("Thermopro-TP12", "53", "118")]
    assert _ids(pm, "Thermopro-TP12") == {"rib-1": "118", "rib-2": "118", "loin-1": "54", "loin-2": "54"}
    saved = _json.loads((tmp_path / "probes.json").read_text())
    assert {p["probe_id"]: p["id"] for p in saved["probes"] if p["probe_id"].startswith("rib")} == {
        "rib-1": 118, "rib-2": 118}
    later = _feed(rl, pm, _rib_swap(1200, 1500))
    rib = [r for r in later if r.probe_id == "rib-1"]
    held = rib[:n // 2]
    assert [r.t for r in held] == sorted(r.t for r in held)
    assert held[0].t == T0.astimezone() + _td(seconds=709) and held[-1].t < T0.astimezone() + _td(seconds=1200)
    assert later[:n] == sorted(later[:n], key=lambda r: r.t)  # released before the next message
    assert all(r.temp_f == 104.9 for r in rib) and len(rib) > n // 2
    assert rl.pending() == []


def test_reject_drops_the_held_readings_and_ignores_the_id():
    pm = _six_probe_map()
    rl, props, _ = _asking(pm)
    _feed(rl, pm, _rib_swap(0, 1200))
    assert rl.reject("Thermopro-TP12", "53", "118") == 2 * len(range(708, 1200, 12))
    later = _feed(rl, pm, _rib_swap(1200, 2400))
    assert not any(r.probe_id.startswith("rib") for r in later)
    assert len(props) == 1 and rl.pending() == []
    assert _ids(pm, "Thermopro-TP12")["rib-1"] == "53"
    with pytest.raises(KeyError):
        rl.accept("Thermopro-TP12", "53", "118")


def test_question_is_withdrawn_when_the_old_id_comes_back():
    pm = _six_probe_map()
    rl, props, warnings = _asking(pm)
    _feed(rl, pm, _rib_swap(0, 1200))
    later = _feed(rl, pm, _rib_swap(1200, 1500, rib_back_from=1200))
    assert rl.pending() == [] and len(props) == 1
    assert len(warnings) == 1 and "id=53 is back on the air" in warnings[0] and "withdrawn" in warnings[0]
    rib = [r for r in later if r.probe_id == "rib-1"]
    assert rib and all(r.temp_f == 104.0 for r in rib)  # 53's, never 118's
    assert _ids(pm, "Thermopro-TP12")["rib-1"] == "53"
    with pytest.raises(KeyError):
        rl.accept("Thermopro-TP12", "53", "118")


def test_review_neighbour_after_12_min_silence_is_held_not_shown():
    # #102 review (22:06): 54 silent 12+ min, a neighbour within 20 F of its last reading.
    # It passes every check, so it is asked about, but its readings never reach the loin probes.
    pm = _six_probe_map()
    rl, props, _ = _asking(pm)
    lines = []
    for s in range(0, 1800, 12):
        lines.append(_tp12(_at(s), 53, 40.0, 40.0))
        if s >= 300:
            lines.append(_tp12(_at(s + 2), 200, 52.0, 52.0))  # 125.6 F vs the loin's 122 F
        if s < 120:
            lines.append(_tp12(_at(s + 5), 54, 50.0, 50.0))
    readings = _feed(rl, pm, lines)
    assert [p[:3] for p in props] == [("Thermopro-TP12", "54", "200")]
    loin = [r for r in readings if r.probe_id.startswith("loin")]
    assert loin and all(r.temp_f == 122.0 and r.t < T0.astimezone() + _td(seconds=120) for r in loin)
    assert _ids(pm, "Thermopro-TP12")["loin-1"] == "54"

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
