"""Ranks and trophies: the rules in roastcmd/awards.py and GET /api/awards."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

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
         "dinner_late_min": 3.0, "cold_start": True, "start_hour": 11, "start_on": day, "weight_lb": 8.0, "roast_min": 300.0,
         "n_probes": 2, "all_probes_safe": False, "notes_len": 0, "complete_record": True}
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
    assert levels(awards.evaluate([cook(1, safe_cut=True, reached_safe=True)], TODAY), "safe-confirmed") == 1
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
    late = season(awards.evaluate([cook(1, "2027-07-01")], date(2027, 7, 2)), "founding-table")
    assert late["current"]["state"] == "closed" and late["editions"] == []
    assert season(awards.evaluate([], TODAY), "founding-table")["current"]["state"] == "open"


def test_a_hidden_trophy_is_veiled_until_it_is_earned():
    r = awards.evaluate([cook(1)], TODAY)
    veiled = trophy(r, "dawn-watch")
    assert veiled["name"] == "Hidden trophy" and veiled["progress"] is None and "dawn" not in veiled["rule_text"].lower()
    r = awards.evaluate([cook(1, start_hour=3)], TODAY)
    assert trophy(r, "dawn-watch")["name"] == "Dawn Watch" and levels(r, "dawn-watch") == 1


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


def test_back_at_the_grill_counts_a_break_of_30_days():
    facts = [cook(1, "2026-01-01"), cook(2, "2026-01-31"), cook(3, "2026-02-10"), cook(4, "2026-04-01")]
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
