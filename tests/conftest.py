"""Shared test setup."""
from __future__ import annotations

import logging

import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "scenario(*numbers): the test checks something the cooking scenario issues (#162) need; see docs/SCENARIO_COVERAGE.md")


@pytest.fixture(autouse=True)
def _restore_roastcmd_logger():
    """Put the `roastcmd` logger back as it was after each test.

    The server and cook CLI entry points add a timestamped handler to it (#143). Without this, a test
    that runs one of them would leave that handler and the INFO level in place for every later test.
    """
    lg = logging.getLogger("roastcmd")
    handlers, level = list(lg.handlers), lg.level
    yield
    lg.handlers[:] = handlers
    lg.setLevel(level)
