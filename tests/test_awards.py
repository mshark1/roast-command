"""Ranks and trophies: the rules in roastcmd/awards.py and GET /api/awards."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from fastapi.testclient import TestClient

from roastcmd import awards
from roastcmd.server.app import Hub, create_app
from roastcmd.store import CookStore

TODAY = date(2026, 12, 22)


def cook(i: int, day: str = "2026-12-01", **kw) -> dict:
    y, m, d = map(int, day.split("-"))
    start = datetime(y, m, d, 11, 0, tzinfo=timezone.utc)
    f = {"id": f"c{i:03d}", "label": f"cook {i}", "cut": "prime_rib", "start": start, "done": start + timedelta(hours=6),
         "done_on": day, "counted": True, "full_method": True, "why_not": None, "safe_cut": False, "reached_safe": None,
         "error_min": 4.0, "in_window": True, "window_min": 40.0, "pull_after_reached_min": 2.0, "cp25_err": 9.0, "cp75_err": 3.0,
         "dinner_late_min": 3.0, "cold_start": True, "start_hour": 11, "start_on": day, "weight_lb": 8.0, "roast_min": 300.0, "rest_min": 25.0,
         "n_probes": 2, "all_probes_safe": False, "rest_safe_all": None, "notes_len": 0, "complete_record": True}
    f.update(kw)
    return f


def trophy(res: dict, tid: str) -> dict:
    return next(t for t in res["trophies"] if t["id"] == tid)


def levels(res: dict, tid: str) -> int:
    return len(trophy(res, tid)["earned"])


def test_no_cooks_is_a_cadet_with_nothing_earned():
    r = awards.evaluate([], TODAY)
    assert r["rank"]["id"] == "cadet" and r["counted_cooks"] == 0 and r["latest"] == []
    assert all(not t["earned"] for t in r["trophies"])
    assert r["rank"]["next"]["left"] == 3


def test_rank_follows_counted_cooks_only():
    facts = [cook(i) for i in range(3)] + [cook(9, counted=False, why_not="x")]
    r = awards.evaluate(facts, TODAY)
    assert r["counted_cooks"] == 3 and r["rank"]["id"] == "cook"
    assert r["skipped"] == [{"cook_id": "c009", "label": "cook 9", "why": "x"}]
    big = awards.evaluate([cook(i) for i in range(60)], TODAY)
    assert big["rank"]["id"] == "fleet-commander" and big["rank"]["next"] is None


def test_service_medal_levels_at_5_10_25_50():
    for n, want in [(4, 0), (5, 1), (10, 2), (25, 3), (50, 4)]:
        assert levels(awards.evaluate([cook(i) for i in range(n)], TODAY), "service-medal") == want


def test_a_cook_that_is_not_full_method_earns_no_accuracy_trophy():
    r = awards.evaluate([cook(1, full_method=False)], TODAY)
    for tid in ("forecast-commendation", "inside-the-window", "prompt-pull", "full-rest", "campaign-prime-rib"):
        assert levels(r, tid) == 0
    assert levels(r, "first-service") == 1


def test_accuracy_thresholds():
    assert levels(awards.evaluate([cook(1, error_min=10.0)], TODAY), "forecast-commendation") == 1
    assert levels(awards.evaluate([cook(1, error_min=-10.5)], TODAY), "forecast-commendation") == 0
    assert levels(awards.evaluate([cook(1, window_min=61.0)], TODAY), "inside-the-window") == 0
    assert levels(awards.evaluate([cook(1, in_window=False)], TODAY), "inside-the-window") == 0
    assert levels(awards.evaluate([cook(1, pull_after_reached_min=5.0)], TODAY), "prompt-pull") == 1
    assert levels(awards.evaluate([cook(1, pull_after_reached_min=5.1)], TODAY), "prompt-pull") == 0
    assert levels(awards.evaluate([cook(1, pull_after_reached_min=-1.0)], TODAY), "prompt-pull") == 0   # early is never rewarded


def test_safe_trophy_needs_a_safe_cut_with_the_temperature_confirmed():
    assert levels(awards.evaluate([cook(1, safe_cut=True, reached_safe=True, rest_safe_all=True)], TODAY), "safe-confirmed") == 1
    assert levels(awards.evaluate([cook(1, safe_cut=True, reached_safe=True, rest_safe_all=False)], TODAY), "safe-confirmed") == 0   # a probe that stayed cold
    assert levels(awards.evaluate([cook(1, safe_cut=False)], TODAY), "safe-confirmed") == 0


def test_field_notes_need_ten_characters():
    assert levels(awards.evaluate([cook(1, notes_len=9)], TODAY), "field-notes") == 0
    assert levels(awards.evaluate([cook(1, notes_len=10)], TODAY), "field-notes") == 1


def test_earned_levels_are_dated_by_the_cook_that_reached_them_and_progress_points_at_the_next():
    facts = [cook(i, day=f"2026-12-{i + 1:02d}") for i in range(6)]
    t = trophy(awards.evaluate(facts, TODAY), "service-medal")
    assert t["earned"] == [{"level": 1, "earned_on": "2026-12-05", "cook_id": "c004"}]
    assert t["progress"] == {"level": 2, "have": 6, "need": 10, "unit": "cooks", "detail": "6 of 10 cooks"}


def test_recurring_awards_come_back_each_period_and_missing_one_costs_nothing():
    facts = [cook(i, day=d) for i, d in enumerate(["2026-09-02", "2026-09-10", "2026-09-20", "2026-12-03", "2026-12-04", "2026-12-05"])]
    r = awards.evaluate(facts, TODAY)
    steady = next(x for x in r["recurring"] if x["id"] == "steady-month")
    assert [h["key"] for h in steady["history"]] == ["2026-09", "2026-12"]
    assert steady["this_period"]["earned"] is True and steady["this_period"]["detail"] == "Earned"
    muster = next(x for x in r["recurring"] if x["id"] == "quarterly-muster")
    assert [h["key"] for h in muster["history"]] == ["2026-Q3", "2026-Q4"]   # no cook in between needed
    assert r["counted_cooks"] == 6 and r["rank"]["id"] == "cook"


def test_steady_month_needs_a_majority_of_accurate_cooks():
    facts = [cook(1, error_min=3.0), cook(2, error_min=30.0), cook(3, error_min=40.0)]
    steady = next(x for x in awards.evaluate(facts, TODAY)["recurring"] if x["id"] == "steady-month")
    assert steady["this_period"]["earned"] is False and steady["history"] == []


def test_annual_ribbon_has_two_levels():
    facts = [cook(i, day=f"2026-{i // 4 + 1:02d}-{i % 4 + 1:02d}") for i in range(12)]
    ribbon = next(x for x in awards.evaluate(facts, TODAY)["recurring"] if x["id"] == "annual-service")
    assert [h["level"] for h in ribbon["history"]] == [1, 2] and ribbon["this_period"]["level"] == 2


def test_latest_is_newest_first_and_capped_at_five():
    facts = [cook(i, day=f"2026-12-{i + 1:02d}") for i in range(12)]
    latest = awards.evaluate(facts, TODAY)["latest"]
    assert len(latest) == 5 and [e["earned_on"] for e in latest] == sorted((e["earned_on"] for e in latest), reverse=True)


def test_the_page_fixture_is_what_evaluate_returns_shape_wise():
    import json
    from pathlib import Path
    fx = json.loads((Path(__file__).resolve().parents[1] / "web" / "fixtures" / "awards.json").read_text(encoding="utf-8"))
    assert fx["rules_version"] == awards.RULES_VERSION
    assert set(fx) == set(awards.evaluate([], TODAY))
    assert {t["id"] for t in fx["trophies"]} == {t.id for t in awards.TROPHIES}
    assert {t["id"] for t in fx["recurring"]} == {t.id for t in awards.RECURRING}
    assert {t["id"] for t in fx["seasonal"]} == {t.id for t in awards.SEASONAL} | {t.id for t in awards.LIMITED}


def test_no_trophy_rewards_speed_or_a_low_pull():
    """Guard the design rule: nothing in a rule's words may praise being fast, early, short or cooler."""
    text = " ".join(t.rule.lower() for t in awards.TROPHIES) + " ".join(r.rule.lower() for r in awards.RECURRING)
    text += " ".join(t.rule.lower() for t in awards.SEASONAL) + " ".join(t.rule.lower() for t in awards.LIMITED)
    for word in ("fastest", "quickest", "shortest", "lowest", "earliest", "speed", "streak", "leaderboard"):
        assert word not in text


def test_endpoint_on_an_empty_kitchen(tmp_path):
    hub = Hub(CookStore(tmp_path / "cooks"), mode="live", key="k")
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        r = c.get("/api/awards")
        assert r.status_code == 200
        body = r.json()
        assert body["rank"]["id"] == "cadet" and body["counted_cooks"] == 0 and len(body["trophies"]) == len(awards.TROPHIES)


# ---- the larger catalog

def test_ids_are_unique_and_every_trophy_has_a_group_and_levels():
    ids = [t.id for t in awards.TROPHIES] + [t.id for t in awards.RECURRING] + [t.id for t in awards.SEASONAL] + [t.id for t in awards.LIMITED]
    assert len(ids) == len(set(ids))
    for t in awards.TROPHIES:
        assert t.group in {"service", "accuracy", "completion", "craft", "discipline"}
        assert list(t.levels) == sorted(set(t.levels)) and t.levels[0] >= 1


def test_holidays_fall_on_the_right_days():
    w = {s.id: s.window for s in awards.SEASONAL}
    assert w["thanksgiving-table"](2026) == (date(2026, 11, 26),) * 2
    assert w["thanksgiving-table"](2027)[0] == date(2027, 11, 25)
    assert w["mothers-day-table"](2026)[0] == date(2026, 5, 10)
    assert w["fathers-day-table"](2026)[0] == date(2026, 6, 21)
    assert w["memorial-day-table"](2026) == (date(2026, 5, 23), date(2026, 5, 25))
    assert w["labor-day-table"](2026) == (date(2026, 9, 5), date(2026, 9, 7))
    assert w["easter-table"](2026)[1] == date(2026, 4, 5) and w["easter-table"](2027)[1] == date(2027, 3, 28)
    assert w["new-years-table"](2027) == (date(2026, 12, 31), date(2027, 1, 1))


def season(res: dict, sid: str) -> dict:
    return next(s for s in res["seasonal"] if s["id"] == sid)


def test_a_holiday_edition_is_earned_once_a_year_and_kept():
    facts = [cook(1, "2026-11-26"), cook(2, "2027-11-25"), cook(3, "2027-11-25", counted=False, why_not="x")]
    r = awards.evaluate(facts, date(2027, 12, 1))
    t = season(r, "thanksgiving-table")
    assert [e["label"] for e in t["editions"]] == ["2026", "2027"]
    assert t["current"]["label"] == "2028" and t["current"]["state"] == "upcoming"
    assert season(r, "christmas-table")["editions"] == []


def test_a_holiday_cook_that_does_not_count_earns_no_edition():
    r = awards.evaluate([cook(1, "2026-11-26", counted=False, why_not="x")], date(2026, 11, 27))
    assert season(r, "thanksgiving-table")["editions"] == []


def test_new_years_edition_can_come_from_either_side_of_the_year():
    assert [e["label"] for e in season(awards.evaluate([cook(1, "2026-12-31")], TODAY), "new-years-table")["editions"]] == ["2027"]
    assert [e["label"] for e in season(awards.evaluate([cook(1, "2027-01-01")], TODAY), "new-years-table")["editions"]] == ["2027"]


def test_the_edition_that_is_open_today_says_so():
    assert season(awards.evaluate([], date(2026, 11, 26)), "thanksgiving-table")["current"]["state"] == "open"


def test_the_limited_edition_closes_and_is_never_shown_as_a_loss():
    early = season(awards.evaluate([cook(1, "2026-12-01")], TODAY), "founding-table")
    assert early["kind"] == "limited" and early["current"]["state"] == "earned" and len(early["editions"]) == 1
    kept = season(awards.evaluate([cook(1, "2027-06-30")], date(2027, 7, 2)), "founding-table")
    assert kept["current"]["state"] == "earned"                          # earned, so it stays on the page
    gone = awards.evaluate([cook(1, "2027-08-01")], date(2027, 8, 2))
    assert "founding-table" not in {x["id"] for x in gone["seasonal"]}    # closed and not earned: not listed at all
    assert season(awards.evaluate([], TODAY), "founding-table")["current"]["state"] == "open"


def test_a_hidden_trophy_is_veiled_until_it_is_earned():
    r = awards.evaluate([cook(1)], TODAY)
    veiled = trophy(r, "on-the-minute")
    assert veiled["name"] == "Hidden trophy" and veiled["progress"] is None and "minute" not in veiled["rule_text"].lower()
    r = awards.evaluate([cook(1, error_min=1.0)], TODAY)
    assert trophy(r, "on-the-minute")["name"] == "On the Minute" and levels(r, "on-the-minute") == 1


def test_a_hidden_trophy_never_appears_in_closest_to_earning():
    r = awards.evaluate([cook(i, error_min=1.0) for i in range(2)], TODAY)
    assert all(not t["hidden"] or t["earned"] for t in r["in_progress"])


def test_personal_best_needs_five_earlier_cooks_and_a_closer_forecast():
    errs = [9.0, 8.0, 7.0, 6.0, 5.0, 3.0, 3.0, 2.5]
    facts = [cook(i, day=f"2026-12-{i + 1:02d}", error_min=e) for i, e in enumerate(errs)]
    t = trophy(awards.evaluate(facts, TODAY), "personal-best")
    assert [r["cook_id"] for r in t["earned"]] == ["c005"]          # 3.0 beats 5.0; the second 3.0 does not; 2.5 is the 2nd best
    assert t["progress"]["have"] == 2


def test_steady_hand_is_the_best_run_and_a_miss_does_not_take_it_back():
    errs = [3, 4, 5, 6, 30, 2, 3]
    facts = [cook(i, day=f"2026-12-{i + 1:02d}", error_min=float(e)) for i, e in enumerate(errs)]
    t = trophy(awards.evaluate(facts, TODAY), "steady-hand")
    assert len(t["earned"]) == 1 and t["progress"]["have"] == 4


def test_back_at_the_grill_counts_a_break_of_60_days():
    facts = [cook(1, "2026-01-01"), cook(2, "2026-03-02"), cook(3, "2026-03-12"), cook(4, "2026-05-12")]
    assert trophy(awards.evaluate(facts, TODAY), "back-at-the-grill")["progress"]["have"] == 2


def test_months_aboard_counts_different_months_not_cooks():
    facts = [cook(i, day=f"2026-0{m}-0{d}") for i, (m, d) in enumerate([(1, 1), (1, 2), (3, 1), (3, 2), (5, 1)])]
    t = trophy(awards.evaluate(facts, TODAY), "months-aboard")
    assert t["progress"]["have"] == 3 and levels(awards.evaluate(facts, TODAY), "months-aboard") == 1


def test_dual_operations_needs_two_cooks_in_the_oven_at_once():
    a = cook(1, "2026-12-01")
    b = cook(2, "2026-12-01", start=a["start"] + timedelta(hours=2), done=a["done"] + timedelta(hours=2))
    c = cook(3, "2026-12-09")
    assert levels(awards.evaluate([a, b, c], TODAY), "dual-operations") == 1
    assert levels(awards.evaluate([a, c], TODAY), "dual-operations") == 0


def test_full_muster_needs_every_cut_full_method():
    cuts = [c for c, _, _ in awards.CUTS]
    facts = [cook(i, day=f"2026-11-{i + 1:02d}", cut=c) for i, c in enumerate(cuts)]
    assert levels(awards.evaluate(facts, TODAY), "full-muster") == 1
    assert levels(awards.evaluate(facts[:-1], TODAY), "full-muster") == 0


def test_experimental_cuts_are_marked_provisional():
    r = awards.evaluate([], TODAY)
    assert trophy(r, "campaign-prime-rib")["provisional"] is False
    assert trophy(r, "campaign-chicken")["provisional"] is True


def test_every_probe_confirmed_needs_two_probes_all_safe():
    ok = cook(1, cut="chicken", safe_cut=True, reached_safe=True, all_probes_safe=True)
    one = cook(2, cut="chicken", safe_cut=True, reached_safe=True, all_probes_safe=True, n_probes=1)
    assert levels(awards.evaluate([ok], TODAY), "every-probe-confirmed") == 1
    assert levels(awards.evaluate([one], TODAY), "every-probe-confirmed") == 0


def test_record_keepers_month_and_four_quarters():
    r = awards.evaluate([cook(1, "2026-12-01", notes_len=12), cook(2, "2026-12-02", notes_len=11)], TODAY)
    assert next(x for x in r["recurring"] if x["id"] == "record-keepers-month")["this_period"]["earned"] is True
    q = [cook(i, day=d) for i, d in enumerate(["2026-01-05", "2026-04-05", "2026-07-05", "2026-10-05"])]
    four = next(x for x in awards.evaluate(q, TODAY)["recurring"] if x["id"] == "four-quarters")
    assert four["this_period"]["earned"] is True
    three = next(x for x in awards.evaluate(q[:3], TODAY)["recurring"] if x["id"] == "four-quarters")
    assert three["this_period"]["earned"] is False and "3 of 4" in three["this_period"]["detail"]


def test_the_limited_editions_dates_read_in_plain_words_on_every_platform():
    assert season(awards.evaluate([], TODAY), "founding-table")["when"] == "January 1, 2026 to June 30, 2027"


# ---- review round (#211): the rules that read a cook folder, and the wording of the rules

def test_dual_operations_does_not_count_a_roast_that_went_in_after_the_first_came_out():
    a = cook(1, "2026-12-01", pull=datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc))   # out of the oven at 3 pm, done at 5 pm
    b = cook(2, "2026-12-01", start=datetime(2026, 12, 1, 15, 30, tzinfo=timezone.utc),
             done=datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc))
    assert levels(awards.evaluate([a, b], TODAY), "dual-operations") == 0


def test_steady_month_and_record_keepers_month_stay_earned_when_a_later_cook_misses():
    steady = [cook(i, f"2026-11-0{i}", error_min=3.0) for i in (1, 2, 3)] + [cook(4, "2026-11-09", error_min=40.0),
                                                                          cook(5, "2026-11-10", error_min=40.0), cook(6, "2026-11-11", error_min=40.0)]
    r = awards.evaluate(steady, date(2026, 11, 20))
    s = next(x for x in r["recurring"] if x["id"] == "steady-month")
    assert s["this_period"]["earned"] is True and s["periods_earned"] == 1
    keep = [cook(1, "2026-11-01", notes_len=12), cook(2, "2026-11-02", notes_len=12), cook(3, "2026-11-03", notes_len=0)]
    k = next(x for x in awards.evaluate(keep, date(2026, 11, 20))["recurring"] if x["id"] == "record-keepers-month")
    assert k["this_period"]["earned"] is True


def test_a_holiday_dinner_done_before_3_am_belongs_to_the_evening_before():
    late = cook(1, "2026-12-26", done=datetime(2026, 12, 26, 1, 30, tzinfo=timezone.utc))
    assert [e["label"] for e in season(awards.evaluate([late], TODAY), "christmas-table")["editions"]] == ["2026"]
    after = cook(2, "2026-12-26", done=datetime(2026, 12, 26, 3, 30, tzinfo=timezone.utc))
    assert season(awards.evaluate([after], TODAY), "christmas-table")["editions"] == []


def test_dawn_watch_is_gone():
    assert "dawn-watch" not in {t.id for t in awards.TROPHIES}     # it rewarded cooking through the night


# A real cook folder, built the way the debrief tests build one, so the rules that read it are run for real.

from roastcmd.models import Phase, PhaseEvent, ProbeRole, Reading, Roast   # noqa: E402
from roastcmd.profiles import plan_for   # noqa: E402

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)


def _at(m):
    return T0 + timedelta(minutes=m)


def save_cook(store, profile="prime-rib-cold-start", cut="prime_rib", pull_m=200, rest_m=40, probes=(("tp08s-1", 118.0, 126.0),), source="rtl_433",
              plan_changes=None, extra_readings=(), pull_temp=None, dropped=()):
    """probes: (id, temperature at the pull, highest in the rest). The pull is at minute `pull_m`, done `rest_m` after it."""
    plan = plan_for(profile, **(plan_changes or {}))
    cid = store.create(Roast(9, 9, 19, ribs=4, cut=cut), plan, T0, "t")
    for m, ph, sp in ((0, Phase.LOW_ROAST, 250), (pull_m, Phase.REST, None), (pull_m + rest_m, Phase.DONE, None)):
        store.append_event(cid, PhaseEvent(_at(m), ph, sp, ""))
    target = plan.pull_temp_f if pull_temp is None else pull_temp
    for pid, at_pull, peak in probes:
        for m in range(0, pull_m - 4, 5):                                   # a steady rise to the pull
            store.append_reading(cid, Reading(_at(m), pid, ProbeRole.MEAT, 60.0 + (at_pull - 60.0) * m / pull_m, source))
        if pid in dropped:                                                   # this probe's signal was lost before the pull
            continue
        store.append_reading(cid, Reading(_at(pull_m - 1), pid, ProbeRole.MEAT, max(at_pull, target), source))
        for k, m in enumerate(range(pull_m + 5, pull_m + rest_m, 5)):        # then up to its peak in the rest
            store.append_reading(cid, Reading(_at(m), pid, ProbeRole.MEAT, min(peak, at_pull + (k + 1) * 3.0), source))
        if peak > at_pull:
            store.append_reading(cid, Reading(_at(pull_m + rest_m - 2), pid, ProbeRole.MEAT, peak, source))
    for r in extra_readings:
        store.append_reading(cid, r)
    return cid


@pytest.fixture
def store(tmp_path):
    return CookStore(tmp_path / "cooks")


def _f(store, cid, **kw):
    awards._cache.clear()
    return awards.facts_for(store, cid, **kw)


def test_a_plain_prime_rib_cook_is_counted_and_full_method(store):
    f = _f(store, save_cook(store))
    assert f["counted"] and f["full_method"], f["why_not"]


def test_a_cook_with_no_rest_planned_or_held_is_not_full_method(store):
    f = _f(store, save_cook(store, plan_changes={"rest_min": 0.0}, rest_m=0))
    assert f["counted"] and not f["full_method"]            # the rest the profile asks for was not held, whatever the plan said


def test_a_rest_shorter_than_the_profiles_is_not_full_method_even_if_planned_short(store):
    f = _f(store, save_cook(store, plan_changes={"rest_min": 10.0}, rest_m=10))
    assert f["counted"] and not f["full_method"]


def test_pork_pulled_at_146_with_no_rest_earns_no_safe_trophy(store):
    cid = save_cook(store, profile="pork-loin", cut="pork_loin", probes=(("tp08s-1", 146.0, 148.0),), rest_m=1, plan_changes={"rest_min": 0.0},
                    pull_temp=140.0)
    f = _f(store, cid)
    assert not f["full_method"]
    r = awards.evaluate([f], TODAY)
    assert levels(r, "safe-confirmed") == 0 and levels(r, "full-rest") == 0


def test_two_probes_where_the_colder_one_never_got_safe_is_not_counted(store):
    cid = save_cook(store, profile="roast-chicken", cut="chicken", pull_m=120, rest_m=30,
                    probes=(("tp08s-1", 160.0, 168.0), ("tp08s-2", 120.0, 127.0)))
    f = _f(store, cid)
    assert not f["counted"] and "every probe" in f["why_not"]


def test_a_probe_that_dropped_out_cold_is_not_ignored_because_the_other_was_fine(store, monkeypatch):
    """The debrief's own check can come out True when the cold probe's readings were set aside as untrusted (#211 review),
    so the rule looks at every probe itself."""
    real = awards.debrief.debrief

    def lenient(st, cid):
        d = real(st, cid)
        d["temps"]["reached_safe"] = True
        return d
    monkeypatch.setattr(awards.debrief, "debrief", lenient)
    cid = save_cook(store, profile="roast-chicken", cut="chicken", pull_m=120, rest_m=30, dropped=("tp08s-2",),
                    probes=(("tp08s-1", 160.0, 168.0), ("tp08s-2", 120.0, 127.0)))
    f = _f(store, cid)
    assert f["rest_safe_all"] is False and not f["counted"]


def test_a_hand_check_before_the_pull_does_not_stop_a_safe_cook_counting(store):
    """The app asks for a hand check before the pull; typed readings are their own probe with nothing in the rest."""
    typed = Reading(_at(60), "manual-meat-1", ProbeRole.MEAT, 110.0, "manual")
    cid = save_cook(store, profile="roast-chicken", cut="chicken", pull_m=120, rest_m=30,
                    probes=(("tp08s-1", 160.0, 168.0),), extra_readings=[typed])
    f = _f(store, cid)
    assert f["rest_safe_all"] is True and f["counted"], f["why_not"]


def test_a_radio_probe_that_dropped_out_still_fails_next_to_a_hand_check(store, monkeypatch):
    typed = Reading(_at(60), "manual-meat-1", ProbeRole.MEAT, 110.0, "manual")
    real = awards.debrief.debrief
    monkeypatch.setattr(awards.debrief, "debrief", lambda st, cid: {**real(st, cid), "temps": {**real(st, cid)["temps"], "reached_safe": True}})
    cid = save_cook(store, profile="roast-chicken", cut="chicken", pull_m=120, rest_m=30, dropped=("tp08s-2",),
                    probes=(("tp08s-1", 160.0, 168.0), ("tp08s-2", 120.0, 127.0)), extra_readings=[typed])
    assert _f(store, cid)["rest_safe_all"] is False


def test_a_cook_whose_only_probes_are_hand_checks_with_no_rest_reading_has_nothing_confirming_it(store):
    typed = Reading(_at(100), "manual-meat-1", ProbeRole.MEAT, 150.0, "manual")
    cid = save_cook(store, profile="roast-chicken", cut="chicken", pull_m=120, rest_m=30, probes=(), extra_readings=[typed])
    f = _f(store, cid)
    assert f["rest_safe_all"] is False and not f["counted"]


def test_the_debriefs_own_safe_check_must_pass_too(store, monkeypatch):
    """Every probe reads above the safe temperature, but the debrief says it is in doubt (a probe that jumped and may
    have moved): the cook earns nothing."""
    real = awards.debrief.debrief

    def doubtful(st, cid):
        d = real(st, cid)
        d["temps"]["reached_safe"] = None
        d["temps"]["safe_why"] = "tp08s-1 jumped 40 F and may have moved."
        return d
    monkeypatch.setattr(awards.debrief, "debrief", doubtful)
    cid = save_cook(store, profile="roast-chicken", cut="chicken", pull_m=120, rest_m=30, probes=(("tp08s-1", 160.0, 168.0),))
    f = _f(store, cid)
    assert f["rest_safe_all"] is True and not f["counted"]


def test_every_probe_safe_in_the_rest_is_counted(store):
    cid = save_cook(store, profile="roast-chicken", cut="chicken", pull_m=120, rest_m=30,
                    probes=(("tp08s-1", 160.0, 168.0), ("tp08s-2", 160.0, 166.0)))
    f = _f(store, cid)
    assert f["counted"] and f["rest_safe_all"] is True, f["why_not"]


def test_a_roast_left_in_long_after_the_pull_temperature_is_not_full_method(store):
    held = Reading(_at(150), "tp08s-1", ProbeRole.MEAT, 119.0, "rtl_433")      # at the pull temperature from minute 150; pulled at 200
    f = _f(store, save_cook(store, extra_readings=[held]))
    assert f["counted"] and f["pull_after_reached_min"] > awards.LATE_PULL_MIN and not f["full_method"]


def test_a_pull_temperature_the_profile_does_not_offer_is_not_full_method(store):
    f = _f(store, save_cook(store, plan_changes={"pull_temp_f": 109.0}, pull_temp=109.0, probes=(("tp08s-1", 109.0, 120.0),)))
    assert f["counted"] and not f["full_method"]


def test_a_cook_under_30_minutes_from_roast_in_to_pull_is_not_counted(store):
    assert "30 minutes" in (_f(store, save_cook(store, pull_m=20, rest_m=5))["why_not"] or "")


def test_a_pull_worked_out_from_a_serving_temperature_is_accepted():
    prof = next(p for p in awards.profiles.PROFILES if p.id == "pork-loin")
    assert awards._pull_temp_allowed({"serve_temp_f": 150.0, "pull_temp_f": 136.0}, prof) is True
    assert awards._pull_temp_allowed({"serve_temp_f": None, "pull_temp_f": 136.0}, prof) is False
    assert awards._pull_temp_allowed({"serve_temp_f": None, "pull_temp_f": 140.0}, prof) is True


def test_every_profile_defaults_to_a_pull_temperature_it_offers():
    for p in awards.profiles.PROFILES:
        assert any(abs(p.pull_temp_f - o) < 0.5 for o, _ in p.pull_options), p.id


def test_a_cook_that_is_only_simulated_is_not_counted_even_with_a_torn_or_typed_line(store):
    cid = save_cook(store, source="sim")
    with open(store.path(cid) / "readings.jsonl", "a", encoding="utf-8") as fh:
        fh.write('{"t": "2026-03-01T15:00:00+00:00", "probe_id": "tp08s-1", "role": "meat", "te')     # torn
        fh.write("\n" + json.dumps({"t": _at(150).isoformat(), "probe_id": "tp08s-1", "role": "meat", "temp_f": 100.0, "source": "manual"}) + "\n")
    assert "Simulated" in (_f(store, cid)["why_not"] or "")
    assert _f(store, cid, allow_sim=True)["counted"]


def test_an_imported_cook_is_not_counted(store):
    cid = save_cook(store)
    (store.path(cid) / "imported.json").write_text("{}", encoding="utf-8")
    assert "Imported" in (_f(store, cid)["why_not"] or "")


def test_a_new_note_or_a_corrected_reading_shows_without_a_restart(store):
    cid = save_cook(store)
    awards._cache.clear()
    assert awards.facts_for(store, cid)["notes_len"] == 0
    (store.path(cid) / "notes.txt").write_text("a careful note about this roast", encoding="utf-8")
    assert awards.facts_for(store, cid)["notes_len"] > 10                         # the cache is not cleared: the stamp changed
    before = awards.facts_for(store, cid)
    assert awards.facts_for(store, cid) is before                                  # unchanged files: the same facts
    store.append_reading(cid, Reading(_at(205), "tp08s-1", ProbeRole.MEAT, 140.0, "manual"))
    assert awards.facts_for(store, cid) is not before                              # the readings file changed


# ------------------------------------------------------------------ stats and personal records (#268)

def records(res: dict) -> dict:
    return {r["id"]: r for r in res["stats"]["records"]}


def test_no_cooks_has_empty_stats_and_no_records():
    st = awards.evaluate([], TODAY)["stats"]
    assert st == {"totals": {"cooks": 0, "hours": 0.0, "pounds": 0.0}, "by_cut": [], "by_month": [], "records": [],
                  "streak": {"best": 0, "current": 0}}


def test_stats_total_only_counted_cooks():
    facts = [cook(1, weight_lb=10.0, roast_min=180.0), cook(2, "2026-12-02", weight_lb=6.0, roast_min=120.0),
             cook(3, "2026-12-03", counted=False, why_not="Simulated readings only.", weight_lb=50.0, roast_min=900.0)]
    st = awards.evaluate(facts, TODAY)["stats"]
    assert st["totals"] == {"cooks": 2, "hours": 5.0, "pounds": 16.0}


def test_stats_by_cut_and_month():
    facts = [cook(1, "2026-10-05", weight_lb=8.0), cook(2, "2026-11-05", cut="chicken", weight_lb=4.5),
             cook(3, "2026-11-20", weight_lb=9.0), cook(4, "2026-12-01", weight_lb=7.0)]
    st = awards.evaluate(facts, TODAY)["stats"]
    assert [(c["cut"], c["name"], c["cooks"], c["pounds"]) for c in st["by_cut"]] == [
        ("prime_rib", "Prime rib", 3, 24.0), ("chicken", "Whole chicken", 1, 4.5)]
    assert [(m["key"], m["label"], m["cooks"]) for m in st["by_month"]] == [
        ("2026-10", "October 2026", 1), ("2026-11", "November 2026", 2), ("2026-12", "December 2026", 1)]


def test_by_month_shows_only_the_latest_twelve():
    facts = [cook(i, f"{2025 + (i - 1) // 12}-{(i - 1) % 12 + 1:02d}-10") for i in range(1, 17)]
    months = awards.evaluate(facts, TODAY)["stats"]["by_month"]
    assert len(months) == 12 and months[0]["key"] == "2025-05" and months[-1]["key"] == "2026-04"


def test_records_point_at_the_cook_and_its_date():
    facts = [cook(1, "2026-10-05", weight_lb=8.0, rest_min=20.0, roast_min=250.0, error_min=-6.0),
             cook(2, "2026-11-05", weight_lb=12.5, rest_min=45.0, roast_min=400.0, error_min=1.0),
             cook(3, "2026-11-20", weight_lb=9.0, rest_min=30.0, roast_min=300.0, error_min=-3.0)]
    r = records(awards.evaluate(facts, TODAY))
    assert (r["heaviest-roast"]["cook_id"], r["heaviest-roast"]["value"], r["heaviest-roast"]["text"]) == ("c002", 12.5, "12 lb 8 oz")
    assert (r["closest-forecast"]["cook_id"], r["closest-forecast"]["text"]) == ("c002", "1 min off the forecast")
    assert (r["longest-rest"]["cook_id"], r["longest-rest"]["text"]) == ("c002", "45 min")
    assert "longest-cook" not in r
    assert r["heaviest-roast"]["earned_on"] == "2026-11-05"
    assert r["busiest-month"]["text"] == "2 cooks in November 2026" and r["busiest-month"]["cook_id"] == "c002"


def test_a_tie_goes_to_the_earlier_cook():
    facts = [cook(1, "2026-10-05", weight_lb=10.0), cook(2, "2026-11-05", weight_lb=10.0)]
    assert records(awards.evaluate(facts, TODAY))["heaviest-roast"]["cook_id"] == "c001"


def test_the_forecast_record_needs_a_full_method_cook():
    facts = [cook(1, "2026-10-05", error_min=0.2, full_method=False), cook(2, "2026-11-05", error_min=-5.0)]
    r = records(awards.evaluate(facts, TODAY))["closest-forecast"]
    assert r["cook_id"] == "c002" and r["value"] == 5.0
    assert "closest-forecast" not in records(awards.evaluate([cook(1, error_min=0.2, full_method=False)], TODAY))


def test_a_cook_with_no_rest_or_weight_leaves_those_records_out():
    r = records(awards.evaluate([cook(1, rest_min=None, weight_lb=None, error_min=None)], TODAY))
    assert not set(r) & {"heaviest-roast", "closest-forecast", "longest-rest"}


def test_spot_on_forecast_is_worded_without_a_zero():
    r = records(awards.evaluate([cook(1, error_min=0.1)], TODAY))["closest-forecast"]
    assert r["text"] == "Spot on"


def test_records_never_use_loss_words():
    facts = [cook(i, f"2026-{i:02d}-05", error_min=float(i)) for i in range(1, 9)]
    text = json.dumps(awards.evaluate(facts, TODAY)["stats"]).lower()
    for bad in ("missed", "lost", "broken", "worst", "fell behind", "fail"):
        assert bad not in text


# ------------------------------------------------------------------ the weekly streak (#268)

def weekly(*days: str) -> list[dict]:
    return [cook(i, d) for i, d in enumerate(days, 1)]


def streak_weeks(facts: list[dict]) -> int:
    return levels_run(awards.evaluate(facts, TODAY))


def levels_run(res: dict) -> int:
    return res["stats"]["streak"]["best"]


def test_cooks_in_consecutive_weeks_make_a_streak():
    res = awards.evaluate(weekly("2026-11-02", "2026-11-09", "2026-11-17", "2026-11-24"), TODAY)
    assert res["stats"]["streak"]["best"] == 4 and levels(res, "weekly-streak") == 2     # levels at 2 and 4 weeks


def test_two_cooks_in_one_week_are_one_week():
    assert streak_weeks(weekly("2026-11-02", "2026-11-04", "2026-11-06")) == 1


def test_weeks_run_monday_to_sunday():
    assert streak_weeks(weekly("2026-11-01", "2026-11-02")) == 2          # a Sunday, then the Monday after


def test_one_skipped_week_a_quarter_is_forgiven_and_does_not_count_as_a_week():
    # weeks of Oct 5, Oct 19 (Oct 12 skipped), Oct 26: 3 cooked weeks in a run
    assert streak_weeks(weekly("2026-10-06", "2026-10-20", "2026-10-27")) == 3


def test_a_second_skipped_week_in_the_same_quarter_ends_the_run():
    # skips Oct 12 and Nov 2, both in Q4: the second one ends it
    res = awards.evaluate(weekly("2026-10-06", "2026-10-20", "2026-10-27", "2026-11-10"), TODAY)
    assert res["stats"]["streak"]["best"] == 3


def test_forgiveness_comes_back_in_a_new_quarter():
    # skips Sep 21 (Q3) and Oct 12 (Q4): one in each quarter
    assert streak_weeks(weekly("2026-09-15", "2026-09-29", "2026-10-06", "2026-10-20")) == 4


def test_two_skipped_weeks_in_a_row_end_the_run_and_the_best_run_is_kept():
    facts = weekly("2026-09-01", "2026-09-08", "2026-09-15", "2026-10-13", "2026-10-20")
    res = awards.evaluate(facts, TODAY)
    assert res["stats"]["streak"]["best"] == 3 and levels(res, "weekly-streak") == 1


def test_the_streak_trophy_is_dated_by_the_cook_that_made_the_week():
    res = awards.evaluate(weekly("2026-11-02", "2026-11-09"), TODAY)
    row = trophy(res, "weekly-streak")["earned"][0]
    assert row["level"] == 1 and row["cook_id"] == "c002" and row["earned_on"] == "2026-11-09"


def test_a_cook_that_does_not_count_adds_no_week():
    facts = weekly("2026-11-02", "2026-11-16")
    facts[1]["counted"] = False
    assert streak_weeks(facts) == 1


def test_the_current_run_is_shown_only_while_it_is_going_and_never_as_a_loss():
    live = awards.evaluate(weekly("2026-12-07", "2026-12-14"), TODAY)["stats"]["streak"]      # TODAY is 2026-12-22
    assert live == {"best": 2, "current": 2}
    quiet = awards.evaluate(weekly("2026-11-02", "2026-11-09"), TODAY)["stats"]["streak"]
    assert quiet == {"best": 2, "current": 0}


# ------------------------------------------------------------------ more hidden trophies, and revealing them (#268)

def veiled(res: dict) -> dict:
    return {t["id"]: t for t in res["trophies"] if t["veiled"]}


def test_the_new_hidden_trophies_are_veiled_until_earned_and_never_in_closest_to_earning():
    res = awards.evaluate([cook(1)], TODAY)
    for tid in ("operation-whole-hog", "heavy-ordnance", "light-duty", "second-helping", "bullseye", "intercalary-service",
                "ill-omened-service", "long-weekend-campaign"):
        t = trophy(res, tid)
        assert t["hidden"] and t["veiled"] and t["name"] == "Hidden trophy" and t["progress"] is None and not t["earned"]
    assert not [t for t in res["in_progress"] if t["hidden"]]


def test_whole_hog_needs_50_lb_and_a_counted_cook_only():
    assert levels(awards.evaluate([cook(1, weight_lb=49.9)], TODAY), "operation-whole-hog") == 0
    assert levels(awards.evaluate([cook(1, weight_lb=50.0, full_method=False)], TODAY), "operation-whole-hog") == 1
    assert levels(awards.evaluate([cook(1, weight_lb=60.0, counted=False, why_not="x")], TODAY), "operation-whole-hog") == 0


def test_heavy_ordnance_and_light_duty_need_a_full_method_cook():
    assert levels(awards.evaluate([cook(1, weight_lb=20.0)], TODAY), "heavy-ordnance") == 1
    assert levels(awards.evaluate([cook(1, weight_lb=20.0, full_method=False)], TODAY), "heavy-ordnance") == 0
    assert levels(awards.evaluate([cook(1, weight_lb=1.5)], TODAY), "light-duty") == 1
    assert levels(awards.evaluate([cook(1, weight_lb=2.0)], TODAY), "light-duty") == 0
    assert levels(awards.evaluate([cook(1, weight_lb=None)], TODAY), "light-duty") == 0


def test_bullseye_needs_all_three_checks_within_two_minutes():
    ok = cook(1, cp25_err=-1.5, error_min=0.5, cp75_err=2.0)
    assert levels(awards.evaluate([ok], TODAY), "bullseye") == 1
    assert levels(awards.evaluate([cook(1, cp25_err=-1.5, error_min=0.5, cp75_err=2.5)], TODAY), "bullseye") == 0
    assert levels(awards.evaluate([cook(1, cp25_err=None, error_min=0.5, cp75_err=1.0)], TODAY), "bullseye") == 0


def test_calendar_trophies():
    assert levels(awards.evaluate([cook(1, "2028-02-29")], TODAY), "intercalary-service") == 1
    assert levels(awards.evaluate([cook(1, "2028-02-28")], TODAY), "intercalary-service") == 0
    assert levels(awards.evaluate([cook(1, "2026-11-13")], TODAY), "ill-omened-service") == 1      # a Friday
    assert levels(awards.evaluate([cook(1, "2026-12-13")], TODAY), "ill-omened-service") == 0      # a Sunday


def test_long_weekend_needs_three_days_in_a_row_and_counts_each_run_once():
    assert levels(awards.evaluate(weekly("2026-11-06", "2026-11-07"), TODAY), "long-weekend-campaign") == 0
    run = weekly("2026-11-06", "2026-11-07", "2026-11-08", "2026-11-09")        # four days in a row is still one run
    assert levels(awards.evaluate(run, TODAY), "long-weekend-campaign") == 1
    two = weekly("2026-10-01", "2026-10-02", "2026-10-03", "2026-11-06", "2026-11-07", "2026-11-08")
    assert len(trophy(awards.evaluate(two, TODAY), "long-weekend-campaign")["earned"]) == 1     # level 2 needs three runs


def test_second_helping_needs_two_different_days_not_two_roasts_in_the_oven_together():
    assert levels(awards.evaluate([cook(1, "2026-11-03"), cook(2, "2026-11-03")], TODAY), "second-helping") == 0
    assert levels(awards.evaluate([cook(1, "2026-11-03"), cook(2, "2026-11-03"), cook(3, "2026-11-04")], TODAY), "second-helping") == 1


def test_second_helping_is_the_same_cut_twice_in_one_week():
    same = [cook(1, "2026-11-02"), cook(2, "2026-11-05")]
    assert levels(awards.evaluate(same, TODAY), "second-helping") == 1
    assert levels(awards.evaluate([cook(1, "2026-11-02"), cook(2, "2026-11-05", cut="chicken")], TODAY), "second-helping") == 0
    assert levels(awards.evaluate([cook(1, "2026-11-08"), cook(2, "2026-11-09")], TODAY), "second-helping") == 0     # Sunday and Monday


def test_revealing_shows_the_name_and_rule_but_not_a_progress_row_in_closest_to_earning():
    res = awards.evaluate([cook(1, weight_lb=40.0)], TODAY, reveal=True)
    t = trophy(res, "operation-whole-hog")
    assert t["name"] == "Operation Whole Hog" and "50 lb" in t["rule_text"] and t["hidden"] and not t["veiled"]
    assert t["progress"] and t["progress"]["have"] == 0
    assert not veiled(res) and not [x for x in res["in_progress"] if x["hidden"]]
    assert len(veiled(awards.evaluate([cook(1)], TODAY))) == sum(1 for x in awards.TROPHIES if x.hidden)


def test_an_earned_hidden_trophy_shows_without_reveal():
    res = awards.evaluate([cook(1, weight_lb=55.0)], TODAY)
    t = trophy(res, "operation-whole-hog")
    assert t["name"] == "Operation Whole Hog" and not t["veiled"] and len(t["earned"]) == 1


def test_the_awards_endpoint_reveals_only_when_asked(tmp_path):
    hub = Hub(CookStore(tmp_path / "cooks"), mode="live")
    c = TestClient(create_app(hub))
    plain = {t["id"]: t for t in c.get("/api/awards").json()["trophies"]}
    shown = {t["id"]: t for t in c.get("/api/awards?reveal=hidden").json()["trophies"]}
    assert plain["operation-whole-hog"]["name"] == "Hidden trophy" and shown["operation-whole-hog"]["name"] == "Operation Whole Hog"
    ignored = {t["id"]: t for t in c.get("/api/awards?reveal=yes").json()["trophies"]}
    assert ignored["operation-whole-hog"]["veiled"]          # anything but "hidden" is ignored


def _mission(client) -> dict:
    return next(t for t in client.get("/api/awards").json()["themes"] if t["id"] == "mission")


def test_an_unlocked_look_stays_unlocked_when_a_cook_is_removed(tmp_path):
    import shutil
    store = CookStore(tmp_path / "cooks")
    cids = [save_cook(store) for _ in range(8)]
    c = TestClient(create_app(Hub(store, mode="live")))
    assert _mission(c)["unlocked"]
    assert (store.root / awards.UNLOCKS_FILE).exists()                        # saved the first time it was earned
    shutil.rmtree(store.path(cids[0]))                                        # now only 7 counted cooks
    awards._cache.clear()
    res = c.get("/api/awards").json()
    assert res["counted_cooks"] == 7 and next(t for t in res["themes"] if t["id"] == "mission")["unlocked"]
    # a new server process reads it back too
    c2 = TestClient(create_app(Hub(store, mode="live")))
    assert _mission(c2)["unlocked"]


def test_a_look_is_not_unlocked_before_it_is_earned_and_a_broken_file_means_none(tmp_path):
    store = CookStore(tmp_path / "cooks")
    save_cook(store)
    c = TestClient(create_app(Hub(store, mode="live")))
    assert not _mission(c)["unlocked"] and not (store.root / awards.UNLOCKS_FILE).exists()
    (store.root / awards.UNLOCKS_FILE).write_text("{not json", encoding="utf-8")
    assert not _mission(c)["unlocked"]
    (store.root / awards.UNLOCKS_FILE).write_text('{"themes": ["no-such-look", 7]}', encoding="utf-8")
    assert not _mission(c)["unlocked"]


def test_a_file_with_the_wrong_shape_counts_as_no_unlocks_not_an_error(tmp_path):
    store = CookStore(tmp_path / "cooks")
    save_cook(store)
    c = TestClient(create_app(Hub(store, mode="live")))
    for text in ('{"themes": null}', '{"themes": 5}', '{"themes": {"mission": true}}', "[1, 2]", "5"):
        (store.root / awards.UNLOCKS_FILE).write_text(text, encoding="utf-8")
        awards._cache.clear()
        r = c.get("/api/awards")
        assert r.status_code == 200 and not next(t for t in r.json()["themes"] if t["id"] == "mission")["unlocked"], text


def test_earning_a_look_keeps_unknown_entries_and_sets_a_damaged_file_aside(tmp_path):
    import json
    store = CookStore(tmp_path / "cooks")
    for _ in range(8):
        save_cook(store)
    path = store.root / awards.UNLOCKS_FILE
    path.write_text('{"themes": ["a-later-look"]}', encoding="utf-8")        # written by a newer version
    c = TestClient(create_app(Hub(store, mode="live")))
    assert _mission(c)["unlocked"]
    assert json.loads(path.read_text(encoding="utf-8"))["themes"] == ["mission", "a-later-look"]
    path.unlink()
    path.write_text("{not json", encoding="utf-8")
    awards._cache.clear()
    assert _mission(c)["unlocked"]
    assert (store.root / (awards.UNLOCKS_FILE + ".bad")).read_text(encoding="utf-8") == "{not json"
    assert json.loads(path.read_text(encoding="utf-8")) == {"themes": ["mission"]}


def test_a_demo_server_neither_reads_nor_writes_the_saved_unlocks(tmp_path):
    store = CookStore(tmp_path / "cooks")
    for _ in range(8):
        save_cook(store)
    c = TestClient(create_app(Hub(store, mode="demo")))
    assert _mission(c)["unlocked"]                                            # the 8 cooks are counted there...
    assert not (store.root / awards.UNLOCKS_FILE).exists()                    # ...but nothing is saved
    (store.root / awards.UNLOCKS_FILE).write_text('{"themes": ["mission"]}', encoding="utf-8")
    empty = CookStore(tmp_path / "empty")
    (empty.root / awards.UNLOCKS_FILE).write_text('{"themes": ["mission"]}', encoding="utf-8")
    c2 = TestClient(create_app(Hub(empty, mode="demo")))
    assert not _mission(c2)["unlocked"]                                       # a saved unlock is not read


def at(*days: str, **kw) -> list[dict]:
    return [cook(i, d, **kw) for i, d in enumerate(days, 1)]


def monday(k: int) -> str:
    """Monday of week k, counted from 2026-10-05 (every week from 0 to 12 is in the fourth quarter)."""
    return (date(2026, 10, 5) + timedelta(days=7 * k)).isoformat()


def weeks(*ks: int) -> list[dict]:
    return at(*(monday(k) for k in ks))


def test_exactly_two_skipped_weeks_in_a_row_end_the_run_across_a_quarter_end():
    # Sep 14 and Sep 21 cooked; Sep 28 (third quarter) and Oct 5 (fourth quarter) skipped; Oct 12 and Oct 19 cooked
    res = awards.evaluate(at("2026-09-15", "2026-09-22", "2026-10-13", "2026-10-20"), TODAY)
    assert res["stats"]["streak"]["best"] == 2
    # the same two skips inside one quarter
    assert streak_weeks(weeks(0, 1, 4, 5)) == 2


def test_an_extra_earlier_cook_never_shortens_the_streak():
    assert streak_weeks(weeks(2, 3, 4, 5, 7, 8, 9)) == 7                 # week 6 is the one forgiven skip
    # week 0 added: weeks 1 and 6 are both skipped in one quarter, so the run through week 5 ends and the next one
    # restarts just after the first skip, weeks 2-5 and 7-9
    res = awards.evaluate(weeks(0, 2, 3, 4, 5, 7, 8, 9), date(2026, 12, 10))
    assert res["stats"]["streak"] == {"best": 7, "current": 7}
    assert streak_weeks(weeks(0, 2, 3, 4, 5, 7, 8, 9)) >= streak_weeks(weeks(2, 3, 4, 5, 7, 8, 9))


def test_the_current_run_shows_one_and_two_weeks_after_its_last_cook():
    facts = weeks(0, 1, 2, 3, 4, 5)                                      # last cook in the week of Nov 9
    now = lambda today: awards.evaluate(facts, today)["stats"]["streak"]["current"]      # noqa: E731
    assert now(date(2026, 11, 10)) == 6                                  # the same week
    assert now(date(2026, 11, 17)) == 6                                  # one week after: still going
    assert now(date(2026, 11, 23)) == 6                                  # two weeks after: the skipped week is still forgivable
    assert now(date(2026, 11, 30)) == 0                                  # three weeks after: the run is only in best


def test_the_current_run_starts_after_the_used_skip_when_the_missed_week_cannot_be_forgiven():
    facts = weeks(0, 2, 3, 4, 5)                                         # week 1 is already this quarter's forgiven skip
    plain = weeks(2, 3, 4, 5)
    now = lambda f, today: awards.evaluate(f, today)["stats"]["streak"]      # noqa: E731
    # week 7: the next cook would restart the run just after the skip, so it shows 4, as it does without week 0
    assert now(facts, date(2026, 11, 23)) == {"best": 5, "current": 4} == {**now(plain, date(2026, 11, 23)), "best": 5}
    assert now(facts, date(2026, 11, 17))["current"] == 5                # week 6: still the whole run
    assert now(facts, date(2026, 11, 30))["current"] == 0                # week 8: too late
    # and the cook that follows continues from there
    assert now(weeks(0, 2, 3, 4, 5, 7), date(2026, 11, 24))["current"] == 5


def test_a_dinner_finished_before_3_am_belongs_to_the_evening_before_for_the_week():
    late = at("2026-11-03", "2026-11-09")                                # Sunday dinner finished at 00:30 on Monday
    late[1]["done"] = datetime(2026, 11, 9, 0, 30, tzinfo=timezone.utc)
    assert streak_weeks(late) == 1
    normal = at("2026-11-03", "2026-11-09")
    normal[1]["done"] = datetime(2026, 11, 9, 3, 30, tzinfo=timezone.utc)
    assert streak_weeks(normal) == 2


# ------------------------------------------------------------------ looks the Record unlocks (#258)

def themes(res: dict) -> dict:
    return {t["id"]: t for t in res["themes"]}


def test_mission_ops_unlocks_at_senior_cook_and_a_later_rank_keeps_it_open():
    need = next(r[2] for r in awards.RANKS if r[0] == "senior-cook")
    assert need == 8
    below = awards.evaluate([cook(i, f"2026-01-{i:02d}") for i in range(1, need)], TODAY)
    t = themes(below)["mission"]
    assert not t["unlocked"] and t["left"] == 1 and t["rank_name"] == "Senior Cook" and "Senior Cook" in t["how"]
    at = awards.evaluate([cook(i, f"2026-01-{i:02d}") for i in range(1, need + 1)], TODAY)
    assert themes(at)["mission"]["unlocked"] and themes(at)["mission"]["left"] == 0
    more = awards.evaluate([cook(i, f"2026-02-{i:02d}") for i in range(1, need + 6)], TODAY)
    assert themes(more)["mission"]["unlocked"]


def test_cooks_that_do_not_count_do_not_unlock_a_look():
    facts = [cook(i, f"2026-01-{i:02d}", counted=False, why_not="x") for i in range(1, 30)]
    assert not themes(awards.evaluate(facts, TODAY))["mission"]["unlocked"]


def test_the_core_looks_are_never_locked_and_every_unlock_names_a_real_look_and_rank():
    import json
    from pathlib import Path
    tokens = json.loads((Path(__file__).resolve().parents[1] / "web" / "tokens" / "tokens.json").read_text(encoding="utf-8"))["themes"]
    ids = {r[0] for r in awards.RANKS}
    for tid, _name, rank in awards.THEME_UNLOCKS:
        assert tid in tokens and tid not in ("night", "day", "contrast") and rank in ids


def test_by_cut_has_the_average_forecast_error_of_full_method_cooks_only():
    facts = [cook(1, "2026-10-05", error_min=-6.0), cook(2, "2026-11-05", error_min=2.0),
             cook(3, "2026-11-20", error_min=0.1, full_method=False),            # pulled early or rest cut short: not a forecast result
             cook(4, "2026-12-01", cut="chicken", error_min=None)]
    cuts = {c["cut"]: c for c in awards.evaluate(facts, TODAY)["stats"]["by_cut"]}
    assert (cuts["prime_rib"]["avg_error_min"], cuts["prime_rib"]["forecast_cooks"], cuts["prime_rib"]["cooks"]) == (4.0, 2, 3)
    assert (cuts["chicken"]["avg_error_min"], cuts["chicken"]["forecast_cooks"]) == (None, 0)


def test_longest_rest_is_full_method_only_and_ignores_rests_over_two_hours():
    facts = [cook(1, "2026-10-05", rest_min=30.0), cook(2, "2026-11-05", rest_min=45.0, full_method=False),
             cook(3, "2026-11-20", rest_min=9 * 60.0)]            # Done pressed 9 hours late
    r = records(awards.evaluate(facts, TODAY))["longest-rest"]
    assert (r["cook_id"], r["text"]) == ("c001", "30 min")
    assert "longest-rest" not in records(awards.evaluate([cook(1, rest_min=121.0)], TODAY))
    assert records(awards.evaluate([cook(1, rest_min=120.0)], TODAY))["longest-rest"]["text"] == "2 h 0 min"


def test_busiest_month_needs_two_cooks_and_a_tie_goes_to_the_later_month():
    one = [cook(1, "2026-10-05"), cook(2, "2026-11-05")]
    assert "busiest-month" not in records(awards.evaluate(one, TODAY))
    tie = [cook(1, "2026-10-05"), cook(2, "2026-10-06"), cook(3, "2026-11-05"), cook(4, "2026-11-06")]
    r = records(awards.evaluate(tie, TODAY))["busiest-month"]
    assert (r["text"], r["cook_id"]) == ("2 cooks in November 2026", "c003")


def test_forecast_and_weight_wording_at_the_edges():
    def text(**kw):
        return records(awards.evaluate([cook(1, **kw)], TODAY))
    assert text(error_min=0.49)["closest-forecast"]["text"] == "Spot on"
    assert text(error_min=0.5)["closest-forecast"]["text"] == "1 min off the forecast"
    assert text(error_min=-1.5)["closest-forecast"]["text"] == "2 min off the forecast"
    assert text(weight_lb=10.1875)["heaviest-roast"]["text"] == "10 lb 3 oz"
    assert text(weight_lb=12.0)["heaviest-roast"]["text"] == "12 lb"
    assert text(weight_lb=12.5)["heaviest-roast"]["text"] == "12 lb 8 oz"
