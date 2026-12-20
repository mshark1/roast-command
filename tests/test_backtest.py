"""Replaying cooks, and the fitted-values table for recorded cooks (python -m roastcmd.backtest --fitted)."""
from __future__ import annotations

from datetime import timedelta

import pytest

from roastcmd import backtest
from roastcmd.models import Phase, PhaseEvent
from roastcmd.sim import make_cook
from roastcmd.store import CookStore


def _record(store: CookStore, seed: int, pulled: bool = True) -> str:
    """Save a synthetic cook as if it had been logged."""
    c = make_cook(seed)
    cid = store.create(c.roast, c.plan, c.truth_pull, label=f"sim{seed}")
    for e in c.events:
        store.append_event(cid, e)
    for r in c.readings:
        if pulled or r.t < c.truth_pull - timedelta(minutes=60):
            store.append_reading(cid, r)
    if pulled:
        store.append_event(cid, PhaseEvent(c.truth_pull, Phase.REST))
    return cid


def test_fitted_prints_one_column_per_cook(tmp_path, capsys):
    store = CookStore(tmp_path)
    a, b = _record(store, 101), _record(store, 102)
    assert backtest.main(["--fitted", a, b, "--data", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].split() == [a, b]
    for label, _ in backtest.FITTED_ROWS:
        assert label in out
    assert "too few to move a default" in out
    assert "sim-meat-1 " in out  # probe depths are labelled with the probe id


def test_fitted_and_cook_together_is_an_error(tmp_path):
    with pytest.raises(SystemExit) as e:
        backtest.main(["--fitted", "a", "--cook", "b", "--data", str(tmp_path)])
    assert e.value.code == 2


def test_replay_does_not_see_a_set_point_change_before_it_happens():
    c = make_cook(101)
    change = c.t_in + timedelta(minutes=90)
    events = [*c.events, PhaseEvent(change, Phase.LOW_ROAST, oven_setpoint_f=250.0, note="setpoint")]
    total = (c.truth_pull - c.t_in).total_seconds() / 60
    plain = backtest.replay(c.roast, c.plan, c.events, c.readings, c.truth_pull)
    changed = backtest.replay(c.roast, c.plan, events, c.readings, c.truth_pull)
    assert len(plain) == len(changed)
    before = [(a, b) for a, b in zip(plain, changed) if a.frac * total < 90]
    after = [(a, b) for a, b in zip(plain, changed) if a.frac * total >= 90]
    assert before and after
    for a, b in before:
        assert b.err == pytest.approx(a.err)
    # once it has happened, the change is used
    assert any(abs(b.err - a.err) > 1 for a, b in after)


def test_fitted_uses_only_readings_up_to_the_pull(tmp_path):
    store = CookStore(tmp_path)
    cid = _record(store, 101)
    roast, plan, readings, events = store.load(cid)
    truth = backtest.recorded_truth(readings, events, plan.pull_temp_f)
    before = backtest.fitted_values(roast, plan, events, readings, truth)
    last = max((r for r in readings if r.t <= truth), key=lambda r: r.t)
    later = type(last)(truth + timedelta(minutes=5), last.probe_id, last.role, 40.0, last.source)
    after = backtest.fitted_values(roast, plan, events, [*readings, later], truth)
    assert after["h_w_m2k"] == pytest.approx(before["h_w_m2k"])
    assert after["n_points"] == before["n_points"]


def test_fitted_skips_cooks_it_cannot_use(tmp_path, capsys):
    store = CookStore(tmp_path)
    unfinished, good = _record(store, 101, pulled=False), _record(store, 102)
    assert backtest.main(["--fitted", unfinished, "missing", good, "--data", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert f"{unfinished}: skipped" in out and "missing: no such cook" in out and good in out
    assert backtest.main(["--fitted", "missing", "--data", str(tmp_path)]) == 1
