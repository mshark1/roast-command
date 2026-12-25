"""scripts/check.py: the repo rules it enforces, and that its pinned ruff matches CI."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import check  # noqa: E402


def _errors(files):
    return [f.text for f in check.rules(set(files)) if f.level == "error"]


def test_models_without_contract_is_an_error():
    assert _errors(["roastcmd/models.py"])
    assert not _errors(["roastcmd/models.py", "CONTRACT.md"])


def test_view_state_without_fixture_is_an_error():
    assert _errors(["docs/VIEW_STATE.md"])
    assert not _errors(["docs/VIEW_STATE.md", "web/fixtures/state.json"])
    # the overview and debrief sections have their own fixtures
    assert not _errors(["docs/VIEW_STATE.md", "web/fixtures/overview.json"])
    assert not _errors(["docs/VIEW_STATE.md", "web/fixtures/debrief.json"])
    assert not _errors(["docs/VIEW_STATE.md", "web/fixtures/awards.json"])
    # the live state through a whole cook, so also after the pull, where state.json has nothing to change
    assert not _errors(["docs/VIEW_STATE.md", "web/fixtures/cook_timeline.json"])
    assert _errors(["docs/VIEW_STATE.md", "web/fixtures/profiles.json"])   # some other fixture is not the one


def test_vendor_and_local_data_are_errors_but_their_readme_and_gitkeep_are_not():
    assert _errors(["web/vendor/three.module.js"])
    assert _errors(["data/probes.json"])
    assert not _errors(["web/vendor/README.md", "data/cooks/.gitkeep"])


def test_engine_change_is_a_note_not_a_failure():
    found = check.rules({"roastcmd/planner.py"})
    assert [f.level for f in found] == ["note"] and "backtest" in found[0].text


def test_an_ordinary_change_has_no_findings():
    assert check.rules({"web/js/index.js", "tests/browser/test_pages.py"}) == []


def test_long_commit_subjects_are_errors():
    assert check.subjects(["Add oven recovery model"]) == []
    assert len(check.subjects(["x" * 81])) == 1


def test_pinned_ruff_matches_the_lint_workflow():
    workflow = (ROOT / ".github" / "workflows" / "lint.yml").read_text(encoding="utf-8")
    assert re.search(rf"ruff=={re.escape(check.RUFF_VERSION)}\b", workflow)


def _commit_msg(tmp_path, subject):
    msg = tmp_path / "msg"
    msg.write_text(subject + "\n\nbody\n", encoding="utf-8")
    return subprocess.run(["sh", str(ROOT / "scripts" / "hooks" / "commit-msg"), str(msg)],
                          capture_output=True, text=True).returncode


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs sh (Git for Windows has one)")
def test_commit_msg_hook_limits_the_subject(tmp_path):
    assert _commit_msg(tmp_path, "x" * 80) == 0
    assert _commit_msg(tmp_path, "x" * 81) == 1
    assert _commit_msg(tmp_path, "Merge branch 'master' into " + "x" * 80) == 0


def test_an_untracked_file_in_data_is_not_a_commit_but_can_complete_a_pair():
    assert check.rules(set(), untracked={"data/analysis.csv"}) == []
    assert _errors(["data/probes.json"])                      # tracked: it is in the change
    assert not check.rules({"docs/VIEW_STATE.md"}, untracked={"web/fixtures/state.json"})


def test_merge_and_revert_subjects_are_not_checked_like_the_hook():
    long_merge = "Merge remote-tracking branch 'origin/master' into " + "x" * 60
    assert check.subjects([long_merge, 'Revert "' + "x" * 80 + '"']) == []
    assert len(check.subjects(["Add " + "x" * 80])) == 1
