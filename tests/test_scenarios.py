"""The adapter that plays the simulated cooks in scenarios/ through the app.

These check that the adapter is fair, not that the app gives good advice: what the app says is a finding to
read in the report (`python -m scenarios.run_app`).
"""
import ast
import copy
from pathlib import Path

import pytest

from scenarios import prepare, run_app
from scenarios import simulate as sim

SCRIPTS = sim.load_scripts()
COOKS = [(n, v) for n, s in SCRIPTS.items() if "not_run" not in run_app.setup(n) for v in s["versions"]]


def test_the_simulator_does_not_know_the_app():
    tree = ast.parse(Path(sim.__file__).read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not any(n.split(".")[0] == "roastcmd" for n in names)


def test_every_script_has_a_story_a_setup_and_results():
    folder = Path(sim.__file__).parent
    for name, script in SCRIPTS.items():
        assert (folder / "stories" / f"{name}.md").exists()
        assert (folder / "results" / f"{name}.md").exists()
        s = run_app.setup(name)
        assert s.get("not_run") or (s["why"] and s["pull_f"])


def test_the_files_an_agent_gets_do_not_mention_the_app(tmp_path):
    prepare.copy_shared(tmp_path)
    assert prepare.leaks(tmp_path) == []
    (tmp_path / "NOTES.md").write_text("as roastcmd does", encoding="utf-8")
    assert prepare.leaks(tmp_path) == ["NOTES.md"]


@pytest.fixture
def folders(tmp_path):
    """A checkout and a clean folder made from it."""
    here, there = tmp_path / "here", tmp_path / "there"
    for folder in (here, there):
        folder.mkdir()
        prepare.copy_shared(folder)
    prepare.record_start(there, [])
    return here, there


OLD = "cooks/176-lights-out/does_nothing/temps.csv"


def test_collect_takes_new_cooks_and_leaves_other_peoples_alone(folders):
    here, there = folders
    (there / "scripts/1-new.json").write_text("{}", encoding="utf-8")
    (here / "stories/2-other.md").write_text("someone else's", encoding="utf-8")
    assert prepare.collect(there, here) == ["scripts/1-new.json"]
    assert (here / "scripts/1-new.json").exists() and (here / "stories/2-other.md").exists()
    assert prepare.collect(there, here) == []


def test_collect_copies_nothing_if_a_finished_cook_changed(folders):
    here, there = folders
    (there / "scripts/1-new.json").write_text("{}", encoding="utf-8")
    (there / OLD).write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="temps.csv is finished"):
        prepare.collect(there, here)
    assert not (here / "scripts/1-new.json").exists()


def test_collect_allows_a_named_correction(folders):
    here, there = folders
    prepare.record_start(there, [176])
    (there / OLD).write_text("changed", encoding="utf-8")
    assert prepare.collect(there, here) == [OLD]
    (there / "scripts/168-suspicious-reading.json").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="168"):
        prepare.collect(there, here)


@pytest.mark.parametrize("name,why", [("simulate.py", "merge it by hand"), ("NOTES.md", "merge it by hand")])
def test_collect_does_not_overwrite_a_change_made_here(folders, name, why):
    for folder in folders:
        (folder / name).write_text(f"changed in {folder.name}", encoding="utf-8")
    here, there = folders
    with pytest.raises(ValueError, match=why):
        prepare.collect(there, here)


def test_collect_reports_deleted_files(folders):
    here, there = folders
    (there / OLD).unlink()
    with pytest.raises(ValueError, match="was deleted"):
        prepare.collect(there, here)


@pytest.mark.parametrize("title,name", [("Scenario: Lights out", "lights-out"),
                                        ("Scenario: The number that doesn't make sense",
                                         "the-number-that-doesnt-make-sense")])
def test_slug(title, name):
    assert prepare.slug(title) == name


@pytest.mark.parametrize("name,version", COOKS)
def test_every_kit_plays_to_the_end(name, version):
    for kit in run_app.KITS:
        r = run_app.run(name, version, kit, every=60)
        assert r["readings"] > 0
        assert any(x["who"] == "app" and x["text"].startswith("Done") for x in r["log"])


def test_hidden_events_are_not_entered():
    events = [{"at": "12:00", "hidden": False, "effect": {"type": "put_in", "food": "x"}},
              {"at": "13:00", "hidden": True, "effect": {"type": "oven_on", "set_f": 300}},
              {"at": "14:00", "hidden": False, "effect": {"type": "take_out", "food": "x"}},
              {"at": "14:05", "hidden": False, "effect": {"type": "oven_on", "set_f": 350}}]
    assert [(t, what) for t, what, _ in run_app.app_entries(events)] == [("12:00", "in"), ("14:00", "out")]


def test_the_cook_types_in_only_what_they_look_at():
    r = run_app.run("176-lights-out", "does_nothing", "own", every=60)
    assert [x["at"] for x in r["log"] if x["who"] == "entered"] == ["15:39", "16:50"]


def test_a_check_of_the_outer_meat_is_not_entered_as_the_center():
    script = SCRIPTS["176-lights-out"]
    times = {t for t, _ in run_app.looks(script, sim.merged_events(script, "responds_well"))}
    assert "16:50" in times and "16:53" not in times


def test_a_probe_that_slipped_unnoticed_is_still_entered():
    script = SCRIPTS["168-suspicious-reading"]
    assert ("17:30", "probe") in run_app.looks(script, sim.merged_events(script, "does_nothing"))


@pytest.mark.parametrize("name", SCRIPTS)
def test_adding_probes_changes_neither_the_script_nor_the_food(name):
    script, version = SCRIPTS[name], next(iter(SCRIPTS[name]["versions"]))
    before = copy.deepcopy(script)
    added = run_app.with_app_probes(script)
    assert script == before
    rows, more = sim.simulate(script, version)[0], sim.simulate(added, version)[0]
    assert all(m[k] == r[k] for r, m in zip(rows, more, strict=True) for k in r)


def test_runs_repeat():
    a, b = (run_app.run("168-suspicious-reading", "does_nothing", "app", every=30) for _ in range(2))
    assert a == b
