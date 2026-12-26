"""Teaching the oven profile from a cook: score first, keep only a fit that remembers the older runs (#135 spike)."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import oven_ingest  # noqa: E402
import real_cooks as RC  # noqa: E402
from roastcmd.oven_detect import Match  # noqa: E402
from roastcmd.oven_model import Oven  # noqa: E402
from test_post_roast import PULL, SEAR, at, entry, make_cook, write_list  # noqa: E402


def test_corrections_reach_the_oven_run(tmp_path):
    write_list(tmp_path, entry(make_cook(tmp_path), corrections={
        "pull": at(PULL - 5).isoformat(), "drop_events": [at(SEAR).isoformat()], "oven_setpoints": [[at(155).isoformat(), 350]]}))
    run = oven_ingest.load_oven_run(tmp_path, RC.load_list(tmp_path)[0])
    seen = [(round(c.m), c.kind, c.setpoint_f) for c in run.commands if c.logged]
    assert (145, "unload", 225.0) in seen and (155, "setpoint", 350.0) in seen and not any(m == SEAR for m, *_ in seen)


class Inline:
    """A process pool that runs here, so the stand-ins below reach the code."""
    def __init__(self, *_):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def submit(self, fn, *args):
        got = fn(*args)
        return type("Done", (), {"result": lambda self: got})()

    map = staticmethod(map)


@pytest.fixture
def taught(tmp_path, monkeypatch):
    """A saved profile that knows cook "old", and a new cook. The fit always returns ``power`` 50."""
    old, new = make_cook(tmp_path, "old"), make_cook(tmp_path, "new")
    write_list(tmp_path, entry(old), entry(new))
    home = tmp_path / "analysis" / "oven-profiles"
    home.mkdir()
    saved = {"oven": vars(Oven()), "runs": [old], "offsets": {}, "cost": 1.0, "made_at": "", "learned_last": ""}
    (home / "bottom.json").write_text(json.dumps(saved), encoding="utf-8")
    monkeypatch.setattr(oven_ingest, "ProcessPoolExecutor", Inline)
    monkeypatch.setattr(oven_ingest, "guess", lambda *_: Match("bottom", {"bottom": 0.5}))
    monkeypatch.setattr(oven_ingest, "_fit", lambda args: (Oven(power=50.0), {}, 1.0))
    monkeypatch.setattr(oven_ingest, "worse", 0.0, raising=False)
    monkeypatch.setattr(oven_ingest.K, "rolling", lambda args: {
        "model": np.array([[10.0 + (oven_ingest.worse if args[2].power == 50.0 else 0), 0.0]]), "today": np.array([[20.0, 0.0]])})
    return tmp_path, home, old, new


def test_ingest_scores_first_then_keeps_the_better_fit(taught):
    data, home, old, new = taught
    assert oven_ingest.main([new, "--data", str(data)]) == 0
    now = json.loads((home / "bottom.json").read_text(encoding="utf-8"))
    assert now["runs"] == [old, new] and now["oven"]["power"] == 50.0
    assert len(list((home / "history").iterdir())) == 1
    score = json.loads((home / "scores.jsonl").read_text(encoding="utf-8"))
    assert (score["blind_rms_f"], score["today_rms_f"], score["kept"]) == (10.0, 20.0, True)
    was = (home / "bottom.json").read_bytes()
    assert oven_ingest.main([new, "--data", str(data)]) == 0       # a second time changes nothing
    assert (home / "bottom.json").read_bytes() == was


def test_ingest_holds_back_a_fit_that_forgets_the_older_runs(taught, monkeypatch):
    data, home, old, new = taught
    was = (home / "bottom.json").read_bytes()
    monkeypatch.setattr(oven_ingest, "worse", 5.0)
    assert oven_ingest.main([new, "--data", str(data)]) == 3
    assert (home / "bottom.json").read_bytes() == was and (home / "bottom.candidate.json").exists()


@pytest.mark.parametrize("change,look", [({"oven": None}, "bottom"), ({"oven": "unknown"}, "bottom"), ({}, "top")])
def test_ingest_stops_when_the_oven_is_unknown_or_looks_wrong(taught, monkeypatch, change, look):
    data, home, old, new = taught
    write_list(data, entry(old), entry(new) | change)
    monkeypatch.setattr(oven_ingest, "guess", lambda *_: Match(look, {look: 0.5}))
    was = (home / "bottom.json").read_bytes()
    assert oven_ingest.main([new, "--data", str(data)]) == 2
    assert (home / "bottom.json").read_bytes() == was and not (home / "scores.jsonl").exists()


def test_the_dry_run_saves_nothing(taught):
    data, home, _, new = taught
    assert oven_ingest.main([new, "--data", str(data), "--dry-run"]) == 0
    assert [p.name for p in home.iterdir()] == ["bottom.json"]
