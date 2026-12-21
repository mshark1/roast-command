"""CLI + radio wiring: readings from the radio thread reach the engine and the cook log."""
import time
from datetime import datetime, timedelta

from roastcmd.cli import Session
from roastcmd.engine import CookEngine
from roastcmd.models import Phase, ProbeRole, Reading, Roast
from roastcmd.profiles import plan_for
from roastcmd.store import CookStore


def test_radio_readings_feed_engine_and_store(tmp_path):
    store = CookStore(tmp_path)
    roast = Roast(weight_lb=9, length_in=8, girth_in=22, ribs=4, start_temp_f=38)
    plan = plan_for()
    now = datetime.now().astimezone()
    cid = store.create(roast, plan, now)
    s = Session(store, cid, CookEngine(roast, plan))
    t_in = now - timedelta(hours=2)
    s.add_event(Phase.LOW_ROAST, t_in, 250)
    # 2 h of radio data every 12 s from three probes (~1800 readings)
    for i in range(600):
        t = t_in + timedelta(seconds=12 * i)
        core = 38 + 50 * (1 - 2.718 ** (-i / 900))
        s.add_radio_reading(Reading(t, "tp08s-1", ProbeRole.MEAT, core, "rtl_433"))
        s.add_radio_reading(Reading(t, "tp08s-2", ProbeRole.MEAT, core + 2, "rtl_433"))
        s.add_radio_reading(Reading(t, "tp07s-1", ProbeRole.AMBIENT, 248.0, "rtl_433"))
    _, _, readings, _ = store.load(cid)
    assert len(readings) == 1800
    t0 = time.perf_counter()
    p = s.eng.predict(now)
    assert time.perf_counter() - t0 < 3.0
    assert p.pull_time is not None


def test_cli_timestamps_roastcmd_log_lines(tmp_path, capsys):
    # #143: `python -m roastcmd new --radio` runs the same rtl_433 source as the server; its
    # warnings carry the time too.
    import logging

    from roastcmd import cli
    from roastcmd.ingest.rtl433 import TimestampFormatter

    assert cli.main(["list", "--data", str(tmp_path / "cooks")]) == 0
    lg = logging.getLogger("roastcmd")
    marked = [h for h in lg.handlers if getattr(h, "_roastcmd_timestamped", False)]
    assert len(marked) == 1 and isinstance(marked[0].formatter, TimestampFormatter)
    assert lg.getEffectiveLevel() == logging.INFO
