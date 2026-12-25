"""The adapter that plays the simulated cooks in scenarios/ through the app.

These check that the adapter is fair, not that the app gives good advice: what the app says is a finding to
read in the report (`python -m scenarios.run_app`).
"""
import ast
import copy
import re
from pathlib import Path

import numpy as np
import pytest

from scenarios import prepare, run_app
from scenarios import simulate as sim

SCRIPTS = sim.load_scripts()
FOLDER = Path(sim.__file__).parent
STORIES = sorted((FOLDER / "stories").glob("*.md"))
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
    prepare.record_start(there, ["176-lights-out"])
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


def test_collect_refuses_a_cook_whose_story_changed_here(folders):
    here, there = folders
    (there / "scripts/1-new.json").write_text("{}", encoding="utf-8")
    (here / "stories/176-lights-out.md").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="fits the story"):
        prepare.collect(there, here)
    assert not (here / "scripts/1-new.json").exists()


def test_collect_reports_deleted_files(folders):
    here, there = folders
    (there / OLD).unlink()
    with pytest.raises(ValueError, match="was deleted"):
        prepare.collect(there, here)


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A checkout with one finished story, 176, and three without a script. One of those has no number."""
    here = tmp_path / "checkout"
    here.mkdir()
    prepare.copy_shared(here)
    for name in ("901-first", "902-second", "no-number"):
        (here / f"stories/{name}.md").write_text("a story", encoding="utf-8")
    monkeypatch.setattr(prepare, "HERE", here)
    monkeypatch.setattr(prepare.tempfile, "tempdir", str(tmp_path))
    return here


def test_the_agent_gets_only_the_chosen_stories_and_the_finished_ones(checkout):
    folder = prepare.new(["901", "no-number"], [])
    assert {p.stem for p in (folder / "stories").glob("*.md")} == {*SCRIPTS, "901-first", "no-number"}


def test_a_story_without_a_number_can_be_made_and_corrected(checkout):
    script = "scripts/no-number.json"
    folder = prepare.new(["no-number"], [])
    (folder / script).write_text("{}", encoding="utf-8")
    assert prepare.collect(folder, checkout) == [script]
    folder = prepare.new([], ["no-number"])
    (folder / script).write_text("corrected", encoding="utf-8")
    assert prepare.collect(folder, checkout) == [script]


@pytest.mark.parametrize("stories,redo,why", [(["176"], [], "already has a script"), ([], ["901"], "no script yet"),
                                              (["90"], [], "no stories"), (["lights"], [], "no stories")])
def test_new_refuses_the_wrong_story(checkout, stories, redo, why):
    with pytest.raises(ValueError, match=why):
        prepare.new(stories, redo)


def title_and_fields(path):
    text = path.read_text(encoding="utf-8")
    title = re.match(r"# Scenario: (.+)\n", text)
    return title and title[1], dict(re.findall(r"^- \*\*(\w+):\*\* (.+)$", text, re.MULTILINE))


@pytest.mark.parametrize("path", STORIES, ids=lambda p: p.stem)
def test_every_story_follows_the_template(path):
    text = path.read_text(encoding="utf-8")
    title, fields = title_and_fields(path)
    assert title, "the first line must be `# Scenario: A few words`"
    assert not prepare.LEAK.search(text), "a story must not mention the app"
    assert list(fields) == ["Skill", "Complexity", "Events", "Food", "Cooker", "Themes"], "see the template in WRITING.md"
    assert fields["Skill"] in ("first-timer", "occasional", "confident", "expert")
    events = int(fields["Events"])
    assert fields["Complexity"] == ("simple" if events < 2 else "moderate" if events < 4 else "complex"), "see Complexity in WRITING.md"
    assert "\n## Story\n" in text and "\n## Good outcome\n" in text, "a section is missing"


@pytest.mark.parametrize("path", STORIES, ids=lambda p: p.stem)
def test_the_table_matches_the_story(path):
    title, fields = title_and_fields(path)
    rows = [line for line in (FOLDER / "README.md").read_text(encoding="utf-8").splitlines()
            if f"](stories/{path.name})" in line]
    assert len(rows) == 1, "each story needs one row in the table in scenarios/README.md"
    cells = [c.strip() for c in rows[0].strip("|").split("|")]
    number = re.match(r"\d+-", path.name)
    assert cells[0] == f"[{number[0][:-1] + ' ' if number else ''}{title}](stories/{path.name})"
    assert cells[1:6] == [fields[k] for k in ("Skill", "Complexity", "Food", "Cooker", "Themes")]
    status = ("Judged" if (FOLDER / "results" / path.name).exists() else
              "Cook made" if path.stem in SCRIPTS else "Not started")
    assert cells[6].startswith(status), f"the status in scenarios/README.md should be {status!r}"


def test_the_table_lists_no_missing_stories():
    listed = re.findall(r"\]\(stories/([^)]+)\)", (FOLDER / "README.md").read_text(encoding="utf-8"))
    assert sorted(listed) == [p.name for p in STORIES]


@pytest.mark.parametrize("name,version", COOKS)
def test_every_kit_plays_to_the_end(name, version):
    for kit in run_app.KITS:
        r = run_app.run(name, version, kit, every=60)
        # Arthur in #173 never looks at his thermometer in does_nothing, so nothing is typed in
        looked = run_app.looks(SCRIPTS[name], sim.merged_events(SCRIPTS[name], version))
        assert (r["readings"] > 0) == bool(kit == "app" or looked)
        assert any(x["who"] == "app" and x["text"].startswith("Done") for x in r["log"])


def test_hidden_events_are_not_entered():
    events = [{"at": "12:00", "hidden": False, "effect": {"type": "put_in", "food": "x"}},
              {"at": "13:00", "hidden": True, "effect": {"type": "oven_on", "set_f": 300}},
              {"at": "14:00", "hidden": False, "effect": {"type": "take_out", "food": "x"}},
              {"at": "14:05", "hidden": False, "effect": {"type": "oven_on", "set_f": 350}}]
    assert [(t, what) for t, what, _ in run_app.app_entries(events)] == [("12:00", "in"), ("14:00", "out")]


def test_covering_or_keeping_warm_is_not_a_new_pull_or_start():
    script = SCRIPTS["172-too-late-to-fix"]
    for version in script["versions"]:
        entries = run_app.app_entries(sim.merged_events(script, version))
        assert [(t, what) for t, what, _ in entries] == [("15:45", "in"), ("17:05", "out"), ("18:15", "served")]


def test_the_probes_go_in_with_the_food():
    r = run_app.run("163-the-late-guests", "does_nothing", "app", every=60)
    assert r["readings"] < 2 * (sim.to_minutes("18:45") - sim.to_minutes("14:00") + 1) + 1


def test_a_probe_that_dies_is_reported_as_the_server_would():
    r = run_app.run("177-the-handoff", "does_nothing", "app", every=60)
    assert [x["at"] for x in r["log"] if x["text"].startswith("nothing from probe")] == ["17:05"]


def test_the_middle_is_found_after_the_food_goes_in():
    fields = [np.full((2, 3), 38.0) for _ in range(200)]
    fields[60] = np.array([[37.0, 38, 38], [38, 38, 38]])  # still in the fridge
    fields[160] = np.array([[90.0, 90, 90], [90, 50, 90]])
    assert tuple(run_app.middle_of(fields, put_in=100)) == (1, 1)


def test_a_question_without_a_true_answer_can_be_reported():
    questions = SCRIPTS["174-the-recital"]["helper_questions"]
    assert any(q["true_answer"] is None for q in questions)
    text = run_app.markdown({"title": "x", "version": "v", "kit": "own", "readings": 0, "stand_in": None, "log": [],
                             "questions": questions})
    assert "True answer: none, a person judges" in text


def test_a_story_can_say_its_roast_is_bone_in():
    assert run_app.make_cook("163-the-late-guests", SCRIPTS["163-the-late-guests"])[0].bone_in
    assert not run_app.make_cook("176-lights-out", SCRIPTS["176-lights-out"])[0].bone_in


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


@pytest.mark.scenario(172, 173)
@pytest.mark.parametrize("name, pull_f", [("172-too-late-to-fix", 140), ("173-the-beep-nobody-heard", 160)])
def test_a_first_reading_is_asked_for_before_the_meat_passes_its_pull(name, pull_f):   # #231
    log = run_app.run(name, "does_nothing", "own")["log"]
    asks = [x for x in log if x["who"] == "app" and x["text"].startswith("No meat temperature has been entered")]
    assert 1 <= len(asks) <= 2 and all(x["true_f"] < pull_f - 10 for x in asks)
    log = run_app.run(name, "does_nothing", "app")["log"]     # a working probe: nothing extra
    assert not any("No meat temperature has been entered" in x["text"] for x in log)
