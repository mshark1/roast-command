"""The scenario coverage table stays in step with the marks on the tests (#162)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scenario_coverage as sc  # noqa: E402


def test_scenario_marks_agree_with_the_statuses():
    assert sc.problems() == []


def test_scenario_coverage_file_is_up_to_date():
    assert sc.OUT.read_text(encoding="utf-8") == sc.render(), "run: python tests/scenario_coverage.py"


def test_a_mark_the_script_cannot_read_is_reported_not_skipped(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text(
        "import pytest\nfrom pytest import mark\npytestmark = pytest.mark.scenario(163)\nN = 164\n\n"
        "@pytest.mark.scenario(N)\ndef test_a():\n    pass\n\n"
        "@pytest.mark.scenario(165)\nclass TestB:\n    pass\n\n"
        "@pytest.mark.scenario(166, 167)\ndef test_c():\n    pass\n", encoding="utf-8")
    monkeypatch.setattr(sc, "ROOT", tmp_path)
    found, bad = sc._scan()
    assert found == {166: ["tests/test_x.py::test_c"], 167: ["tests/test_x.py::test_c"]}
    assert len(bad) == 4 and all("cannot read" in b or "hides" in b for b in bad), bad
