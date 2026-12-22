"""A probe that slips toward the outside must not make the meat look done or safe (#194)."""
from datetime import datetime, timedelta, timezone

import pytest

from roastcmd import debrief as db
from roastcmd.engine import CookEngine
from roastcmd.models import Phase, PhaseEvent, ProbeRole, Reading, Roast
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
    assert (m.from_f, m.to_f, m.check) == (125, 148, None)
    # over several 12 s packets, each step small enough for the spike filter
    assert moves(rd(0, 125), rd(.2, 134), rd(.4, 142), rd(.6, 147))
    assert moves(typed(0, 118), typed(10, 149))
    assert moves(rd(0, 132), rd(1, 146.9))      # small, but enough to pass 145 F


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


@pytest.mark.parametrize("after", [
    [127, 128],                       # put back
    [140, 134, 129, 135, 149],        # slipped: the outer meat cools, then heats again
    [250, 200, 150, 120, 80],         # fell out and cools on the counter
])
def test_reading_lower_again_clears_nothing(after):
    trusted, m = moved_probes([rd(0, 125), rd(1, 148), *[rd(2 + i, f) for i, f in enumerate(after)]])
    assert set(m) == {"tp08s-1"} and [r.temp_f for r in trusted] == [125]


def test_what_a_hand_check_does():
    slip = [rd(0, 125), rd(1, 148)]
    assert moves(*slip, typed(2, 147), rd(3, 148)) == {}
    assert moves(*slip, typed(2, 127))["tp08s-1"].check.temp_f == 127
    assert moves(*slip, rd(3, 129), typed(4, 128), rd(5, 129)) == {}     # put back, then checked
    assert moves(*slip, rd(2, 147, "tp08s-2"))["tp08s-1"].check is None   # another probe left in is no check
    assert moves(*slip, typed(30, 148))["tp08s-1"].check                 # too long after the probe's last reading
    # the same typed-in line is not a second thermometer; Meat 2 is
    assert moves(typed(0, 118), typed(10, 149), typed(12, 149))["manual-meat-1"].check is None
    assert moves(typed(0, 118), typed(10, 149), typed(12, 148, "manual-meat-2")) == {}


def test_two_typed_lines_that_both_jumped_settle_each_other():
    m2 = "manual-meat-2"
    assert moves(typed(0, 118), typed(0, 118, m2), typed(10, 149), typed(10, 149, m2)) == {}
    apart = [typed(0, 118), typed(0, 118, m2), typed(10, 149), typed(10, 170, m2)]
    assert set(moves(*apart)) == {"manual-meat-1", m2}
    assert moves(*apart, typed(12, 128), typed(13, 129, m2)) == {}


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


def outcome(tmp_path, readings, pull, slip=True, sear=None):
    """(live safety note, debrief's reached_safe, its safe_why) at the last reading."""
    store, cid, s, _ = slipped(tmp_path) if slip else pork(tmp_path)
    s.eng.plan.sear_min = 8.0 if sear else 0.0
    s.eng.events.append(PhaseEvent(T0 + timedelta(minutes=pull), Phase.REST))
    store.append_event(cid, s.eng.events[-1])
    if sear:
        s.add_event(Phase.SEAR, T0 + timedelta(minutes=sear), 500.0)
    for r in sorted(readings, key=lambda r: r.t):
        s.eng.add_reading(r)
        store.append_reading(cid, r)
    t = db.debrief(store, cid)["temps"]
    return safety(s, (r.t - T0).total_seconds() / 60 + .1), t["reached_safe"], t["safe_why"]


def test_debrief_does_not_count_a_moved_probe(tmp_path):
    note, reached, why = outcome(tmp_path, [rd(93, 149)], 92)
    assert note.startswith("NOT SAFE YET") and reached is None and "may have moved" in why


@pytest.mark.parametrize("fell", [
    [250 - 17 * i for i in range(10)],                    # fell out, cools past 145 F
    [148 - i for i in range(20)] + [129 + i for i in range(21)],     # slipped, cools, back in the oven
])
def test_a_probe_out_of_place_never_makes_it_safe(tmp_path, fell):
    note, reached, _ = outcome(tmp_path, [rd(92.5 + i, f) for i, f in enumerate(fell)], 92)
    assert note.startswith("NOT SAFE YET") and reached is None


def test_a_check_before_the_pull_still_counts_after_it(tmp_path):
    second = [rd(m, 142, "tp08s-2") for m in (91, 91.8)] + [rd(94, 144, "tp08s-2"), rd(97, 146, "tp08s-2")]
    note, reached, _ = outcome(tmp_path, [typed(91.5, 128), *second], 92)
    assert "peak so far 128 F" in note and reached is False
    note, reached, _ = outcome(tmp_path / "b", [typed(91.5, 128), *second, typed(110, 146), rd(110.2, 146, "tp08s-2")], 92)
    assert note.startswith("Reached 145 F") and reached is True


def test_a_check_under_the_safe_temperature_does_not_clear_a_probe_over_it(tmp_path):
    note, reached, _ = outcome(tmp_path, [typed(91.5, 141), rd(93, 146)], 92)
    assert "peak so far 141 F" in note and reached is False


@pytest.mark.parametrize("sear", [None, 110])
def test_a_probe_pulled_out_after_145_f_does_not_take_the_result_back(tmp_path, sear):
    rs = [rd(m, 40 + m) for m in range(102)] + [rd(102 + i, 141 + i) for i in range(7)] + [rd(112, 190), rd(113, 230)]
    note, reached, why = outcome(tmp_path, rs, 102, slip=False, sear=sear)
    assert note.startswith("Reached 145 F") and reached is True and why is None
