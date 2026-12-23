"""The cooker measurements (#135 spike) against a synthetic oven whose behaviour is known."""
import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from roastcmd.cooker_profile import Command, Profile, Run, learn, load_run, measure, predict_air
from roastcmd.oven import OvenSchedule, nominal_air

T0 = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
RATE, OVER, OFFSET, SWING, TAU, DOOR = 25.0, 60.0, 8.0, 5.0, 40.0, 0.25


def synthetic(minutes=150, sp=350.0, door=90.0, off=110.0, seed=1):
    """Cold start, overshoot, thermostat cycles, one door opening, then off. One reading every 12 s."""
    dt = 0.02             # the oven moves in fine steps; the probe reports every tenth one
    m = np.arange(0, minutes, dt)
    f = np.empty(len(m))
    t, heat, first, opened = 70.0, True, True, False
    for i, now in enumerate(m):
        if now >= off:
            heat = False
        elif first and t >= sp + OVER:
            heat = first = False
        elif not first and t >= sp + OFFSET + SWING:
            heat = False
        elif not first and t <= sp + OFFSET - SWING:
            heat = True
        t += RATE * dt if heat else -(t - 70) * (1 - np.exp(-dt / TAU))
        if now >= door and not opened:
            t, opened = t - DOOR * (t - 70), True
        f[i] = t
    m, f = m[::10], f[::10]
    f = f + np.random.default_rng(seed).normal(0, 0.3, len(f))
    commands = [Command(0.0, "setpoint", sp), Command(off, "off")]
    if door < minutes:
        commands.insert(1, Command(door, "door", sp))
    return Run("synthetic", T0, m, f, commands)


def test_recovers_a_known_oven():
    got = measure(synthetic())
    climb, hold, dip = got.climbs[0], got.holds[0], got.dips[0]
    assert climb.rate_f_per_min == pytest.approx(RATE, rel=0.05)
    assert climb.overshoot_f == pytest.approx(OVER, abs=4)
    assert not climb.cut_short
    assert hold.offset_f == pytest.approx(OFFSET, abs=1)
    assert hold.swing_f == pytest.approx(SWING, abs=1)
    assert dip.frac == pytest.approx(DOOR, abs=0.05)
    assert got.cools[-1].tau_min == pytest.approx(TAU, rel=0.05)


def test_a_radio_gap_loses_measures_but_does_not_invent_them():
    run = synthetic()
    keep = (run.m < 5) | (run.m > 105)          # the climb's end, its peak and the hold are missing
    run.m, run.f = run.m[keep], run.f[keep]
    got = measure(run)
    assert all(c.rate_f_per_min is None and c.over_min is None for c in got.climbs)
    assert got.cools[-1].tau_min == pytest.approx(TAU, rel=0.05)


def write_cook(folder, run, events, cold=True):
    folder.mkdir()
    (folder / "plan.json").write_text(json.dumps({"cold_start": cold}), encoding="utf-8")
    stamp = lambda m: (T0 + timedelta(minutes=float(m))).isoformat()  # noqa: E731
    rows = [{"t": stamp(m), "role": "ambient", "temp_f": float(f)} for m, f in zip(run.m, run.f)]
    (folder / "readings.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    rows = [{"t": stamp(m), "phase": p, "oven_setpoint_f": sp, "note": note} for m, p, sp, note in events]
    (folder / "events.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    return load_run(folder)


def test_finds_a_door_nobody_logged(tmp_path):
    run = write_cook(tmp_path / "cook", synthetic(off=150), [(0, "low_roast", 350, "")])
    assert [c.logged for c in run.commands] == [True, False]
    assert measure(run).dips[0].logged is False


def test_ignores_the_probe_once_it_leaves_with_the_roast(tmp_path):
    raw = synthetic(door=999, off=999)
    out = raw.m > 100
    raw.f[out] = 70 + 280 * np.exp(-(raw.m[out] - 100) / 5)      # on the counter, cooling fast
    run = write_cook(tmp_path / "cook", raw, [(0, "low_roast", 350, ""), (100, "rest", None, ""),
                                              (101, "sear_preheat", 500, "")])
    assert run.m[-1] < 100
    assert all(c.tau_min > 30 for c in measure(run).cools)


def test_does_not_time_a_probe_warming_up_in_a_hot_oven(tmp_path):
    run = write_cook(tmp_path / "cook", synthetic(), [(0, "low_roast", 350, "")], cold=False)
    assert measure(run).climbs[0].rate_f_per_min is None


def test_an_empty_profile_predicts_what_the_app_does_today():
    commands = [Command(0, "load", 220.0), Command(40, "setpoint", 300.0), Command(80, "setpoint", 200.0)]
    s = OvenSchedule(T0, [(T0 + timedelta(minutes=c.m), c.setpoint_f) for c in commands])
    ours = predict_air(learn([]), commands, 0, 180, 220.0)
    assert ours == pytest.approx(nominal_air(s, 180), abs=0.01)


def test_overshoot_is_read_between_the_set_points_seen():
    p = Profile(overshoot=[(200, 10), (200, 20), (300, 95)])
    assert [p.overshoot_at(sp) for sp in (170, 200, 250, 400)] == [15, 15, 55, 95]


def test_measures_the_rise_after_a_lowered_set_point():
    run = synthetic(minutes=60, door=999, off=999)
    k = np.flatnonzero(run.m >= 40)
    run.f[k] = np.interp(run.m[k], [40, 43, 60], [360, 430, 345])
    run.commands.append(Command(40.0, "setpoint", 340.0))
    climb = measure(run).climbs[-1]
    assert climb.setpoint_f == 340 and climb.overshoot_f == pytest.approx(90, abs=3)
