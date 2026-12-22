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
