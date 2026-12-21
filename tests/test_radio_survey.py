"""radio_survey: per-transmitter numbers and the before/after comparison, on made-up captures."""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone

from roastcmd import radio_survey as rs

T0 = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)


def line(t: float, model="Thermopro-TP12", dev_id=56, snr=20.0, rssi=-10.0, **extra) -> str:
    obj = {"time": (T0 + timedelta(seconds=t)).isoformat(timespec="microseconds"), "model": model, "id": dev_id,
           "temperature_1_C": 40.0, "temperature_2_C": 60.0, "mic": "CRC", "rssi": rssi, "snr": snr, "noise": rssi - snr}
    obj.update(extra)
    return json.dumps(obj)


def capture(devices: dict, minutes=20, seed=1, drop: float = 0.0, snr_shift: float = 0.0) -> list[str]:
    """devices: {id: (model, interval_s, snr)}. Each sends every interval_s with a little jitter."""
    rnd = random.Random(seed)
    out = []
    for dev_id, (model, every, snr) in devices.items():
        t = rnd.uniform(0, every)
        while t < minutes * 60:
            if rnd.random() >= drop:
                out.append(line(t, model, dev_id, snr=snr + snr_shift + rnd.uniform(-1, 1)))
            t += every + rnd.uniform(-0.5, 0.5)
    return out


def stats_of(lines):
    packets, skipped = rs.read_packets(lines)
    return rs.device_stats(packets), packets, skipped


def test_reports_rate_gaps_and_signal():
    stats, _, _ = stats_of(capture({56: ("Thermopro-TP12", 12, 22.0)}))
    s = next(iter(stats.values()))
    assert 4.5 < s.per_min < 5.5
    assert 11 < s.median_gap_s < 13
    assert 20 < s.snr_med < 24
    assert s.missed == 0
    assert s.probes[1][0] == 40.0 and s.probes[2][1] == 60.0


def test_repeats_of_one_burst_count_once():
    ls = [line(0.0), line(0.1), line(0.2), line(12.0), line(12.1)]
    stats, packets, _ = stats_of(ls)
    assert len(packets) == 2 and next(iter(stats.values())).packets == 2


def test_a_missing_stretch_counts_as_lost_packets():
    ls = [line(t) for t in list(range(0, 120, 12)) + list(range(180, 300, 12))]   # 72 s of silence after the packet at 108 s
    s = next(iter(stats_of(ls)[0].values()))
    assert s.missed == 5 and 71 < s.longest_gap_s < 73


def test_unplugged_jacks_are_counted_apart_from_temperatures():
    ls = [line(t, temperature_2_C=320.0) for t in range(0, 100, 12)]
    s = next(iter(stats_of(ls)[0].values()))
    assert s.unplugged[2] == len(ls) and 2 not in s.probes


def test_minus_20_c_is_a_bad_reading_not_minus_4_f():
    ls = [line(t, temperature_2_C=-20.0) for t in range(0, 100, 12)]
    stats, _, _ = stats_of(ls)
    s = next(iter(stats.values()))
    assert s.unplugged[2] == len(ls) and 2 not in s.probes
    text = rs.format_survey(stats, {})
    assert "-4 F" not in text and "bad reading" in text


def test_lines_without_a_usable_time_are_skipped_and_counted():
    ls = [line(0), '{"model": "Thermopro-TP12", "id": 1, "time": "@0.2s", "temperature_1_C": 20}', "not json", '{"count": 3}']
    stats, packets, skipped = stats_of(ls)
    assert len(packets) == 1 and skipped == 3
    assert "skipped" in rs.format_survey(stats, {}, skipped)
    assert "No packets found" in rs.format_survey({}, {}, 4)


def test_close_sends_from_two_transmitters_are_counted_as_overlaps():
    ls = [line(t, dev_id=1) for t in (0, 12, 24)] + [line(t + 0.2, dev_id=2) for t in (0, 12)] + [line(30, dev_id=2)]
    _, packets, _ = stats_of(ls)
    pairs = rs.overlaps(packets)
    assert sum(pairs.values()) == 2


def test_comparison_passes_when_nothing_changes():
    base = {56: ("Thermopro-TP12", 12, 22.0), 3508: ("Thermopro-TP11", 15, 18.0)}
    lines, flagged = rs.compare(stats_of(capture(base, seed=1))[0], stats_of(capture(base, seed=2))[0])
    assert not flagged and all("no change" in x for x in lines[:2])


def test_comparison_flags_lost_packets_and_a_weaker_signal():
    base = {56: ("Thermopro-TP12", 12, 22.0)}
    a = stats_of(capture(base, seed=1))[0]
    b = stats_of(capture(base, seed=2, drop=0.3, snr_shift=-6.0))[0]
    lines, flagged = rs.compare(a, b)
    assert flagged and "CHECK" in lines[0] and "packets per minute fell" in lines[0] and "median snr fell" in lines[0]


def test_comparison_names_transmitters_that_are_new_or_gone_quiet():
    a = stats_of(capture({56: ("Thermopro-TP12", 12, 22.0), 7: ("Thermopro-TP11", 15, 18.0)}))[0]
    b = stats_of(capture({56: ("Thermopro-TP12", 12, 22.0), 900: ("Thermopro-TP829B", 10, 15.0)}))[0]
    lines, flagged = rs.compare(a, b)
    text = "\n".join(lines)
    assert flagged and "Only in the trial: Thermopro-TP829B #900" in text and "Only in the baseline" in text


def test_too_few_packets_is_said_not_judged():
    a = stats_of([line(t) for t in range(0, 60, 12)])[0]
    lines, flagged = rs.compare(a, a)
    assert "too few packets" in lines[0]
    assert not flagged


def test_a_quiet_neighbour_is_not_flagged_but_a_real_probe_is():
    mine = ("Thermopro-TP12", 12, 22.0)
    base = stats_of(capture({56: mine, 7: ("Thermopro-TP11", 600, 18.0)}))[0]   # 7 heard only twice
    trial = stats_of(capture({56: mine}, seed=2))[0]
    lines, flagged = rs.compare(base, trial)
    assert not flagged and "Only in the baseline" in "\n".join(lines)
    base = stats_of(capture({56: mine, 7: ("Thermopro-TP11", 15, 18.0)}))[0]
    assert rs.compare(base, trial)[1]


def test_overlap_lines_name_the_channel():
    ls = [line(t, dev_id=5, channel=1) for t in (0, 12)] + [line(t + 0.2, dev_id=5, channel=2) for t in (0, 12)]
    _, packets, _ = stats_of(ls)
    text = rs.format_survey(rs.device_stats(packets), rs.overlaps(packets))
    assert "#5 ch1 and Thermopro-TP12 #5 ch2" in text


def test_main_reads_files_and_sets_the_exit_code(tmp_path, capsys):
    base, good, bad = tmp_path / "b.jsonl", tmp_path / "g.jsonl", tmp_path / "x.jsonl"
    dev = {56: ("Thermopro-TP12", 12, 22.0)}
    base.write_text("\n".join(capture(dev, seed=1)), encoding="utf-8")
    good.write_text("\n".join(capture(dev, seed=2)), encoding="utf-8")
    bad.write_text("\n".join(capture(dev, seed=3, drop=0.4)), encoding="utf-8")
    assert rs.main([str(base)]) == 0
    assert rs.main([str(base), str(good)]) == 0
    assert rs.main([str(base), str(bad)]) == 1
    assert rs.main([str(tmp_path / "missing.jsonl")]) == 2
    assert "COMPARISON" in capsys.readouterr().out


def test_no_packets_found_exits_1(tmp_path):
    f = tmp_path / "empty.jsonl"
    f.write_text('{"count": 3}\n', encoding="utf-8")
    assert rs.main([str(f)]) == 1


def test_a_utf8_bom_does_not_lose_the_first_line(tmp_path):
    f = tmp_path / "bom.jsonl"
    f.write_text("\n".join([line(0), line(12)]), encoding="utf-8-sig")
    packets, skipped = rs._read(str(f))
    assert len(packets) == 2 and skipped == 0


def test_a_utf16_file_is_named_as_such(tmp_path, capsys):
    f = tmp_path / "ps.jsonl"
    f.write_text("\n".join([line(0), line(12)]), encoding="utf-16")
    assert rs.main([str(f)]) == 2
    err = capsys.readouterr().err
    assert "UTF-16" in err and "-F json:file.jsonl" in err and "time:iso:usec" not in err
