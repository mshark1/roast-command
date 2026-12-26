"""The post-roast report, and the list of real cooks with their corrections."""
import json
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import post_roast  # noqa: E402
import real_cooks as RC  # noqa: E402
from roastcmd.engine import CookEngine  # noqa: E402
from roastcmd.models import CookPlan, Phase, PhaseEvent, ProbeRole, Reading, Roast  # noqa: E402
from roastcmd.physics import c2f, f2c, simulate, with_fit  # noqa: E402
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
    {"ovne": "top"}, {"oven_from": ""}, {"use": ["oven", "stuff"]}, {"path": "cooks/none"},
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
    assert [(a, f) for a, _, f in post_roast.spans(post_roast.engine(tmp_path, cook), cook)] == [(at(0), 225), (at(155), 350)]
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


def test_it_works_without_a_list_or_an_oven_probe(tmp_path):
    cid = make_cook(tmp_path)
    store = CookStore(tmp_path / "cooks")
    *_, readings, _ = store.load(cid)
    store.rewrite_readings(cid, [r for r in readings if r.role == ProbeRole.MEAT])
    assert post_roast.main([cid, "--data", str(tmp_path)]) == 0


def test_an_ordinary_cook_raises_no_false_questions(tmp_path):
    cid = make_cook(tmp_path)
    write_list(tmp_path, entry(cid))
    assert post_roast.build(tmp_path, cid)[1]["questions"] == post_roast.ALWAYS


def edit(data, cid, readings=None, events=None):
    store = CookStore(data / "cooks")
    if readings is not None:
        store.rewrite_readings(cid, readings)
    if events is not None:
        store.rewrite_events(cid, events)


def saved(data, cid):
    return CookStore(data / "cooks").load(cid)


def backups(data, cid):
    return {p.name: post_roast.logs(p.read_bytes()) for p in (data / "analysis" / "cooks" / cid).glob("backup*.zip")}


def test_an_early_backup_is_completed_and_a_changed_log_never_replaces_one(tmp_path):
    cid = make_cook(tmp_path)
    *_, readings, events = saved(tmp_path, cid)
    edit(tmp_path, cid, readings[:100], events[:1])
    run = [cid, "--data", str(tmp_path), "--unfinished"]
    assert post_roast.main(run) == 0
    edit(tmp_path, cid, readings, events)
    assert post_roast.main(run) == 0 and post_roast.main(run) == 0
    whole = backups(tmp_path, cid)
    assert list(whole) == ["backup.zip"] and whole["backup.zip"]["readings.jsonl"].count(b"\n") == len(readings)
    edit(tmp_path, cid, readings[50:])
    assert post_roast.main(run) == 0 and post_roast.main(run) == 0
    assert set(backups(tmp_path, cid)) == {"backup.zip", "backup-2.zip"}
    second = backups(tmp_path, cid)["backup-2.zip"]
    edit(tmp_path, cid, readings[100:])
    assert post_roast.main(run) == 0 and post_roast.main(run) == 0
    kept = backups(tmp_path, cid)
    assert set(kept) == {"backup.zip", "backup-2.zip", "backup-3.zip"}
    assert kept["backup.zip"] == whole["backup.zip"] and kept["backup-2.zip"] == second


def test_a_pull_that_was_never_logged_can_be_filled_in(tmp_path):
    cid = make_cook(tmp_path)
    edit(tmp_path, cid, events=[e for e in saved(tmp_path, cid)[3] if e.phase != Phase.REST])
    write_list(tmp_path, entry(cid))
    assert "No pull was logged" in " ".join(post_roast.build(tmp_path, cid)[1]["questions"])
    write_list(tmp_path, entry(cid, corrections={"pull": at(PULL).isoformat()}))
    text, facts = post_roast.build(tmp_path, cid)
    assert facts["questions"] == post_roast.ALWAYS and facts["rest"] and "pull 2:30 PM" in text


def test_a_pull_corrected_past_the_sear_preheat_is_used(tmp_path):
    cid = make_cook(tmp_path)
    edit(tmp_path, cid, events=sorted([*saved(tmp_path, cid)[3], PhaseEvent(at(PULL + 1), Phase.SEAR_PREHEAT, 500.0)], key=lambda e: e.t))
    write_list(tmp_path, entry(cid, corrections={"pull": at(PULL + 5).isoformat()}))
    assert RC.pull_time(RC.load_cook(tmp_path, RC.load_list(tmp_path)[0])[3]) == at(PULL + 5)


def test_doors_and_set_point_changes_are_not_second_marks(tmp_path):
    cid = make_cook(tmp_path)
    extra = [PhaseEvent(at(PULL + 3), Phase.REST, None, "door"), PhaseEvent(at(PULL + 4), Phase.REST, 230.0, "setpoint")]
    edit(tmp_path, cid, events=sorted([*saved(tmp_path, cid)[3], *extra], key=lambda e: e.t))
    write_list(tmp_path, entry(cid))
    assert post_roast.build(tmp_path, cid)[1]["questions"] == post_roast.ALWAYS


def test_every_table_uses_the_corrected_times(tmp_path):
    """The rest runs to the real sear, and so does the debrief's highest reading."""
    cid = make_cook(tmp_path)
    false_start = PhaseEvent(at(PULL + 3), Phase.SEAR)
    edit(tmp_path, cid, events=sorted([*saved(tmp_path, cid)[3], false_start], key=lambda e: e.t))
    write_list(tmp_path, entry(cid, corrections={"drop_events": [false_start.t.isoformat()]}))
    text, facts = post_roast.build(tmp_path, cid)
    top = max(r.temp_f for r in saved(tmp_path, cid)[2] if r.probe_id == "meat" and r.t <= at(SEAR))
    assert f"120.0 F at the pull, {top:.1f} F at most in the rest" in text
    assert facts["rest"]["rise_f"] == pytest.approx(top - 120, abs=0.11)


def test_an_oven_turned_down_was_not_turned_up(tmp_path):
    cid = make_cook(tmp_path)
    _, _, readings, events = saved(tmp_path, cid)
    cooling = [replace(r, temp_f=225 + 175 * np.exp(-(r.t - at(20)).total_seconds() / 60 / 36))
               if r.role == ProbeRole.AMBIENT and at(20) <= r.t < at(PULL) else r for r in readings]
    edit(tmp_path, cid, cooling, sorted([*events, PhaseEvent(at(20), Phase.LOW_ROAST, 225.0, "setpoint")], key=lambda e: e.t))
    write_list(tmp_path, entry(cid))
    assert "turned up" not in " ".join(post_roast.build(tmp_path, cid)[1]["questions"])


def test_the_surface_heat_that_made_the_cook_is_found(tmp_path):
    """Meat readings from the heat model itself, at h = 7, must give 7 back."""
    cid = make_cook(tmp_path)
    write_list(tmp_path, entry(cid))
    roast, plan, readings, _ = saved(tmp_path, cid)
    air = [r.temp_f for r in readings if r.role == ProbeRole.AMBIENT]
    base = CookEngine(roast, plan).base
    core = c2f(simulate(with_fit(base, 1.0, 7 / base.h), f2c(40.0), f2c(np.array(air[::2])), 60.0)[:, 0])
    edit(tmp_path, cid, [replace(r, temp_f=float(np.interp((r.t - T0).total_seconds() / 60, np.arange(len(core)), core)))
                         if r.role == ProbeRole.MEAT else r for r in readings])
    got = post_roast.build(tmp_path, cid)[1]["heat"][cid]
    assert got["best_h"] == pytest.approx(7, abs=0.5) and got["error_at_default_min"] < -10


def test_a_goal_the_default_never_reaches_is_said_in_words(tmp_path):
    """45 min of high heat, then an oven at 90 F: enough for a high h, never enough at the default."""
    cid = make_cook(tmp_path)
    write_list(tmp_path, entry(cid))
    *_, readings, events = saved(tmp_path, cid)
    edit(tmp_path, cid, [replace(r, temp_f=350.0 if r.t < at(45) else 90.0) if r.role == ProbeRole.AMBIENT else r for r in readings],
         [replace(events[0], oven_setpoint_f=90.0), *events[1:]])
    text, facts = post_roast.build(tmp_path, cid)
    got = facts["heat"][cid]
    assert got["best_h"] > got["default_h"] and got["error_at_default_min"] is None
    row, = [x for x in text.splitlines() if x.startswith(f"| **{cid}** |")]
    assert row.endswith("| never reached |")


def break_corrections(data, cid):
    return {"corrections": {"drop_events": ["2026-01-02T03"]}}


def break_log(data, cid):
    (data / "cooks" / cid / "roast.json").unlink()
    return {}


@pytest.mark.parametrize("spoil, why", [(break_corrections, "must match exactly one event"), (break_log, "FileNotFoundError")])
def test_another_cook_that_cannot_be_read_does_not_stop_the_report(tmp_path, spoil, why):
    good, other = make_cook(tmp_path), make_cook(tmp_path, name="b")
    write_list(tmp_path, entry(other, **spoil(tmp_path, other)), entry(good))
    text, facts = post_roast.build(tmp_path, good)
    assert facts["heat"][good]["best_h"] > 0 and why in facts["heat"][other]["problem"]
    assert f"| {other} | - | not computed | - | - |" in text
    line, = [x for x in text.splitlines() if x.startswith(f"- {other} was not computed.")]
    assert why in line


def test_a_problem_with_the_reported_cook_is_not_hidden(tmp_path, monkeypatch):
    cid = make_cook(tmp_path)
    write_list(tmp_path, entry(cid, **break_corrections(tmp_path, cid)))
    with pytest.raises(ValueError, match="exactly one"):
        post_roast.build(tmp_path, cid)
    write_list(tmp_path, entry(cid))

    def fail(eng):
        raise ValueError("no heat")

    monkeypatch.setattr(post_roast, "heat", fail)
    with pytest.raises(ValueError, match="no heat"):
        post_roast.build(tmp_path, cid)


def test_free_text_stays_in_its_cell(tmp_path):
    cid = make_cook(tmp_path)
    events = saved(tmp_path, cid)[3]
    edit(tmp_path, cid, events=[replace(events[0], note="fan | on\nrack 2"), *events[1:]])
    write_list(tmp_path, entry(cid) | {"name": "rib | small"})
    text = post_roast.build(tmp_path, cid)[0]
    assert "low_roast fan \\| on rack 2 | 225 F |" in text and "| **rib \\| small** |" in text


def test_the_model_rise_covers_the_same_rest(tmp_path, monkeypatch):
    cid = make_cook(tmp_path)
    write_list(tmp_path, entry(cid))
    curve = np.concatenate([np.linspace(0, 5, 11), np.linspace(5, -20, 90)])     # up to 5 F at 10 min, then it cools
    monkeypatch.setattr(CookEngine, "_rest_model", lambda self, pull: ("meat", 120.0, curve))
    got = post_roast.build(tmp_path, cid)[1]["rest"]
    assert (got["model_f"], got["model_minutes"]) == (5.0, 10) and got["minutes"] > 30


def test_a_bird_says_whether_it_was_safe_and_gets_no_rest_model(tmp_path):
    store = CookStore(tmp_path / "cooks")
    *_, readings, events = saved(tmp_path, make_cook(tmp_path))
    cid = store.create(Roast(4.5, 8, 17, bone_in=False, start_temp_f=40, cut="chicken"), CookPlan(pull_temp_f=160), T0, "bird")
    edit(tmp_path, cid, readings, events)
    text, facts = post_roast.build(tmp_path, cid)
    assert facts["rest"] is None and "Safe temperature, 165 F: **NOT reached**" in text


@pytest.mark.parametrize("keep", [
    lambda r, e: ([], []), lambda r, e: ([], e), lambda r, e: (r, []), lambda r, e: (r, e[:1]),
    lambda r, e: ([replace(x, source="manual") for x in r[::20]], e), lambda r, e: (r, [x for x in e if x.phase != Phase.SEAR])])
def test_odd_cooks_still_get_a_report(tmp_path, keep):
    cid = make_cook(tmp_path)
    *_, readings, events = saved(tmp_path, cid)
    edit(tmp_path, cid, *keep(readings, events))
    assert post_roast.main([cid, "--data", str(tmp_path), "--unfinished"]) == 0
    text = (tmp_path / "analysis" / "cooks" / cid / "report.md").read_text(encoding="utf-8")
    assert "None" not in text and "nan" not in text


def test_a_wrong_id_or_folder_is_said_plainly(tmp_path, capsys):
    make_cook(tmp_path)
    assert post_roast.main(["nope", "--data", str(tmp_path)]) == 1
    assert post_roast.main(["nope", "--data", str(tmp_path / "typo")]) == 1
    assert "No cook nope" in capsys.readouterr().out and not (tmp_path / "typo").exists()
