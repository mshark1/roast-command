"""The post-roast commands: the list of real cooks, the report, and teaching the oven profile."""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import oven_ingest  # noqa: E402
import post_roast  # noqa: E402
import real_cooks as RC  # noqa: E402
from roastcmd.models import CookPlan, Phase, PhaseEvent, ProbeRole, Reading, Roast  # noqa: E402
from roastcmd.oven_detect import Match  # noqa: E402
from roastcmd.oven_model import Oven  # noqa: E402
from roastcmd.store import CookStore  # noqa: E402

T0 = datetime(2026, 1, 2, 12, 0, tzinfo=timezone(timedelta(hours=-8)))
PULL, SEAR, DONE = 150, 185, 195


def at(m):
    return T0 + timedelta(minutes=float(m))


def make_cook(data, name="a", done=True, turned_up=False, late_pull=0):
    """A small roast at 225 F. ``turned_up``: the oven goes to 350 F at minute 155 and nobody logs it."""
    store = CookStore(data / "cooks")
    cid = store.create(Roast(weight_lb=4, length_in=8, girth_in=14, start_temp_f=40), CookPlan(pull_temp_f=118), T0, name)
    rng = np.random.default_rng(1)
    readings = []
    for m in np.arange(0, 200, 0.5):
        air = 225 + 6 * np.sin(m * 1.5) + rng.normal(0, 0.2)
        if PULL <= m < PULL + 1:
            air = 170
        elif turned_up and m > 155:
            air = min(350, 225 + 25 * (m - 155))
        core = 40 + 80 * min(m, PULL) / PULL + (6 * (1 - np.exp(-(m - PULL) / 12)) if m > PULL else 0)
        readings += [Reading(at(m), "air", ProbeRole.AMBIENT, float(air), "rtl_433"),
                     Reading(at(m), "meat", ProbeRole.MEAT, float(core), "rtl_433")]
    store.rewrite_readings(cid, readings)
    events = [PhaseEvent(at(0), Phase.LOW_ROAST, 225.0), PhaseEvent(at(PULL + late_pull), Phase.REST),
              PhaseEvent(at(SEAR), Phase.SEAR)]
    store.rewrite_events(cid, events + ([PhaseEvent(at(DONE), Phase.DONE)] if done else []))
    return cid


def write_list(data, *entries):
    (data / "analysis").mkdir(exist_ok=True)
    (data / RC.LIST).write_text(json.dumps(list(entries)), encoding="utf-8")


def entry(cid, **more):
    return {"path": f"cooks/{cid}", "name": cid, "oven": "bottom", "oven_from": "user", "use": ["heat", "oven"], **more}


# ---------------------------------------------------------------- the list

@pytest.mark.parametrize("bad", [
    {"ovne": "top"}, {"oven": "middle"}, {"oven_from": ""}, {"use": ["oven", "stuff"]}, {"path": "cooks/none"},
    {"corrections": {"pull": "2026-01-02T14:00:00"}}, {"corrections": {"pul": "x"}}])
def test_a_slip_in_the_list_is_refused(tmp_path, bad):
    write_list(tmp_path, entry(make_cook(tmp_path)) | bad)
    with pytest.raises(ValueError):
        RC.load_list(tmp_path)


def test_corrections_apply_without_touching_the_log(tmp_path):
    cid = make_cook(tmp_path)
    before = (tmp_path / "cooks" / cid / "events.jsonl").read_bytes()
    write_list(tmp_path, entry(cid, corrections={
        "pull": at(PULL - 5).isoformat(), "drop_events": [at(SEAR).isoformat()], "oven_setpoints": [[at(155).isoformat(), 350]]}))
    cook, = RC.load_list(tmp_path)
    *_, events = RC.load_cook(tmp_path, cook)
    assert RC.pull_time(events) == at(PULL - 5) and Phase.SEAR not in [e.phase for e in events]
    run = RC.load_oven_run(tmp_path, cook)
    seen = [(round(c.m), c.kind, c.setpoint_f) for c in run.commands if c.logged]
    assert (145, "unload", 225.0) in seen and (155, "setpoint", 350.0) in seen and not any(m == SEAR for m, *_ in seen)
    assert (tmp_path / "cooks" / cid / "events.jsonl").read_bytes() == before


def test_a_dropped_event_must_match(tmp_path):
    write_list(tmp_path, entry(make_cook(tmp_path), corrections={"drop_events": ["2026-01-02T03"]}))
    with pytest.raises(ValueError, match="exactly one"):
        RC.load_cook(tmp_path, RC.load_list(tmp_path)[0])


# ---------------------------------------------------------------- the report

def test_report_saves_a_backup_and_asks_what_the_log_cannot_say(tmp_path, capsys):
    cid = make_cook(tmp_path, turned_up=True, late_pull=4)
    write_list(tmp_path)
    assert post_roast.main([cid, "--data", str(tmp_path)]) == 0
    out = tmp_path / "analysis" / "cooks" / cid
    assert (out / "backup.zip").stat().st_size and (out / "report.md").exists()
    facts = json.loads((out / "report.json").read_text(encoding="utf-8"))
    asked = " ".join(facts["questions"])
    assert "real cook?" in asked and "Which oven" in asked
    assert "come out at about 2:2" in asked        # the door opened 4 min before the pull was marked
    assert "turned up" in asked
    assert facts["heat"][cid]["best_h"] > 0 and facts["rest"]["rise_f"] > 3


def test_answered_questions_are_not_asked_again(tmp_path):
    cid = make_cook(tmp_path, turned_up=True, late_pull=4)
    write_list(tmp_path, entry(cid, corrections={"pull": at(PULL).isoformat(), "oven_setpoints": [[at(155).isoformat(), 350]]}))
    _, facts = post_roast.build(tmp_path, cid)
    assert facts["questions"] == post_roast.ALWAYS


def test_a_running_cook_is_left_alone(tmp_path):
    cid = make_cook(tmp_path, done=False)
    write_list(tmp_path)
    assert post_roast.main([cid, "--data", str(tmp_path)]) == 2
    assert not (tmp_path / "analysis" / "cooks").exists()


# ---------------------------------------------------------------- teaching the oven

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


@pytest.mark.parametrize("change,look", [({"oven": None}, "bottom"), ({}, "top")])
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
