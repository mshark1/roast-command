"""A probe that slips toward the outside must not make the meat look done or safe (#194)."""
from datetime import datetime, timedelta, timezone

import pytest

from roastcmd import debrief as db
from roastcmd.engine import CookEngine
from roastcmd.models import Phase, ProbeRole, Reading, Roast
from roastcmd.profiles import plan_for
from roastcmd.session import CookSession
from roastcmd.spikes import moved_probes
from roastcmd.store import CookStore

T0 = datetime(2026, 12, 20, 16, 0, tzinfo=timezone(timedelta(hours=-8)))


def rd(m, f, pid="tp08s-1", source="rtl_433"):
    return Reading(T0 + timedelta(minutes=m), pid, ProbeRole.MEAT, float(f), source)


def typed(m, f, pid="manual-meat-1"):
    return rd(m, f, pid, "manual")


def moves(*rs):
    return moved_probes(rs)[1]


@pytest.mark.scenario(168)
def test_a_jump_meat_cannot_make_is_a_move():
    m = moves(rd(0, 124), rd(1, 125), rd(2, 148), rd(3, 148))["tp08s-1"]
    assert (m.from_f, m.to_f, m.checked) == (125, 148, False)
    # over several 12 s packets, each step small enough for the spike filter
    assert moves(rd(0, 125), rd(.2, 134), rd(.4, 142), rd(.6, 147))
    assert moves(typed(0, 118), typed(10, 149))


@pytest.mark.parametrize("rs", [
    [rd(m, 40 + 2.4 * m) for m in range(50)],                       # a small bird in a very hot oven
    [rd(0, 100), rd(60, 145)],                                      # an hour of radio silence
    [typed(0, 60), typed(20, 105)],                                 # hand checks far apart
    [rd(0, 125), rd(.2, 90), rd(.4, 60)],                           # taken out: only rises count
    [rd(0, 140), rd(1, 80), rd(2, 72), rd(3, 110), rd(4, 142)],     # and put back where it was
])
def test_real_changes_are_not_moves(rs):
    assert moves(*rs) == {}
    assert moved_probes(rs)[0] == rs


def test_put_back_too_shallow_is_a_move():
    assert moves(rd(0, 140), rd(1, 80), rd(2, 72), rd(3, 149))


def test_reseated_probe_counts_again_but_not_what_it_read_meanwhile():
    trusted, m = moved_probes([rd(0, 125), rd(1, 148), rd(2, 149), rd(3, 127), rd(4, 128)])
    assert m == {} and [r.temp_f for r in trusted] == [125, 127, 128]


def test_put_back_after_the_middle_has_warmed_up():
    assert moves(typed(0, 118), typed(10, 148), typed(20, 133)) == {}
    assert moves(rd(0, 125), rd(1, 148), rd(2, 149), rd(10, 149), rd(11, 133)) == {}


def test_an_outer_layer_cooling_in_the_rest_stays_in_doubt():
    assert moves(rd(0, 125), *[rd(1 + m, 148 - m) for m in range(15)])


def test_what_a_hand_check_does():
    slip = [rd(0, 125), rd(1, 148)]
    assert moves(*slip, typed(2, 146)) == {}
    assert moves(*slip, typed(2, 127))["tp08s-1"].checked
    assert not moves(*slip, rd(2, 147, "tp08s-2"))["tp08s-1"].checked   # another probe left in is no check
    # the same typed-in line is not a second thermometer; Meat 2 is
    assert not moves(typed(0, 118), typed(10, 149), typed(12, 149))["manual-meat-1"].checked
    assert moves(typed(0, 118), typed(10, 149), typed(12, 148, "manual-meat-2")) == {}


def pork(tmp_path):
    store, plan = CookStore(tmp_path / "cooks"), plan_for("pork-loin", pull_temp_f=140.0)
    roast = Roast(4.0, 10, 13, start_temp_f=40, bone_in=False, cut="pork_loin")
    cid = store.create(roast, plan, T0)
    s = CookSession(store, cid, CookEngine(roast, plan))
    s.add_event(Phase.LOW_ROAST, T0, 325.0)
    said = []
    s.add_listener(lambda e: said.append((e["level"], e["text"])) if e["type"] == "notice" else None)
    return store, cid, s, said


def slipped(tmp_path):
    store, cid, s, said = pork(tmp_path)
    for m in range(0, 90):
        s.ingest_reading(rd(m, 40 + m * 85 / 89))
    for m in (90, 91):
        s.ingest_reading(rd(m, 148))
    return store, cid, s, said


def safety(s, m):
    return next(n for n in s.predict(T0 + timedelta(minutes=m)).notes if "NOT SAFE" in n or n.startswith("Reached"))


@pytest.mark.scenario(168)
def test_the_alarm_sounds_and_says_what_to_check(tmp_path):
    _, _, s, said = slipped(tmp_path)
    s.predict(T0 + timedelta(minutes=91))
    s.predict(T0 + timedelta(minutes=91.5))
    alarm, = [t for lv, t in said if lv == "alarm"]
    assert "may have moved" in alarm and "before you pull" in alarm and "Pull the roast now" not in alarm
    assert len([t for lv, t in said if lv == "warn" and "faster than meat heats" in t]) == 1


@pytest.mark.scenario(168)
def test_not_safe_until_checked(tmp_path):
    store, cid, s, _ = slipped(tmp_path)
    s.add_event(Phase.REST, T0 + timedelta(minutes=92))
    s.ingest_reading(rd(93, 149))
    assert safety(s, 94).startswith("NOT SAFE YET: tp08s-1 jumped") and "Meat 1" in safety(s, 94)
    # the same after a resume
    assert safety(CookSession(store, cid, store.load_engine(cid)), 94).startswith("NOT SAFE YET: tp08s-1 jumped")
    s.add_reading("m", 128, T0 + timedelta(minutes=95))
    assert "peak so far 128 F" in safety(s, 96)
    s.add_reading("m", 146, T0 + timedelta(minutes=110))
    assert safety(s, 111) == "Reached 145 F at the probe."


def test_a_check_that_agrees_makes_it_safe_and_undo_takes_that_back(tmp_path):
    _, _, s, _ = slipped(tmp_path)
    s.add_event(Phase.REST, T0 + timedelta(minutes=92))
    s.ingest_reading(rd(93, 149))
    s.add_reading("m", 147, T0 + timedelta(minutes=94))
    s.ingest_reading(rd(95, 149))
    assert safety(s, 96).startswith("Reached 145 F")
    s.undo()
    assert safety(s, 96).startswith("NOT SAFE YET")


def test_debrief_does_not_count_a_moved_probe(tmp_path):
    store, cid, s, _ = slipped(tmp_path)
    s.add_event(Phase.REST, T0 + timedelta(minutes=92))
    s.ingest_reading(rd(93, 149))
    t = db.debrief(store, cid)["temps"]
    assert t["reached_safe"] is None and "may have moved" in t["safe_why"]
    s.add_reading("m", 128, T0 + timedelta(minutes=95))
    t = db.debrief(store, cid)["temps"]
    assert t["reached_safe"] is False and t["safe_why"] is None
