"""The simulated rtl_433 (#114): its packets decode, and a whole radio runs on it with no dongle."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from roastcmd.ingest.rtl433 import ProbeMap, parse_message
from roastcmd.server import __main__ as srv
from roastcmd.server.app import Hub, create_app
from roastcmd.server.sim_rtl433 import OURS, SCENARIOS, packets
from roastcmd.store import CookStore

SCRIPT = Path(srv.__file__).with_name("sim_rtl433.py")


def ids(name, until=600.0, seed=7):
    out: dict[tuple[str, int], list[float]] = {}
    for t, p in packets(name, seed, until):
        out.setdefault((p["model"], p["id"]), []).append(t)
    return out


@pytest.mark.parametrize("name", SCENARIOS)
def test_every_packet_decodes_like_a_real_one_and_has_a_signal(name):
    n = 0
    for _, p in packets(name, 7, 900.0):
        msg = parse_message(json.dumps({"time": "2026-12-24 14:00:01.123456", **p}))
        assert msg is not None and msg.signal is not None and msg.signal.rssi_db is not None and msg.temps_c
        n += 1
    assert n > 60


def test_the_packets_are_the_same_every_time_for_a_seed_and_in_time_order():
    a = list(packets("neighbors", 7, 300.0))
    assert a == list(packets("neighbors", 7, 300.0)) and a != list(packets("neighbors", 8, 300.0))
    assert [t for t, _ in a] == sorted(t for t, _ in a)


def test_the_map_it_writes_matches_our_transmitters_and_not_the_neighbors():
    pm = ProbeMap.from_dict(OURS)
    ours = {k for k in ids("neighbors") if any(a.model == k[0] and a.id == str(k[1]) for a in pm.assignments)}
    assert ours == {("Thermopro-TP12", 56), ("Thermopro-TP11", 3508)}
    assert {("Thermopro-TP12", 201), ("Thermopro-TP11", 777)} <= set(ids("neighbors"))
    assert set(ids("basic")) == ours


def test_scenarios_do_what_they_say():
    fade = ids("fading", 1200.0)[("Thermopro-TP12", 56)]
    early = [t for t in fade if t < 240]
    worst = [t for t in fade if 600 <= t < 840]
    assert len(worst) < len(early) * 0.7                                  # packets are lost when it is weak
    quiet = ids("dropout", 600.0)[("Thermopro-TP11", 3508)]
    assert not [t for t in quiet if 120 <= t < 420] and [t for t in quiet if t >= 420]
    ch = ids("battery-change", 600.0)
    assert max(ch[("Thermopro-TP12", 56)]) < 180 and min(ch[("Thermopro-TP12", 142)]) >= 200


def test_unknown_scenario_is_refused():
    with pytest.raises(ValueError, match="unknown scenario"):
        list(packets("nonsense"))


def test_run_as_a_program_it_prints_lines_and_a_banner():
    p = subprocess.run([sys.executable, str(SCRIPT), "--scenario", "basic", "--speed", "2000", "--hours", "0.05",
                        "-f", "433.92M", "-R", "84"], capture_output=True, text=True, timeout=60)
    lines = [json.loads(x) for x in p.stdout.splitlines()]
    assert p.returncode == 0 and len(lines) > 10 and {x["id"] for x in lines} == {56, 3508}
    assert "simulated" in p.stderr


def test_the_server_option_builds_a_radio_with_its_own_probe_map():
    cfg = srv.sim_radio("neighbors", 20.0, None)
    assert cfg["exe"] == sys.executable and cfg["args"][0].endswith("sim_rtl433.py") and "20" in cfg["args"]
    assert [p["probe_id"] for p in json.loads(Path(cfg["probes"]).read_text())["probes"]] == ["tp08s-1", "tp08s-2", "tp07s-1"]
    assert srv.sim_radio("basic", 1.0, "mine.json")["probes"] == "mine.json"


def test_a_whole_radio_runs_on_it_and_the_heard_list_fills_in(tmp_path):
    cfg = srv.sim_radio("neighbors", 600.0, None)
    cfg["max_restarts"] = 0
    hub = Hub(CookStore(tmp_path / "cooks"), mode="live", key="k", radio=cfg)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        end, body = time.monotonic() + 30, {"devices": []}
        while time.monotonic() < end and len(body["devices"]) < 4:
            time.sleep(0.2)
            body = c.get("/api/radio/heard", headers={"x-roast-key": "k"}).json()
    got = {(d["model"], d["device_id"]): d for d in body["devices"]}
    assert set(got) == {("Thermopro-TP12", "56"), ("Thermopro-TP11", "3508"), ("Thermopro-TP12", "201"), ("Thermopro-TP11", "777")}
    assert [d["ours"] for d in body["devices"]][:2] == [True, True] and not got[("Thermopro-TP12", "201")]["ours"]
    assert got[("Thermopro-TP11", "777")]["rssi_db"] < got[("Thermopro-TP11", "3508")]["rssi_db"]


def run_main(argv, tmp_path, monkeypatch):
    """Run the server's `main` far enough to read its options and make the hub, without serving."""
    import uvicorn
    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(app=app))
    monkeypatch.setattr(srv, "port_in_use", lambda p: False)
    monkeypatch.chdir(tmp_path)
    return srv.main(argv), seen


def test_a_simulated_radio_keeps_its_cooks_and_log_out_of_the_real_data_folder(tmp_path, monkeypatch, capsys):
    rc, _ = run_main(["--radio-sim", "basic", "--allow-sleep", "--port", "8999", "--host", "127.0.0.1", "--key", "k"], tmp_path, monkeypatch)
    out = capsys.readouterr().out
    assert rc == 0 and not (tmp_path / "data").exists()
    where = Path(next(x for x in out.splitlines() if "cooks and radio log go in" in x).split(" go in ")[1].split(",")[0])
    assert (where / "cooks").is_dir() and where != tmp_path and "roastcmd-radio-sim-" in where.name


@pytest.mark.parametrize("argv", [["--sim-speed", "5"], ["--radio-sim", "basic", "--sim-speed", "0"],
                                  ["--radio-sim", "basic", "--sim-speed", "nan"], ["--radio-args", "-x"],
                                  ["--radio-sim", "basic", "--radio-args", "-x"]])
def test_options_that_would_do_nothing_are_refused(argv, capsys):
    with pytest.raises(SystemExit):
        srv.main(argv)
    assert "error" in capsys.readouterr().err


def test_quoted_radio_args_lose_their_quotes_on_windows(monkeypatch):
    monkeypatch.setattr(srv.os, "name", "nt")
    assert srv.split_args(r'-c "C:\Program Files\x.py" -f 433.92M') == ["-c", r"C:\Program Files\x.py", "-f", "433.92M"]
