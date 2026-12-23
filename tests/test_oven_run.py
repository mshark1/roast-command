"""The two-oven test recorder (#135 spike)."""
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

from roastcmd.cooker_profile import load_run
from roastcmd.models import ProbeRole, Reading

spec = importlib.util.spec_from_file_location("oven_run", Path(__file__).parents[1] / "scripts" / "oven_run.py")
oven_run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oven_run)
T0 = datetime(2026, 12, 23, 10, tzinfo=timezone.utc)


def run_all(tmp_path):
    rec = oven_run.Recorder(tmp_path, "x")
    for i in range(900):
        for oven, f in (("top", 200.0), ("bottom", 300.0)):
            rec.reading(Reading(T0 + timedelta(seconds=12 * i), oven, ProbeRole.AMBIENT, f, "rtl_433"))
    now = T0
    for n, s in enumerate(oven_run.STEPS):
        now += timedelta(minutes=s["gap"])
        assert rec.press(n, now)
    return rec


def test_each_oven_gets_its_own_commands_and_readings(tmp_path):
    run_all(tmp_path)
    for oven, temp, first in (("top", 200, 0), ("bottom", 300, 10)):
        run = load_run(tmp_path / f"oven-cal_x_{oven}.jsonl")
        assert set(run.f) == {temp}
        assert [(c.kind, c.setpoint_f) for c in run.commands] == [
            ("setpoint", 225), ("setpoint", 350), ("setpoint", 325), ("setpoint", 375), ("door", 375), ("off", None)]
        assert run.commands[0].m == first and run.commands[0].from_cold


def test_a_double_tap_counts_once_and_undo_takes_one_back(tmp_path):
    rec = oven_run.Recorder(tmp_path, "x")
    assert rec.press(0, T0) and not rec.press(0, T0)
    assert rec.press(1, T0) and rec.undo(2) and not rec.undo(2)
    assert len(rec.done) == 1
    assert rec.path("bottom", ".events").read_text() == ""


def test_a_late_step_moves_the_rest(tmp_path):
    rec = oven_run.Recorder(tmp_path, "x")
    rec.press(0, T0)
    rec.press(1, T0 + timedelta(minutes=17))
    assert rec.due() == T0 + timedelta(minutes=37)


def test_the_page_escapes_and_flags_a_missing_probe(tmp_path):
    text = oven_run.page(oven_run.Recorder(tmp_path, "x"), "key", T0)
    assert "Set the TOP oven to 225 F" in text and text.count("no reading") == 3
