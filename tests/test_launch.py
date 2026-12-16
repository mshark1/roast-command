import socket
from datetime import datetime, timedelta

from roastcmd.cli import method_plan
from roastcmd.models import Phase, PhaseEvent, Roast
from roastcmd.server.launch import port_in_use, unfinished_cook
from roastcmd.store import CookStore

NOW = datetime.now().astimezone()


def test_unfinished_cook(tmp_path):
    store = CookStore(tmp_path)
    assert unfinished_cook(store, NOW) is None
    cid = store.create(Roast(9, 8, 22), method_plan(), NOW)
    assert unfinished_cook(store, NOW) is None  # never went in the oven
    store.append_event(cid, PhaseEvent(NOW - timedelta(hours=2), Phase.LOW_ROAST, 250))
    assert unfinished_cook(store, NOW) == cid
    assert unfinished_cook(store, NOW + timedelta(days=2)) is None
    store.append_event(cid, PhaseEvent(NOW, Phase.DONE))
    assert unfinished_cook(store, NOW) is None


def test_port_in_use():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        assert port_in_use(port)
    assert not port_in_use(port)
