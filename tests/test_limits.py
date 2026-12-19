"""Implausible numbers and times typed into the CLI are refused (the server side is in test_server.py)."""
from datetime import datetime, timedelta

import pytest

from roastcmd.cli import Session, split_when
from roastcmd.engine import CookEngine
from roastcmd.models import CookPlan, Roast
from roastcmd.store import CookStore


def test_cli_refuses_implausible_entries(tmp_path, capsys):
    store = CookStore(tmp_path)
    roast, plan = Roast(weight_lb=9, length_in=8, girth_in=22, ribs=4, start_temp_f=38), CookPlan()
    cid = store.create(roast, plan, datetime.now().astimezone())
    s = Session(store, cid, CookEngine(roast, plan))
    for line in ("pulltemp 12", "pulltemp nan", "sp 2500", "in -500", "restmin nan", "in @1999-01-01_13:00",
                 "in @-99999", "in @-99999999999999"):
        assert s.handle(line) is True
        assert "  ! " in capsys.readouterr().out, line
    assert s.eng.plan == CookPlan() and s.eng.events == []
    assert store.load(cid)[1] == CookPlan()


def test_split_when_still_accepts_recent_times():
    now = datetime(2026, 12, 25, 1, 0).astimezone()
    assert split_when("in @-10", now) == ("in", now - timedelta(minutes=10))
    assert split_when("in @2026-12-24_23:30", now) == ("in", now - timedelta(minutes=90))
    with pytest.raises(ValueError):
        split_when("in @2025-12-24_23:30", now)
