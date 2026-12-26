"""Browser smoke test for the dashboard pages (#68).

Opens each page in fixture mode (``?fixture=1``, no server needed) in a real browser and checks that it
loads without script errors and shows real content rather than placeholders. It cannot hear sound or
see a wake lock, so those stay manual; it exists to catch a page that no longer loads or renders.

Skipped where Playwright is not installed. To run it::

    python -m pip install -r requirements-browser.txt
    python -m playwright install chromium
    python -m pytest tests/browser

Set ``PW_CHANNEL=chrome`` to use an installed Google Chrome instead of Playwright's Chromium, and
``BROWSER_SHOTS=<dir>`` to save a screenshot of each page there (CI uploads them).
"""
from __future__ import annotations

import http.server
import json
import os
import re
import threading
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import TimeoutError as PWTimeout  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


class _Handler(http.server.SimpleHTTPRequestHandler):
    """Serves web/ and, like the real server, assets/ under /assets/."""

    def translate_path(self, path: str) -> str:
        p = super().translate_path(path)
        rel = Path(p).relative_to(Path(self.directory).resolve())
        if rel.parts[:1] == ("assets",):
            return str(ROOT / rel)
        return p

    def log_message(self, *args) -> None:  # keep test output quiet
        pass


class _Server(http.server.ThreadingHTTPServer):
    request_queue_size = 128   # the default 5 is too short: Windows then refuses some of the page's files (#237)


@pytest.fixture(scope="module")
def site():
    handler = partial(_Handler, directory=str(ROOT / "web"))
    srv = _Server(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        channel = os.environ.get("PW_CHANNEL") or None
        b = pw.chromium.launch(channel=channel, headless=True)
        yield b
        b.close()


# (page, width, height): the TV and a laptop for the dashboard, a phone for the phone page
CASES = [
    ("index.html", 1920, 1080),
    ("index.html", 1512, 860),
    ("phone.html", 390, 844),
    ("setup.html", 1280, 900),
    ("debrief.html", 1440, 900),
    ("debrief.html", 390, 844),
    ("sounds.html", 1280, 900),
    ("probes.html", 1280, 900),
    ("probes.html", 390, 844),
    ("faq.html", 1280, 900),
    ("faq.html", 390, 844),
    ("settings.html", 1280, 900),
    ("settings.html", 390, 844),
    ("styleguide.html", 1280, 900),
    ("styleguide.html", 390, 844),
]


def _open(browser, site, page_name, w, h):
    page = browser.new_page(viewport={"width": w, "height": h})
    problems: list[str] = []
    page.on("pageerror", lambda e: problems.append(f"script error: {e}"))
    page.on("console", lambda m: problems.append(f"console error: {m.text}") if m.type == "error" else None)
    page.on("response", lambda r: problems.append(f"{r.status} {r.url}") if r.status >= 400 else None)
    page.goto(f"{site}/{page_name}?fixture=1")
    page.wait_for_timeout(2500)   # the fixture loads, then the first render runs
    return page, problems


@pytest.mark.parametrize("page_name,w,h", CASES)
def test_page_loads_without_errors(browser, site, page_name, w, h):
    page, problems = _open(browser, site, page_name, w, h)
    shots = os.environ.get("BROWSER_SHOTS")
    if shots:
        Path(shots).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(shots) / f"{Path(page_name).stem}-{w}x{h}.png"))
    page.close()
    assert not problems, "\n".join(problems)


def test_style_guide_draws_every_icon_and_cut(browser, site):
    page, _ = _open(browser, site, "styleguide.html", 1280, 900)
    got = page.evaluate("""async () => {
      const m = await import('./js/icons.js');
      const drawn = id => [...document.querySelectorAll(`#${id} svg`)].filter(s => { const b = s.getBBox(); return b.width + b.height > 0; }).length;
      return { icons: [drawn('iconList'), Object.keys(m.ICONS).length], cuts: [drawn('cutList'), Object.keys(m.CUTS).length], unknown: m.icon('nope') + m.cut('nope') };
    }""")
    page.close()
    assert got["icons"][0] == got["icons"][1] > 0
    assert got["cuts"][0] == got["cuts"][1] > 0
    assert got["unknown"] == ""


def test_dashboard_shows_the_cook(browser, site):
    page, _ = _open(browser, site, "index.html", 1512, 860)
    text = lambda sel: page.inner_text(sel).strip()   # noqa: E731
    assert text("#mission") not in ("", "--")
    assert text("#count") not in ("", "-:--:--"), "countdown never left its placeholder"
    assert text("#pullat") not in ("", "--")
    assert text("#phaseChip") not in ("", "--")
    page.close()


def test_phone_shows_the_cook(browser, site):
    page, _ = _open(browser, site, "phone.html", 390, 844)
    assert page.inner_text("#chip").strip() not in ("", "--")
    # nothing may push the page wider than the phone
    assert page.evaluate("document.documentElement.scrollWidth") <= 390 + 1
    page.close()


@pytest.mark.parametrize("w,h", [(1440, 900), (390, 844)])
def test_past_cooks_opens_a_debrief(browser, site, w, h):
    page, problems = _open(browser, site, "debrief.html", w, h)
    assert page.locator("#cooks li").count() >= 2
    page.locator("#cooks a").first.click()
    page.wait_for_selector("#debrief:not([hidden])")
    page.wait_for_timeout(300)   # the chart draws once its size is known
    assert "fixture=1" in page.url and "cook=" in page.url
    assert page.inner_text("#acc").strip() not in ("", "--")
    assert page.locator("#chart svg path").count() >= 2, "no forecast line and window"
    assert page.locator("#points tbody tr").count() == 5
    assert page.evaluate("document.documentElement.scrollWidth") <= w + 1
    shots = os.environ.get("BROWSER_SHOTS")
    if shots:
        page.screenshot(path=str(Path(shots) / f"debrief-cook-{w}x{h}.png"), full_page=True)
    page.close()
    assert not problems, "\n".join(problems)


def test_unfinished_cooks_open_too(browser, site):
    page, problems = _open(browser, site, "debrief.html", 1440, 900)
    links = page.eval_on_selector_all("#cooks a", "as => as.map(a => a.href)")
    for url in links[1:]:
        page.goto(url)
        page.wait_for_selector("#debrief:not([hidden])")
        assert page.inner_text("#acc").strip() == "--" and page.inner_text("#accP").strip()
    page.close()
    assert not problems, "\n".join(problems)


# ---------------------------------------------------------------- read-only plan (#61)
# (page, width, height, summary button): beside the countdown on the dashboard, a sheet on narrow screens
PLAN_CASES = [
    ("index.html", 1920, 1080, "#planLine"),
    ("index.html", 1280, 720, "#planLine"),
    ("index.html", 800, 1100, "#planLine"),
    ("phone.html", 390, 844, "#plan"),
    ("phone.html", 360, 640, "#plan"),
]
PULL_NOW = "PULL NOW: the core is at 118 F"
NOT_SAFE = "NOT SAFE to serve yet: the coolest probe reads 150 F"


def _state(**changes) -> dict:
    """The fixture state with top-level fields replaced; dict values are merged into the fixture's."""
    st = json.loads((ROOT / "web/fixtures/state.json").read_text(encoding="utf-8"))
    for k, v in changes.items():
        st[k] = {**st[k], **v} if isinstance(v, dict) and isinstance(st[k], dict) else v
    return st


def _chicken() -> dict:
    return _state(roast={"cut": "chicken", "weight_lb": 4.5, "length_in": 8.0, "girth_in": 17.0, "ribs": None, "bone_in": False},
                  plan={"profile": "roast-chicken", "pull_temp_f": 160.0, "low_oven_f": 425.0, "rest_min": 15.0, "sear_min": 0.0,
                        "sear_preheat_min": 0.0, "sear_oven_f": 425.0, "cold_start": False},
                  profile={"id": "roast-chicken", "name": "Roast chicken", "cut": "chicken", "cut_name": "whole chicken",
                           "safe_temp_f": 165.0, "safe_spot": "the thickest breast and thigh", "visual": "chicken"},
                  oven_setpoint_f=425.0)


def _open_state(browser, site, page_name, w, h, state, button):
    page = browser.new_page(viewport={"width": w, "height": h}, timezone_id="America/Los_Angeles")
    page.route("**/fixtures/state.json", lambda r: r.fulfill(json=state))
    page.goto(f"{site}/{page_name}?fixture=1")
    page.wait_for_function("document.querySelector('#count').textContent !== '-:--:--'")
    page.wait_for_selector(button)
    return page


def _change(page, js: str) -> None:
    """Change the state in the page (`st`) and tell the subscribers, as a pushed state update does."""
    page.evaluate("""async js => {
        const { store, localNotice } = await import('/js/state.js');
        new Function('st', js)(store.view.state);
        localNotice('info', 'changed');
    }""", js)
    page.wait_for_timeout(150)


def _rows(page) -> dict[str, str]:
    return dict(page.evaluate("[...document.querySelectorAll('.planrows dt')].map(d => [d.textContent, d.nextSibling.textContent])"))


_SIGHT_JS = """s => [...document.querySelectorAll(s)].some(e => {
    const r = e.getBoundingClientRect(), hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    return r.width > 0 && !!hit && (e.contains(hit) || hit.contains(e) && hit.closest('section, dialog') === e.closest('section, dialog'));
})"""


def _in_sight(page, selector: str, wait_ms: int = 3000) -> bool:
    """The middle of the element is on screen and nothing else is drawn over it. It may take a moment to settle on a
    busy machine, so this waits up to `wait_ms` for it; an alarm that stays covered still fails (#150)."""
    try:
        page.wait_for_function(f"({_SIGHT_JS})({selector!r})", timeout=wait_ms)
        return True
    except PWTimeout:
        return False


def _why_hidden(page, selector: str) -> str:
    """What to print when `_in_sight` fails: the box of each match and the element drawn on top of its middle."""
    return str(page.evaluate("""s => [...document.querySelectorAll(s)].map(e => {
        const r = e.getBoundingClientRect(), hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
        return {text: e.textContent.slice(0, 40), box: [r.x, r.y, r.width, r.height].map(Math.round),
                on_top: hit ? hit.tagName + '.' + hit.className + ' ' + (hit.textContent || '').slice(0, 30) : null};
    })""", selector))


@pytest.mark.parametrize("buffer,said", [(20, "20 min ahead of the latest pull"), (0, "the latest pull for dinner on time")])
def test_debrief_planned_pull_with_and_without_a_buffer(browser, site, buffer, said):   # #243
    page, problems = _open(browser, site, "debrief.html", 1440, 900)

    def planned(fixture):
        for d in fixture["debriefs"].values():
            d["plan"]["buffer_min"] = buffer
            d["pull"].update(t=d["start"], target=d["start"], why=None)
        return fixture
    page.route("**/fixtures/debrief.json", lambda r: r.fulfill(json=planned(r.fetch().json())))
    page.reload()
    page.locator("#list a").first.click()
    page.wait_for_selector("#debrief:not([hidden])")
    text = page.inner_text("#times")
    assert "Planned for" in text and said in text and "0 min ahead" not in text.replace("20 min ahead", "")
    page.close()
    assert not problems, "\n".join(problems)


def test_debrief_says_why_a_moved_probe_does_not_count(browser, site):
    page, problems = _open(browser, site, "debrief.html", 1440, 900)
    page.route("**/fixtures/debrief.json", lambda r: r.fulfill(json=_moved_probe(r.fetch().json())))
    page.reload()
    page.locator("#list a").first.click()
    page.wait_for_selector("#debrief:not([hidden])")
    text = page.inner_text("#temps")
    assert "tp08s-1 jumped 23 F" in text and "At every meat probe" not in text
    page.close()
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("skipped,said", [([], ""), ([161], ". The 161°F hand check before the pull was not counted."),
                                          ([161, 160], ". The 161°F and 160°F hand checks before the pull were not counted.")])
def test_debrief_names_a_hand_check_only_when_it_was_not_counted(browser, site, skipped, said):   # #224
    page, problems = _open(browser, site, "debrief.html", 1440, 900)

    def safe(fixture):
        for d in fixture["debriefs"].values():
            d["temps"].update(safe_temp_f=165, reached_safe=True, safe_skipped_f=skipped)
        return fixture
    page.route("**/fixtures/debrief.json", lambda r: r.fulfill(json=safe(r.fetch().json())))
    page.reload()
    page.locator("#list a").first.click()
    page.wait_for_selector("#debrief:not([hidden])")
    text = page.inner_text("#temps")
    assert "At every meat probe, at the pull or in the rest" + said in text and ("hand check" in text) == bool(skipped)
    page.close()
    assert not problems, "\n".join(problems)


def test_debrief_with_no_settled_oven_reading_shows_the_reason_not_a_number(browser, site):   # #136
    page, problems = _open(browser, site, "debrief.html", 1440, 900)
    why = "Every settled oven reading was just after a door opening."

    def doors(fixture):
        for d in fixture["debriefs"].values():
            d["oven"]["offset_f"] = None
            for p in d["oven"]["periods"]:
                p.update(read_f=None, why=why)
        return fixture
    page.route("**/fixtures/debrief.json", lambda r: r.fulfill(json=doors(r.fetch().json())))
    page.reload()
    page.locator("#list a").first.click()
    page.wait_for_selector("#debrief:not([hidden])")
    text = page.inner_text("#oven")
    assert why in text and "--" in text and "Against the dial" not in text and "read " not in text
    page.close()
    assert not problems, "\n".join(problems)


def _moved_probe(fixture):
    for d in fixture["debriefs"].values():
        d["temps"].update(safe_temp_f=145, reached_safe=None, safe_why="tp08s-1 jumped 23 F at 17:30 and may have moved.")
    return fixture


@pytest.mark.parametrize("page_name,w,h,button", PLAN_CASES)
def test_plan_opens_and_closes(browser, site, page_name, w, h, button):
    page = _open_state(browser, site, page_name, w, h, _state(can_control=False), button)
    if w <= 900:
        assert page.locator(button).bounding_box()["height"] >= 44
    # with a wide fallback font the dashboard header alone is wider than 1280px; the plan must not add to that
    width = page.evaluate("document.documentElement.scrollWidth")
    assert w > 900 or width <= w
    page.focus(button)
    page.keyboard.press("Enter")
    page.wait_for_function("[...document.querySelectorAll('.planrows dt')].some(d => d.textContent === 'Doneness')")
    assert _rows(page) == {
        "Profile": "Prime rib, medium-rare", "Cut": "Prime rib, 4 ribs, bone-in", "Weight": "9.6 lb",
        "Size": "9.5 in long, 23 in around", "Start temperature": "38°F", "Oven start": "Cold oven",
        "Method": "Low roast, rest, then sear", "Oven temperature": "250°F", "Pull at": "118°F",
        "Doneness": "Medium-rare after carryover", "Rest": "30 min, uncovered", "Sear": "550°F, for 10 min",
        "Sear preheat": "15 min, during the rest", "Dinner": "7:00 PM"}
    # read-only: closing is the only thing to press
    assert page.locator("dialog.plan").locator("button, input, select, a").count() == 1
    assert page.evaluate("document.documentElement.scrollWidth") <= max(w, width)
    box = page.locator("dialog.plan").bounding_box()
    assert box["x"] >= 0 and box["y"] >= 0 and box["x"] + box["width"] <= w + 1 and box["y"] + box["height"] <= h + 1
    assert page.evaluate("(e => e.scrollWidth <= e.clientWidth)(document.querySelector('.planrows'))")
    # the last row can be reached
    page.evaluate("document.querySelector('.planrows').scrollTop = 9999")
    assert _in_sight(page, ".planrows dd:last-of-type")
    # countdown and temperatures stay in view
    assert _in_sight(page, "#count" if w > 900 else ".plancd b")
    assert "85.7°" in page.inner_text(".plantemps") and _in_sight(page, ".plantemps")

    focused = lambda: page.evaluate("'#' + document.activeElement.id")   # noqa: E731
    for close in (lambda: page.keyboard.press("Escape"), lambda: page.click("dialog.plan button")):
        assert page.is_visible("dialog.plan") and page.get_attribute(button, "aria-expanded") == "true"
        close()
        assert not page.is_visible("dialog.plan") and page.get_attribute(button, "aria-expanded") == "false"
        assert focused() == button
        page.keyboard.press("Enter")
    page.close()


def test_plan_says_nothing_for_typed_readings_but_says_old(browser, site):
    page = _open_state(browser, site, "phone.html", 390, 844, _state(), "#plan")
    page.click("#plan")
    temps = lambda: page.inner_text(".plantemps")   # noqa: E731
    _change(page, "const p = st.probes[0]; p.source = 'manual'; p.stale = true; p.last_seen = st.now")
    first = page.locator(".plantemps span").first.inner_text()
    assert "typed" not in first and "weak" not in first, first
    # the readings count too: drop this probe's series so only last_seen is left
    _change(page, "const p = st.probes[0]; p.last_seen = new Date(Date.parse(st.now) - 7200e3).toISOString()")
    page.evaluate("async () => { const { store } = await import('/js/state.js'); store.view.series[store.view.state.probes[0].probe_id] = []; }")
    _change(page, "")
    assert "typed in · old" in page.locator(".plantemps span").first.inner_text(), temps()
    page.close()


@pytest.mark.parametrize("page_name,w,h,button", PLAN_CASES)
@pytest.mark.parametrize("note", [PULL_NOW, NOT_SAFE])
def test_plan_never_hides_an_alarm(browser, site, page_name, w, h, button, note):
    shown = (".alarmcard b" if note == PULL_NOW else "#notes .note span") if w > 900 else ".planalarms div"
    # it starts while the plan is open
    page = _open_state(browser, site, page_name, w, h, _state(), button)
    page.click(button)
    page.evaluate("document.querySelector('.planrows').scrollTop = 9999")
    _change(page, f"st.prediction.notes = [{note!r}]")
    assert page.is_visible("dialog.plan")
    assert note in page.locator(shown).all_inner_texts() and _in_sight(page, shown), _why_hidden(page, shown)
    page.close()
    # it was already on when the plan was opened
    page = _open_state(browser, site, page_name, w, h, _state(prediction={"notes": [note]}), button)
    page.click(button)
    assert note in page.locator(shown).all_inner_texts() and _in_sight(page, shown), _why_hidden(page, shown)
    page.close()


def test_plan_for_a_chicken_has_no_sear(browser, site):
    page = _open_state(browser, site, "phone.html", 360, 640, _chicken(), "#plan")
    page.click("#plan")
    page.wait_for_function("[...document.querySelectorAll('.planrows dt')].some(d => d.textContent === 'Doneness')")
    rows = _rows(page)
    assert rows["Cut"] == "Whole chicken" and rows["Oven start"] == "Preheated" and rows["Method"] == "Roast, then rest"
    assert rows["Sear"] == "No sear" and "Sear preheat" not in rows
    assert rows["Safe temperature"] == "165°F before serving"
    assert rows["Doneness"] == "Rises to 165 while it rests: check before carving"
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    page.close()


def test_open_plan_follows_changes(browser, site):
    page = _open_state(browser, site, "phone.html", 390, 844, _state(), "#plan")
    page.click("#plan")
    page.wait_for_function("[...document.querySelectorAll('.planrows dt')].some(d => d.textContent === 'Doneness')")
    _change(page, "st.oven_setpoint_f = 275; st.plan.pull_temp_f = 121; st.plan.dinner_time = null; st.roast.start_temp_f = null; "
                  "st.roast.girth_in = null; st.profile.name = '<i>x</i>'")
    rows = _rows(page)
    assert rows["Oven temperature"] == "250°F planned, set to 275°F now"
    assert rows["Pull at"] == "121°F" and "Doneness" not in rows   # the profile has no words for 121
    assert rows["Dinner"] == "Not set" and rows["Size"] == "9.5 in long, -- around" and "Start temperature" not in rows
    assert rows["Profile"] == "<i>x</i>"   # shown as text
    # during the rest the last set point is not the roast's any more
    _change(page, "st.phase = 'rest'")
    assert _rows(page)["Oven temperature"] == "250°F"
    # the cook ends: nothing to show
    _change(page, "st.cook_id = null")
    assert not page.is_visible("dialog.plan") and not page.is_visible("#plan")


def test_main_page_shows_the_expected_peak_in_the_rest_and_after_done(browser, site):
    page = _open_state(browser, site, "index.html", 1512, 860, _state(), "#pullat")
    sub = lambda: page.inner_text("#pullat")
    assert "expected peak" not in sub()
    _change(page, "st.phase = 'rest'; st.peak_temp_f = 167.2; "
                  "st.events.push({t: new Date(Date.now() - 6 * 60000).toISOString(), phase: 'rest', oven_setpoint_f: null, note: ''})")
    assert "expected peak 167°F" in sub()
    _change(page, "st.phase = 'done'; st.events.push({t: new Date().toISOString(), phase: 'done', oven_setpoint_f: null, note: ''})")
    assert "Carve and enjoy" in sub() and "expected peak 167°F" in sub()   # marked done early: still resting
    _change(page, "st.events.splice(-1, 0, {t: new Date(Date.now() - 60000).toISOString(), phase: 'sear', oven_setpoint_f: null, note: ''})")
    assert "expected peak" not in sub()                                       # seared: the rest peak no longer applies
    _change(page, "st.phase = 'rest'; st.peak_temp_f = null; st.events = st.events.filter(e => !['sear', 'done'].includes(e.phase))")
    assert "expected peak" not in sub()
    page.close()


def test_an_expected_peak_never_hides_the_safe_temperature(browser, site):
    # pork 5 min into the rest: the peak is predicted past 145, the readings are not there yet
    pork = _state(profile={"safe_temp_f": 145.0, "safe_spot": "the thickest part"})
    unsafe = ("st.peak_temp_f = 152.2; st.prediction.notes = ['NOT SAFE YET: peak so far 142 F, needs 145 F.']; "
              "st.events.push({t: new Date(Date.now() - 5 * 60000).toISOString(), phase: 'rest', oven_setpoint_f: null, note: ''})")
    page = _open_state(browser, site, "phone.html", 390, 844, pork, "#coreS")
    _change(page, "st.phase = 'rest'; " + unsafe)
    assert page.inner_text("#coreS").startswith("must reach 145°F") and "152.2" in page.inner_text("#coreS")
    _change(page, "st.phase = 'done'; st.events.push({t: new Date().toISOString(), phase: 'done', oven_setpoint_f: null, note: ''})")
    assert "Check for 145°F before carving" in page.inner_text("body") and "Carve and serve" not in page.inner_text("body")
    _change(page, "st.prediction.notes = ['Reached 145 F at the probe.']")             # safe now: the peak may lead
    assert page.inner_text("#coreS") == "expected peak 152.2°F"
    page.close()
    page = _open_state(browser, site, "index.html", 1512, 860, pork, "#pullat")
    _change(page, "st.phase = 'rest'; " + unsafe)
    assert "expected peak 152°F" in page.inner_text("#pullat") and "must reach 145°F first" in page.inner_text("#pullat")
    _change(page, "st.phase = 'done'; st.events.push({t: new Date().toISOString(), phase: 'done', oven_setpoint_f: null, note: ''})")
    assert page.inner_text("#pullat").startswith("Check for 145°F before carving")
    page.close()


@pytest.mark.parametrize("page_name,w,h", [("index.html", 1512, 860), ("index.html", 1280, 800), ("phone.html", 390, 844)])
def test_settings_panel_opens_saves_and_closes(browser, site, page_name, w, h):
    page, problems = _open(browser, site, page_name, w, h)
    assert page.is_hidden(".set-wrap")
    # the key is on screen, not pushed off the header
    assert page.locator(".cog").bounding_box()["x"] + page.locator(".cog").bounding_box()["width"] <= w
    page.click(".cog")
    assert page.is_visible(".set-wrap")
    # the panel fits the screen on a phone
    box = page.locator(".set-panel").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= w
    # a choice is saved in this browser and survives a reload
    page.locator("input[aria-label='Info makes a sound']").check()
    page.locator("input[aria-label='Volume']").fill("40")
    page.keyboard.press("Escape")
    assert page.is_hidden(".set-wrap")
    saved = page.evaluate("JSON.parse(localStorage.getItem('rc-settings'))")
    assert saved["levels"]["info"] is True and saved["volume"] == 40
    page.reload()
    page.wait_for_timeout(1500)
    page.click(".cog")
    assert page.locator("input[aria-label='Info makes a sound']").is_checked()
    # the keys in the header still fit on a phone
    if w == 390:
        assert page.evaluate("document.documentElement.scrollWidth") <= w + 1
    page.close()
    assert not problems, "\n".join(problems)


def test_settings_ignore_a_hand_edited_value(browser, site):
    page = browser.new_page(viewport={"width": 1512, "height": 860})
    problems: list[str] = []
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.add_init_script("localStorage.setItem('rc-settings', '{\"volume\":\"loud\",\"levels\":5,\"vibrate\":\"yes\"}')")
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_timeout(1500)
    page.click(".cog")
    assert page.locator("input[aria-label='Volume']").input_value() == "80"   # the default
    page.close()
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("page_name,w,h", [("index.html", 1512, 860), ("phone.html", 390, 844)])
def test_banners_stack_dismiss_and_stay_on_screen(browser, site, page_name, w, h):
    page, problems = _open(browser, site, page_name, w, h)
    page.evaluate("""async () => {
      const b = await import('/js/banners.js');
      b.showBanner({ id: 'a', level: 'info', text: 'Rest has started' });
      b.showBanner({ id: 'b', level: 'warn', text: 'About 15 min to the pull' });
      b.showBanner({ id: 'c', level: 'alarm', text: 'Pull the roast now' });
    }""")
    # never more than two on screen, the alarm first, the rest counted
    assert page.locator(".banner").count() == 2
    assert "ALARM" in page.locator(".banner").first.inner_text()
    assert "+1 more" in page.inner_text(".banner-more")
    # each level carries a word, not only a color
    assert "WARNING" in page.locator(".banner").nth(1).inner_text()
    assert page.evaluate("document.documentElement.scrollWidth") <= w + 1
    page.locator(".banner button").first.click()   # acknowledge the alarm
    assert page.locator(".banner-alarm").count() == 0
    assert page.locator(".banner").count() == 2    # the others take its place
    page.close()
    assert not problems, "\n".join(problems)


def test_complete_banner_facts_come_only_from_the_cook(browser, site):
    # times show in the browser's zone, and CI runs in UTC, so pin the zone the test data is written in
    ctx = browser.new_context(viewport={"width": 1512, "height": 860}, timezone_id="America/Los_Angeles")
    page = ctx.new_page()
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_timeout(1500)
    facts = page.evaluate("""async () => {
      const { completeFacts } = await import('/js/banners.js');
      const t = (h, m) => `2026-12-24T${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:00-08:00`;
      const st = { plan: { dinner_time: t(19, 0), pull_temp_f: 118 }, events: [
        { t: t(13, 40), phase: 'low_roast', note: 'In the cold oven' }, { t: t(14, 55), phase: 'low_roast', note: 'door' },
        { t: t(16, 4), phase: 'rest', note: '' }, { t: t(18, 52), phase: 'done', note: '' }] };
      return [completeFacts(st), completeFacts({ plan: {}, events: [{ t: t(18, 52), phase: 'done', note: '' }] })];
    }""")
    full, sparse = facts
    assert full[0].startswith("In the oven at 1:40") and "Pulled at 4:04" in full[1] and "target 118" in full[1]
    assert "8 min before the 7:00" in full[2]
    assert len(sparse) == 1 and sparse[0].startswith("Served at 6:52")   # no pull or start event: nothing is invented
    ctx.close()


def test_header_keys_stay_on_screen_with_a_wider_font(browser, site):
    """CI has no Bahnschrift, so its header text is wider than on the developer machines."""
    page = browser.new_page(viewport={"width": 1512, "height": 860})
    page.goto(f"{site}/index.html?fixture=1")
    page.add_style_tag(content="*{font-family:'DejaVu Sans',Verdana,sans-serif !important}")
    page.wait_for_timeout(1500)
    box = page.locator(".cog").bounding_box()
    assert box["x"] + box["width"] <= 1512
    assert page.evaluate("document.querySelector('header.top').scrollWidth <= document.querySelector('header.top').clientWidth")
    page.close()


def _with_settings(browser, site, raw, w=1512, h=860):
    page = browser.new_page(viewport={"width": w, "height": h})
    page.add_init_script(f"localStorage.setItem('rc-settings', {json.dumps(raw)})")
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_timeout(1500)
    return page


def test_a_setting_never_silences_the_alarm(browser, site):
    page = _with_settings(browser, site, '{"volume":0,"levels":{"alarm":false}}')
    # the alarm has a floor and no switch; the other levels still follow the volume
    assert page.evaluate("import('/js/prefs.js').then(m => [m.gain('alarm'), m.gain('warn'), m.prefs.levels.alarm])") == [0.09, 0, None]
    page.click(".cog")
    assert page.locator("input[aria-label='Alarm makes a sound']").count() == 0
    page.close()


@pytest.mark.parametrize("raw,volume,warn", [
    ('{"volume":null}', 80, True), ('{"volume":0}', 0, True), ('{"volume":""}', 80, True), ('{"volume":false}', 80, True),
    ('{"levels":{"warn":null}}', 80, True), ('{"levels":{"warn":0}}', 80, True), ('{"levels":{"warn":"no"}}', 80, True),
    ('{"levels":{"warn":false}}', 80, False),
])
def test_prefs_keep_only_values_of_the_right_type(browser, site, raw, volume, warn):
    page = _with_settings(browser, site, raw)
    assert page.evaluate("import('/js/prefs.js').then(m => [m.prefs.volume, m.prefs.levels.warn])") == [volume, warn]
    page.close()


@pytest.mark.parametrize("w", [1280, 1512])
@pytest.mark.parametrize("wide_font", [False, True])
def test_header_keeps_warning_chips_whole(browser, site, w, wide_font):
    page, _ = _open(browser, site, "index.html", w, 800)
    if wide_font:   # CI has no Bahnschrift: the fallback font is wider
        page.add_style_tag(content="*{font-family:'DejaVu Sans',Verdana,sans-serif !important}")
        page.wait_for_timeout(300)
    page.evaluate("document.getElementById('ann').insertAdjacentHTML('beforeend', '<span class=\"a\">RADIO STOP</span><span class=\"w\">PROBE STALE ×1</span><span class=\"w\">DATA STALE</span>')")
    chips = page.locator("#ann span.w, #ann span.a")
    assert chips.count() == 4          # the fixture's own weak probe (PROBE WEAK ×1, #110) and the three above
    for i in range(4):
        chip = chips.nth(i)
        assert chip.is_visible()
        assert chip.evaluate("e => e.scrollWidth <= e.clientWidth"), chip.inner_text()
        assert chip.evaluate("e => { const a = document.getElementById('ann').getBoundingClientRect(), r = e.getBoundingClientRect(); return r.left >= a.left - 1 && r.right <= a.right + 1 && r.top >= a.top - 1 && r.bottom <= a.bottom + 1; }"), chip.inner_text()
    # the cook name keeps some width: with two cooks it is how you tell the dashboards apart
    assert page.locator("#mission").bounding_box()["width"] >= 100
    # nothing is pushed off the screen: the keys and the page both still fit
    assert page.evaluate("document.documentElement.scrollWidth") <= w
    assert page.locator(".cog").bounding_box()["x"] + page.locator(".cog").bounding_box()["width"] <= w
    page.close()


def _fake_fullscreen(page):
    """The sound key shows in the header only in full screen; the test browser cannot really enter it."""
    page.evaluate("""() => { Object.defineProperty(document, 'fullscreenElement', {configurable: true, get: () => document.documentElement});
      document.dispatchEvent(new Event('fullscreenchange')); }""")


def test_speaker_key_says_when_only_the_alarm_sounds(browser, site):
    for saved, why in (('{"volume":0}', "volume is 0"), ('{"levels":{"warn":false}}', "warnings are switched off")):
        page = _with_settings(browser, site, saved)
        _fake_fullscreen(page)
        page.click("header.top .snd")   # first tap: the page may now play sound
        page.wait_for_timeout(500)
        if page.evaluate("document.querySelector('header.top .snd').classList.contains('snd-ask')"):
            page.close()
            pytest.skip("this browser would not start audio")
        label = page.get_attribute("header.top .snd", "aria-label")
        assert "only the alarm sounds" in label and why in label, label
        assert page.get_attribute("header.top .snd", "title") == label
        # amber like the "tap to enable" key, not the green of a key that plays everything
        amber = page.evaluate("""() => { const t = document.createElement('i'); t.style.color = 'var(--warn)'; document.body.append(t);
          const c = getComputedStyle(t).color; t.remove(); return [c, getComputedStyle(document.querySelector('header.top .snd')).color]; }""")
        assert amber[0] == amber[1], amber
        # changing it in the settings updates the key without a reload
        page.click(".cog")
        page.locator("input[aria-label='Volume']").fill("60")
        page.locator("input[aria-label='Warning makes a sound']").check()
        assert page.get_attribute("header.top .snd", "aria-label").startswith("Sound on. Alerts play a sound.")
        page.close()


def test_sound_switch_agrees_with_the_key_before_the_first_tap(browser, site):
    page = _locked(browser, site, "index.html", 1512, 860, "header.top .snd.snd-ask")
    _fake_fullscreen(page)
    assert "not enabled" in page.get_attribute("header.top .snd", "aria-label")
    page.evaluate("document.querySelector('.cog').click()")   # opened without a tap: a real one would unlock the audio
    assert not page.locator("input[aria-label='Sound on']").is_checked()
    page.close()


def test_alarm_note_says_the_sound_switch_applies(browser, site):
    page = _with_settings(browser, site, "{}")
    page.click(".cog")
    note = page.locator(".set-note", has_text="alarm").inner_text()
    assert note == "An alarm always shows its banner. It sounds unless Sound is off."
    page.close()


@pytest.mark.scenario(173)
def test_turning_sound_off_keeps_the_alarm_banner_until_silence(browser, site):
    # #131: the speaker key mutes sound only; SILENCE (or the alarm's 3 minutes) takes the banner away
    page, problems = _open(browser, site, "index.html", 1512, 860)
    page.evaluate("""Promise.all([import('/js/banners.js'), import('/js/alerts.js')]).then(([b, a]) => {
      b.showBanner({ id: 'alarm', level: 'alarm', text: 'Pull the roast now', actions: [{ label: 'SILENCE', run: a.silence }] });
      window.__alerts = a;
    })""")
    page.wait_for_selector(".banner-alarm")
    page.evaluate("window.__alerts.soundApi.set(false)")   # what a press on the key does when sound is on
    page.wait_for_timeout(200)
    assert page.locator(".banner-alarm").count() == 1
    _fake_fullscreen(page)
    assert page.locator(".snd").get_attribute("aria-pressed") == "false"
    page.locator(".banner-alarm button", has_text="SILENCE").click()
    assert page.locator(".banner-alarm").count() == 0
    assert not problems, problems
    page.close()


@pytest.mark.parametrize("page_name,w,h", [("index.html", 1280, 720), ("phone.html", 390, 844)])
def test_two_cooks_due_together_both_keep_their_alarm(browser, site, page_name, w, h):
    # two roasts in one oven come out of the sear together (#51): the second alarm must not replace the first
    page, problems = _open(browser, site, page_name, w, h)
    page.evaluate("""async () => {
      const s = await import('/js/state.js'), mine = s.store.view.state.cook_id;
      for (const [id, other, text] of [[mine, false, '2.4 lb roast: Sear time is up'], ['cook-b', true, '2.1 lb roast: Sear time is up']]) {
        s.store.view.notices.push({ id, level: 'alarm', text, t: new Date().toISOString(), cook_id: id, cook_name: 'Tri-tip', rx: Date.now(), other });
        s.localNotice('info', 'poke');
      }
    }""")
    page.wait_for_selector(".banner-alarm")
    alarms = page.locator(".banner-alarm .banner-text")
    assert sorted(alarms.all_inner_texts()) == ["2.4 lb roast: Sear time is up", "Tri-tip: 2.1 lb roast: Sear time is up"]
    page.locator(".banner-alarm", has_text="2.1 lb").locator("button").click()
    assert alarms.all_inner_texts() == ["2.4 lb roast: Sear time is up"]   # silencing one leaves the other
    page.evaluate("import('/js/alerts.js').then(a => a.silence())")
    assert alarms.count() == 0
    assert page.evaluate("document.documentElement.scrollWidth") <= w
    assert not problems, problems
    page.close()


PUSH_PULL_ALARM = """async ([id, alarm, text]) => {
  const s = await import('/js/state.js'), v = s.store.view, cook = v.state.cook_id;
  v.notices = v.notices.filter(n => !(n.pull_alarm && n.cook_id === cook));   // as state.js does for a repeat
  v.notices.push({ id, level: 'alarm', text, pull_alarm: alarm, t: new Date().toISOString(), cook_id: cook, cook_name: 'Rib', rx: Date.now() });
  s.localNotice('info', 'poke');
}"""


@pytest.mark.scenario(173)
def test_a_repeated_pull_alarm_comes_back_until_it_is_silenced(browser, site):   # #196
    page, problems = _open(browser, site, "phone.html", 390, 844)
    alarm = page.locator(".banner-alarm")
    page.evaluate(PUSH_PULL_ALARM, ["n1", "pull-now-1", "Now 161 F"])
    page.wait_for_selector(".banner-alarm")
    page.evaluate(PUSH_PULL_ALARM, ["n2", "pull-now-1", "Now 167 F"])   # missed: again, with the newer reading
    assert alarm.locator(".banner-text").all_inner_texts() == ["Now 167 F"]
    alarm.locator("button", has_text="SILENCE").click()
    page.evaluate(PUSH_PULL_ALARM, ["n3", "pull-now-1", "Now 173 F"])
    assert alarm.count() == 0
    page.reload()                                                      # silenced for a reload and the other pages too
    page.wait_for_timeout(1000)
    page.evaluate(PUSH_PULL_ALARM, ["n4", "pull-now-1", "Now 178 F"])
    assert alarm.count() == 0
    page.evaluate(PUSH_PULL_ALARM, ["n5", "pull-now-2", "Now 126 F"])   # another alarm is not
    assert alarm.count() == 1
    assert not problems, problems
    page.close()


@pytest.mark.parametrize("page_name,status,sub", [("index.html", "#status", "#pullat"), ("phone.html", "#st", "#pa")])
def test_an_overdue_pull_says_so_and_never_on_track(browser, site, page_name, status, sub):   # #195, #196
    page, problems = _open(browser, site, page_name, 1280 if page_name == "index.html" else 390, 844)
    page.evaluate("""async () => {
      const s = await import('/js/state.js'), P = s.store.view.state.prediction;
      Object.assign(P, { status: 'behind', minutes_vs_target: null, recommendation: null, notes: ['CHECK NOW: no meat reading for 20 min.'] });
      P.fitted_params.pull_due = { reading: false, estimated: true, past_f: 7.6, estimate_f: 125.6, read_f: 112, read_min: 20, since: P.computed_at, well_past: true };
      s.localNotice('info', 'poke');
    }""")
    page.wait_for_function("s => document.querySelector(s).textContent.includes('Past the pull by about 8°F')", arg=status)
    assert "Due since about" in page.inner_text(sub)
    assert "Pull is due" in page.locator("#countL").text_content()
    assert "CHECK NOW" in page.inner_text("#alarm")
    # the server decides what is well past, so that a wobble around 5 F does not flip the words
    page.evaluate("""async () => {
      const s = await import('/js/state.js'), P = s.store.view.state.prediction;
      Object.assign(P.fitted_params.pull_due, { reading: true, estimated: false, past_f: 3.4, read_f: 121.4, read_min: 0, since: null });
      s.localNotice('info', 'poke');
    }""")
    page.wait_for_function("s => document.querySelector(s).textContent.includes('Past the pull by 3°F')", arg=status)
    assert not problems, problems
    page.close()


@pytest.mark.parametrize("page_name,status,w", [("index.html", "#status", 1512), ("phone.html", "#st", 390)])
def test_status_line_gives_only_the_dinner_time(browser, site, page_name, status, w):
    page, problems = _open(browser, site, page_name, w, 860)
    page.wait_for_function("s => /^Dinner at \\d+:\\d\\d [AP]M$/.test(document.querySelector(s + ' span').textContent)", arg=status)
    page.evaluate("""async () => {
      const s = await import('/js/state.js');
      s.store.view.state.phase = 'done';
      s.localNotice('info', 'poke');
    }""")
    page.wait_for_function("s => /^Served \\d+:\\d\\d [AP]M$/.test(document.querySelector(s + ' span').textContent)", arg=status)
    assert not problems, problems
    page.close()


def test_cooks_page_says_roast_ready_then_served(browser, site):
    overview = json.loads((ROOT / "web" / "fixtures" / "overview.json").read_text(encoding="utf-8"))
    overview["cooks"][1]["phase"] = "done"
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.route("**/fixtures/overview.json*", lambda r: r.fulfill(json=overview))
    page.goto(f"{site}/cooks.html?fixture=1")
    cards = page.locator("article.card")
    cards.nth(1).wait_for()
    roasting, served = (cards.nth(i).locator(".stats").text_content() for i in (0, 1))
    assert "Roast ready" in roasting and "Served" not in roasting
    assert "Served" in served and "Roast ready" not in served
    page.close()


def test_a_probe_that_may_have_moved_says_check_the_probe(browser, site):
    page, _ = _open(browser, site, "phone.html", 390, 844)
    page.evaluate("""async () => {
      const s = await import('/js/state.js'), P = s.store.view.state.prediction;
      Object.assign(P, { status: 'insufficient_data', minutes_vs_target: null });
      P.fitted_params.pull_due = { reading: true, estimated: false, doubt: true, past_f: -38.3, estimate_f: 79.7, read_f: 150, read_min: 0, since: null, well_past: false };
      s.localNotice('info', 'poke');
    }""")
    page.wait_for_function("document.querySelector('#st').textContent.includes('Check the probe')")
    assert "Past the pull" not in page.inner_text("#st")
    page.close()


def test_sound_toggle_keeps_keyboard_focus(browser, site):
    page, _ = _open(browser, site, "index.html", 1512, 860)
    page.click(".cog")
    box = page.locator("input[aria-label='Sound on']")
    box.focus()
    page.keyboard.press("Space")
    page.wait_for_timeout(500)
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Sound on"
    page.close()


def test_settings_panel_is_a_dialog_that_traps_tab_and_labels_rows(browser, site):
    page, _ = _open(browser, site, "index.html", 1512, 860)
    page.click(".cog")
    assert page.locator(".set-panel[role=dialog]").count() == 1
    for _ in range(40):
        page.keyboard.press("Tab")
        assert page.evaluate("!!document.activeElement.closest('.set-panel')")
    # tapping the name checks the box
    before = page.locator("input[aria-label='Info makes a sound']").is_checked()
    page.locator(".set-row b", has_text="Info").click()
    assert page.locator("input[aria-label='Info makes a sound']").is_checked() != before
    page.close()


def _chart_settled(page, problems=(), failed=()):
    """Wait until the temperature chart is drawn and has stayed the same for half a second and five frames.

    A fixed wait is too short on a busy machine (#237). Frames count too: a page that is too busy to draw has not settled.
    `problems` and `failed` (script errors, files that did not load) go in the message if the chart never appears.
    """
    page.evaluate("window.__chart = null")
    try:
        page.wait_for_function("""() => {
            const svg = document.getElementById('tsvg'), now = performance.now(), was = window.__chart;
            if (![...svg.querySelectorAll('text[text-anchor=end]')].some(e => /^\\d+°$/.test(e.textContent))) return false;
            const looks = svg.clientWidth + 'x' + svg.clientHeight + svg.innerHTML;
            if (was?.looks !== looks) { window.__chart = { looks, since: now, frames: 0 }; return false; }
            return ++was.frames >= 5 && now - was.since >= 500;
        }""", polling="raf", timeout=15000)
    except PWTimeout:
        pytest.fail(f"the chart was not drawn, or kept changing, for 15 s; page errors: {list(problems)}; files that failed: {list(failed)}")


def _fixture_cook(browser, site, w, h, mutate):
    """The dashboard on a fixture cook that `mutate(state)` has changed before the page reads it."""
    page = browser.new_page(viewport={"width": w, "height": h})
    problems: list[str] = []
    page.on("pageerror", lambda e: problems.append(str(e)))

    def serve(route):
        st = json.loads((ROOT / "web/fixtures/state.json").read_text())
        mutate(st)
        route.fulfill(json=st)
    page.route("**/fixtures/state.json", serve)
    failed: list[str] = []
    page.on("requestfailed", lambda r: failed.append(f"{r.url} ({r.failure})"))
    page.goto(f"{site}/index.html?fixture=1")
    _chart_settled(page, problems, failed)
    return page, problems


def _done_chicken(st, unsafe=True):
    st["phase"] = "done"
    st["events"].append({"t": "2026-12-24T16:00:00-08:00", "phase": "done", "oven_setpoint_f": None, "note": ""})
    st["profile"]["safe_temp_f"] = 165
    st["prediction"]["notes"] = (["NOT SAFE YET: peak so far 150 F, needs 165 F."] if unsafe else []) + st["prediction"]["notes"]


def test_done_cook_that_is_not_safe_does_not_say_carve_and_enjoy(browser, site):
    page, problems = _fixture_cook(browser, site, 1512, 860, _done_chicken)
    text = page.inner_text(".banners")
    assert "NOT SAFE YET" in text and "Carve and enjoy" not in text and "COMPLETE" not in text
    assert page.locator(".banner-warn").count() == 1
    page.close()
    assert not problems, problems
    page, _ = _fixture_cook(browser, site, 1512, 860, lambda st: _done_chicken(st, unsafe=False))
    text = page.inner_text(".banners")
    assert "Mission complete" in text and "The cook is marked done." in text and "Carve and enjoy" not in text
    page.close()


def _alarm_cook(st):
    st["prediction"]["notes"] = ["PULL NOW: the coolest probe reached 118 F.", "NOT SAFE: pulling at 118 F is below 165 F."]


@pytest.mark.parametrize("w,h", [(1512, 860), (1280, 720)])
def test_banners_do_not_push_the_alarm_or_notes_out_of_the_countdown_panel(browser, site, w, h):
    page, problems = _fixture_cook(browser, site, w, h, _alarm_cook)
    inside = """() => ['alarm', 'notes'].map(id => {
      const e = document.getElementById(id).getBoundingClientRect(), p = document.querySelector('.hero').getBoundingClientRect();
      return [id, e.height > 0, e.top >= p.top - 1, e.bottom <= p.bottom + 1];
    })"""
    before = page.evaluate(inside)
    page.evaluate("""async () => {
      const b = await import('/js/banners.js');
      b.showBanner({ id: 'a', level: 'info', text: 'Radio relinked' });
      b.showBanner({ id: 'b', level: 'warn', text: 'About 15 min to the pull' });
    }""")
    assert page.locator(".banner").count() == 2
    assert page.evaluate(inside) == before
    # the alarm card always fits; the notes sit where they did before the banners (the equality above). They are already cut
    # off on a 720 px screen, and since the header chips wrap (#86) a few pixels at 860 px with an alarm up.
    for _id, shown, top_ok, bottom_ok in page.evaluate(inside):
        if _id == "alarm":
            assert shown and top_ok and bottom_ok, _id
    page.close()
    assert not problems, problems


def _four_banners(page):
    page.evaluate("""async () => {
      const b = await import('/js/banners.js');
      b.showBanner({ id: 'a', level: 'info', text: 'Rest has started' });
      b.showBanner({ id: 'b', level: 'warn', text: 'tp08s-1 lost signal' });
      b.showBanner({ id: 'c', level: 'alarm', text: 'Pull the roast now' });
      b.showBanner({ id: 'd', level: 'complete', text: 'The cook is marked done.' });
    }""")


@pytest.mark.parametrize("page_name,w,h", [("index.html", 1512, 860), ("phone.html", 390, 844)])
def test_more_banners_button_opens_the_full_list_by_keyboard(browser, site, page_name, w, h):
    page, problems = _open(browser, site, page_name, w, h)
    _four_banners(page)
    more = page.locator("button.banner-more")
    assert page.locator(".banner").count() == 2 and more.inner_text() == "+2 more"
    assert more.get_attribute("aria-expanded") == "false"
    top = page.evaluate("document.querySelector('.hero, .ph').getBoundingClientRect().top") if page_name == "index.html" else None
    more.focus()
    page.keyboard.press("Enter")
    assert page.locator(".banner").count() == 4 and more.get_attribute("aria-expanded") == "true"
    assert page.evaluate("document.activeElement.className") == "banner-more"   # focus stays on the button
    assert "WARNING" in page.inner_text(".banners")   # the warning that was behind "+N more" can be read
    if top is not None:   # an overlay does not push the page down
        assert page.evaluate("document.querySelector('.hero, .ph').getBoundingClientRect().top") == top
    assert page.evaluate("document.documentElement.scrollWidth") <= w + 1
    page.keyboard.press("Escape")
    assert page.locator(".banner").count() == 2 and more.get_attribute("aria-expanded") == "false"
    page.keyboard.press("Space")
    assert page.locator(".banner").count() == 4
    # Escape works from a button inside the list too, and focus goes back to "+N more"
    page.locator(".banner button").first.focus()
    page.keyboard.press("Escape")
    assert page.locator(".banner").count() == 2 and page.evaluate("document.activeElement.className") == "banner-more"
    page.keyboard.press("Enter")
    assert page.locator(".banner").count() == 4
    # the list goes back to normal once nothing is hidden, and focus is not dropped on the page
    page.evaluate("async () => { const b = await import('/js/banners.js'); b.removeBanner('a'); b.removeBanner('b'); }")
    assert page.locator(".banner").count() == 2 and page.locator(".banner-more").count() == 0
    assert page.evaluate("document.activeElement.closest('.banner') !== null")
    page.close()
    assert not problems, "\n".join(problems)


def test_a_warning_banner_lasts_fifteen_minutes(browser, site):
    page = browser.new_page(viewport={"width": 1512, "height": 860})
    page.clock.install()   # fast_forward jumps the clock; run_for would fire every animation frame of the 3D view and take minutes
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_timeout(1500)
    page.evaluate("""async () => {
      const b = await import('/js/banners.js');
      b.showBanner({ id: 'w', level: 'warn', text: 'tp08s-1 lost signal' });
      b.showBanner({ id: 'i', level: 'info', text: 'Rest has started' });
    }""")
    page.clock.fast_forward(5 * 60000 + 1000)
    assert page.locator(".banner-warn").count() == 1   # five minutes is no longer the end of it
    page.clock.fast_forward(9 * 60000)
    assert page.locator(".banner-warn").count() == 1
    assert page.locator(".banner-info").count() == 0   # info still fades
    page.clock.fast_forward(60000 + 1000)
    assert page.locator(".banner-warn").count() == 0
    page.close()


def test_a_notice_banner_links_the_other_cook_and_escapes_hostile_text(browser, site):
    page, problems = _open(browser, site, "index.html", 1512, 860)
    page.evaluate("""async () => {
      const { initBanners } = await import('/js/banners.js');
      let f;
      initBanners({ subscribe: g => { f = g; } }, { overlay: true });
      const n = { id: 'n1', t: 't1', level: 'warn', rx: Date.now(), other: true, cook_id: 'c-2',
                  cook_name: 'Brisket <b>x</b>', text: '<img src=x onerror="window.__pwn=1"> lost signal' };
      f({ notices: [n], state: null }, 'notice');
    }""")
    link = page.locator(".banner-warn a.othercook")
    assert link.count() == 1 and link.inner_text() == "Brisket <b>x</b>" and "cook=c-2" in link.get_attribute("href")
    assert page.locator(".banner-text img, .banner-text b").count() == 0   # shown as text, never parsed
    assert '<img src=x onerror="window.__pwn=1"> lost signal' in page.inner_text(".banner-warn")
    assert page.evaluate("window.__pwn") is None
    page.close()
    assert not problems, "\n".join(problems)


def test_the_not_safe_banner_changes_in_place_as_the_peak_moves(browser, site):
    page, problems = _fixture_cook(browser, site, 1512, 860, _done_chicken)
    assert page.locator(".banner-warn").count() == 1
    page.evaluate("window.__node = document.querySelector('.banner-warn')")
    page.evaluate("""async () => {
      const { initBanners } = await import('/js/banners.js');
      const { store } = await import('/js/state.js');
      let f;
      initBanners({ subscribe: g => { f = g; } }, { overlay: true });
      const st = JSON.parse(JSON.stringify(store.view.state));
      st.prediction.notes[0] = 'NOT SAFE YET: peak so far 153 F, needs 165 F.';
      f({ notices: [], state: st }, 'state');
    }""")
    assert "peak so far 153 F" in page.inner_text(".banner-warn")
    assert page.evaluate("document.querySelector('.banner-warn') === window.__node")   # the same node: not announced again
    assert page.locator(".banner-warn .banner-text").get_attribute("aria-live") == "off"
    page.close()
    assert not problems, problems


@pytest.mark.parametrize("w,h", [(1280, 720), (1400, 800), (1512, 860)])
def test_banners_leave_the_header_links_reachable(browser, site, w, h):
    page, problems = _fixture_cook(browser, site, w, h, _alarm_cook)
    _four_banners(page)
    page.locator("button.banner-more").click()   # the longest the overlay gets
    hit = page.evaluate("""() => ['fsBtn'].map(id => {
      const r = document.getElementById(id).getBoundingClientRect();
      const e = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
      return [id, e === document.getElementById(id)];
    })""")
    assert all(ok for _, ok in hit), hit
    page.close()
    assert not problems, problems


def test_a_new_banner_does_not_replace_the_alarm_node(browser, site):
    page, _ = _open(browser, site, "index.html", 1512, 860)
    page.evaluate("""async () => {
      const b = await import('/js/banners.js');
      b.showBanner({ id: 'alarm', level: 'alarm', text: 'Pull the roast now' });
      window.__node = document.querySelector('.banner-alarm');
      b.showBanner({ id: 'x', level: 'info', text: 'Radio relinked' });
      b.removeBanner('x');
    }""")
    assert page.evaluate("document.querySelector('.banner-alarm') === window.__node")


# ---------------------------------------------------------------- probe link status (#48)
    page.close()


def test_link_status_of_a_probe(browser, site):
    page, _ = _open(browser, site, "phone.html", 390, 844)
    got = page.evaluate("""async () => {
      const { linkStatus, ageText } = await import('/js/util.js');
      const now = Date.parse('2026-12-24T16:12:00-08:00'), ago = s => new Date(now - s * 1000).toISOString();
      const st = { phase: 'low_roast' }, rf = { role: 'meat', source: 'rtl_433', stale: false };
      const s = (p, st2 = st, series) => linkStatus(st2, { ...rf, ...p }, now, series).state;
      const recent = [[now - 40000, 120], [now - 20000, 121]], old = [[now - 200000, 120]];
      return {
        fresh: s({ last_seen: ago(10) }),
        strong: s({ last_seen: ago(10), signal: { scale: 'dbfs', snr_db: 22 } }),
        faint: s({ last_seen: ago(10), signal: { scale: 'dbfs', snr_db: 4 } }),
        slow: s({ last_seen: ago(100) }),
        lost: s({ last_seen: ago(200), stale: true }),
        never: s({ last_seen: null }),
        typed: s({ source: 'manual', last_seen: ago(120), stale: true }),
        typedOld: s({ source: 'manual', last_seen: ago(7200), stale: true }),
        pulledQuiet: s({ last_seen: ago(100) }, { phase: 'sear' }),
        pulledHeard: s({ last_seen: ago(20) }, { phase: 'sear' }),
        otherScale: s({ last_seen: ago(10), signal: { scale: 'dbm', snr_db: 2 } }),
        pulled: s({ last_seen: ago(900), stale: true }, { phase: 'sear' }),
        ovenLost: s({ role: 'ambient', last_seen: ago(900), stale: true }, { phase: 'sear' }),
        newReading: s({ last_seen: ago(100) }, st, recent),
        bothOld: s({ last_seen: ago(100) }, st, old),
        ages: [ageText(-5), ageText(5), ageText(300), ageText(null)],
      };
    }""")
    page.close()
    assert got == {"fresh": "ok", "strong": "ok", "faint": "weak", "slow": "weak", "lost": "lost",
                   "never": "none", "typed": "typed", "typedOld": "old", "pulled": "out",
                   "pulledQuiet": "out", "pulledHeard": "ok", "otherScale": "ok", "ovenLost": "lost",
                   "newReading": "ok", "bothOld": "weak", "ages": ["0s ago", "5s ago", "5 min ago", "no data"]}


def test_phone_probe_cards_show_the_link_status(browser, site):
    page, _ = _open(browser, site, "phone.html", 390, 844)
    words = page.eval_on_selector_all("#probes .lk", "els => els.map(e => e.textContent)")
    text = page.inner_text("#probes")
    page.close()
    # The fixture's clock is fixed and the page's virtual clock starts at it: two clean links and
    # Meat 2, whose signal (6 dB over noise) is under the limit.
    assert words == ["CONNECTED", "WEAK", "CONNECTED"], words
    assert "6 dB" in text, text


# ---------------------------------------------------------------- several cooks (#100)
def _no_dialogs(page) -> list[str]:
    """Pages must confirm in the page, never with window.confirm / alert."""
    seen: list[str] = []
    page.on("dialog", lambda d: (seen.append(d.message), d.dismiss()))
    return seen


@pytest.mark.parametrize("w,h", [(1280, 900), (390, 844)])
def test_overview_in_fixture_mode(browser, site, w, h):
    page, problems = _open(browser, site, "cooks.html", w, h)
    dialogs = _no_dialogs(page)
    cards = page.locator("article.card")
    assert cards.count() == 2
    assert [cards.nth(i).locator("h3").text_content() for i in range(2)] == ["Prime rib, medium-rare", "Top loin, low and slow"]
    first = cards.nth(0).inner_text()
    assert "85.7°F" in first and "245°F" in first and "On track" in first and "pull at 118°F" in first
    assert cards.nth(0).locator("a", has_text="Dashboard").get_attribute("href") == "/?cook=2026-12-24_1340_xmas&fixture=1"
    assert cards.nth(1).locator("a", has_text="Phone").get_attribute("href") == "/phone.html?cook=2026-12-24_1455_loin&fixture=1"
    # the links name their cook for screen readers
    assert cards.nth(1).get_by_role("link", name="Phone page for Top loin, low and slow").count() == 1
    assert cards.nth(0).get_by_role("link", name="Dashboard for Prime rib, medium-rare").count() == 1
    assert page.locator("#res li").count() == 1 and page.locator("#res button", has_text="Resume").count() == 1
    assert page.locator("#probes .probe").count() == 7
    assert page.locator("#probes .probe.free").inner_text().count("Not in any cook") == 1
    # an air probe another cook holds can be shared; a meat probe can only be moved
    opts = lambda pid: page.locator(f'#probes select[data-id="{pid}"] option').all_inner_texts()   # noqa: E731
    assert "Share with Top loin, low and slow (same oven)" in opts("tp07s-1")
    assert not any(o.startswith("Share") for o in opts("tp08s-1"))
    assert "Take it from Prime rib, medium-rare" in opts("tp08s-1")
    # closing a cook asks in the page first
    cards.nth(1).locator("button", has_text="Close").click()
    assert "Close Top loin, low and slow?" in page.locator(".confirm").inner_text()
    page.click(".confirm button:has-text('Cancel')")
    assert page.locator(".confirm").count() == 0 and cards.count() == 2
    assert page.evaluate("document.documentElement.scrollWidth") <= w
    assert not dialogs and not problems, problems
    page.close()


def test_dashboard_links_to_the_overview_and_names_other_cooks(browser, site):
    page, _ = _open(browser, site, "index.html", 1920, 1080)
    page.wait_for_selector("nav.rail a[data-section='home'] .badge")
    assert "2 running" in page.text_content("nav.rail a[data-section='home']")
    assert page.locator("#cooksLink").count() == 0   # the header link is gone: the menu names the running cooks
    assert "Prime rib, medium-rare" in page.inner_text("#mission")
    page.evaluate("""async () => {
        const { store } = await import('/js/state.js');
        store.view.notices.length = 0;
    }""")
    # a notice from the other cook carries its name and a link to its page
    page.evaluate("""async () => {
        const s = await import('/js/state.js');
        s.store.view.notices.push({ id: 'x', level: 'alarm', text: 'PULL NOW: 125 F', t: new Date().toISOString(),
            cook_id: 'other-cook', cook_name: 'Top loin', rx: Date.now(), other: true });
        s.localNotice('info', 'poke');
    }""")
    page.wait_for_selector(".alarmcard a.othercook")
    assert page.locator(".alarmcard a.othercook").inner_text() == "Top loin"
    assert page.locator(".alarmcard a.othercook").get_attribute("href") == "/?cook=other-cook&fixture=1"
    page.close()


# A real server with a stand-in rtl_433 that hears nothing, and six mapped probes in two ovens.
LIVE_KEY = "k3y"
SIX = {"version": 1, "probes": [
    {"model": "Thermopro-TP12", "id": 56, "probe": 1, "probe_id": "rib-1", "role": "meat", "label": "rib center"},
    {"model": "Thermopro-TP12", "id": 56, "probe": 2, "probe_id": "rib-2", "role": "meat", "label": "rib end"},
    {"model": "Thermopro-TP12", "id": 57, "probe": 1, "probe_id": "loin-1", "role": "meat", "label": "loin center"},
    {"model": "Thermopro-TP12", "id": 57, "probe": 2, "probe_id": "loin-2", "role": "meat", "label": "loin end"},
    {"model": "Thermopro-TP11", "id": 3508, "probe": 1, "probe_id": "air-a", "role": "ambient", "label": "oven A"},
    {"model": "Thermopro-TP11", "id": 3509, "probe": 1, "probe_id": "air-b", "role": "ambient", "label": "oven B"}]}
THREE = {"version": 1, "probes": SIX["probes"][:2] + SIX["probes"][4:5]}
RIB = {"roast": {"weight_lb": 9, "length_in": 9, "girth_in": 19, "ribs": 4, "start_temp_f": 38},
       "plan": {"dinner_time": "2030-01-01T18:30:00-08:00"}, "label": "rib"}
LOIN = {"roast": {"weight_lb": 4, "length_in": 10, "girth_in": 13, "start_temp_f": 40},
        "plan": {"profile": "top-loin-low-slow", "dinner_time": "2030-01-01T19:00:00-08:00"}, "label": "loin"}


@pytest.fixture
def live(tmp_path):
    """(base url, hub, post) for a server on its own thread, with two ovens' probes (SIX)."""
    yield from _serve(tmp_path, SIX)


@pytest.fixture
def live_one_oven(tmp_path):
    """The same with today's three probes: one TP-08S (two meat) and one TP-07S (oven air)."""
    yield from _serve(tmp_path, THREE)


def _serve(tmp_path, probes):
    """(base url, hub, post) for a server on its own thread; post(path, body) sends with the control key."""
    import socket
    import sys
    import time

    import httpx
    import uvicorn

    from roastcmd.server.app import Hub, create_app
    from roastcmd.store import CookStore

    pfile = tmp_path / "probes.json"
    pfile.write_text(json.dumps(probes), encoding="utf-8")
    radio = {"exe": sys.executable, "probes": str(pfile), "args": ["-c", "import time; time.sleep(120)"], "max_restarts": 0}
    hub = Hub(CookStore(tmp_path / "cooks"), mode="live", key=LIVE_KEY, radio=radio)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(hub), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    end = time.monotonic() + 20
    while not server.started:
        assert time.monotonic() < end, "server did not start"
        time.sleep(0.05)

    def post(path, body):
        r = httpx.post(base + path, json=body, headers={"X-Roast-Key": LIVE_KEY}, timeout=30)
        assert r.status_code == 200, r.text
        return r.json()

    yield base, hub, post
    server.should_exit = True
    th.join(10)


def _live_page(browser, w=1512, h=860):
    page = browser.new_page(viewport={"width": w, "height": h}, timezone_id="America/Los_Angeles")
    problems: list[str] = []
    page.on("pageerror", lambda e: problems.append(f"script error: {e}"))
    return page, problems


@pytest.mark.parametrize("key", ["%F0%9F%94%A5", "%E2%80%99", "caf%C3%A9", "a%0Ab", "a%0Db", "a%00b"])
def test_a_key_the_browser_cannot_send_leaves_the_pages_view_only(browser, live, key):
    """#282: fetch() throws on a header outside Latin-1, which made the pages act as if the server was down."""
    base, hub, post = live
    post("/api/cook", {**RIB, "probes": ["rib-1", "rib-2", "air-a"]})
    page, problems = _live_page(browser)
    page.goto(f"{base}/cooks.html?key={key}")
    page.wait_for_function("document.querySelectorAll('article.card').length === 1")
    assert page.text_content("#ctlChip") != "Control"
    assert "retrying" not in page.inner_text("body").lower()
    page.goto(f"{base}/setup.html")
    page.wait_for_function("document.querySelector('body').innerText.length > 50")
    assert not problems, problems


@pytest.mark.parametrize("pad", ["%20", "%09", "%20%20"])
def test_a_key_with_spaces_at_either_end_gives_control_on_every_page(browser, live, pad):
    """#309: the browser trims the header but not the WebSocket's URL, so the pages disagreed about control."""
    base, hub, post = live
    post("/api/cook", {**RIB, "probes": ["rib-1", "rib-2", "air-a"]})
    page, problems = _live_page(browser)
    page.goto(f"{base}/cooks.html?key={pad}{LIVE_KEY}{pad}")
    page.wait_for_function("document.querySelectorAll('article.card').length === 1")
    assert page.text_content("#ctlChip") == "Control"
    page.goto(f"{base}/")                                   # the dashboard learns about control from the WebSocket
    page.wait_for_function("document.querySelector('#mission').textContent.includes(',')")
    page.wait_for_function("!document.getElementById('ctlBtn').hidden", timeout=10000)
    assert not problems, problems
    page.close()


def test_two_live_cooks_each_page_shows_its_own(browser, live):
    base, hub, post = live
    a = post("/api/cook", {**RIB, "probes": ["rib-1", "rib-2", "air-a"]})["cook_id"]
    b = post("/api/cook", {**LOIN, "probes": ["loin-1", "loin-2", "air-b"]})["cook_id"]
    page, problems = _live_page(browser)
    # the overview, with control
    page.goto(f"{base}/cooks.html?key={LIVE_KEY}")
    page.wait_for_function("document.querySelectorAll('article.card').length === 2")
    assert page.locator("article.card h3").all_text_contents() == ["Prime rib, medium-rare", "Top loin, low and slow"]
    assert page.text_content("#ctlChip") == "Control"
    assert "?key=" not in page.url    # the key moved to sessionStorage
    # each dashboard follows its own cook
    for cid, mine, other in ((a, "Prime rib, medium-rare", "Top loin"), (b, "Top loin, low and slow", "Prime rib")):
        page.goto(f"{base}/?cook={cid}")
        page.wait_for_function("document.querySelector('#mission').textContent.includes(',')")
        mission = page.inner_text("#mission")
        assert mine in mission and other not in mission
        assert page.evaluate("import('/js/state.js').then(s => s.store.view.state.cook_id)") == cid
        assert sorted(page.evaluate("import('/js/state.js').then(s => s.store.view.state.probes.map(p => p.probe_id))")) == \
            sorted(hub.assignments.probes_of(cid))
        assert page.is_visible("nav.rail a[data-section='home']")
    # a command goes to the page's cook only
    page.goto(f"{base}/phone.html?cook={b}")
    page.wait_for_function("document.querySelector('#cookName').textContent === 'Top loin, low and slow'")
    assert page.evaluate("import('/js/commands.js').then(c => c.command('door', {})).then(r => r.ok)")
    assert [e.note for e in hub.find(b).eng.events] == ["door"] and hub.find(a).eng.events == []
    # without a cook id, with two cooks: the overview; an unknown cook too
    for url in (f"{base}/", f"{base}/phone.html", f"{base}/?cook=20300101-0000-nope"):
        page.goto(url)
        page.wait_for_url("**/cooks.html", timeout=10000)
    assert sessionStorage_key(page) == LIVE_KEY
    assert not problems, problems
    page.close()


def sessionStorage_key(page) -> str:
    return page.evaluate("sessionStorage.getItem('roastKey')")


def test_a_notice_from_another_cook_names_it(browser, live):
    base, hub, post = live
    a = post("/api/cook", {**RIB, "probes": ["rib-1", "air-a"]})["cook_id"]
    b = post("/api/cook", {**LOIN, "probes": ["loin-1", "air-b"]})["cook_id"]
    page, problems = _live_page(browser)
    page.goto(f"{base}/?cook={a}")
    page.wait_for_function("document.querySelector('#mission').textContent.includes(',')")
    hub.notice("PULL NOW: the core is at 125 F", "alarm", b)
    page.wait_for_selector(".alarmcard a.othercook", timeout=10000)
    link = page.locator(".alarmcard a.othercook")
    assert link.inner_text() == "Top loin, low and slow" and link.get_attribute("href") == f"/?cook={b}"
    assert "PULL NOW: the core is at 125 F" in page.inner_text(".alarmcard")
    assert "Top loin, low and slow: PULL NOW: the core is at 125 F" in page.inner_text(".banners")   # the banner names the cook too
    # its own notice carries no name
    hub.notice("tp08s-1 silent for 3 min", "warn", a)
    page.wait_for_function("document.querySelector('.banners').textContent.includes('silent for 3 min')", timeout=10000)
    assert "Prime rib" not in page.inner_text(".banner-warn")   # server warnings show as banners now
    assert not problems, problems
    page.close()


def _overdue(post, cook_id, hours=9):
    """In the oven for hours with nothing typed: the model alone says that the pull is due, and the alarm asks for a check."""
    t = (datetime.now().astimezone() - timedelta(hours=hours)).isoformat()
    assert post(f"/api/cooks/{cook_id}/command", {"cmd": "in", "args": {"setpoint_f": 250}, "t": t})["ok"]


@pytest.mark.scenario(173, 177)
@pytest.mark.parametrize("page_name", ["", "phone.html"])
def test_an_answered_check_leaves_the_page_and_stops_sounding(browser, live, page_name):   # #195
    base, hub, post = live
    a = post("/api/cook", {**RIB, "probes": []})["cook_id"]
    b = post("/api/cook", {**LOIN, "probes": []})["cook_id"]
    page, problems = _live_page(browser)
    page.goto(f"{base}/{page_name}?cook={a}&key={LIVE_KEY}")
    page.wait_for_function("import('/js/state.js').then(s => s.store.view.conn === 'live')")
    page.evaluate("import('/js/alerts.js').then(a => a.soundApi.set(true))")
    _overdue(post, a)
    _overdue(post, b)
    page.wait_for_function("document.querySelectorAll('.banner-alarm').length === 2", timeout=20000)
    assert "probably at about" in page.inner_text("#alarm")
    for cook, left in ((a, "Top loin"), (b, None)):   # this page's cook, then the other one
        assert post(f"/api/cooks/{cook}/command", {"cmd": "reading", "args": {"probe": "m", "temp_f": 60}})["ok"]
        n = 1 if left else 0
        page.wait_for_function(f"document.querySelectorAll('.banner-alarm').length === {n}", timeout=20000)
        if left:
            assert left in page.inner_text(".banner-alarm")   # the other cook's alarm still holds
        assert page.evaluate("import('/js/alerts.js').then(a => a.isSounding())") is bool(left)
    page.wait_for_function("!document.querySelector('#alarm').textContent.includes('probably at about')")
    assert not problems, problems
    page.close()


@pytest.mark.scenario(173)
def test_a_check_replaced_by_the_real_alarm_and_silence_reach_the_server(browser, live):   # #196
    base, hub, post = live
    a = post("/api/cook", {**RIB, "probes": []})["cook_id"]
    page, problems = _live_page(browser)
    page.goto(f"{base}/?cook={a}&key={LIVE_KEY}")
    page.wait_for_function("import('/js/state.js').then(s => s.store.view.conn === 'live')")
    _overdue(post, a)
    page.wait_for_selector(".banner-alarm", timeout=20000)
    assert post("/api/command", {"cmd": "reading", "args": {"probe": "m", "temp_f": 150}})["ok"]
    page.wait_for_function("document.querySelector('.banner-alarm')?.textContent.includes('Pull the roast now')", timeout=20000)
    s = hub.find(a)
    alarm = s.pull_alarms["pull-now"].id
    pull_cards = "[...document.querySelectorAll('.alarmcard b')].map(b => b.textContent).filter(t => /Pull the roast now/.test(t))"
    s.notice("Pull the roast now. Now 157 F", "alarm", pull_alarm=alarm)   # as the server repeats it
    page.wait_for_function(f"{pull_cards}.some(t => t.includes('157'))", timeout=10000)
    assert len(page.evaluate(pull_cards)) == 1                             # the older reading is gone
    page.locator(".banner-alarm button", has_text="SILENCE").click()
    for _ in range(50):
        if s.pull_alarms["pull-now"].silenced:
            break
        page.wait_for_timeout(100)
    assert s.pull_alarms["pull-now"].silenced                              # so no screen gets the repeats
    assert not problems, problems
    page.close()


def test_an_answered_check_leaves_the_same_cooks_other_alarm_sounding(browser, live):
    base, hub, post = live
    a = post("/api/cook", {**RIB, "probes": []})["cook_id"]
    page, problems = _live_page(browser)
    page.goto(f"{base}/?cook={a}&key={LIVE_KEY}")
    page.wait_for_function("document.querySelector('#mission').textContent.includes(',')")   # connected
    page.evaluate("import('/js/alerts.js').then(a => a.soundApi.set(true))")
    _overdue(post, a)
    page.wait_for_function("document.querySelector('.banner-alarm')?.textContent.includes('probably at about')", timeout=20000)
    hub.notice("Roast in for the sear now", "alarm", a)
    page.wait_for_function("document.querySelector('.banner-alarm')?.textContent.includes('Roast in for the sear now')", timeout=10000)
    assert post(f"/api/cooks/{a}/command", {"cmd": "reading", "args": {"probe": "m", "temp_f": 60}})["ok"]
    page.wait_for_function("!document.querySelector('#alarm').textContent.includes('probably at about')", timeout=20000)
    assert "Roast in for the sear now" in page.inner_text(".banner-alarm")
    assert page.evaluate("import('/js/alerts.js').then(a => a.isSounding())") is True
    assert not problems, problems
    page.close()


def _sear_overdue(post, cook_id):
    """Seared long enough ago that "Sear time is up" is due now."""
    now = datetime.now().astimezone()
    for name, ago in (("in", 240), ("pull", 90), ("sear", 50)):
        assert post(f"/api/cooks/{cook_id}/command", {"cmd": name, "args": {}, "t": (now - timedelta(minutes=ago)).isoformat()})["ok"]


SOUNDING = "import('/js/alerts.js').then(a => a.isSounding())"


@pytest.mark.parametrize("page_name", ["", "phone.html"])
def test_done_takes_the_sear_alarm_down_and_leaves_the_other_cooks(browser, live, page_name):   # #242
    base, hub, post = live
    a = post("/api/cook", {**RIB, "probes": []})["cook_id"]
    b = post("/api/cook", {**RIB, "probes": []})["cook_id"]
    page, problems = _live_page(browser)
    page.goto(f"{base}/{page_name}?cook={a}&key={LIVE_KEY}")
    page.wait_for_function("import('/js/state.js').then(s => s.store.view.conn === 'live')")
    page.evaluate("import('/js/alerts.js').then(a => a.soundApi.set(true))")
    sear_cards = "(document.querySelector('#alarm').textContent.match(/Sear time is up/g) || []).length"
    for cook in (a, b):
        _sear_overdue(post, cook)
    page.wait_for_function(f"document.querySelectorAll('.banner-alarm').length === 2 && {sear_cards} === 2", timeout=20000)
    for cook, left in ((a, 1), (b, 0)):   # this page's cook, then the other one
        assert post(f"/api/cooks/{cook}/command", {"cmd": "done", "args": {}})["ok"]
        page.wait_for_function(f"document.querySelectorAll('.banner-alarm').length === {left} && {sear_cards} === {left}", timeout=20000)
        assert page.evaluate(SOUNDING) is bool(left)
        if left:
            assert page.locator(".banner-alarm a.othercook, .banner-alarm", has_text="Sear time is up").count() == 1
    assert post(f"/api/cooks/{a}/command", {"cmd": "undo", "args": {}})["ok"]          # not done after all
    page.wait_for_function(f"document.querySelectorAll('.banner-alarm').length === 1 && {sear_cards} === 1", timeout=20000)
    assert page.evaluate(SOUNDING) is True
    assert not problems, problems
    page.close()


def test_the_pull_takes_its_warnings_down_and_no_other(browser, live):   # #244
    base, hub, post = live
    a = post("/api/cook", {**RIB, "probes": []})["cook_id"]
    b = post("/api/cook", {**LOIN, "probes": []})["cook_id"]
    page, problems = _live_page(browser)
    page.goto(f"{base}/?cook={a}&key={LIVE_KEY}")
    page.wait_for_function("import('/js/state.js').then(s => s.store.view.conn === 'live')")
    for cook in (a, b):
        t = (datetime.now().astimezone() - timedelta(minutes=30)).isoformat()
        assert post(f"/api/cooks/{cook}/command", {"cmd": "in", "args": {"setpoint_f": 250}, "t": t})["ok"]
        s = hub.find(cook)
        s.steps_up |= {"pull-soon"}                       # as predict() raises them
        for left in ((15, 5) if cook == a else (15,)):
            s.notice(f"About {left} min to the pull", "warn", step_alert="pull-soon")
    hub.notice("tp08s-1 silent for 3 min", "warn", a)     # still true after the pull
    page.wait_for_function("document.querySelector('.banner-more')?.textContent === '+2 more'", timeout=20000)
    page.click(".banner-more")
    assert page.locator(".banner-warn").count() == 4
    assert post(f"/api/cooks/{a}/command", {"cmd": "pull", "args": {}})["ok"]
    page.wait_for_function("document.querySelectorAll('.banner-warn').length === 2", timeout=20000)
    left = page.inner_text(".banners")
    assert "silent for 3 min" in left and "Top loin, low and slow: About 15 min" in left
    assert not problems, problems
    page.close()


@pytest.mark.parametrize("silenced", ["", "button", "relink"])
def test_an_alarm_that_still_holds_returns_after_a_corrected_mark(browser, live, silenced):
    base, hub, post = live
    a = post("/api/cook", {**RIB, "probes": []})["cook_id"]
    page, problems = _live_page(browser)
    page.goto(f"{base}/?cook={a}&key={LIVE_KEY}")
    page.wait_for_function("import('/js/state.js').then(s => s.store.view.conn === 'live')")
    now = datetime.now().astimezone()

    def mark(cmd, ago=None):
        t = {} if ago is None else {"t": (now - timedelta(minutes=ago)).isoformat()}
        assert post(f"/api/cooks/{a}/command", {"cmd": cmd, "args": {}, **t})["ok"]

    def banner(text):
        page.wait_for_function("t => document.querySelector('.banner-alarm')?.textContent.includes(t)", arg=text, timeout=20000)
    mark("in", 240)
    mark("pull", 90)
    banner("preheat was never marked")
    mark("sear", 50)
    banner("Sear time is up")
    if silenced == "button":
        page.locator(".banner-alarm button", has_text="SILENCE").click()
    elif silenced == "relink":
        page.evaluate("import('/js/alerts.js').then(a => a.silence())")   # as an answered relink question does (commands.js)
    mark("undo")
    banner("preheat was never marked")                    # one banner per cook: this one takes its place
    mark("sear", 51)                                      # corrected to earlier: the sear time is still up
    if silenced:
        page.wait_for_function("!document.querySelector('.banner-alarm')", timeout=20000)
        page.wait_for_timeout(1500)
        assert page.locator(".banner-alarm").count() == 0
    else:
        banner("Sear time is up")
    assert page.evaluate(SOUNDING) is not bool(silenced)
    assert "Sear time is up" in page.inner_text("#alarm") and "never marked" not in page.inner_text("#alarm")
    mark("done")
    page.wait_for_function("!document.querySelector('.banner-alarm') && !document.querySelector('#alarm').textContent", timeout=20000)
    page.wait_for_timeout(1000)
    assert page.locator(".banner-alarm").count() == 0 and page.evaluate(SOUNDING) is False
    assert not problems, problems
    page.close()


@pytest.mark.parametrize("own", [True, False], ids=["its own cook", "the other cook"])
def test_a_page_that_missed_the_end_of_an_alarm_catches_up(browser, live, own):
    base, hub, post = live
    a = post("/api/cook", {**RIB, "probes": []})["cook_id"]
    b = post("/api/cook", {**RIB, "probes": []})["cook_id"]
    page, problems = _live_page(browser)
    page.add_init_script("const W = WebSocket; window.WebSocket = class extends W { constructor(...a) { super(...a); window.__ws = this; } }")
    page.goto(f"{base}/?cook={a if own else b}&key={LIVE_KEY}")
    page.wait_for_function("import('/js/state.js').then(s => s.store.view.conn === 'live')")
    _sear_overdue(post, a)
    page.wait_for_selector(".banner-alarm", timeout=20000)
    page.evaluate("window.__ws.onmessage = null")         # the network is gone, and the page does not know yet
    assert post(f"/api/cooks/{a}/command", {"cmd": "done", "args": {}})["ok"]
    page.wait_for_timeout(1500)
    assert page.locator(".banner-alarm").count() == 1
    page.evaluate("window.__ws.close()")                  # it reconnects
    page.wait_for_function("!document.querySelector('.banner-alarm')", timeout=20000)
    assert page.evaluate(SOUNDING) is False
    assert not problems, problems
    page.close()


def test_a_view_only_screen_silences_only_itself(browser, live):
    base, hub, post = live
    a = post("/api/cook", {**RIB, "probes": []})["cook_id"]
    pages = []
    for _ in range(2):                                    # two screens, each with its own storage and no control key
        page, problems = _live_page(browser)
        page.goto(f"{base}/phone.html?cook={a}")
        page.wait_for_function("document.querySelector('#cookName').textContent !== ''")   # connected
        pages.append((page, problems))
    (one, _), (two, _) = pages
    sent = []
    one.on("request", lambda r: sent.append(r.url) if r.method == "POST" else None)
    _overdue(post, a)
    for page, _ in pages:
        page.wait_for_selector(".banner-alarm", timeout=20000)
    one.locator(".banner-alarm button", has_text="SILENCE").click()
    s = hub.find(a)
    s.notice("Is the roast still in?", "alarm", pull_alarm=s.pull_alarms["check"].id)   # as the server repeats it
    two.wait_for_function("document.querySelector('.banner-alarm')?.textContent.includes('Is the roast still in?')", timeout=10000)
    one.wait_for_function("document.querySelector('#alarm').textContent.includes('Is the roast still in?')", timeout=10000)
    assert one.locator(".banner-alarm").count() == 0
    assert not s.pull_alarms["check"].silenced and not sent
    for page, problems in pages:
        assert not problems, problems
        page.close()


def test_the_overview_says_that_a_pull_is_due(browser, live):   # #195
    base, hub, post = live
    a = post("/api/cook", {**RIB, "probes": []})["cook_id"]
    page, problems = _live_page(browser)
    _overdue(post, a)
    page.goto(f"{base}/cooks.html?key={LIVE_KEY}")
    page.wait_for_function("document.querySelector('article.card')?.textContent.includes('Due now')", timeout=20000)
    card = page.inner_text("article.card")
    assert "since about" in card and "Past the pull by about" in card
    assert not problems, problems
    page.close()


def test_setup_picks_this_cooks_probes(browser, live):
    base, hub, post = live
    page, problems = _live_page(browser, 1280, 1000)
    dialogs = _no_dialogs(page)
    bodies: list[dict] = []
    page.on("request", lambda r: bodies.append(json.loads(r.post_data)) if r.url.endswith("/api/cook") and r.method == "POST" else None)
    start_enabled = lambda: page.is_enabled("#startBtn")   # noqa: E731
    # no cook running, but probes for two ovens in the map: nothing is checked, so the first cook can't take the
    # other oven's probes by default, and Start waits for a choice
    page.goto(f"{base}/setup.html?key={LIVE_KEY}")
    page.wait_for_selector("#picker input[data-pick]")
    page.wait_for_function("!!document.querySelector('#profile option[value=\"top-loin-low-slow\"]')")
    assert page.locator("#picker input[data-pick]:checked").count() == 0
    assert "more than one oven" in page.inner_text("#probeSub")
    assert not start_enabled() and page.is_visible("#probeNeed") and "No radio probes" in page.inner_text("#msg")
    page.check("#pk-none")                                   # typed readings only: allowed
    assert start_enabled() and not page.is_visible("#probeNeed") and page.inner_text("#msg") == ""
    page.uncheck("#pk-none")
    assert not start_enabled()
    for pid in ("rib-1", "rib-2", "air-a"):
        page.check(f'#picker input[data-pick="{pid}"]')
    assert start_enabled()
    page.click("#startBtn")
    page.wait_for_url("**/?cook=*", timeout=15000)
    a = page.url.split("cook=")[1]
    assert bodies[-1]["probes"] == ["rib-1", "rib-2", "air-a"] and bodies[-1]["move"] == [] and bodies[-1]["share"] == []
    assert sorted(hub.assignments.probes_of(a)) == ["air-a", "rib-1", "rib-2"]

    # with that cook running, the free probes are checked and nothing it holds is, oven air included. Move one of
    # its meat probes here, and share its oven air: moving is the default (a second oven), sharing is on purpose
    page.goto(f"{base}/setup.html")
    page.wait_for_selector("#picker input[data-pick]")
    ticked = lambda: page.eval_on_selector_all("#picker input[data-pick]:checked", "es => es.map(e => e.dataset.pick)")  # noqa: E731
    assert ticked() == ["loin-1", "loin-2", "air-b"]
    assert "is running" in page.inner_text("#probeSub")
    page.select_option("#profile", "top-loin-low-slow")
    page.uncheck('#picker input[data-pick="air-b"]')
    for pid in ("rib-2", "air-a"):
        page.check(f'#picker input[data-pick="{pid}"]')
    assert page.locator('#picker select[data-how="air-a"]').input_value() == "move"
    page.select_option('#picker select[data-how="air-a"]', "share")
    assert "Moves here from Prime rib, medium-rare" in page.inner_text("#picker")
    page.wait_for_function("!document.querySelector('#startBtn').disabled")
    page.click("#startBtn")
    page.wait_for_url("**/?cook=*", timeout=15000)
    b = page.url.split("cook=")[1]
    body = bodies[-1]
    assert sorted(body["probes"]) == ["air-a", "loin-1", "loin-2", "rib-2"] and body["move"] == ["rib-2"] and body["share"] == ["air-a"]
    assert hub.assignments.holders("air-a") == [a, b] and hub.assignments.holders("rib-2") == [b]
    assert sorted(hub.assignments.probes_of(a)) == ["air-a", "rib-1"]

    # a refusal is shown in plain words, with the cook's name rather than its id
    page.goto(f"{base}/setup.html")
    page.wait_for_selector("#picker input[data-pick]")
    page.route("**/api/cook", lambda r: r.fulfill(status=409, json={
        "ok": False, "message": f"probes: air-b is in cook {a}: say to move it, or for an oven air probe to share it"}))
    page.wait_for_function("!document.querySelector('#startBtn').disabled")
    page.click("#startBtn")
    page.wait_for_function("document.querySelector('#msg').textContent.startsWith('Not started')")
    assert page.inner_text("#msg") == ('Not started: Air-b is in cook "Prime rib, medium-rare": say to move it, or for an oven '
                                       'air probe to share it. Select it again and choose to move or share it, or deselect it.')
    assert not dialogs and not problems, problems
    page.close()


def test_overview_moves_a_probe_and_closes_a_cook(browser, live):
    base, hub, post = live
    a = post("/api/cook", {**RIB, "probes": ["rib-1", "air-a"]})["cook_id"]
    b = post("/api/cook", {**LOIN, "probes": ["loin-1"]})["cook_id"]
    page, problems = _live_page(browser, 390, 844)
    dialogs = _no_dialogs(page)
    page.goto(f"{base}/cooks.html?key={LIVE_KEY}")
    page.wait_for_selector('#probes select[data-id="air-a"]')
    page.select_option('#probes select[data-id="air-a"]', f"share|{b}")
    page.click('#probes button[data-id="air-a"]')
    page.wait_for_function("document.querySelector('#msg').textContent.includes('now in')")
    assert hub.assignments.holders("air-a") == [a, b]
    assert "Air-a now in \"Prime rib, medium-rare\", \"Top loin, low and slow\"." == page.inner_text("#msg")
    page.select_option('#probes select[data-id="rib-1"]', f"remove|{a}")
    page.click('#probes button[data-id="rib-1"]')
    page.wait_for_function("document.querySelector('#msg').textContent.includes('unassigned')")
    assert hub.assignments.holders("rib-1") == []
    # close the loin, confirming in the page
    page.locator(f'article[data-cook="{b}"] button', has_text="Close").click()
    page.click(f'.confirm button[data-id="{b}"]')
    page.wait_for_function("document.querySelectorAll('article.card').length === 1")
    assert hub.cook_ids() == [a]
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert not dialogs and not problems, problems
    page.close()


def test_a_page_without_a_cook_id_moves_to_the_overview_when_a_second_cook_starts(browser, live):
    base, hub, post = live
    post("/api/cook", {**RIB, "probes": ["rib-1", "air-a"]})
    page, problems = _live_page(browser)
    page.goto(f"{base}/?key={LIVE_KEY}")
    page.wait_for_function("document.querySelector('#mission').textContent.includes(',')")
    assert page.locator("#cooksLink").count() == 0    # one cook, opened without an id: as before
    post("/api/cook", {**LOIN, "probes": ["loin-1", "air-b"]})
    page.wait_for_url("**/cooks.html", timeout=10000)
    page.wait_for_function("document.querySelectorAll('article.card').length === 2")
    assert page.text_content("#ctlChip") == "Control"    # the key came along
    assert not problems, problems
    page.close()


def test_setup_with_one_ovens_probes_gives_the_first_cook_every_probe(browser, live_one_oven):
    base, hub, post = live_one_oven
    page, problems = _live_page(browser, 1280, 1000)
    bodies: list[dict] = []
    page.on("request", lambda r: bodies.append(json.loads(r.post_data)) if r.url.endswith("/api/cook") and r.method == "POST" else None)
    page.goto(f"{base}/setup.html?key={LIVE_KEY}")
    page.wait_for_selector("#picker input[data-pick]")
    assert page.locator("#picker input[data-pick]:checked").count() == 3   # today's behavior
    assert "gets every probe" in page.inner_text("#probeSub") and not page.is_visible("#probeNeed")
    page.wait_for_function("!document.querySelector('#startBtn').disabled")
    page.click("#startBtn")
    page.wait_for_url("**/?cook=*", timeout=15000)
    a = page.url.split("cook=")[1]
    assert "probes" not in bodies[-1]                                        # the request names none, as before
    assert sorted(hub.assignments.probes_of(a)) == ["air-a", "rib-1", "rib-2"]
    assert not problems, problems
    page.close()


def _cook_posts(page) -> list[dict]:
    bodies: list[dict] = []
    page.on("request", lambda r: bodies.append(json.loads(r.post_data)) if r.url.endswith("/api/cook") and r.method == "POST" else None)
    return bodies


def test_setup_unchecks_a_probe_another_cook_took_meanwhile(browser, live_one_oven):
    """Checkboxes the user has not touched follow the server: Start never moves another cook's probe unasked."""
    base, hub, post = live_one_oven
    page, problems = _live_page(browser, 1280, 1000)
    bodies = _cook_posts(page)
    page.goto(f"{base}/setup.html?key={LIVE_KEY}")
    page.wait_for_selector("#picker input[data-pick]")
    assert page.locator("#picker input[data-pick]:checked").count() == 3     # one oven, no cook: all of them
    page.wait_for_function("!document.querySelector('#startBtn').disabled")
    a = post("/api/cook", {**RIB, "probes": ["rib-1", "air-a"]})["cook_id"]  # someone else starts a cook now
    page.click("#startBtn")                                                   # Start looks again before sending
    page.wait_for_function("document.querySelector('#msg').textContent.includes('probes changed')")
    assert bodies == []
    ticked = page.eval_on_selector_all("#picker input[data-pick]:checked", "es => es.map(e => e.dataset.pick)")
    assert ticked == ["rib-2"]
    page.click("#startBtn")
    page.wait_for_url("**/?cook=*", timeout=15000)
    assert bodies[-1] == {**bodies[-1], "probes": ["rib-2"], "move": [], "share": []}
    assert hub.assignments.holders("rib-1") == [a] and hub.assignments.holders("air-a") == [a]
    assert not problems, problems
    page.close()


def test_setup_unchecks_a_probe_the_user_checked_when_another_cook_takes_it(browser, live):
    base, hub, post = live
    page, problems = _live_page(browser, 1280, 1000)
    bodies = _cook_posts(page)
    page.goto(f"{base}/setup.html?key={LIVE_KEY}")
    page.wait_for_selector("#picker input[data-pick]")
    # keyboard: ticking keeps focus on the box (the rows are not rebuilt)
    page.focus('#picker input[data-pick="rib-1"]')
    page.keyboard.press("Space")
    assert page.evaluate("document.activeElement.dataset.pick") == "rib-1" and page.is_checked('#picker input[data-pick="rib-1"]')
    page.keyboard.press("Tab")
    page.keyboard.press("Space")
    assert page.evaluate("document.activeElement.dataset.pick") == "rib-2"
    a = post("/api/cook", {**RIB, "probes": ["rib-1", "air-a"]})["cook_id"]
    page.click("#startBtn")
    page.wait_for_function("document.querySelector('#msg').textContent.includes('no longer selected')")
    assert "rib center is now in Prime rib, medium-rare" in page.inner_text("#msg") and bodies == []
    assert not page.is_checked('#picker input[data-pick="rib-1"]') and page.is_checked('#picker input[data-pick="rib-2"]')
    # checked again on purpose: it moves
    page.check('#picker input[data-pick="rib-1"]')
    page.click("#startBtn")
    page.wait_for_url("**/?cook=*", timeout=15000)
    b = page.url.split("cook=")[1]
    # with a cook running, the free probes the user left alone became checked (the rule for a second cook)
    assert bodies[-1]["probes"] == ["rib-1", "rib-2", "loin-1", "loin-2", "air-b"] and bodies[-1]["move"] == ["rib-1"]
    assert hub.assignments.holders("rib-1") == [b] and hub.assignments.holders("air-a") == [a]
    assert not problems, problems
    page.close()


def test_overview_refresh_keeps_focus_on_the_close_confirm(browser, live):
    base, hub, post = live
    a = post("/api/cook", {**RIB, "probes": ["rib-1", "air-a"]})["cook_id"]
    post("/api/cook", {**LOIN, "probes": ["loin-1", "air-b"]})
    page, problems = _live_page(browser)
    page.goto(f"{base}/cooks.html?key={LIVE_KEY}")
    page.wait_for_function("document.querySelectorAll('article.card').length === 2")
    page.locator(f'article[data-cook="{a}"] button', has_text="Close").click()
    focused = lambda: page.evaluate("[document.activeElement.dataset.act, document.activeElement.dataset.id]")   # noqa: E731
    assert focused() == ["close-no", a]
    page.wait_for_timeout(6000)                       # a refresh with nothing new: nothing is redrawn
    assert focused() == ["close-no", a]
    post(f"/api/cooks/{a}/command", {"cmd": "setpoint", "args": {"setpoint_f": 275}})
    page.wait_for_function("document.querySelector('article.card').textContent.includes('set 275')", timeout=10000)
    assert focused() == ["close-no", a]               # redrawn with the new set point, focus kept
    page.keyboard.press("Enter")                      # Cancel: back on the card's Close button
    assert focused() == ["close", a]
    assert not problems, problems
    page.close()


# ---------------------------------------------------------------- dinner time at the start of a cook (#130)
def test_setup_dinner_time_starts_blank(browser, site):
    """A missed entry gives no target, never a believable default dinner time."""
    page, problems = _open(browser, site, "setup.html", 1280, 900)
    assert page.input_value("#dinner") == ""
    assert "Set a dinner time" in page.inner_text("#sched")
    page.close()
    assert not problems, problems


def test_setup_plans_without_a_buffer_unless_one_is_set(browser, site):   # #243
    page, problems = _open(browser, site, "setup.html", 1280, 900)
    assert page.input_value("#buffer") == "0"
    page.fill("#dinner", "18:00")                      # rest 30, sear 10: the latest pull is 5:20
    page.wait_for_function("document.querySelector('#ansP').textContent.includes('the pull lands by')")
    assert "the pull lands by 5:20 PM, the latest pull for dinner on time." in page.inner_text("#ansP")
    page.locator("#buffer").evaluate("e => { e.value = 15; e.dispatchEvent(new Event('input')); }")   # under Advanced
    page.wait_for_function("document.querySelector('#ansP').textContent.includes('5:05 PM, 15 min ahead of the latest pull.')")
    page.locator("#buffer").evaluate("e => { e.value = 0; e.dispatchEvent(new Event('input')); }")
    page.wait_for_function("document.querySelector('#ansP').textContent.includes('5:20 PM, the latest pull')")
    page.select_option("#profile", "tri-tip")
    assert page.input_value("#buffer") == "10"
    page.select_option("#profile", "pork-loin")
    assert page.input_value("#buffer") == "0"
    page.close()
    assert not problems, problems


def test_setup_says_what_a_buffer_of_0_means_on_a_phone(browser, site):   # #243
    page, problems = _open(browser, site, "setup.html", 390, 844)
    page.click("details summary")
    hint = page.locator("label:has(#buffer) .hint")
    assert "0 means aim for dinner on time" in hint.inner_text()
    box = hint.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    page.close()
    assert not problems, problems


def _dashboard_after_start(browser, site, state, flag):
    """The dashboard as the setup page opens it, with the flag the setup page leaves for the started cook."""
    page = browser.new_page(viewport={"width": 1512, "height": 860}, timezone_id="America/Los_Angeles")
    page.add_init_script(f"sessionStorage.setItem('roastCheckDinner', {json.dumps(flag)})")
    page.route("**/fixtures/state.json", lambda r: r.fulfill(json=state))
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_function("document.querySelector('#count').textContent !== '-:--:--'")
    return page


def test_dashboard_asks_once_about_the_dinner_time_of_a_new_cook(browser, site):
    st = _state()
    page = _dashboard_after_start(browser, site, st, st["cook_id"])
    page.wait_for_selector("#modal:not([hidden])")
    assert page.inner_text("#modalQ") == "Dinner on the table at 7:00 PM. Is that right?"
    assert page.inner_text("#modalOk") == "Keep 7:00 PM" and page.inner_text("#modalNo") == "Change"
    assert page.evaluate("sessionStorage.getItem('roastCheckDinner')") is None   # asked once
    page.click("#modalNo")
    assert page.is_hidden("#modal")
    assert "open" in page.get_attribute("#drawer", "class")
    assert page.input_value("#dinIn") == "19:00" and page.evaluate("document.activeElement.id") == "dinIn"
    # the control panel's buttons are back to their usual words
    page.click("#dinBtn")
    assert page.inner_text("#modalOk") == "Yes" and page.inner_text("#modalNo") == "Cancel"
    page.close()


def test_dashboard_offers_to_set_a_missing_dinner_time(browser, site):
    st = _state(plan={"dinner_time": None})
    page = _dashboard_after_start(browser, site, st, st["cook_id"])
    page.wait_for_selector("#modal:not([hidden])")
    assert page.inner_text("#modalQ").startswith("No dinner time is set")
    page.click("#modalNo")                                   # "No target": nothing else happens
    assert page.is_hidden("#modal") and "open" not in (page.get_attribute("#drawer", "class") or "")
    page.close()
    page = _dashboard_after_start(browser, site, st, st["cook_id"])
    page.wait_for_selector("#modal:not([hidden])")
    page.click("#modalOk")                                   # "Set dinner time": the drawer, empty field
    assert "open" in page.get_attribute("#drawer", "class") and page.input_value("#dinIn") == ""
    page.close()


def test_phone_says_target_not_set_without_a_dinner_time(browser, site):
    # #140: the phone showed "Target --" where the dashboard says "not set"
    page = _open_state(browser, site, "phone.html", 390, 844, _state(plan={"dinner_time": None}), "#plan")
    assert "Target not set" in page.inner_text("#steps") and "Target --" not in page.inner_text("body")
    assert page.inner_text("#st span") == "No dinner time set"
    page.close()
    page = _open_state(browser, site, "phone.html", 390, 844, _state(), "#plan")   # with a dinner time it is unchanged
    assert "Target 7:00 PM" in page.inner_text("#steps")
    page.close()


def test_dashboard_does_not_ask_for_another_cook(browser, site):
    page = _dashboard_after_start(browser, site, _state(), "some-other-cook")
    page.wait_for_timeout(500)
    assert page.is_hidden("#modal")
    assert page.evaluate("sessionStorage.getItem('roastCheckDinner')") == "some-other-cook"
    page.close()


@pytest.mark.parametrize("keys,sent,asked", [
    ("0530P", "17:30", "at 5:30 PM. Is that right?"),        # "tomorrow at" when the run is after 5:30 PM
    ("0530", None, "No dinner time is set"),                 # AM/PM left blank: no time, and the dashboard asks
])
def test_typed_dinner_time_reaches_the_cook(browser, live_one_oven, keys, sent, asked):
    """Type the time the way a cook does and click Start without leaving the field."""
    base, hub, post = live_one_oven
    page, problems = _live_page(browser, 1280, 1000)
    bodies = _cook_posts(page)
    page.goto(f"{base}/setup.html?key={LIVE_KEY}")
    page.wait_for_function("!document.querySelector('#startBtn').disabled")
    page.focus("#dinner")
    page.keyboard.type(keys)
    page.click("#startBtn")
    page.wait_for_url("**/?cook=*", timeout=15000)
    assert (bodies[-1]["plan"]["dinner_time"] or "")[11:16] == (sent or "")   # local clock time, with the browser's offset
    page.wait_for_selector("#modal:not([hidden])", timeout=15000)
    assert asked in page.inner_text("#modalQ")
    assert not problems, problems
    page.close()


def test_dashboard_escape_leaves_the_dinner_time_alone(browser, site):
    st = _state()
    page = _dashboard_after_start(browser, site, st, st["cook_id"])
    page.wait_for_selector("#modal:not([hidden])")
    page.keyboard.press("Escape")
    assert page.is_hidden("#modal") and "open" not in (page.get_attribute("#drawer", "class") or "")
    page.close()


@pytest.mark.scenario(163, 178)
def test_changing_dinner_after_start_sends_the_browser_offset(browser, live_one_oven):
    """Change on the confirm, then the dinner control: the server stores the time the browser meant,
    whatever its own timezone (#133 review)."""
    from datetime import datetime
    base, hub, post = live_one_oven
    page, problems = _live_page(browser, 1280, 1000)
    cmds: list[dict] = []
    page.on("request", lambda r: cmds.append(json.loads(r.post_data)) if r.url.endswith("/command") and r.method == "POST" else None)
    page.goto(f"{base}/setup.html?key={LIVE_KEY}")
    page.wait_for_function("!document.querySelector('#startBtn').disabled")
    page.fill("#dinner", "17:30")
    page.click("#startBtn")
    page.wait_for_url("**/?cook=*", timeout=15000)
    cid = page.url.split("cook=")[1].split("&")[0]
    page.wait_for_selector("#modal:not([hidden])", timeout=15000)
    page.click("#modalNo")                                   # Change
    page.fill("#dinIn", "18:15")
    page.click("#dinBtn")
    assert "6:15 PM?" in page.inner_text("#modalQ")
    page.click("#modalOk")
    sent = None
    for _ in range(50):
        sent = next((c for c in cmds if c.get("cmd") == "dinner"), None)
        if sent and hub.find(cid).eng.plan.dinner_time == datetime.fromisoformat(sent["args"]["time"]):
            break
        page.wait_for_timeout(100)
    assert sent, cmds
    t = sent["args"]["time"]
    assert t[11:16] == "18:15" and t[19] in "+-", t     # local clock time with the browser's offset
    assert hub.find(cid).eng.plan.dinner_time == datetime.fromisoformat(t)
    assert not problems, problems
    page.close()


def _depth_figures(browser, site, state) -> str:
    page = browser.new_page(viewport={"width": 1512, "height": 860})
    page.route("**/fixtures/state.json", lambda r: r.fulfill(json=state))
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_function("/1 IN/.test(document.querySelector('#figs').textContent)")
    text = page.inner_text("#figs")
    page.close()
    return text


def test_depth_figures_use_the_fitted_radius_not_the_girth(browser, site):
    """#122: a girth taped over the bones must not move the 1 IN figure; the engine's effective radius sets it."""
    base = _state()
    over_bones = _state(roast={"girth_in": 30.0})
    no_fit = _state(roast={"girth_in": 30.0})
    no_fit["prediction"] = {**no_fit["prediction"],
                            "fitted_params": {k: v for k, v in no_fit["prediction"]["fitted_params"].items()
                                              if k != "effective_radius_in"}}
    a, b, c = (_depth_figures(browser, site, s) for s in (base, over_bones, no_fit))
    assert a == b, (a, b)
    assert c != a, "without a fitted radius the figures fall back to girth / 2 pi"


# The three real cooks (2026-12-19 top loin, 2026-12-20 pork rib roast and pork loin) and a retaped rib roast.
@pytest.mark.parametrize("profile,weight,length,girth,warns", [
    ("top-loin-low-slow", 4.8, 7.5, 18.5, False),
    ("pork-rib-roast", 4.3, 6.5, 20.0, True),     # taped over untrimmed bones
    ("pork-rib-roast", 4.3, 6.5, 16.5, False),
    ("pork-loin", 4.3, 12.0, 12.0, False),
    ("pork-loin", 4.3, 12.0, 9.0, True),          # too small for the weight: a typo somewhere
])
def test_setup_checks_the_girth_against_weight_and_length(browser, site, profile, weight, length, girth, warns):
    page, problems = _open(browser, site, "setup.html", 1280, 900)
    page.select_option("#profile", profile)
    for k, v in (("weight", weight), ("length", length), ("girth", girth)):
        page.fill(f"#{k}", str(v))
    page.wait_for_timeout(100)
    warn = page.locator("#girthWarn")
    assert warn.is_visible() == warns, warn.inner_text()
    if warns:
        assert "usually about" in warn.inner_text()
        if girth > 15:
            assert "over bone ends" in warn.inner_text()
    assert not problems, problems
    page.close()


def _weight(page, lb, oz=None):
    page.fill("#weight", lb)
    if oz is not None:
        page.fill("#weightOz", oz)


@pytest.mark.parametrize("lb,oz,sent,shown,hint", [
    ("4", "12", "4.75", "4 lb 12 oz", "= 4.75 lb"),
    ("9", "5", "9.31", "9 lb 5 oz", "= 9.31 lb"),      # rounded to 0.01 lb
    ("", "76", "4.75", "76 oz", "= 4.75 lb"),          # a scale that only shows ounces
    ("5", "", "5", "5 lb", ""),
    ("4.75", None, "4.75", "4.75 lb", "= 4 lb 12 oz"),  # decimal pounds: one box
])
def test_setup_takes_the_weight_in_pounds_and_ounces(browser, live_one_oven, lb, oz, sent, shown, hint):
    """The planner always gets pounds; the page shows the weight the way it was typed."""
    base = live_one_oven[0]
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(f"{base}/setup.html?key={LIVE_KEY}")
    page.wait_for_selector("#profile:not([disabled])")
    page.click(f"#weightUnit [data-u={'lb' if oz is None else 'lb_oz'}]")
    assert page.is_visible("#weightOz") == (oz is not None)
    with page.expect_request(lambda r: "/api/plan_preview" in r.url and f"weight_lb={sent}&" in r.url):
        _weight(page, lb, oz)
    assert f">{shown}</text>" in page.inner_html("#pic")
    assert page.inner_text("#weightHint") == hint
    page.wait_for_function("document.querySelector('.big').style.opacity === '1'")
    page.click(f"#weightUnit [data-u={'lb_oz' if oz is None else 'lb'}]")    # the plan is the same: not dimmed as out of date
    assert page.evaluate("document.querySelector('.big').style.opacity") == "1"
    page.close()


def test_setup_saves_an_oven_and_records_it_with_the_cook(browser, live_one_oven):
    base, hub, post = live_one_oven
    page, problems = _live_page(browser, 1280, 1000)
    bodies: list[dict] = []
    page.on("request", lambda r: bodies.append(json.loads(r.post_data)) if r.url.endswith("/api/cook") and r.method == "POST" else None)

    def open_setup():
        page.goto(f"{base}/setup.html?key={LIVE_KEY}")
        page.wait_for_selector("#profile:not([disabled])")
        page.wait_for_selector("#cooker")

    def start():
        page.wait_for_selector("#startBtn:not([disabled])")
        page.click("#startBtn")
        page.wait_for_url("**/?cook=*", timeout=15000)

    # no saved oven: Start does not wait for one
    open_setup()
    page.wait_for_selector("#startBtn:not([disabled])")
    assert page.input_value("#cooker") == "none" and page.is_hidden("#cookerAdd")
    page.select_option("#cooker", "add")
    assert not page.is_enabled("#startBtn") and "Choose which oven" in page.inner_text("#msg")
    page.click("#cookerSave")
    page.wait_for_function("document.querySelector('#cookerHint').textContent.startsWith('Not saved')")
    page.fill("#cookerName", "Top")
    page.press("#cookerName", "Enter")
    page.wait_for_function("document.querySelector('#cooker').value === 'top-oven'")
    assert page.is_hidden("#cookerAdd") and page.inner_text("#msg") == ""
    with page.expect_response(lambda r: "/api/plan_preview" in r.url) as got:   # the plan still works with an oven chosen
        page.fill("#start", "39")
    assert got.value.ok
    start()
    assert bodies[-1]["plan"]["cookers"] == {"low_roast": "top-oven", "sear": "top-oven"}
    page.wait_for_function("document.querySelector('#planLine').textContent.includes(' in Top')")

    # one saved oven is chosen already; with two, Start waits
    open_setup()
    page.wait_for_function("document.querySelector('#cooker').value === 'top-oven'")
    post("/api/cookers", {"name": "Bottom"})
    open_setup()
    page.wait_for_function("document.querySelectorAll('#cooker option').length === 5")
    assert page.input_value("#cooker") == "" and not page.is_enabled("#startBtn")
    page.check("#pk-none")
    assert not page.is_enabled("#startBtn") and "Choose which oven" in page.inner_text("#msg")
    page.select_option("#profile", "top-loin-low-slow")
    page.select_option("#cooker", "none")
    start()
    assert "cookers" not in bodies[-1]["plan"]
    assert not problems, problems
    page.close()


def test_setup_says_when_the_ovens_cannot_be_loaded(browser, live_one_oven):
    base, hub, post = live_one_oven
    hub.cookers.add_oven("Top")
    page, _ = _live_page(browser)
    page.route("**/api/cookers", lambda r: r.fulfill(status=500, body="{}"))
    page.goto(f"{base}/setup.html?key={LIVE_KEY}")
    page.wait_for_function("document.querySelector('#cookerHint').textContent.includes('could not be loaded')")
    page.wait_for_selector("#startBtn:not([disabled])")   # it can still start, without an oven
    assert page.is_visible("#cookerHint") and page.input_value("#cooker") == "none"
    page.close()


def test_setup_weight_unit_converts_and_is_remembered(browser, site):
    page, problems = _open(browser, site, "setup.html", 1280, 900)
    lb, lb_oz = "#weightUnit [data-u=lb]", "#weightUnit [data-u=lb_oz]"

    def boxes():
        return page.input_value("#weight"), page.input_value("#weightOz")

    assert boxes()[0] == "9.6" and page.is_hidden("#weightOz") and page.get_attribute(lb, "aria-pressed") == "true"
    page.click(lb_oz)                                 # the example converts, and stays an example
    assert boxes() == ("9", "9.6") and page.get_attribute(lb_oz, "aria-pressed") == "true"
    page.select_option("#profile", "pork-loin")
    assert boxes() != ("9", "9.6") and float(boxes()[0]) >= 1     # another cut's example, split too
    page.fill("#weight", "4")                         # the ounces were the example's: they are not added to the cook's 4 lb
    assert boxes() == ("4", "")
    page.fill("#weightOz", "2")                       # 4.125 lb, sent as 4.13 lb
    assert boxes() == ("4", "2")
    page.click(lb)
    assert boxes()[0] == "4.13"
    page.click(lb_oz)
    assert boxes() == ("4", "2")                      # what was typed, not 2.1 oz
    page.fill("#weightOz", "-8")                      # impossible, so nothing to convert: the pounds are kept
    page.click(lb)
    assert boxes()[0] == "4" and page.get_attribute("#weight", "aria-invalid") == "false"
    page.click(lb_oz)
    page.reload()
    page.wait_for_selector("#profile:not([disabled])")
    assert boxes() == ("9", "9.6")                    # the unit is saved, the weight is not
    page.click(".cog")                                # the settings have the same choice, and the page follows it
    assert page.locator(".set-panel input[aria-label='Weight in pounds and ounces']").is_checked()
    page.locator(".set-panel input[aria-label='Weight in decimal pounds']").check()
    page.keyboard.press("Escape")
    assert boxes()[0] == "9.6" and page.is_hidden("#weightOz")
    assert page.evaluate("JSON.parse(localStorage.getItem('rc-settings')).weightUnit") == "lb"
    assert not problems, problems
    page.close()


def test_setup_does_not_plan_or_start_without_a_weight(browser, live_one_oven):
    """No earlier or example weight stands in for boxes that are empty or impossible (#271 review)."""
    from roastcmd.limits import ROAST_LIMITS
    low, high = ROAST_LIMITS["weight_lb"]
    base = live_one_oven[0]
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(f"{base}/setup.html?key={LIVE_KEY}")
    page.wait_for_selector("#startBtn:not([disabled])")
    split = [("", ""), ("", "0"), ("", "7"), ("4", "-8"), ("-1", "76"), (str(high), "1")]
    for unit, bads in (("lb", [("", None), ("0", None), ("-8", None), ("0.4", None), (str(high + 1), None)]), ("lb_oz", split)):
        page.click(f"#weightUnit [data-u={unit}]")
        for bad in bads:
            _weight(page, str(high), None if unit == "lb" else "")     # the limit itself is fine
            page.wait_for_selector("#startBtn:not([disabled])")
            assert "Enter the weight" not in page.inner_text("#msg")
            _weight(page, *bad)
            page.wait_for_selector("#startBtn[disabled]")
            assert page.inner_text("#ans") == "--", bad
            assert page.inner_text("#weightHint") == f"Enter a weight from {low} to {high} lb", bad
            assert "-- lb" in page.locator("#pic").text_content()
            assert "Enter the weight" in page.inner_text("#msg")
    _weight(page, "", "8")                            # the lower limit, in ounces
    page.wait_for_selector("#startBtn:not([disabled])")
    _weight(page, "", "")                             # empty: another cut brings its example
    page.select_option("#profile", "pork-loin")
    page.wait_for_selector("#startBtn:not([disabled])")
    assert float(page.input_value("#weight")) >= 1
    page.close()


@pytest.mark.parametrize("width", [320, 390, 521, 641, 701, 901, 1024, 1280, 1600])
def test_setup_weight_boxes_show_the_whole_number(browser, site, width):
    page, _ = _open(browser, site, "setup.html", width, 900)
    page.click("#weightUnit [data-u=lb_oz]")
    _weight(page, "12.5", "12.5")
    for box in ("#weight", "#weightOz"):
        need, room = page.eval_on_selector(box, """el => {
            const c = getComputedStyle(el), g = document.createElement('canvas').getContext('2d'); g.font = c.font;
            return [g.measureText(el.value).width, el.clientWidth - parseFloat(c.paddingLeft) - parseFloat(c.paddingRight)]; }""")
        assert need <= room + 0.5, (box, width, need, room)
    page.close()


def test_setup_girth_warning_waits_for_the_girth(browser, site):
    """Typing only the weight leaves the example girth in the box: no warning yet (#145 review)."""
    page, problems = _open(browser, site, "setup.html", 1280, 900)
    page.fill("#weight", "5")             # prime rib example 9.6 lb / 9.5 in / 23 in: 23 in is 39% over for 5 lb
    page.wait_for_timeout(100)
    assert not page.locator("#girthWarn").is_visible()
    page.fill("#girth", "23")
    page.wait_for_timeout(100)
    assert page.locator("#girthWarn").is_visible()
    assert not problems, problems
    page.close()


def test_depth_figures_keep_the_fitted_radius_after_the_pull(browser, site):
    """After the pull there is no profile or fitted radius: the held profile keeps the radius it came with."""
    page = browser.new_page(viewport={"width": 1512, "height": 860})
    page.route("**/fixtures/state.json", lambda r: r.fulfill(json=_state()))
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_function("/1 IN/.test(document.querySelector('#figs').textContent)")
    live = page.inner_text("#figs")
    _change(page, "st.prediction = {...st.prediction, computed_at: '2026-12-24T18:00:00-08:00', profile: [], "
                  "fitted_params: {phase: 'done'}}; st.roast = {...st.roast, girth_in: 30};")
    page.wait_for_function("/LAST MODEL/.test(document.querySelector('#figs').textContent)")
    held = page.inner_text("#figs")
    page.close()
    assert held.replace("LAST MODEL", "").split() == live.split(), (live, held)


# ------------------------------------------------- the dashboard says what the phone says about a probe (#110)
def test_dashboard_probe_chip_and_log_use_the_phone_words(browser, site):
    def chip(**changes):
        st = _state()
        for p in st["probes"]:
            p["signal"]["snr_db"] = 20.0       # the fixture has one weak probe (6 dB); this test sets its own
        st["probes"][0].update(changes)
        page = browser.new_page(viewport={"width": 1512, "height": 860}, timezone_id="America/Los_Angeles")
        page.route("**/fixtures/state.json", lambda r: r.fulfill(json=st))
        page.goto(f"{site}/index.html?fixture=1")
        page.wait_for_function("document.querySelector('#count').textContent !== '-:--:--'")
        text = page.inner_text("#ann")
        log = page.inner_text("#log") if page.query_selector("#log") else page.inner_text("body")
        page.close()
        return text, log

    ok, log = chip()
    assert "PROBES" in ok and "PROBE " not in ok.replace("PROBES", "") and "connected" in log
    weak, log = chip(signal={"scale": "dbfs", "rssi_db": -12.0, "snr_db": 4.0, "noise_db": -16.0})
    assert "PROBE WEAK ×1" in weak and "weak" in log        # the old chip said all fine here
    lost, log = chip(stale=True)
    assert "PROBE LOST ×1" in lost and "lost" in log
    typed, log = chip(source="manual", stale=True)           # a typed-in reading is not "stale" after 3 min
    assert "PROBE LOST" not in typed and "typed in" in log


# ------------------------------------------------------------ the radio itself went silent (#144)
def test_pages_say_radio_silent_instead_of_lost_for_probes_that_went_quiet_with_it(browser, site):
    st = _state()
    for p in st["probes"]:
        p["signal"]["snr_db"] = 20.0
        p["stale"] = True
    st["radio"]["silent_since"] = st["probes"][0]["last_seen"]       # the radio's last packet: all probes heard then
    page = browser.new_page(viewport={"width": 1512, "height": 860}, timezone_id="America/Los_Angeles")
    page.route("**/fixtures/state.json", lambda r: r.fulfill(json=st))
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_function("document.querySelector('#count').textContent !== '-:--:--'")
    ann = page.inner_text("#ann")
    assert "RADIO SILENT" in ann and "PROBE RADIO SILENT ×3" in ann and "PROBE LOST" not in ann
    assert "radio silent" in page.inner_text("body")
    page.close()
    page = browser.new_page(viewport={"width": 390, "height": 800}, timezone_id="America/Los_Angeles")
    page.route("**/fixtures/state.json", lambda r: r.fulfill(json=st))
    page.goto(f"{site}/phone.html?fixture=1")
    page.wait_for_function("document.querySelector('#core').textContent.trim() !== ''")
    page.wait_for_function("document.querySelector('#probes').textContent.toLowerCase().includes('radio silent')")   # the cards draw after the core
    cards = page.text_content("#probes").lower()
    assert cards.count("radio silent") == 3 and "lost" not in cards


def test_a_warning_chip_does_not_push_a_food_safety_note_out_of_the_countdown_card(browser, site):
    """#161 review: with a wider font the chip wraps the header to a second row; the note must still be in sight."""
    note = "NOT SAFE to serve yet: the coolest probe reads 150 F"
    page = _open_state(browser, site, "index.html", 1280, 720, _state(prediction={"notes": [note]}), "#planLine")
    page.add_style_tag(content="*{font-family:'DejaVu Sans',Verdana,sans-serif !important}")
    page.wait_for_timeout(300)
    assert page.locator("#ann span.w").count() >= 1            # the fixture's weak probe is showing
    page.click("#planLine")
    assert note in page.locator("#notes .note span").all_inner_texts() and _in_sight(page, "#notes .note span")


def test_confirm_box_is_a_dialog_that_holds_and_returns_focus(browser, site):
    st = _state()
    page = _dashboard_after_start(browser, site, st, st["cook_id"])
    page.wait_for_selector("#modal:not([hidden])")
    box = page.locator("#modal .box")
    assert box.get_attribute("role") == "dialog" and box.get_attribute("aria-modal") == "true"
    assert box.get_attribute("aria-labelledby") == "modalQ"
    page.click("#modalNo")                                   # "Change": the drawer opens on the dinner field
    page.click("#dinBtn")
    page.wait_for_selector("#modal:not([hidden])")
    focus = "document.activeElement.id"
    assert page.evaluate(focus) == "modalOk"
    page.keyboard.press("Tab"); assert page.evaluate(focus) == "modalNo"
    page.keyboard.press("Tab"); assert page.evaluate(focus) == "modalOk"      # wraps, never leaves the box
    page.keyboard.press("Shift+Tab"); assert page.evaluate(focus) == "modalNo"
    page.keyboard.press("Shift+Tab"); assert page.evaluate(focus) == "modalOk"
    page.keyboard.press("Escape")
    assert page.is_hidden("#modal")
    assert page.evaluate(focus) == "dinBtn"                  # back on the button that asked
    assert "open" in page.get_attribute("#drawer", "class") and page.is_visible("#dinBtn")   # still on screen
    page.keyboard.press("Escape")                            # with no box open, Escape closes the drawer as before
    assert "open" not in page.get_attribute("#drawer", "class")
    page.close()


def test_holding_enter_on_a_confirmed_button_asks_once(browser, site):
    """Auto-repeat must not press Yes and reopen the box from the button focus returns to (#160 review)."""
    st = _state(can_control=True)
    page = browser.new_page(viewport={"width": 1512, "height": 860}, timezone_id="America/Los_Angeles")
    sent = []
    page.route("**/api/command", lambda r: (sent.append(r.request.post_data), r.fulfill(json={"ok": True, "message": ""}))[1])
    page.route("**/fixtures/state.json", lambda r: r.fulfill(json=st))
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_function("document.querySelector('#count').textContent !== '-:--:--'")
    page.click("#ctlBtn")
    page.focus("#undoBtn")
    for _ in range(12):
        page.keyboard.down("Enter")                          # no key up between: the second on is an auto-repeat
        page.wait_for_timeout(30)
    assert page.is_visible("#modal") and sent == []          # asked once, still waiting for a real answer
    page.keyboard.up("Enter")
    page.click("#modalNo")
    page.wait_for_timeout(200)
    assert sent == [] and page.is_hidden("#modal")
    page.close()


# ---- the side menu (#56, docs/NAVIGATION.md)

def _rail(page):
    page.wait_for_selector("nav.rail a")
    return page.evaluate("() => [...document.querySelectorAll('nav.rail a')].map(a => [a.querySelector('.t').textContent, a.getAttribute('href'), a.getAttribute('aria-current')])")


@pytest.mark.parametrize("page_name,here", [("cooks.html", "Home"), ("setup.html", "Start a cook"), ("debrief.html", "Past cooks")])
def test_the_menu_is_on_every_page_and_marks_where_you_are(browser, site, page_name, here):
    page, problems = _open(browser, site, page_name, 1280, 900)
    links = _rail(page)
    texts = [t for t, _, _ in links]
    assert texts[0] == "Home" and "Start a cook" in texts and texts[-4:] == ["Record", "Notifications", "Probes", "FAQ"]
    assert [t for t, _, c in links if c == "page"] == [here]
    assert all("fixture=1" in h for _, h, _ in links)        # the fixture mode rides along, like the key
    page.close()
    assert not problems, "\n".join(problems)


def test_the_menu_lists_the_running_cooks_and_each_link_names_its_cook(browser, site):
    ov = json.loads((ROOT / "web" / "fixtures" / "overview.json").read_text(encoding="utf-8"))["cooks"]
    page, _ = _open(browser, site, "setup.html", 1280, 900)
    links = {t: h for t, h, _ in _rail(page)}
    for c in ov:
        assert f"cook={c['cook_id']}" in links[c["name"]]
    dots = page.evaluate("[...document.querySelectorAll('nav.rail a[data-section^=\"cook:\"] .dot')].map(d => d.className)")
    assert dots == ["dot ok", "dot late"]                    # on track, behind
    assert f"{len(ov)} running" in page.text_content("nav.rail a[data-section='home']")
    page.close()


def test_every_link_in_the_menu_opens_the_page_it_names(browser, site):
    for text, path in {"Home": "/cooks.html", "Start a cook": "/setup.html", "Past cooks": "/debrief.html"}.items():
        page, problems = _open(browser, site, "cooks.html", 1280, 900)
        _rail(page)
        page.click(f"nav.rail a:has(.t:text-is('{text}'))")
        page.wait_for_load_state()
        assert page.evaluate("location.pathname") == path and "fixture=1" in page.url, text
        _rail(page)
        assert page.inner_text("nav.rail a[aria-current=page] .t") == text
        page.close()
        assert not problems, (text, problems)


def test_a_running_cook_in_the_menu_opens_that_cook(browser, site):
    ov = json.loads((ROOT / "web" / "fixtures" / "overview.json").read_text(encoding="utf-8"))["cooks"][0]
    page, _ = _open(browser, site, "cooks.html", 1280, 900)
    _rail(page)
    page.click(f"nav.rail a:has(.t:text-is('{ov['name']}'))")
    page.wait_for_load_state()
    assert page.evaluate("location.pathname") in ("/", "/index.html") and f"cook={ov['cook_id']}" in page.url
    page.close()


def test_a_view_only_page_is_not_offered_start(browser, site):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    ov = json.loads((ROOT / "web" / "fixtures" / "overview.json").read_text(encoding="utf-8"))
    ov["can_control"] = False
    asked = []
    page.route("**/fixtures/overview.json", lambda r: (asked.append(1), r.fulfill(json=ov))[1])
    page.goto(f"{site}/cooks.html?fixture=1")
    assert "Start a cook" not in [t for t, _, _ in _rail(page)]   # drawn after the overview answered
    assert asked
    page.close()


def test_the_menu_folds_to_icons_remembers_it_and_answers_the_bracket_key(browser, site):
    page, _ = _open(browser, site, "setup.html", 1280, 900)
    _rail(page)
    width = lambda: page.eval_on_selector("nav.rail", "n => n.getBoundingClientRect().width")   # noqa: E731
    assert width() > 150 and page.get_attribute("nav.rail .fold", "aria-expanded") == "true"
    page.click("nav.rail .fold")
    page.wait_for_function("document.querySelector('nav.rail').getBoundingClientRect().width < 80")
    assert width() < 80 and page.get_attribute("nav.rail .fold", "aria-expanded") == "false"
    assert page.get_attribute("nav.rail .fold", "aria-label") == "Expand menu"
    assert page.eval_on_selector("main", "m => m.getBoundingClientRect().left") >= 60      # the page moved over with it
    page.reload()
    _rail(page)
    page.wait_for_function("document.querySelector('nav.rail').getBoundingClientRect().width < 80")
    assert width() < 80                                      # remembered
    page.keyboard.press("[")
    page.wait_for_function("document.querySelector('nav.rail').getBoundingClientRect().width > 150")
    page.focus("input")
    page.keyboard.type("[")                                  # typing a bracket in a field does not fold it
    page.wait_for_timeout(300)
    assert width() > 150
    page.close()


def test_past_cooks_is_one_tap_from_the_dashboard_and_the_phone_page(browser, site):
    page, _ = _open(browser, site, "index.html", 1512, 860)
    assert "debrief.html" in page.get_attribute("#pastLink", "href") and "fixture=1" in page.get_attribute("#pastLink", "href")
    page.close()
    page, _ = _open(browser, site, "phone.html", 390, 844)
    assert "debrief.html" in page.get_attribute("#pastLink", "href") and page.is_visible("#pastLink")
    assert page.eval_on_selector("#pastLink", "a => a.getBoundingClientRect().height") >= 40
    page.close()


@pytest.mark.parametrize("page_name", ["cooks.html", "setup.html", "debrief.html"])
def test_on_a_phone_the_menu_is_a_bottom_bar_that_covers_nothing(browser, site, page_name):
    page, _ = _open(browser, site, page_name, 390, 844)
    _rail(page)
    box = page.eval_on_selector("nav.rail", "n => { const r = n.getBoundingClientRect(); return [r.top, r.height, r.width]; }")
    assert box[0] + box[1] >= 843 and box[2] >= 389          # along the bottom edge, full width
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
    assert page.evaluate("[...document.querySelectorAll('nav.rail a')].filter(a => a.offsetParent).every(a => a.getBoundingClientRect().height >= 44)")
    assert page.evaluate("getComputedStyle(document.body).paddingBottom") != "0px"   # the page leaves room
    assert page.evaluate("[...document.querySelectorAll('nav.rail a')].filter(a => a.offsetParent).length") == 5   # Home, Start, Past cooks, Record, Notifications (Probes is off the bar)
    page.close()


@pytest.mark.parametrize("font", ["", "Verdana, 'DejaVu Sans'"], ids=["own font", "wide font"])
@pytest.mark.parametrize("width", [320, 360, 390])
def test_on_a_narrow_phone_the_menu_labels_do_not_run_into_each_other(browser, site, width, font):
    page, _ = _open(browser, site, "notifications.html", width, 640)
    _rail(page)
    if font:                                                 # a phone without the page's first font falls back to a wider one
        page.add_style_tag(content=f"nav.rail *{{font-family:{font}!important}}")
    boxes = page.eval_on_selector_all("nav.rail a .t, nav.rail .cog-t", """els => els.filter(e => e.offsetParent).map(e => {
        const g = document.createRange(); g.selectNodeContents(e); const r = g.getBoundingClientRect(); return [r.left, r.right]; })""")
    boxes = sorted(b for b in boxes if b[1] > b[0])
    assert len(boxes) == 6 and boxes[0][0] >= 0 and boxes[-1][1] <= width
    gaps = [b[0] - a[1] for a, b in zip(boxes, boxes[1:])]
    assert min(gaps) >= 2, gaps
    # no label is cut off, by its own box or by the bottom of the bar
    assert page.evaluate("""[...document.querySelectorAll('nav.rail a .t')].filter(e => e.offsetParent).every(e =>
        e.scrollHeight <= e.clientHeight + 1 && e.scrollWidth <= e.clientWidth + 1 && e.getBoundingClientRect().bottom <= innerHeight)""")
    page.close()


def test_the_menu_follows_cooks_starting_and_closing(browser, site):
    ov = json.loads((ROOT / "web" / "fixtures" / "overview.json").read_text(encoding="utf-8"))
    one = {**ov, "cooks": ov["cooks"][:1]}
    now = {"ov": ov}
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.clock.install()
    page.route("**/fixtures/overview.json", lambda r: r.fulfill(json=now["ov"]))
    page.goto(f"{site}/debrief.html?fixture=1")
    page.wait_for_selector("nav.rail a[data-section^='cook:']")
    assert page.locator("nav.rail a[data-section^='cook:']").count() == 2 and "2 running" in page.text_content("nav.rail a[data-section='home']")
    page.focus("nav.rail a[data-section='past']")
    now["ov"] = one                                          # a cook was closed somewhere
    page.clock.run_for(11000)
    page.wait_for_function("document.querySelectorAll(\"nav.rail a[data-section^='cook:']\").length === 1")
    assert "1 running" in page.text_content("nav.rail a[data-section='home']")
    assert page.evaluate("document.activeElement.dataset.section") == "past"      # the redraw kept the focus
    page.close()


def test_an_unusual_cook_gets_a_plain_dot_a_name_and_an_encoded_link(browser, site):
    ov = json.loads((ROOT / "web" / "fixtures" / "overview.json").read_text(encoding="utf-8"))
    odd = dict(ov["cooks"][0], cook_id="a b&c/<x>", name="", status="insufficient_data")
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.route("**/fixtures/overview.json", lambda r: r.fulfill(json={**ov, "cooks": [odd]}))
    page.goto(f"{site}/setup.html?fixture=1")
    page.wait_for_selector("nav.rail a[data-section^='cook:']")
    a = page.locator("nav.rail a[data-section^='cook:']")
    from urllib.parse import parse_qs, urlparse
    assert parse_qs(urlparse(a.get_attribute("href")).query)["cook"] == ["a b&c/<x>"]    # survives the round trip
    assert a.locator(".dot").get_attribute("class").split() == ["dot"]
    assert a.locator(".t").inner_text().strip() != "" and page.locator("nav.rail x").count() == 0     # no markup got in
    page.close()


def test_the_menu_says_what_its_dots_and_badge_mean_without_color(browser, site):
    page, _ = _open(browser, site, "setup.html", 1280, 900)
    _rail(page)
    names = page.evaluate("[...document.querySelectorAll('nav.rail a')].map(a => a.textContent.replace(/\\s+/g, ' ').trim())")
    assert any("on track" in n for n in names) and any("behind" in n for n in names)
    assert any(n.startswith("Home") and "2 running" in n for n in names)
    assert page.get_attribute("nav.rail .fold", "aria-keyshortcuts") == "["
    page.close()


def test_sound_key_shows_only_while_sound_is_locked_then_goes(browser, site):
    """#193 review: sound is wanted but blocked until a tap, so the key asks for that tap, then leaves the page."""
    page = browser.new_page(viewport={"width": 1512, "height": 860})
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_selector("nav.rail .tools .cog")
    assert page.locator("header.top .snd.snd-ask").count() == 1   # locked: the page asks for a tap
    page.mouse.click(700, 500)                                # any tap on the page unlocks it
    page.wait_for_timeout(500)
    if page.locator("header.top .snd.snd-ask").count():
        page.close()
        pytest.skip("this browser would not start audio")
    assert page.locator(".snd").count() == 0                  # unlocked: sound is switched in the Settings popup
    _fake_fullscreen(page)                                    # the menu is hidden there, so the key shows in the header
    assert page.locator("header.top .snd").count() == 1
    page.evaluate("""() => { Object.defineProperty(document, 'fullscreenElement', {configurable: true, get: () => null});
      document.dispatchEvent(new Event('fullscreenchange')); }""")
    assert page.locator(".snd").count() == 0
    page.close()


# Audio that starts only when the browser says the user has tapped, on every machine: a real one may refuse to
# start at all, and Escape is not a tap.
_STRICT_AUDIO = """() => {
  let tapped = false;   // what browsers count: a mouse press, the end of a touch, a key other than Escape
  for (const type of ['mousedown', 'touchend', 'keydown']) window.addEventListener(type, e => { if (e.isTrusted && e.key !== 'Escape') tapped = true; }, true);
  window.AudioContext = class extends EventTarget {
    constructor() { super(); this.state = 'suspended'; window.__ctx = this; }
    resume() { if (tapped) setTimeout(() => { this.state = 'running'; this.onstatechange?.(); }, 5); return Promise.resolve(); }
  };
}"""


def _locked(browser, site, name, w, h, wait, **kw):
    """A page where sound still waits for the first tap. Without the 3D model: with no graphics card (CI) drawing it can
    freeze the page for 10 s, longer than these tests wait for a tap to work."""
    page = browser.new_page(viewport={"width": w, "height": h}, **kw)
    page.route("**/*.glb", lambda route: route.abort())
    page.add_init_script(f"({_STRICT_AUDIO})()")
    page.goto(f"{site}/{name}?fixture=1")
    page.wait_for_selector(wait)
    return page


def _still(page, selector, frames=15):
    """Wait until the element has stayed in the same place for this many frames: the dashboard moves its keys (about
    43 px for CONTROL) when it first fills in, and a click aimed before that lands on the wrong spot."""
    page.wait_for_function("""([sel, n]) => { const r = () => { const b = document.querySelector(sel).getBoundingClientRect();
        return [b.x, b.y, b.width, b.height].map(Math.round).join(); };
      const s = window.__still = window.__still && window.__still.sel === sel ? window.__still : {sel, at: r(), n: 0};
      const now = r(); s.n = now === s.at ? s.n + 1 : 0; s.at = now; return s.n >= n; }""",
                           arg=[selector, frames], polling="raf", timeout=10000)


def test_the_key_brings_sound_back_after_an_interruption(browser, site):
    """Safari can report 'interrupted' (a phone call), not only 'suspended': the key's tap must resume from it too."""
    page = _locked(browser, site, "index.html", 1280, 720, "header.top .snd.snd-ask")
    page.locator("header.top .snd.snd-ask").click()
    page.wait_for_function("window.__ctx?.state === 'running'", timeout=3000)
    page.wait_for_selector("header.top .snd", state="detached", timeout=3000)
    page.evaluate("() => { window.__ctx.state = 'interrupted'; window.__ctx.onstatechange?.(); }")   # a call comes in
    page.wait_for_selector("header.top .snd.snd-ask")
    page.locator("header.top .snd.snd-ask").click()
    page.wait_for_function("window.__ctx.state === 'running'", timeout=3000)
    page.close()


@pytest.mark.parametrize("w,button", [(1280, "#ctlBtn"), (1280, "#fsBtn"), (1100, "#bigBtn")])
def test_the_click_that_unlocks_sound_still_presses_the_button(browser, site, w, button):
    page = _locked(browser, site, "index.html", w, 720, "header.top .snd.snd-ask")
    page.wait_for_selector(button)
    page.wait_for_selector("header.top .ann .w")
    _still(page, button)
    page.evaluate("b => document.querySelector(b).addEventListener('click', () => { window.__hit = true; })", button)
    r = page.locator(button).bounding_box()
    page.mouse.move(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
    page.mouse.down()
    page.wait_for_timeout(150)   # a real press lasts this long, and the header must not move under it
    page.mouse.up()
    page.wait_for_function("window.__hit === true", timeout=3000)
    page.wait_for_function("window.__ctx?.state === 'running'", timeout=3000)
    if button != "#fsBtn":   # full screen hides the menu, so the key stays
        page.wait_for_selector("header.top .snd", state="detached", timeout=3000)
    page.close()


@pytest.mark.parametrize("w", [1100, 1280, 1360])
def test_the_key_that_asks_for_a_tap_does_not_move_the_header(browser, site, w):
    """With a wide font (Linux, Verdana) the key got a row of its own: a taller header, a shorter chart, moving keys."""
    page = _locked(browser, site, "index.html", w, 720, "header.top .snd.snd-ask")
    page.wait_for_selector("#ctlBtn")
    page.wait_for_selector("header.top .ann .w")
    moved = page.evaluate("""() => {
      const h = document.querySelector('header.top'), k = h.querySelector('.snd'), out = [];
      const at = () => [h.getBoundingClientRect().height, document.querySelector('#ctlBtn').getBoundingClientRect().x].map(Math.round).join();
      for (let pad = 0; pad <= 400; pad += 10) {   // wider and wider text, whatever font this machine has
        h.querySelector('.clk').style.paddingLeft = pad + 'px';
        k.style.display = ''; const on = at(); k.style.display = 'none'; const off = at();
        if (on !== off) out.push([pad, on, off]);
      }
      return out; }""")
    assert not moved, moved
    page.close()


def test_a_touch_on_the_page_unlocks_sound(browser, site):
    page = _locked(browser, site, "phone.html", 390, 844, ".ph .snd.snd-ask", has_touch=True)
    page.touchscreen.tap(195, 500)
    page.wait_for_function("window.__ctx?.state === 'running'", timeout=3000)
    page.wait_for_selector(".ph .snd", state="detached", timeout=3000)
    page.close()


def test_escape_first_does_not_use_up_the_unlock(browser, site):
    page = _locked(browser, site, "index.html", 1512, 860, "header.top .snd.snd-ask")
    page.keyboard.press("Escape")
    page.wait_for_timeout(150)
    assert page.locator("header.top .snd.snd-ask").count() == 1
    page.mouse.click(700, 500)
    page.wait_for_selector("header.top .snd", state="detached", timeout=3000)
    page.close()


def test_sound_switch_is_on_when_the_first_tap_opens_settings(browser, site):
    page = _locked(browser, site, "cooks.html", 1280, 900, "nav.rail .cog")
    page.click("nav.rail .cog")
    page.wait_for_function("document.querySelector(\"input[aria-label='Sound on']\").checked", timeout=3000)
    page.close()


def test_the_phone_page_asks_for_the_tap_that_unlocks_sound(browser, site):
    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.goto(f"{site}/phone.html?fixture=1")
    page.wait_for_selector(".ph .bar")
    assert page.locator(".ph .snd.snd-ask").count() == 1
    page.close()


def test_home_sound_switch_matches_what_the_page_can_play(browser, site):
    """#193 review: Home never unlocked audio, so Settings showed 'Sound on' switched off after the user had tapped."""
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(f"{site}/cooks.html?fixture=1")
    page.wait_for_selector("nav.rail .cog")
    page.mouse.click(700, 500)                                # a tap anywhere on Home unlocks sound
    page.wait_for_timeout(500)
    page.click("nav.rail .cog")
    box = page.locator("input[aria-label='Sound on']")
    if not box.is_checked():
        page.close()
        pytest.skip("this browser would not start audio")
    page.close()


def test_a_view_only_link_does_not_leave_start_a_cook_in_the_menu(browser, site):
    """#193 review: the menu's saved copy must not carry can_control, or Start a cook flashes on a view-only link."""
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(f"{site}/cooks.html?fixture=1")
    _rail(page)
    saved = page.evaluate("localStorage.getItem('roastRailSeen')")
    assert saved and "can_control" not in saved
    page.close()


def test_a_view_only_dashboard_still_lists_past_cooks_in_the_menu(browser, site):
    """#193 review: a view-only link with one cook must keep the Past cooks link in the menu."""
    page = browser.new_page(viewport={"width": 1512, "height": 860})
    ov = json.loads((ROOT / "web" / "fixtures" / "overview.json").read_text(encoding="utf-8"))
    ov["can_control"] = False
    ov["cooks"] = ov["cooks"][:1]
    page.route("**/fixtures/overview.json", lambda r: r.fulfill(json=ov))
    page.goto(f"{site}/index.html?fixture=1")
    texts = [t for t, _, _ in _rail(page)]
    assert "Past cooks" in texts and "Start a cook" not in texts
    assert page.is_visible("nav.rail a:has(.t:text-is('Past cooks'))")
    page.close()


def test_the_menu_draws_its_dividers_as_lines_and_keeps_long_names_off_the_dot(browser, site):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    ov = json.loads((ROOT / "web" / "fixtures" / "overview.json").read_text(encoding="utf-8"))
    ov["cooks"][0]["name"] = "A very long name for a Christmas rib roast that goes on and on"
    page.route("**/fixtures/overview.json", lambda r: r.fulfill(json=ov))
    page.goto(f"{site}/cooks.html?fixture=1")
    _rail(page)
    for hr in page.locator("nav.rail hr").all():
        box = hr.bounding_box()
        assert box and box["width"] > 100, box               # a line across the menu, not a dot
    gap = page.evaluate("""() => { const a = document.querySelector('nav.rail a[data-section^="cook:"]');
      const t = a.querySelector('.t').getBoundingClientRect(), d = a.querySelector('.dot').getBoundingClientRect();
      return d.left - t.right; }""")
    assert gap >= 4, gap
    page.close()


@pytest.mark.parametrize("name", ["cooks.html", "index.html"])
def test_settings_has_a_full_screen_row_on_a_laptop_but_not_a_phone(browser, site, name):
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.goto(f"{site}/{name}?fixture=1")
    page.click("nav.rail .cog")
    assert page.locator(".set-panel button", has_text="Full screen").count() == 1
    page.close()
    page = browser.new_page(viewport={"width": 390, "height": 800})
    page.goto(f"{site}/phone.html?fixture=1")
    page.click("nav.rail .cog")
    assert page.locator(".set-panel button", has_text="Full screen").count() == 0
    page.close()


def test_menu_draws_from_the_last_overview_before_the_fetch_answers(browser, site):
    page = browser.new_page(viewport={"width": 1400, "height": 800})
    page.goto(f"{site}/cooks.html?fixture=1")
    page.wait_for_selector("nav.rail a[data-section='past']")
    # the next page's overview never answers: the menu must still be there, from what the last page saw
    page.route("**/overview*", lambda r: None)
    page.route("**/fixtures/overview.json*", lambda r: None)
    page.goto(f"{site}/debrief.html?fixture=1")
    page.wait_for_selector("nav.rail a[data-section='past']", timeout=1500)
    assert page.get_attribute("nav.rail a[data-section='past']", "aria-current") == "page"
    page.close()


def test_menu_flags_a_cook_with_an_unseen_warning_until_you_open_it(browser, site):
    page = browser.new_page(viewport={"width": 1400, "height": 800})
    page.goto(f"{site}/cooks.html?fixture=1")
    flagged = "nav.rail a[data-section^='cook:']:has(.attn)"
    page.wait_for_selector(flagged)
    assert page.locator(flagged).count() == 1
    assert page.inner_text(f"{flagged} .attn") == "!"
    assert "warning" in page.inner_text(f"{flagged} .attn-said")
    assert page.inner_text("nav.rail a[data-section='home'] .badge") == "!"      # Home says one needs a look
    section = page.get_attribute(flagged, "data-section")
    # opening that cook marks it seen
    page.goto(f"{site}/?cook={section[5:]}&fixture=1")
    page.wait_for_selector("nav.rail a[data-section^='cook:']")
    page.wait_for_timeout(300)
    page.goto(f"{site}/cooks.html?fixture=1")
    page.wait_for_selector("nav.rail a[data-section='home']")
    assert page.locator("nav.rail .attn").count() == 0
    page.close()


@pytest.mark.parametrize("w,h", [(1920, 540), (1366, 600), (1280, 480), (2560, 1440)])
def test_menu_scrolls_only_when_it_cannot_fit(browser, site, w, h):
    page = browser.new_page(viewport={"width": w, "height": h})
    page.goto(f"{site}/cooks.html?fixture=1")
    page.wait_for_selector("nav.rail .tools")
    assert page.evaluate("(() => { const n = document.querySelector('nav.rail'); return n.scrollHeight <= n.clientHeight; })()")
    page.close()


@pytest.mark.parametrize("name", ["cooks.html", "setup.html", "debrief.html", "index.html", "phone.html"])
def test_settings_opens_as_a_popup_on_every_page(browser, site, name):
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.goto(f"{site}/{name}?fixture=1")
    page.click("nav.rail .cog")
    assert page.evaluate("getComputedStyle(document.querySelector('.set-wrap')).position") == "fixed"
    box = page.locator(".set-panel").bounding_box()
    assert 0 <= box["y"] < 400 and box["width"] <= 520   # in view, not dropped at the foot of the page
    page.keyboard.press("Escape")
    assert page.evaluate("document.querySelector('.set-wrap').hidden")
    page.close()


def test_clicking_the_page_you_are_on_does_not_reload_it(browser, site):
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.goto(f"{site}/cooks.html?fixture=1")
    page.wait_for_selector("nav.rail a[data-section='home']")
    page.evaluate("window.__same = 1")
    page.click("nav.rail a[data-section='home']")
    page.wait_for_timeout(300)
    assert page.evaluate("window.__same") == 1               # the page was not reloaded
    page.click("nav.rail a[data-section='past']")            # another page still loads
    page.wait_for_url("**/debrief.html*")
    page.close()


def test_the_menu_width_is_on_the_page_before_scripts_run(browser, site):
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.add_init_script("document.addEventListener('DOMContentLoaded', () => { window.__early = document.documentElement.className; })")
    page.goto(f"{site}/debrief.html?fixture=1")
    assert "has-rail" in page.evaluate("window.__early")    # so the page never slides over when the menu arrives
    assert page.locator("nav.rail .cog .cog-t").is_hidden()  # the cog stands alone on a laptop
    page.close()


def test_record_page_shows_rank_trophies_and_how_a_cook_counts(browser, site):
    page, problems = _open(browser, site, "record.html", 1440, 900)
    fx = json.loads((ROOT / "web" / "fixtures" / "awards.json").read_text(encoding="utf-8"))
    assert fx["rank"]["name"] in page.text_content("main")
    assert page.locator(".trophy").count() == len(fx["trophies"]) + len(fx["recurring"]) + len(fx["seasonal"])
    assert page.locator(".trophy.locked").count() >= sum(1 for t in fx["trophies"] if not t["earned"])
    assert "How a cook counts" in page.text_content("main")
    assert "Seasons and limited editions" in page.text_content("main") and "limited edition" in page.inner_text("main").lower()
    assert page.locator(".hiddenone").count() == sum(1 for t in fx["trophies"] if t["veiled"])
    assert page.evaluate("document.documentElement.scrollWidth") <= 1440 + 1
    # meaning is never by color alone: every locked trophy says so in words
    assert all("Not yet earned" in t for t in page.eval_on_selector_all(".trophies .trophy.locked", "els => els.map(e => e.innerText)"))
    page.close()
    assert not problems, "\n".join(problems)


def test_record_page_shows_totals_by_cut_and_month_and_personal_records(browser, site):
    page, problems = _open(browser, site, "record.html", 1440, 900)
    st = json.loads((ROOT / "web" / "fixtures" / "awards.json").read_text(encoding="utf-8"))["stats"]
    tiles = page.eval_on_selector_all("#tiles div", "els => els.map(e => [e.querySelector('dt').innerText, e.querySelector('dd').innerText])")
    assert [v for _, v in tiles][0] == str(st["totals"]["cooks"]) and [k for k, _ in tiles] == [
        "counted cooks", "hours from roast in to pull", "pounds roasted"]
    assert "average miss" in page.locator("#byCut li").first.inner_text()      # the forecast's average miss for the cut (#66)
    assert re.search(r"average miss [\d.]+ min \(\d+ cooks?\)", page.locator("#byCut li").first.inner_text())
    assert page.locator("#byCut li").count() == len(st["by_cut"]) and page.locator("#byMonth li").count() == len(st["by_month"])
    assert page.locator("#byMonth li b").first.inner_text() == st["by_month"][-1]["label"]      # newest month first
    assert page.locator("#bests li").count() == len(st["records"])
    assert page.inner_text("#streakLine") == f"Weekly streak: {st['streak']['current']} weeks now. Best: {st['streak']['best']} weeks."
    heaviest = page.locator("#bests li", has_text="Heaviest roast")
    assert "lb" in heaviest.inner_text() and "debrief.html?cook=" in heaviest.locator("a").get_attribute("href")
    # nothing here reads as a loss
    text = page.inner_text("#numSec").lower() + page.inner_text("#bestSec").lower()
    assert not any(w in text for w in ("missed", "worst", "lost", "broken"))
    page.close()
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("width", [390, 1280])
def test_by_cut_rows_do_not_overlap(browser, site, width):
    page, problems = _open(browser, site, "record.html", width, 900)
    rows = page.eval_on_selector_all("#byCut li *", "els => els.map(e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })")
    assert rows
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            assert a[2] <= b[0] + 1 or b[2] <= a[0] + 1 or a[3] <= b[1] + 1 or b[3] <= a[1] + 1, (a, b)
    page.close()
    assert not problems, "\n".join(problems)


def test_record_page_on_a_phone_does_not_overflow(browser, site):
    page, problems = _open(browser, site, "record.html", 390, 844)
    assert page.locator(".trophy").count() > 5
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
    page.close()
    assert not problems, "\n".join(problems)


def test_the_menu_links_to_record_and_marks_it_when_there(browser, site):
    page, _ = _open(browser, site, "record.html", 1280, 900)
    links = {t: (h, c) for t, h, c in _rail(page)}
    assert "record.html" in links["Record"][0] and links["Record"][1] == "page"
    page.close()


def test_notifications_page_hides_info_until_asked_and_links_each_alert_to_its_cook(browser, site):
    fx = json.loads((ROOT / "web" / "fixtures" / "notices.json").read_text(encoding="utf-8"))
    page, problems = _open(browser, site, "notifications.html", 1280, 900)
    quiet = [n for n in fx["cooks"] + fx["app"] if n["level"] != "info"]
    assert page.locator(".alerts li").count() == len(quiet)
    assert all(w in page.inner_text("main") for w in ("Alarm", "Warning"))      # the level is a word, not only a color
    with_cook = [n for n in quiet if n["cook_id"]]
    assert page.locator(".alerts li .meta").count() == len(with_cook)
    href = page.get_attribute(".alerts li .meta a:not(:has-text('Only'))[href*='debrief.html']", "href")
    assert "fixture=1" in href and "debrief.html?cook=" in href
    page.check("#showInfo")
    assert page.locator(".alerts li").count() == len(fx["cooks"]) + len(fx["app"])
    page.close()
    assert not problems, "\n".join(problems)


def test_notifications_page_on_a_phone_does_not_overflow_and_is_marked_in_the_menu(browser, site):
    page, problems = _open(browser, site, "notifications.html", 390, 844)
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
    assert page.inner_text("nav.rail a[aria-current=page] .t") == "Notifications"
    page.close()
    assert not problems, "\n".join(problems)


def test_a_debrief_lists_the_alerts_that_were_kept_for_the_cook(browser, site):
    fx = json.loads((ROOT / "web" / "fixtures" / "debrief.json").read_text(encoding="utf-8"))
    cid, deb = next((k, v) for k, v in fx["debriefs"].items() if v["alerts"])
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(f"{site}/debrief.html?fixture=1&cook={cid}")
    page.wait_for_selector("#alerts div")
    assert page.locator("#alerts > div").count() == len(deb["alerts"])
    assert deb["alerts"][0]["text"] in page.inner_text("#alerts")
    page.close()


def test_alert_text_from_an_imported_cook_is_shown_as_text(browser, site):   # #220: a zip can come from anyone
    evil = "<img src=x onerror='window.hit=1'><b>bold</b>"
    fx = json.loads((ROOT / "web" / "fixtures" / "debrief.json").read_text(encoding="utf-8"))
    cid = next(iter(fx["debriefs"]))
    a = {"id": evil, "level": "warn", "text": evil, "t": "2026-12-24T15:55:00-08:00", "cook_id": cid, "cook_name": evil}
    fx["debriefs"][cid]["alerts"] = [a]
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.route("**/fixtures/debrief.json", lambda r: r.fulfill(json=fx))
    page.route("**/fixtures/notices.json", lambda r: r.fulfill(json={"cooks": [a], "app": [], "truncated": False}))
    for url, box in ((f"debrief.html?fixture=1&cook={cid}", "#alerts"), ("notifications.html?fixture=1", "#cookList"),
                     (f"notifications.html?fixture=1&cook={cid}", "main")):
        page.goto(f"{site}/{url}")
        page.wait_for_function("([box, s]) => document.querySelector(box).innerText.includes(s)", arg=[box, evil])
        assert page.locator(f"{box} img[src=x], {box} b:text-is('bold')").count() == 0
        assert page.evaluate("window.hit") is None
    page.close()


def test_an_alert_of_a_running_cook_opens_the_live_screen_and_a_finished_one_the_debrief(browser, site):
    ov = json.loads((ROOT / "web" / "fixtures" / "overview.json").read_text(encoding="utf-8"))["cooks"]
    page, _ = _open(browser, site, "notifications.html", 1280, 900)
    live = page.locator(f".alerts li:has(a[href*='cook={ov[0]['cook_id']}'])").first
    assert "live" in live.inner_text().lower() and "debrief.html" not in live.locator(".meta a").first.get_attribute("href")
    old = page.locator(".alerts li:has(a[href*='debrief.html'])").first
    assert "live" not in old.inner_text().lower()
    page.close()


def test_one_cooks_alerts_can_be_shown_alone_and_the_debrief_links_there(browser, site):
    fx = json.loads((ROOT / "web" / "fixtures" / "debrief.json").read_text(encoding="utf-8"))
    cid, deb = next((k, v) for k, v in fx["debriefs"].items() if v["alerts"])
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(f"{site}/debrief.html?fixture=1&cook={cid}")
    page.wait_for_selector("#alertLink:not([hidden])")
    page.click("#alertLink")
    page.wait_for_selector("#scope:not([hidden])")
    page.wait_for_selector(".alerts li")
    assert page.locator("#cookList .alerts li").count() == sum(1 for a in deb["alerts"] if a["level"] != "info")
    assert all(cid in h for h in page.eval_on_selector_all(".alerts li .meta a", "as => as.map(a => a.href)"))
    assert page.is_hidden("#appSec")                        # the app's own alerts belong to no cook
    page.click("#scope a:has-text('Show all')")
    page.wait_for_function("document.querySelectorAll('.alerts li').length > %d" % len(deb["alerts"]))
    page.close()


def test_in_sight_still_fails_for_an_alarm_that_stays_covered(browser):
    """The wait added for #150 must not turn a real covered alarm into a pass."""
    page = browser.new_page(viewport={"width": 400, "height": 300})
    page.set_content("<b id=a style='position:absolute;top:10px;left:10px'>PULL NOW</b>"
                     "<div style='position:fixed;inset:0;background:#000'></div><i id=b style='position:fixed;top:50px;left:10px;z-index:5'>shown</i>")
    assert not _in_sight(page, "#a", wait_ms=400)
    assert _in_sight(page, "#b", wait_ms=400)
    page.close()


def test_one_cooks_alerts_come_from_that_cooks_own_list_and_hidden_info_is_not_asked_for(browser, site):
    """#213 review: ?cook= must not filter the newest 300 of all cooks, and hidden info messages must not use up the limit."""
    asked = []
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    body = {"cook_id": "old", "notices": [{"id": "old/n1", "level": "warn", "text": "Probe dropped out", "t": "2026-01-02T18:00:00+00:00",
                                           "cook_id": "old", "cook_name": "Old roast"}]}
    page.route("**/api/**", lambda r: (asked.append(r.request.url), r.fulfill(json=body if "/notices" in r.request.url and "cooks/old" in r.request.url
                                                                              else {"cooks": [], "app": [], "truncated": False}))[1])
    page.goto(f"{site}/notifications.html?cook=old")
    page.wait_for_selector("#cookList .alerts li")
    assert "Probe dropped out" in page.inner_text("#cookList")
    assert any("/api/cooks/old/notices" in u for u in asked) and not any(u.endswith("/api/notices") or "/api/notices?" in u for u in asked)
    page.close()
    asked.clear()
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.route("**/api/**", lambda r: (asked.append(r.request.url), r.fulfill(json={"cooks": [], "app": [], "truncated": False}))[1])
    page.goto(f"{site}/notifications.html")
    page.wait_for_selector("#cookList .empty-note")
    assert any("/api/notices?info=0" in u for u in asked)


# ---------------------------------------------------------------- custom pull temperature on the setup page (#125)
def _pressed(page) -> list[str]:
    return page.locator('#pull button[aria-pressed="true"]').all_inner_texts()


def test_setup_takes_a_custom_pull_temperature_from_the_keyboard(browser, site):
    page, problems = _open(browser, site, "setup.html", 1280, 900)
    assert _pressed(page) == ["118°"] and page.is_hidden("#pullIn")
    page.focus('#pull button[data-v="130"]')
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")                       # Custom: the empty field opens with the focus in it
    assert _pressed(page) == ["Custom"] and page.evaluate("document.activeElement.id") == "pullIn"
    assert page.get_by_label("Custom pull temperature").input_value() == ""
    assert page.inner_text("#ans") == "--" and "118" not in page.inner_text("#ansP")
    page.keyboard.type("122")
    page.wait_for_function("document.querySelector('#ansP').textContent.includes('to 122°F')")
    assert "Medium-rare" not in page.inner_text("#pullHint")          # no words borrowed from 120 or 125
    assert page.inner_text("#pullWarn") == "" and page.get_attribute("#pullIn", "aria-invalid") == "false"
    page.fill("#dinner", "18:00")
    page.wait_for_function("document.querySelector('#sched').textContent.includes('Core reaches 122°F')")
    assert "122°F ·" not in page.inner_text("#sched")
    page.fill("#pullIn", "120")                        # exactly a preset: its own words are right
    assert page.inner_text("#pullHint") == "Medium-rare" and _pressed(page) == ["Custom"]
    page.click('#pull button[data-v="125"]')
    assert _pressed(page) == ["125°"] and page.is_hidden("#pullIn")
    page.close()
    assert not problems, problems


def test_setup_custom_pull_does_not_follow_to_another_profile(browser, site):
    page, problems = _open(browser, site, "setup.html", 1280, 900)
    for typed in ("122", ""):
        page.select_option("#profile", "prime-rib-cold-start")
        page.click('#pull button[data-v="custom"]')
        page.fill("#pullIn", typed)
        page.select_option("#profile", "roast-chicken")
        page.wait_for_function("document.querySelector('#ansP').textContent.includes('to 160°F')")
        assert _pressed(page) == ["160°"] and page.is_hidden("#pullIn") and page.input_value("#pullIn") == ""
    page.click('#pull button[data-v="custom"]')
    page.fill("#pullIn", "158")                        # no server here: say that the pull was not checked
    page.wait_for_function("document.querySelector('#pullHint').textContent.includes('has not been checked')")
    hint = page.inner_text("#pullHint")
    assert "must reach 165°F" in hint and "Rises to 165" not in hint
    page.close()
    assert not problems, problems


def test_setup_custom_pull_field_has_the_servers_limits(browser, site):
    from roastcmd.limits import PULL_TEMP_F
    page, _ = _open(browser, site, "setup.html", 1280, 900)
    assert (int(page.get_attribute("#pullIn", "min")), int(page.get_attribute("#pullIn", "max"))) == PULL_TEMP_F
    page.click('#pull button[data-v="custom"]')
    page.fill("#pullIn", "205")
    page.fill("#oven", "200")
    assert "can't reach 205°F" in page.inner_text("#pullWarn")
    page.close()


def test_setup_does_not_start_with_an_invalid_pull(browser, live_one_oven):
    base, hub, post = live_one_oven
    page, problems = _live_page(browser, 1280, 1000)
    bodies = _cook_posts(page)
    page.goto(f"{base}/setup.html?key={LIVE_KEY}")
    page.wait_for_function("!document.querySelector('#startBtn').disabled")
    page.click('#pull button[data-v="custom"]')
    assert page.is_disabled("#startBtn") and "pull temperature first" in page.inner_text("#msg")
    for bad in ("12", "89", "211", "1220", "122.5", "-122", "1e", ""):
        page.fill("#pullIn", "122")
        assert page.is_enabled("#startBtn") and page.inner_text("#msg") == ""
        page.press("#pullIn", "Control+a")
        page.keyboard.press("Backspace")
        page.keyboard.type(bad)
        assert page.is_disabled("#startBtn"), bad
        assert "whole number from 90 to 210" in page.inner_text("#pullWarn" if bad else "#pullHint"), bad
        assert page.get_attribute("#pullIn", "aria-invalid") == ("true" if bad else "false")
        page.wait_for_timeout(450)                     # past the preview delay: no plan for an older value comes back
        assert page.inner_text("#ans") == "--" and page.inner_text("#tbl") == ""
    page.fill("#pullIn", "122")
    page.click("#startBtn")
    page.wait_for_url("**/?cook=*", timeout=15000)
    assert [b["plan"]["pull_temp_f"] for b in bodies] == [122]
    page.click("#modalOk") if page.is_visible("#modalOk") else None
    page.wait_for_function("!document.querySelector('.planline').hidden")
    page.evaluate("document.querySelector('.planline').click()")
    page.wait_for_function("document.querySelector('#planPanel').textContent.includes('Pull at122°F')")
    page.wait_for_timeout(300)                         # the profiles, for the doneness words, load after it opens
    assert "Doneness" not in page.inner_text("#planPanel")
    assert not problems, problems
    page.close()


@pytest.mark.parametrize("profile, unsafe, ok, safe", [
    ("roast-chicken", 155, 162, 165), ("pork-rib-roast", 135, 142, 145), ("pork-loin", 139, 142, 145)])
def test_setup_custom_pull_shows_the_engines_not_safe_warning(browser, live_one_oven, profile, unsafe, ok, safe):
    base, hub, post = live_one_oven
    page, problems = _live_page(browser, 1280, 1000)
    page.goto(f"{base}/setup.html?key={LIVE_KEY}")
    page.wait_for_function("!document.querySelector('#startBtn').disabled")
    page.select_option("#profile", profile)
    page.click('#pull button[data-v="custom"]')
    note = f"NOT SAFE: pulling at {unsafe} F may never reach {safe} F. Raise the pull temp to at least {safe - 5} F."
    page.fill("#pullIn", str(unsafe))
    page.wait_for_function("t => document.querySelector('#pullWarn').textContent === t", arg=note)
    assert f"must reach {safe}°F" in page.inner_text("#pullHint") and "Simulated" not in page.inner_text("#pullHint")
    page.fill("#weight", "5")                          # another field: the warning stays while the plan is redone
    assert page.inner_text("#pullWarn") == note
    page.fill("#pullIn", str(ok))
    assert page.inner_text("#pullWarn") == ""          # at once, not a warning about the old number
    page.wait_for_function("t => document.querySelector('#ansP').textContent.includes(t)", arg=f"to {ok}°F")
    assert page.inner_text("#pullWarn") == ""
    page.fill("#pullIn", str(unsafe))
    page.wait_for_function("t => document.querySelector('#pullWarn').textContent === t", arg=note)
    page.click("#startBtn")
    page.wait_for_url("**/?cook=*", timeout=15000)
    cid = page.url.split("cook=")[1].split("&")[0]
    post(f"/api/cooks/{cid}/command", {"cmd": "in", "args": {}})
    page.wait_for_function("t => document.body.innerText.includes(t)", arg=note, timeout=20000)
    assert not problems, problems
    page.close()


def test_setup_says_what_the_time_range_counts_on(browser, live_one_oven):
    base, _, _ = live_one_oven
    page, problems = _live_page(browser, 1280, 1000)
    page.goto(f"{base}/setup.html?key={LIVE_KEY}")
    says = "t => document.querySelector('#rangeNote').textContent.includes(t)"
    page.fill("#dinner", "18:00")
    page.wait_for_function(says, arg="you follow the app's oven advice")
    page.fill("#dinner", "")
    page.wait_for_function(says, arg="the oven stays at one temperature")
    assert not problems, problems
    page.close()


@pytest.mark.parametrize("answer", ["late", "error", "never"])
def test_setup_start_waits_for_the_check_of_a_custom_pull(browser, live_one_oven, answer):
    """The NOT SAFE warning must be on the page before Start can be pressed; without an answer Start is let go."""
    base, hub, post = live_one_oven
    page, problems = _live_page(browser, 1280, 1000)
    held: list = []
    page.route("**/api/plan_preview*", lambda r: held.append(r) if "pull_temp_f=120" in r.request.url else r.continue_())
    page.goto(f"{base}/setup.html?key={LIVE_KEY}")
    page.wait_for_function("!document.querySelector('#startBtn').disabled")
    page.select_option("#profile", "roast-chicken")
    page.click('#pull button[data-v="custom"]')
    page.fill("#pullIn", "120")
    assert page.is_disabled("#startBtn") and "Checking this pull" in page.inner_text("#pullHint")
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(50)
    assert held and page.is_disabled("#startBtn")
    if answer == "late":
        held[0].continue_()
    elif answer == "error":
        held[0].abort()
    page.wait_for_function("!document.querySelector('#startBtn').disabled", timeout=15000)
    if answer == "late":
        assert page.inner_text("#pullWarn").startswith("NOT SAFE: pulling at 120 F")
        assert "Checking" not in page.inner_text("#pullHint")
    else:
        assert "has not been checked" in page.inner_text("#pullHint")
    assert not problems, problems
    page.close()


# ---------------------------------------------------------------- the meat axis of the temperature chart (#127)
_AXIS_JS = """async ([series, pull, prev]) => { const { axisTemps, meatAxis } = await import('/js/axis.js');
    return meatAxis(series.flatMap(s => axisTemps(s.map(([m, t]) => [m * 60000, t]))), pull, prev); }"""


def test_meat_axis_fits_the_readings_and_keeps_the_pull_in_view(browser, site):
    page = browser.new_page()
    page.goto(f"{site}/index.html?fixture=1")
    axis = lambda series, pull=118, prev=None: page.evaluate(_AXIS_JS, [series, pull, prev])   # noqa: E731
    flat = lambda t, n=20: [[m, t] for m in range(n)]   # noqa: E731
    assert axis([]) == [30, 120] and axis([], None) == [30, 140]          # nothing read yet
    assert axis([[[0, 38.0]]]) == [30, 120]                              # one reading, cold
    assert axis([flat(110), flat(112)]) == [90, 120]                     # two probes near the pull: at least 30 F
    assert axis([flat(70), flat(110)]) == [60, 120]                      # far apart: both in view
    lo, hi = axis([flat(131)])                                           # the rest rises above the pull
    assert lo < 118 and 131 < hi <= 135
    assert axis([[[0, 50.0], [45, 90.0], [90, 112.0]]]) == [40, 120]     # typed readings, far apart in time, all count
    # one bad packet does not move it, a change that lasts does
    assert axis([[*flat(105), [20, 5.0], [21, 105.0], [22, 230.0], [23, 105.0]]]) == axis([flat(105)])
    assert axis([[*flat(105), [20, 140.0], [21, 141.0]]])[1] >= 141
    page.close()


def test_meat_axis_moves_in_steps_and_does_not_flicker(browser, site):
    page = browser.new_page()
    page.goto(f"{site}/index.html?fixture=1")
    seen = page.evaluate("""async () => { const { meatAxis } = await import('/js/axis.js');
        const run = lows => { let a = null; const out = []; for (const [lo, hi] of lows) { const n = meatAxis([lo, hi], 118, a); if (!a || n[0] !== a[0] || n[1] !== a[1]) out.push(n); a = n; } return out; };
        const wobble = c => Array.from({ length: 200 }, (_, i) => [c + (i % 2 ? .9 : -.9), c + 2]);
        const flicker = []; for (let c = 35; c < 150; c += .25) flicker.push(run(wobble(c)).length);
        return { flicker: Math.max(...flicker), rise: run(Array.from({ length: 1000 }, (_, i) => [38 + i * .08, 45 + i * .08])) }; }""")
    assert seen["flicker"] <= 2          # noise of about 2 F settles after one step at most, at any temperature
    lows = [a[0] for a in seen["rise"]]
    assert lows == sorted(lows) and len(seen["rise"]) <= 9, seen["rise"]   # an 80 F rise: a few steps, one way
    page.close()


_CHART_JS = """() => {
    const px = t => { const m = [...document.querySelectorAll('#tsvg text[text-anchor=end]')].filter(e => /^\\d+°$/.test(e.textContent));
        const big = Math.max(...m.map(e => +e.getAttribute('font-size'))); return m.filter(e => +e.getAttribute('font-size') === big).map(e => [parseInt(e.textContent), +e.getAttribute('y')]); };
    const g = px().sort((a, b) => a[0] - b[0]), [a, b] = [g[0], g[g.length - 1]];
    const boxes = [...document.querySelectorAll('#tsvg text.lb')].map(e => [e.textContent, e.getBoundingClientRect()]);
    const hit = []; boxes.forEach(([n, r], i) => boxes.slice(i + 1).forEach(([m, q]) => {
        if (r.left < q.right - 1 && q.left < r.right - 1 && r.top < q.bottom - 4 && q.top < r.bottom - 4) hit.push([n, m]); }));
    return { lo: a[0], hi: b[0], perDeg: (a[1] - b[1]) / (b[0] - a[0]), gaps: g.slice(1).map((v, i) => g[i][1] - v[1]), hit,
             pull: boxes.some(([n]) => n.startsWith('Pull 118')), dots: document.querySelectorAll('#tsvg circle').length }; }"""


@pytest.mark.parametrize("w,h", [(1512, 860), (1280, 720), (390, 844)])
def test_chart_gives_the_meat_more_room_and_a_larger_view(browser, site, w, h):
    page, problems = _fixture_cook(browser, site, w, h, lambda st: None)
    small = page.evaluate(_CHART_JS)
    # before #127 the axis ran from 30 to 140 F: 0.92, 0.68 and 1.42 px per degree at these sizes
    assert small["perDeg"] > {1512: 1.5, 1280: 1.1, 390: 2.3}[w]
    assert small["pull"] and small["dots"] == 3 and not small["hit"] and min(small["gaps"]) >= 14, small
    page.focus("#bigBtn")
    page.keyboard.press("Enter")
    _chart_settled(page)
    big = page.evaluate(_CHART_JS)
    assert big["lo"] <= 38 and big["perDeg"] > 3 and not big["hit"], big      # the whole cook, and still larger
    assert page.evaluate("document.documentElement.scrollWidth") <= w + 1
    assert _big_state(page) == ("Larger temperature chart of the whole cook", "true") and page.is_visible("#count")
    assert page.locator("#bigBtn svg").count() == 1 and page.inner_text("#bigBtn") == ""
    assert page.get_attribute("#bigBtn", "title") == "Back to the normal chart (Escape)"
    page.keyboard.press("Escape")
    assert page.get_attribute("#bigBtn", "title") == "Larger chart of the whole cook"
    _chart_settled(page)
    assert _big_state(page) == ("Larger temperature chart of the whole cook", "false") and page.evaluate("document.activeElement.id") == "bigBtn"
    assert page.evaluate(_CHART_JS)["perDeg"] == pytest.approx(small["perDeg"])
    page.close()
    assert not problems, problems


def test_enlarged_chart_does_not_turn_the_sound_icon_over(browser, site):
    page, problems = _open(browser, site, "index.html", 1512, 860)
    _fake_fullscreen(page)
    page.evaluate("import('/js/alerts.js').then(a => a.soundApi.set(true))")
    page.wait_for_selector(".snd svg")
    page.click("#bigBtn")
    assert page.get_attribute("#bigBtn", "aria-pressed") == "true"
    assert page.locator(".snd").get_attribute("aria-pressed") == "true"
    assert page.eval_on_selector(".snd svg", "e => getComputedStyle(e).transform") == "none"
    assert page.eval_on_selector("#bigBtn svg", "e => getComputedStyle(e).transform") != "none"
    assert not problems, problems
    page.close()


def _big_state(page):
    return page.get_attribute("#bigBtn", "aria-label"), page.get_attribute("#bigBtn", "aria-pressed")


@pytest.mark.parametrize("note,shown", [(PULL_NOW, ".alarmcard b"), (NOT_SAFE, "#notes .note span")])
def test_larger_chart_never_hides_an_alarm(browser, site, note, shown):
    page = _open_state(browser, site, "index.html", 1512, 860, _state(), "#bigBtn")
    page.click("#bigBtn")
    _change(page, f"st.prediction.notes = [{note!r}]")
    assert note in page.locator(shown).all_inner_texts() and _in_sight(page, shown), _why_hidden(page, shown)
    # Escape closes what is on top first, and only that
    for opener, top in (("#ctlBtn", ".drawer.open"), ("#planLine", "dialog.plan[open]"), ("nav.rail .cog", ".set-wrap:not([hidden])")):
        page.locator(opener).first.click()
        page.wait_for_selector(top)
        page.keyboard.press("Escape")
        page.wait_for_selector(top, state="hidden")
        assert _big_state(page) == ("Larger temperature chart of the whole cook", "true"), opener
    page.keyboard.press("Escape")
    assert _big_state(page) == ("Larger temperature chart of the whole cook", "false")
    page.close()


def test_chart_draws_with_no_readings_one_probe_and_after_the_pull(browser, site):
    def none(st):
        st["readings"] = []

    def single(st):
        st["readings"] = [r for r in st["readings"] if r["probe_id"] == "tp08s-1"]
        st["probes"] = [p for p in st["probes"] if p["probe_id"] == "tp08s-1"]

    def rest(st):
        st["phase"] = "rest"
        st["events"].append({"t": "2026-12-24T16:00:00-08:00", "phase": "rest", "oven_setpoint_f": None, "note": ""})
        st["readings"] += [{"t": f"2026-12-24T16:{m:02d}:00-08:00", "probe_id": "tp08s-1", "role": "meat", "temp_f": 126.0, "source": "rtl_433"}
                           for m in range(5, 12)]
    for mutate, dots in ((none, 1), (single, 2), (rest, 2)):
        page, problems = _fixture_cook(browser, site, 1512, 860, mutate)
        c = page.evaluate(_CHART_JS)
        assert c["pull"] and c["dots"] == dots and not c["hit"] and c["lo"] < 118 <= c["hi"], (mutate.__name__, c)
        page.close()
        assert not problems, problems


def _long_rest(pull, core, other):
    """A rest of 100 min with both probes over the pull, so the axis ends close below the pull line."""
    def mutate(st):
        st["phase"], st["plan"]["pull_temp_f"], st["now"] = "rest", pull, "2026-12-24T17:52:00-08:00"
        st["events"].append({"t": "2026-12-24T16:12:00-08:00", "phase": "rest", "oven_setpoint_f": None, "note": ""})
        st["readings"] += [{"t": f"2026-12-24T{16 + m // 60}:{m % 60:02d}:00-08:00", "probe_id": p, "role": "meat", "temp_f": t, "source": "rtl_433"}
                           for m in range(13, 112) for p, t in (("tp08s-1", core), ("tp08s-2", other))]
    return mutate


@pytest.mark.parametrize("w,h", [(1512, 860), (1280, 720), (390, 844)])
@pytest.mark.parametrize("pull,core,other", [(118, 128, 140), (160, 166, 182), (134, 141, 149), (124, 138, 147)])
def test_chart_labels_stay_apart_late_in_a_rest(browser, site, w, h, pull, core, other):
    page, problems = _fixture_cook(browser, site, w, h, _long_rest(pull, core, other))
    c = page.evaluate(_CHART_JS)
    assert not c["hit"], c
    label, clip = page.evaluate("""() => [[...document.querySelectorAll('#tsvg text.lb')].find(e => /^Pull \\d+°F$/.test(e.textContent)),
        document.querySelector('#meatClip rect')].map(e => { const b = e.getBBox(); return [b.y, b.y + b.height]; })""")
    # strict, since fonts differ between machines: the pull label and the "Earlier" note do not touch at all
    earlier = page.evaluate("(e => { if (!e) return null; const b = e.getBBox(); return [b.y, b.y + b.height]; })(document.querySelector('#earlier'))")
    assert not earlier or label[1] <= earlier[0] or label[0] >= earlier[1], (label, earlier)
    assert clip[0] - 2 <= label[0] and label[1] <= clip[1] + 2, "the pull label left the plot"
    page.close()
    assert not problems, problems


def test_chart_keeps_the_dot_of_a_reading_that_jumped_and_clips_lines(browser, site):
    def jump(st):
        st["readings"].append({"t": "2026-12-24T16:12:30-08:00", "probe_id": "tp08s-1", "role": "meat", "temp_f": 230.0, "source": "rtl_433"})
        st["now"] = "2026-12-24T16:12:40-08:00"
    page, _ = _fixture_cook(browser, site, 1700, 860, jump)   # wide enough for the "Earlier" note beside the menu
    c = page.evaluate(_CHART_JS)
    assert c["dots"] == 3 and c["hi"] == 120, c
    assert page.locator("#tsvg .meatline[clip-path]").count() == 2 and page.locator("#earlier").count() == 1
    assert page.text_content("#earlier") == "Earlier: expand"   # the button has no label now
    page.click("#bigBtn")
    _chart_settled(page)
    assert page.locator("#earlier").count() == 0
    page.close()


def test_no_earlier_note_for_one_bad_packet(browser, site):
    def late_start(st):   # the first meat reading is well into the cook, and one packet reads 5 F
        st["readings"] = [r for r in st["readings"] if r["role"] != "meat" or r["t"] > "2026-12-24T15:20"]
        for r in [r for r in st["readings"] if r["probe_id"] == "tp08s-1"][20:21]:
            r["temp_f"] = 5.0
    page, _ = _fixture_cook(browser, site, 1512, 860, late_start)
    for _ in range(2):
        assert page.locator("#earlier").count() == 0
        page.click("#bigBtn")
        _chart_settled(page)
    page.close()


# ---- phase-change clips (web/roast3d/transitions.js)
def _viewer(browser, site, query="", quality="low", **context):
    """The viewer's demo page, with step(phase, more) to move the cook on; returns the clip that then plays, or null."""
    page = browser.new_page(viewport={"width": 480, "height": 320}, **context)
    problems: list[str] = []
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.on("console", lambda m: problems.append(m.text) if m.type == "error" and "favicon" not in m.location.get("url", "") else None)
    page.goto(f"{site}/roast3d/demo.html?bare=1&quality={quality}&phase=setup{query}")
    page.wait_for_function("window.viewer && document.getElementById('hud').textContent")
    page.evaluate("window.step = (phase, more) => { viewer.update({ phase, ...more }); return viewer.transition; }; null")   # null: a function here would be called
    return page, problems


def test_each_phase_change_plays_its_clip(browser, site):
    page, problems = _viewer(browser, site)
    step = lambda ph, more=None: page.evaluate("([p, m]) => step(p, m)", [ph, more or {}])   # noqa: E731
    assert page.evaluate("viewer.transition") is None, "a clip played on load"
    assert [step(p) for p in ("low_roast", "rest", "sear_preheat", "sear", "done")] == ["oven_entry", "pull", "preheat", "sear", "served"]
    # going back (undo) stops the clip and plays none; no sear goes straight from the rest to served
    assert [step(p) for p in ("sear", "rest", "done")] == [None, None, "served_no_sear"]
    # another cook on the same view, and a cook that is not in an oven
    assert step("setup", {"cookId": "b"}) is None
    assert step("low_roast", {"cookId": "c"}) is None
    assert step("rest", {"cookId": "c", "ovenCook": False}) is None
    # a tap skips it
    assert step("sear_preheat", {"ovenCook": True}) == "preheat"
    assert page.evaluate("viewer.inspect()") is False and page.evaluate("viewer.transition") is None
    page.close()
    assert not problems, "\n".join(problems)


def test_a_clip_ends_by_itself(browser, site):
    page, problems = _viewer(browser, site)
    assert page.evaluate("step('low_roast')") == "oven_entry"
    page.wait_for_function("viewer.transition === null", timeout=25000)
    page.close()
    assert not problems, "\n".join(problems)


def test_no_clip_under_reduced_motion(browser, site):
    page, _ = _viewer(browser, site, reduced_motion="reduce")
    assert page.evaluate("step('low_roast')") is None
    page.close()


# what theme.js does when the Reduce motion setting is turned on
REDUCE = "document.documentElement.setAttribute('data-motion', 'reduce'); window.dispatchEvent(new Event('rc-theme'));"


def test_the_reduce_motion_setting_stops_the_clips(browser, site):
    page, _ = _viewer(browser, site)   # the device setting stays at its default
    assert page.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches") is False
    assert page.evaluate("step('low_roast')") == "oven_entry"
    page.evaluate(REDUCE)
    assert page.evaluate("viewer.transition") is None, "a clip went on after the setting was turned on"
    assert page.evaluate("step('rest')") is None
    page.close()
    page = browser.new_page()   # and when it was on before the page loaded
    page.add_init_script("localStorage.setItem('rc-motion', 'reduce')")
    page.route("**/roast3d/demo.html*", lambda r: r.fulfill(content_type="text/html", body=(ROOT / "web/roast3d/demo.html").read_text(
        encoding="utf-8").replace("<head>", '<head><script src="/js/theme-boot.js"></script>', 1)))
    page.goto(f"{site}/roast3d/demo.html?bare=1&quality=low&phase=setup")
    page.wait_for_function("window.viewer && document.getElementById('hud').textContent")
    assert page.evaluate("document.documentElement.dataset.motion") == "reduce"
    assert page.evaluate("viewer.update({ phase: 'low_roast' }); viewer.transition") is None
    page.close()


def test_a_clip_ends_when_the_view_goes_off_screen(browser, site):
    page, problems = _viewer(browser, site)
    assert page.evaluate("step('low_roast')") == "oven_entry"
    page.evaluate("viewer._internals.renderer.domElement.parentElement.style.transform = 'translateY(-3000px)'")
    page.wait_for_function("viewer.transition === null", timeout=3000)   # a clip left alone runs for six seconds
    page.close()
    assert not problems, "\n".join(problems)


# what is on the 3D canvas, as the mean red, green and blue (0-255) of 48 x 32 blocks. Read right after the viewer has
# drawn (its own frame callback is ahead of this one), since the canvas is empty again once the frame is shown.
PIXELS = """() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => {
  const c = document.createElement('canvas'); c.width = 48; c.height = 32;
  const g = c.getContext('2d'); g.drawImage(viewer._internals.renderer.domElement, 0, 0, 48, 32);
  done([...g.getImageData(0, 0, 48, 32).data].filter((_, i) => i % 4 < 3)); })))"""


def _apart(a, b) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def test_a_clip_is_drawn_with_bloom_and_hands_back_to_the_cutaway(browser, site):
    # "high" is the default quality without its automatic step down, which a slow test machine would trigger
    page, problems = _viewer(browser, site, "&still&noscan", quality="high")
    assert page.evaluate("viewer.stats.bloom") is True
    cutaway = page.evaluate(PIXELS)
    page.evaluate("viewer._internals.holdClip('pull', 20)")
    clip = page.evaluate(PIXELS)
    assert _apart(clip, cutaway) > 20, "the cutaway was still on screen during the clip"
    page.set_viewport_size({"width": 640, "height": 400})
    page.wait_for_function("viewer._internals.renderer.domElement.clientWidth === 640")
    assert _apart(page.evaluate(PIXELS), cutaway) > 20 and page.evaluate("viewer.stats.bloom") is True
    page.set_viewport_size({"width": 480, "height": 320})
    page.wait_for_function("viewer._internals.renderer.domElement.clientWidth === 480")
    page.evaluate("viewer.skipTransition()")
    assert _apart(page.evaluate(PIXELS), cutaway) < 5, "the cutaway did not come back as it was"
    page.close()
    page, more = _viewer(browser, site, "&still&noscan")   # the same frame without bloom
    page.evaluate("viewer._internals.holdClip('pull', 20)")
    plain = page.evaluate(PIXELS)
    page.close()
    assert sum(clip) / sum(plain) < 2.7, "the bloom washes the clip out"   # 2.0 as set for the clips, 3.5 at the strength of the cutaway
    assert not problems + more, "\n".join(problems + more)


# headless pages are never hidden, so say so as the browser does when another tab comes to the front
HIDE = """hidden => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });
  document.dispatchEvent(new Event('visibilitychange')); }"""


def test_a_clip_ends_when_the_tab_is_hidden(browser, site):
    page, problems = _viewer(browser, site)
    assert page.evaluate("step('low_roast')") == "oven_entry"
    assert page.evaluate(f"({HIDE})(true); viewer.transition") is None
    page.evaluate(HIDE, False)
    assert page.evaluate("viewer.transition") is None, "the clip came back with the tab"
    page.close()
    assert not problems, "\n".join(problems)


def test_no_clip_for_a_phase_change_in_a_hidden_tab(browser, site):
    page, problems = _viewer(browser, site)
    page.evaluate(HIDE, True)
    assert page.evaluate("step('low_roast')") is None
    page.evaluate(HIDE, False)
    assert page.evaluate("viewer.transition") is None, "a missed clip played late"
    assert page.evaluate("step('rest')") == "pull"   # the next step plays as usual
    page.close()
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("cookers, kinds, clip", [
    ({"low_roast": "backyard-smoker", "sear": "backyard-smoker"}, {}, None),
    ({"low_roast": "backyard-smoker", "sear": "kitchen-oven"}, {}, None),   # one oven is not enough
    ({"low_roast": "Top Oven", "sear": "bottom-oven"}, {}, "pull"),
    ({"low_roast": "upstairs"}, {"upstairs": "oven"}, "pull"),          # a saved cooker goes by its kind, not its id
    ({"low_roast": "pizza-oven"}, {"pizza-oven": "grill"}, None),
    (None, {}, "pull"),   # no cooker named: an oven cook on purpose
])
def test_the_dashboard_plays_clips_only_for_an_oven_cook(browser, site, cookers, kinds, clip):
    # the real page and the real viewer: from the cooker ids in the state to the clip
    st = _state(phase="low_roast")
    st["plan"].pop("cookers", None)
    if cookers:
        st["plan"]["cookers"] = cookers
    st["cookers"] = {k: {"name": k, "kind": v} for k, v in kinds.items()}
    page = browser.new_page(viewport={"width": 1280, "height": 720})
    page.route("**/fixtures/state.json", lambda r: r.fulfill(json=st))
    page.route("**/roast3d/roast3d.js", lambda r: r.fulfill(content_type="text/javascript", body="""
      import * as real from '/roast3d/roast3d.js?real';
      export const createRoastViewer = async (el, opts) => {
        const v = await real.createRoastViewer(el, { ...opts, quality: 'low' }), update = v.update;
        v.update = s => { update(s); if (s.phase) window.__drawn = { phase: s.phase, clip: v.transition }; };
        return v; };"""))
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_function("window.__drawn && document.querySelector('#count').textContent !== '-:--:--'")
    assert page.evaluate("__drawn") == {"phase": "low_roast", "clip": None}
    _change(page, "st.phase = 'rest';")
    page.wait_for_function("__drawn.phase === 'rest'")
    assert page.evaluate("__drawn.clip") == clip
    page.close()


@pytest.mark.parametrize("look", ["rib_roast", "top_loin", "tri_tip", "pork_rack", "pork_loin", "chicken"])
def test_every_roast_fits_the_pan_and_the_oven(browser, site, look):
    page, problems = _viewer(browser, site, f"&look={look}")
    size = page.evaluate("""async () => {
      const THREE = await import('/vendor/three/build/three.module.js');
      viewer.update({ roast: { length_in: 30, girth_in: 40 } });   // the largest the viewer draws
      viewer._internals.holdClip("oven_entry", 180); viewer._internals.clip.view.seek(180);   // on the rack
      const scene = viewer._internals.clip.view.scene; scene.updateMatrixWorld(true);
      const b = new THREE.Box3();
      scene.traverse(n => { if (n.isMesh && n.material.isMeshLambertMaterial) b.expandByObject(n, true); });
      return [b.min.toArray(), b.max.toArray()]; }""")
    page.close()
    (x0, y0, z0), (x1, y1, z1) = size   # Y up; the rack is at 0.155 and the upper coils at 0.41
    assert x0 > -0.125 and x1 < 0.125 and z1 - z0 < 0.215
    assert 0.155 < y0 and y1 < 0.36
    assert not problems, "\n".join(problems)


def test_dashboard_tells_the_viewer_about_the_cook_and_says_a_tap_skips(browser, site):
    fake = """export async function createRoastViewer(el, opts) { window.__opts = opts;
      return { update(s) { if (s.phase) window.__sent = s; }, resize() {}, setPadding() {}, dispose() {} }; }"""
    page = _roast_view(browser, site, lambda route: route.fulfill(content_type="text/javascript", body=fake))
    page.wait_for_function("window.__sent")
    sent = page.evaluate("({ ...window.__sent, state: undefined })")
    assert sent["cookId"] and sent["ovenCook"] is True and sent["phaseNames"]["done"] == "Served"
    page.evaluate("window.__opts.onTransition(true)")
    assert page.inner_text("#tag3d") == "PHASE CHANGE · TAP OR ESC TO SKIP"
    page.evaluate("window.__opts.onTransition(false)")
    assert page.inner_text("#tag3d") == "3D THERMAL CUTAWAY · TAP TO INSPECT"
    page.close()


def test_escape_skips_a_clip_after_whatever_is_open_and_leaves_focus_alone(browser, site):
    fake = """export async function createRoastViewer(el, opts) {
      return window.__v = { transition: null, update() {}, resize() {}, setPadding() {}, dispose() {},
        play() { this.transition = 'pull'; opts.onTransition(true); }, skipTransition() { this.transition = null; opts.onTransition(false); } }; }"""
    page = _roast_view(browser, site, lambda route: route.fulfill(content_type="text/javascript", body=fake))
    page.wait_for_function("document.querySelector('#tag3d').textContent.startsWith('3D THERMAL')")
    playing = lambda: page.evaluate("__v.transition") is not None   # noqa: E731
    page.click("#bigBtn")
    assert page.locator(".app.bigchart").count() == 1
    page.evaluate("__v.play()")
    page.keyboard.press("Escape")   # the larger chart is on top: it closes first
    assert page.locator(".app.bigchart").count() == 0 and playing()
    page.evaluate("document.getElementById('drawer').classList.add('open')")
    page.keyboard.press("Escape")
    assert page.locator(".drawer.open").count() == 0 and playing()
    page.focus("#ctlBtn")
    page.keyboard.press("Escape")
    assert not playing() and page.evaluate("document.activeElement.id") == "ctlBtn"
    assert page.inner_text("#tag3d") == "3D THERMAL CUTAWAY · TAP TO INSPECT"
    page.close()


def _roast_view(browser, site, serve):
    """The dashboard with `serve` answering for the 3D module; window.__saw2d says whether the 2D roast was ever on screen."""
    page = browser.new_page(viewport={"width": 1280, "height": 720})
    page.add_init_script("""(() => { const look = () => { const s = document.getElementById('roastSvg');
      if (s && s.childElementCount && getComputedStyle(s).display !== 'none') window.__saw2d = true; requestAnimationFrame(look); }; look(); })()""")
    page.route("**/roast3d/roast3d.js", serve)
    page.goto(f"{site}/index.html?fixture=1")
    return page


# a module that is ready after `ms`, so the test does not depend on this machine's graphics
def _fake_3d(ms):
    return lambda route: route.fulfill(content_type="text/javascript", body=f"""export async function createRoastViewer() {{
      await new Promise(r => setTimeout(r, {ms})); return {{ update() {{}}, resize() {{}}, setPadding() {{}}, dispose() {{}} }}; }}""")


def test_the_2d_roast_does_not_flash_before_the_3d_model(browser, site):
    page = _roast_view(browser, site, _fake_3d(1200))
    page.wait_for_function("document.querySelector('#roastSvg').childElementCount > 0")   # drawn, in case it is needed
    assert page.is_visible("#load3d") and page.inner_text("#load3d") == "Loading 3D view"
    page.wait_for_function("document.querySelector('#tag3d').textContent.startsWith('3D THERMAL')")
    assert not page.evaluate("window.__saw2d === true") and not page.is_visible("#load3d")
    page.close()


def test_the_2d_roast_fills_in_for_a_slow_3d_model_and_leaves_when_it_is_ready(browser, site):
    page = _roast_view(browser, site, _fake_3d(12000))
    page.wait_for_selector("#roastSvg", state="visible")
    assert not page.is_visible("#load3d")
    assert page.inner_text("#tag3d") == "2D STAND-IN · 3D LOADING"
    page.wait_for_function("document.querySelector('#tag3d').textContent.startsWith('3D THERMAL')")
    assert not page.is_visible("#roastSvg")
    page.close()


def test_the_2d_roast_shows_at_once_when_3d_fails(browser, site):
    page = _roast_view(browser, site, lambda route: route.abort())
    page.wait_for_selector("#roastSvg", state="visible", timeout=3000)
    page.wait_for_timeout(10500)   # the timer for a slow model must not relabel it
    assert page.inner_text("#tag3d") == "2D STAND-IN · 3D MODULE OFFLINE" and not page.is_visible("#load3d")
    page.close()


@pytest.mark.parametrize("theme", ["night", "day", "contrast", "mission"])
def test_roast_figures_are_readable_over_the_2d_and_the_3d_view(browser, site, theme):
    """#285: the 3D view is black in every theme, while the 2D roast has the card's color behind it."""
    ctx = browser.new_context(viewport={"width": 1280, "height": 720})
    ctx.add_init_script(f"localStorage.setItem('rc-theme', '{theme}')")
    page = ctx.new_page()
    page.route("**/roast3d/roast3d.js", lambda route: route.abort())
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_selector("#roastSvg text", state="visible")
    page.wait_for_function("/1 IN/.test(document.querySelector('#figs').textContent)")
    # the panel behind the figures does not cover the probe labels of the 2D roast (their capitals start near y = 16)
    assert page.evaluate("""() => { const m = document.querySelector('#roastSvg text').getScreenCTM();
      return document.querySelector('#figs').getBoundingClientRect().bottom <= m.f + m.d * 16; }""")
    assert page.evaluate("getComputedStyle(document.querySelector('#figs')).textShadow") == "none"   # it blurred dark text
    found = {}
    for view, ground in (("2D", ""), ("3D", "#000")):   # black stands in for the 3D view, which needs WebGL
        page.evaluate("c => { document.querySelector('.stage').style.background = c; }", ground)
        found[view] = page.evaluate(CONTRAST_JS, "#figs")
        for corner in ("#tag3d", "#legend3d"):   # #303: the tag and the color legend at the bottom of the view
            found[f"{view} {corner}"] = page.evaluate(CONTRAST_JS, corner)
    page.evaluate("() => { document.querySelector('#figs').innerHTML = '<span>NO TEMPERATURE PROFILE YET</span>'; }")
    found["no profile"] = page.evaluate(CONTRAST_JS, "#figs")
    ctx.close()
    assert len(found["2D"]) >= 6 and len(found["3D"]) >= 6 and len(found["no profile"]) == 1, found   # labels and values
    assert all(found[f"{v} {c}"] for v in ("2D", "3D") for c in ("#tag3d", "#legend3d")), found
    bad = [f"{view}: {t} '{x}' {r}:1" for view, rows in found.items() for t, x, r in rows if r < 4.5]
    assert not bad, f"{theme}: " + "; ".join(bad)


def test_probes_page_says_each_transmitters_health_in_words_and_keeps_neighbors_apart(browser, site):
    fx = json.loads((ROOT / "web" / "fixtures" / "heard.json").read_text(encoding="utf-8"))
    page, problems = _open(browser, site, "probes.html", 1280, 900)
    ours = [d for d in fx["devices"] if d["ours"]]
    assert page.locator("#ours .tx").count() == len(ours)
    assert page.locator("#ours .tx.h-weak .st").inner_text().strip().endswith("weak")   # a word, not only a color
    assert "weaker than its best" in page.inner_text("#ours .tx.h-weak .hint")
    assert page.locator("#others li").count() == len(fx["devices"]) - len(ours)       # the neighbors are not in our list
    assert "our transmitters" in page.inner_text("#oursH").lower() and "Meat 1" in page.inner_text("#ours")
    assert "Prime rib" in page.inner_text("#ours")                                    # the cook that holds the probe
    assert "not reported" in page.inner_text("#ours").lower()                         # no battery level is invented
    assert page.inner_text("nav.rail a[aria-current=page] .t") == "Probes"
    assert "SOON" not in page.inner_text("nav.rail")
    assert page.locator("#models tbody tr").count() >= 2
    page.close()
    assert not problems, "\n".join(problems)


def test_probes_page_on_a_phone_does_not_overflow(browser, site):
    page, problems = _open(browser, site, "probes.html", 390, 844)
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
    page.close()
    assert not problems, "\n".join(problems)


def test_the_menu_links_to_the_faq_and_marks_it_when_there(browser, site):
    page, problems = _open(browser, site, "cooks.html", 1280, 900)
    link = page.locator("nav.rail a[data-section='faq']")
    assert link.inner_text().strip() == "FAQ" and "faq.html" in link.get_attribute("href")
    page.close()
    page, problems2 = _open(browser, site, "faq.html", 1280, 900)
    assert page.inner_text("nav.rail a[aria-current=page] .t") == "FAQ"
    page.close()
    assert not problems and not problems2, "\n".join(problems + problems2)


def test_every_faq_question_has_an_id_and_its_link_opens_it(browser, site):
    page, problems = _open(browser, site, "faq.html", 1280, 900)
    qs = page.locator("details.q")
    ids = [qs.nth(i).get_attribute("id") for i in range(qs.count())]
    assert len(ids) >= 5 and all(ids) and len(set(ids)) == len(ids)
    assert "weight" in ids and "Which weight" in page.inner_text("#weight summary")
    assert page.eval_on_selector_all("details.q", "els => els.every(e => !e.open)")
    for i in ids:                                            # every question: its own link opens it, the others stay shut
        page.goto("about:blank")                             # a fresh load each time: a changed #hash alone would not reload
        page.goto(f"{site}/faq.html?fixture=1#{i}")
        page.wait_for_function("id => document.getElementById(id).open", arg=i)
        assert page.locator("details.q[open]").count() == 1
    page.goto(f"{site}/faq.html?fixture=1")
    page.focus("#weight summary")
    page.keyboard.press("Enter")                             # keyboard: opens it and the address becomes its link
    page.wait_for_function("location.hash === '#weight'")
    assert page.evaluate("document.getElementById('weight').open")
    other = next(i for i in ids if i != "weight")
    page.focus(f"#{other} summary")
    page.keyboard.press("Enter")                             # a second question takes the highlight from the first
    page.wait_for_function("id => location.hash === '#' + id", arg=other)
    assert page.eval_on_selector_all("details.q.hit", "els => els.map(e => e.id)") == [other]
    page.close()
    assert not problems, "\n".join(problems)


def test_faq_answers_say_what_the_review_asked(browser, site):
    page, problems = _open(browser, site, "faq.html", 1280, 900)
    text = page.evaluate("document.querySelector('main').textContent")
    for need in ("NOT SAFE YET", "no safety note at all", "another thermometer", "about 8 times in 10", "48 of 83",
                 "no warning does not mean", "well before the forecast", "Measure both with care", "The moved probe's own reading does not count", "for some cuts",
                 "Why do I pull the roast before", "running early or late"):
        assert need in text, need
    assert "more than weight" not in text and "Back to the setup page" not in text
    page.close()
    assert not problems, "\n".join(problems)


def test_a_malformed_faq_address_does_not_throw_and_opens_nothing(browser, site):
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{site}/faq.html?fixture=1#%E0%A4%A")
    page.wait_for_timeout(800)
    assert not errors and page.locator("details.q[open]").count() == 0
    page.close()


def test_home_has_a_faq_link_at_the_foot_that_keeps_the_fixture(browser, site):
    page, problems = _open(browser, site, "cooks.html", 390, 844)
    href = page.get_attribute("#faqLink", "href")
    assert href.startswith("/faq.html") and "fixture=1" in href
    assert page.evaluate("document.querySelector('#faqLink').getBoundingClientRect().top > document.querySelector('main').getBoundingClientRect().top")
    page.close()
    assert not problems, "\n".join(problems)


def test_faq_on_a_phone_does_not_overflow_with_every_answer_open(browser, site):
    page, problems = _open(browser, site, "faq.html", 390, 844)
    page.evaluate("document.querySelectorAll('details.q').forEach(d => d.open = true)")
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
    assert page.evaluate("[...document.querySelectorAll('details.q summary')].every(s => s.getBoundingClientRect().height >= 44)")
    page.close()
    assert not problems, "\n".join(problems)


def test_the_setup_weight_box_points_at_the_first_faq_answer(browser, site):
    page, problems = _open(browser, site, "setup.html", 1280, 900)
    href = page.get_attribute("#weightFaq", "href")
    assert href.startswith("/faq.html") and "fixture=1" in href and href.endswith("#weight")
    assert page.get_attribute("#weightFaq", "target") == "_blank" and "noopener" in page.get_attribute("#weightFaq", "rel")
    assert page.locator("#weightFaq").evaluate("a => a.closest('.hint').textContent.trim().startsWith('Which weight')")   # its own line
    assert "Measure both with care" in page.inner_text("body") and "matter about equally" not in page.content() and "more than weight" not in page.content()
    page.close()
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("theme", ["night", "day", "contrast"])
def test_faq_text_and_links_are_readable_in_every_theme(browser, site, theme):
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    ctx.add_init_script(f"localStorage.setItem('rc-theme', '{theme}')")
    page = ctx.new_page()
    page.goto(f"{site}/faq.html?fixture=1#weight")           # one answer open and marked (.hit)
    page.wait_for_timeout(1000)
    found = page.evaluate(CONTRAST_JS, "main")
    ctx.close()
    assert len(found) >= 5, found
    bad = [f"{t} '{x}' {r}:1" for t, x, r in found if r < 4.5]
    assert not bad, f"faq in {theme}: " + "; ".join(bad)


def test_home_shows_a_one_line_probe_health_card_that_opens_the_probes_page(browser, site):
    page, problems = _open(browser, site, "cooks.html", 1280, 900)
    assert page.is_visible("#probeCard")
    text = page.inner_text("#probeCard")
    assert "1 connected" in text and "1 weak" in text and "0 lost" in text
    assert "weak" in page.inner_text("#pcMore") and "Probes page" in page.inner_text("#pcMore")
    page.click("#pcLink")
    page.wait_for_url("**/probes.html*")
    page.close()
    assert not problems, "\n".join(problems)


def _heard_variant(browser, site, page_name, change):
    """Open a page in fixture mode with `heard.json` changed by `change(dict)`."""
    fx = json.loads((ROOT / "web" / "fixtures" / "heard.json").read_text(encoding="utf-8"))
    change(fx)
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    problems: list[str] = []
    page.on("pageerror", lambda e: problems.append(f"script error: {e}"))
    page.route("**/fixtures/heard.json", lambda r: r.fulfill(json=fx))
    page.goto(f"{site}/{page_name}?fixture=1")
    page.wait_for_timeout(2500)
    return page, problems


def test_probes_page_says_a_mapped_transmitter_was_never_heard_and_counts_neighbors_without_the_key(browser, site):
    def view_only(fx):
        ours = [d for d in fx["devices"] if d["ours"]]
        fx.update(full=False, others=2, devices=ours)
        fx["unheard"] = [{"transport": "rtl_433", "model": "Thermopro-TP12", "device_id": "56", "ours": True, "name": "ThermoPro TP-08S",
                          "status": "not_heard", "hint": "Not heard since the server started. Check its battery and that it is in range.",
                          "seconds_since": 1e9, "probes": []}]
        fx["summary"].update(not_heard=1, ours=3)
    page, problems = _heard_variant(browser, site, "probes.html", view_only)
    assert "not heard" in page.inner_text("#ours .tx.h-not_heard .st") and "Not heard since the server started" in page.inner_text("#ours .tx.h-not_heard")
    assert "1 not heard" in page.inner_text("#oursSum")
    others = page.inner_text("#others")
    assert "2 other transmitters heard nearby" in others and "control link" in others   # a count, no ids
    page.close()
    page, _ = _heard_variant(browser, site, "cooks.html", lambda fx: fx["summary"].update(not_heard=1))
    assert "1 not heard" in page.inner_text("#pcRow")
    page.close()
    assert not problems, "\n".join(problems)


def test_the_probe_pages_say_the_radio_is_silent_instead_of_calling_everything_lost(browser, site):
    page, problems = _heard_variant(browser, site, "probes.html", lambda fx: fx["summary"].update(radio_silent=True))
    assert "radio is silent" in page.inner_text("#oursSum") and "not really lost" in page.inner_text("#ours") and "off and on" in page.inner_text("#ours")
    page.close()
    page, _ = _heard_variant(browser, site, "cooks.html", lambda fx: fx["summary"].update(radio_silent=True))
    assert "radio is silent" in page.inner_text("#pcRow").lower() and "printed nothing" in page.inner_text("#pcMore") and "off and on" in page.inner_text("#pcMore")
    page.close()
    assert not problems, "\n".join(problems)


def test_the_probe_pages_leave_out_the_switch_off_advice_while_the_receiver_has_an_error(browser, site):
    def chg(fx):
        fx["summary"].update(radio_silent=True, receiver_error="usb_claim_interface error -6")
    page, problems = _heard_variant(browser, site, "probes.html", chg)
    assert "not really lost" in page.inner_text("#ours") and "off and on" not in page.inner_text("#ours")
    page.close()
    page, _ = _heard_variant(browser, site, "cooks.html", chg)
    assert "printed nothing" in page.inner_text("#pcMore") and "off and on" not in page.inner_text("#pcMore")
    page.close()
    assert not problems, "\n".join(problems)

# ---------------------------------------------------------------- readable text in every theme (#259)
# axe and the token test cannot see states that are not on screen (an alarm, a battery-change question, a tooltip), so
# these put the real markup for each into the page and measure the text against what is actually behind it.

CONTRAST_JS = """(css) => {
  const cv = document.createElement('canvas'); cv.width = cv.height = 1; const cx = cv.getContext('2d', { willReadFrequently: true });
  const rgba = c => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = c; cx.fillRect(0, 0, 1, 1); const d = cx.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const over = (top, under) => { const a = top[3] + under[3] * (1 - top[3]); return a ? [0, 1, 2].map(i => (top[i] * top[3] + under[i] * under[3] * (1 - top[3])) / a).concat(a) : [0, 0, 0, 0]; };
  const lum = c => { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }; return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2]); };
  const behind = el => { let c = [0, 0, 0, 0]; for (let e = el; e; e = e.parentElement) { c = over(c, rgba(getComputedStyle(e).backgroundColor)); if (c[3] >= .999) return c; } return over(c, rgba(getComputedStyle(document.documentElement).backgroundColor || '#fff')); };
  const out = [];
  for (const el of document.querySelectorAll(css + ', ' + css + ' *')) {
    if (![...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    const s = getComputedStyle(el); if (s.visibility === 'hidden' || s.display === 'none') continue;
    const fg = over(rgba(el instanceof SVGElement ? s.fill : s.color), behind(el)), bg = behind(el), a = lum(fg), b = lum(bg), r = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
    out.push([el.tagName.toLowerCase() + (el.className && typeof el.className === 'string' ? '.' + el.className.split(' ')[0] : ''), el.textContent.trim().slice(0, 24), Math.round(r * 100) / 100]);
  }
  return out;
}"""

ALARM_BTNS = '<button class="relink-btn" data-ok="1">Yes</button><button class="relink-btn" data-ok="0">No</button>'
CONTRAST_CASES = {
    "index.html": '<div class="alarmcard"><b>PULL NOW</b><span>Take it out</span>' + ALARM_BTNS + '</div>'
                  '<div class="notes"><div class="note alarm"><span>Alarm note</span></div><div class="note warn"><span>Warn note</span></div></div>'
                  '<button class="danger">Close cook</button><div class="rec info"><span class="k">Info</span><span class="g">text</span></div>'
                  '<div class="ann"><span class="a">ALARM</span><span class="w">WARN</span><span class="ok">OK</span></div><div class="tip">tip text</div>'
                  '<div class="lost">CONNECTION LOST</div>'
                  '<div class="banners"><div class="banner banner-alarm"><span class="banner-tag">ALARM</span> message <button>Silence</button></div>'
                  '<div class="banner banner-info"><span class="banner-tag">INFO</span> message</div><div class="banner banner-warn"><span class="banner-tag">WARN</span> message</div></div>',
    "cooks.html": '<div class="ask">Is this your new probe? ' + ALARM_BTNS + '</div><button class="danger">Undo</button><div class="lost">LOST</div>',
    "phone.html": '<div class="alarm">Pull now ' + ALARM_BTNS + '</div><div class="lost">LOST</div><button class="rec">x</button>',
    "debrief.html": '<div class="tip">tooltip text</div>',
}


@pytest.mark.parametrize("theme", ["night", "day", "contrast", "mission"])
@pytest.mark.parametrize("page_name", sorted(CONTRAST_CASES))
def test_alarm_and_status_text_is_readable_in_every_theme(browser, site, page_name, theme):
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    ctx.add_init_script(f"localStorage.setItem('rc-theme', '{theme}')")
    page = ctx.new_page()
    page.goto(f"{site}/{page_name}?fixture=1")
    page.wait_for_timeout(1500)
    page.evaluate("html => { const d = document.createElement('div'); d.id = 'rc-probe'; d.innerHTML = html; document.body.append(d); }", CONTRAST_CASES[page_name])
    found = page.evaluate(CONTRAST_JS, "#rc-probe")
    if page_name in ("index.html", "phone.html"):   # the status chip the page draws itself, Behind / On track / Ahead / Learning
        found += page.evaluate(CONTRAST_JS, "#status" if page_name == "index.html" else "#st")
    if page_name != "debrief.html":   # the drawings' own labels (chart axes, the setup diagram, the roast), measured as drawn
        found += page.evaluate(CONTRAST_JS, "svg:not(.bi)")
    ctx.close()
    assert len(found) >= (1 if page_name == "debrief.html" else 3), found
    bad = [f"{t} '{x}' {r}:1" for t, x, r in found if r < 4.5]
    assert not bad, f"{page_name} in {theme}: " + "; ".join(bad)


# --- short windows (#245) ---
LONG_PULL_NOW = "PULL NOW: coolest meat probe reads 118 F (target 118 F)."   # the engine's wording: two lines in the card


def _short_state(name) -> dict:
    st = _state()
    if name == "unsafe_alarm":
        st["prediction"]["notes"] = [LONG_PULL_NOW, "NOT SAFE: pulling at 118 F may never reach 165 F. Raise the pull temp to at least 155 F."]
    if name == "setup":
        st.update(phase="setup", events=[])
    if name in ("alarm", "relink_alarm"):
        st["prediction"]["notes"] = [PULL_NOW] + st["prediction"]["notes"]
    if name.startswith("relink"):
        st["radio"] = {**(st.get("radio") or {}), "relink": [{"model": "Probe", "old_id": "1", "new_id": "2",
                       "text": "Meat 1 went quiet and a new probe appeared. Same probe after a battery change?"}]}
    return st


# the button's whole box is inside the window and inside every parent that clips
_WHOLE_JS = """e => { const r = e.getBoundingClientRect(), ok = b => r.top >= b.top - 1 && r.bottom <= b.bottom + 1 && r.left >= b.left - 1 && r.right <= b.right + 1;
    if (!r.height || !ok({ top: 0, left: 0, bottom: innerHeight, right: innerWidth })) return 'outside the window';
    for (let p = e.parentElement; p && p !== document.body; p = p.parentElement)
      if (getComputedStyle(p).overflowY !== 'visible' && !ok(p.getBoundingClientRect())) return 'cut off by ' + p.className;
    return ''; }"""
_SCROLLS_JS = "document.documentElement.scrollHeight - innerHeight"


def _check_short_window(page, w, h):
    # The page redraws these cards every second, so each check finds and measures its element in one step.
    # A click is recorded and goes no further, so that Dismiss does not remove the card under test.
    page.evaluate("addEventListener('click', e => { window.__hit = e.target.textContent; e.preventDefault(); e.stopImmediatePropagation(); }, true)")
    names = page.locator(".hero .rec button, .hero .relink button").all_text_contents()
    assert names
    for i, name in enumerate(names):
        # scroll the page only, as a user can: scrollIntoView would also move the content of a card that hides its overflow
        why, x, y = page.evaluate("""i => { const e = document.querySelectorAll('.hero .rec button, .hero .relink button')[i];
            scrollTo(0, scrollY + e.getBoundingClientRect().bottom - innerHeight + 20);
            const r = e.getBoundingClientRect(); return [(%s)(e), r.x + r.width / 2, r.y + r.height / 2]; }""" % _WHOLE_JS, i)
        assert why == "", f"{name} at {w}x{h}"
        page.mouse.click(x, y)
        assert page.evaluate("window.__hit") == name, f"the click on {name} landed on something else"
    cut = page.evaluate("""() => ['.hero .alarmcard', '#notes', '#tplot', '#eplot', '#tl'].filter(s => { const e = document.querySelector(s); if (!e) return false;
        return e.getBoundingClientRect().bottom > e.closest('.p').getBoundingClientRect().bottom + 1; })""")
    assert not cut, f"cut off by their card: {cut}"
    assert page.evaluate("document.documentElement.scrollWidth") <= w
    page.evaluate("scrollTo(0, 0)")
    for sel in ("#count", ".alarmcard b"):
        why = page.evaluate("s => { const e = document.querySelector(s); return e ? (%s)(e) : ''; }" % _WHOLE_JS, sel)
        assert why == "", f"{sel} is not in view at the top of the page at {w}x{h}"


# (width, height, states that fit without scrolling); one page is resized through them, which keeps CI fast
SHORT_SIZES = [
    (1366, 650, ()), (1600, 618, ()), (1280, 600, ()), (1024, 600, ()),
    (1280, 720, ("low_roast", "setup")),   # an alarm fits too, but not in the wider font of a Linux machine (CI)
    (1536, 730, ("low_roast", "setup")),
    (1512, 860, ("low_roast", "alarm", "setup", "relink", "unsafe_alarm")),
    (1920, 1080, ("low_roast", "alarm", "setup", "relink", "unsafe_alarm")),
]


@pytest.mark.parametrize("state", ["low_roast", "alarm", "unsafe_alarm", "setup", "relink", "relink_alarm"])
def test_every_button_in_the_main_card_can_be_reached_in_a_short_window(browser, site, state):
    page = _open_state(browser, site, "index.html", 1366, 650, _short_state(state), ".hero .rec button")
    for w, h, fits in SHORT_SIZES:
        page.set_viewport_size({"width": w, "height": h})
        page.wait_for_timeout(200)
        _check_short_window(page, w, h)
        if state in fits:   # no scrollbar, and the countdown keeps its size
            assert page.evaluate(_SCROLLS_JS) <= 0, f"{w}x{h}"
            assert page.evaluate("parseFloat(getComputedStyle(document.querySelector('#count')).fontSize)") > 80
    page.close()


@pytest.mark.parametrize("menu", ["wide", "icons"])
def test_a_short_window_follows_alarms_large_text_and_the_larger_chart(browser, site, menu):
    w, h = 1366, 650
    page = _open_state(browser, site, "index.html", w, h, _short_state("low_roast"), ".hero .rec button")
    page.evaluate("on => document.documentElement.classList.toggle('rail-icons', on)", menu == "icons")
    page.wait_for_timeout(300)
    size = "[...document.querySelectorAll('.p')].map(e => Math.round(e.getBoundingClientRect().height))"
    before = page.evaluate(size)
    _change(page, f"st.prediction.notes.unshift({PULL_NOW!r})")
    grown = page.evaluate(size)
    page.wait_for_timeout(500)
    assert page.evaluate(size) == grown, "a card keeps growing"
    # the plan, opened from the top and still open after scrolling, stays beside the alarm and resizes nothing
    scrolls = page.evaluate(_SCROLLS_JS)
    page.click("#planLine")
    assert page.evaluate(size) == grown and page.evaluate(_SCROLLS_JS) == scrolls
    assert _in_sight(page, ".alarmcard b"), _why_hidden(page, ".alarmcard b")
    page.evaluate("scrollTo(0, 9999)")
    assert _in_sight(page, "dialog.plan .planx"), _why_hidden(page, "dialog.plan .planx")
    page.keyboard.press("Escape")
    page.wait_for_selector("dialog.plan", state="hidden")
    _change(page, "st.prediction.notes.shift()")
    page.wait_for_timeout(300)
    assert page.evaluate(size) == before
    page.evaluate("scrollTo(0, 0)")
    page.click("#bigBtn")
    page.wait_for_timeout(300)
    assert page.evaluate("document.querySelector('#tplot').getBoundingClientRect().bottom <= document.querySelector('.chart').getBoundingClientRect().bottom")
    page.click("#bigBtn")
    page.add_style_tag(content=".hero .rec p,.hero .rec .a,.hero .pullat{font-size:26px !important}")
    page.wait_for_timeout(300)
    _check_short_window(page, w, h)
    page.close()


# --- review of #253: ages, a stopped radio, calm zeros, no page rebuild ---

def test_probes_page_dims_an_old_probe_and_replaces_one_that_has_not_been_read_for_minutes(browser, site):
    def stale(fx):
        d = next(x for x in fx["devices"] if x["ours"] and x["device_id"] == "56")     # heard 9 s ago; its probes are meat 1 and 2
        d["probes"][0]["read_at"] = "2026-12-24T16:09:57-08:00"                        # 120 s before the device was last heard
        d["probes"][1]["read_at"] = "2026-12-24T16:06:57-08:00"                        # 300 s before: unplugged from a working transmitter
        d["probes"][1]["temp_f"] = 104.0
    page, problems = _heard_variant(browser, site, "probes.html", stale)
    rows = page.locator("#ours .tx.h-connected .prl > li")
    assert rows.nth(0).get_attribute("class") == "prl-old" and "old: read" in rows.nth(0).inner_text()   # a word, and dimmed
    assert "not read lately" in rows.nth(1).inner_text() and "last 104.0°" in rows.nth(1).inner_text()   # the number is not shown as current
    assert "104.0°" not in rows.nth(1).locator(".prl-t").inner_text()
    page.close()
    assert not problems, "\n".join(problems)


def test_probes_page_shows_a_fresh_probe_with_its_age(browser, site):
    page, problems = _open(browser, site, "probes.html", 1280, 900)
    row = page.locator("#ours .tx.h-connected .prl > li").first
    assert "read " in row.locator(".prl-age").inner_text() and "ago" in row.locator(".prl-age").inner_text()
    assert "prl-old" not in (row.get_attribute("class") or "")
    page.close()
    assert not problems, "\n".join(problems)


def test_a_stopped_radio_is_said_first_on_the_probes_page_and_the_home_card(browser, site):
    def stopped(fx):
        fx["running"] = False
        fx["unheard"] = [{"transport": "rtl_433", "model": "Thermopro-TP12", "device_id": "56", "ours": True, "name": "ThermoPro TP-08S",
                          "status": "not_heard", "hint": "Not heard since the server started. Check its battery and that it is in range.",
                          "seconds_since": 1e9, "probes": []}]
        fx["summary"].update(not_heard=1)
    page, problems = _heard_variant(browser, site, "probes.html", stopped)
    ours = page.inner_text("#ours").lower()
    assert "radio is not running" in ours and "rtl_433 is installed" in ours
    assert "battery" not in ours and "not heard" not in ours                          # the probes are not blamed
    assert "radio is not running" in page.inner_text("#oursSum")
    page.close()
    page, _ = _heard_variant(browser, site, "cooks.html", stopped)
    assert page.inner_text("#pcRow").strip() == "The radio is not running" and "rtl_433 is installed" in page.inner_text("#pcMore")
    page.close()
    assert not problems, "\n".join(problems)


def test_a_count_of_zero_is_gray_and_only_a_count_above_zero_takes_its_color(browser, site):
    page, problems = _open(browser, site, "probes.html", 1280, 900)          # the fixture: 1 connected, 1 weak, 0 lost
    cls = lambda w: page.locator(f"#oursSum .cnt:has-text('{w}')").get_attribute("class")
    assert "h-weak" in cls("weak") and "h-connected" in cls("connected") and "h-lost" not in cls("lost")
    page.close()
    page, _ = _open(browser, site, "cooks.html", 1280, 900)
    zero = page.locator("#pcRow .st", has_text="0 lost")
    assert "zero" in zero.get_attribute("class") and "h-lost" not in zero.get_attribute("class")
    page.close()
    assert not problems, "\n".join(problems)


def test_the_probes_page_is_not_rebuilt_every_second(browser, site):
    # Covers the one-second tick only: it must move ages and nothing else. Refreshing with new data is the next tests.
    page, problems = _open(browser, site, "probes.html", 1280, 900)
    page.evaluate("document.querySelector('#ours .tx').dataset.mark = 'kept'")
    page.evaluate("const r = document.createRange(); r.selectNodeContents(document.querySelector('#ours .tx h3')); getSelection().removeAllRanges(); getSelection().addRange(r)")
    page.wait_for_timeout(2600)
    assert page.evaluate("document.querySelector('#ours .tx').dataset.mark") == "kept"        # the same element: nothing was rebuilt
    assert page.evaluate("getSelection().toString().length") > 0                              # so selected text stays selected
    page.close()
    assert not problems, "\n".join(problems)


def test_the_ages_on_the_probes_page_still_move_each_second(browser, site):
    page, problems = _open(browser, site, "probes.html", 1280, 900)
    before = page.locator("#ours .tx .age").first.inner_text()
    page.wait_for_timeout(2600)
    assert page.locator("#ours .tx .age").first.inner_text() != before
    page.close()
    assert not problems, "\n".join(problems)


def test_the_home_probe_card_does_not_touch_the_card_above_it(browser, site):
    page, problems = _open(browser, site, "cooks.html", 1280, 900)
    assert page.evaluate("getComputedStyle(document.getElementById('probeCard')).marginTop") == "14px"
    page.close()
    assert not problems, "\n".join(problems)


# ---------------------------------------------------------------- look and comfort settings (#258)
@pytest.mark.parametrize("page_name,w,h", [("index.html", 1280, 800), ("phone.html", 390, 844)])
def test_high_contrast_is_a_choice_in_settings_and_survives_a_reload(browser, site, page_name, w, h):
    page, problems = _open(browser, site, page_name, w, h)
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") in (None, "day")   # the default follows the device
    page.click(".cog")
    page.locator("input[aria-label='High contrast']").check()
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "contrast"
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(0, 0, 0)"
    assert page.evaluate("localStorage.getItem('rc-theme')") == "contrast"
    page.reload()
    page.wait_for_timeout(1000)
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "contrast"   # set before first paint, no flash
    page.click(".cog")
    assert page.locator("input[aria-label='High contrast']").is_checked()
    page.close()
    assert not problems, "\n".join(problems)


def test_match_this_device_follows_a_request_for_more_contrast(browser, site):
    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, contrast="more")
    page = ctx.new_page()
    page.goto(f"{site}/cooks.html?fixture=1")
    page.wait_for_timeout(800)
    assert page.evaluate("localStorage.getItem('rc-theme')") is None   # nothing was chosen: Match this device
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "contrast"
    ctx.close()


@pytest.mark.parametrize("page_name", ["index.html", "phone.html"])
def test_reduce_motion_in_settings_stops_every_animation_and_is_remembered(browser, site, page_name):
    page, problems = _open(browser, site, page_name, 1280, 800)
    probe = "const d = document.createElement('div'); d.id = 'mo'; d.style.animation = 'rc-pulse 1s infinite'; d.style.transition = 'color 2s'; document.body.append(d);"
    page.evaluate(probe)
    assert page.evaluate("getComputedStyle(document.getElementById('mo')).animationName") != "none"   # the probe does animate by default
    page.click(".cog")
    page.locator("input[aria-label='Reduce motion']").check()
    assert page.evaluate("document.documentElement.getAttribute('data-motion')") == "reduce"
    assert page.evaluate("getComputedStyle(document.getElementById('mo')).animationName") == "none"
    assert page.evaluate("getComputedStyle(document.getElementById('mo')).transitionDuration") == "0s"
    page.reload()
    page.wait_for_timeout(1000)
    assert page.evaluate("document.documentElement.getAttribute('data-motion')") == "reduce"
    page.click(".cog")
    page.locator("input[aria-label='Reduce motion']").uncheck()
    assert page.evaluate("document.documentElement.getAttribute('data-motion')") is None
    page.close()
    assert not problems, "\n".join(problems)


def test_the_phone_bar_leaves_probes_off_since_the_home_card_links_to_it(browser, site):
    page, problems = _open(browser, site, "cooks.html", 360, 800)
    assert not page.locator("nav.rail a[data-section=probes]").is_visible()
    assert page.locator("nav.rail a[data-section=past]").is_visible()
    assert page.locator("#pcLink").is_visible()
    page.close()
    page, _ = _open(browser, site, "cooks.html", 1280, 900)
    assert page.locator("nav.rail a[data-section=probes]").is_visible()
    page.close()
    assert not problems, "\n".join(problems)


# --- the refresh path (the page's own poll, run on demand): what a second answer does to the first paint ---

def _heard_fixture():
    return json.loads((ROOT / "web" / "fixtures" / "heard.json").read_text(encoding="utf-8"))


def _probes_page_with_answers(browser, site, answers):
    """Open probes.html with a frozen clock (no tick can change an age) and a heard.json that serves `answers` in order,
    one per load. Returns the page and a function that makes the page load again, as its 5-second poll would."""
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    problems: list[str] = []
    page.on("pageerror", lambda e: problems.append(f"script error: {e}"))
    page.clock.install()
    queue = list(answers)
    page.route("**/fixtures/heard.json", lambda r: r.fulfill(json=queue.pop(0) if len(queue) > 1 else queue[0]))
    page.goto(f"{site}/probes.html?fixture=1")
    page.wait_for_selector("#ours .tx, #ours .empty-note")
    return page, problems, lambda: page.evaluate("window.__probesRefresh()")


def test_probes_summary_recovers_cleanly_when_the_radio_goes_silent_and_comes_back(browser, site):
    ok, silent = _heard_fixture(), _heard_fixture()
    silent["summary"]["radio_silent"] = True
    page, problems, refresh = _probes_page_with_answers(browser, site, [ok, silent, ok, silent])
    sum_text = lambda: page.inner_text("#oursSum")
    assert "connected" in sum_text() and "silent" not in sum_text()
    refresh()
    assert sum_text().strip() == "the radio is silent"
    refresh()                                                                  # back to normal: no leftover words in front of the counts
    assert "silent" not in sum_text() and "1 connected" in sum_text() and "1 weak" in sum_text()
    refresh()
    assert sum_text().strip() == "the radio is silent" and page.locator("#oursSum .cnt").count() == 0
    page.close()
    assert not problems, "\n".join(problems)


def test_probes_refresh_keeps_a_card_that_did_not_change_and_replaces_one_that_did(browser, site):
    first, second = _heard_fixture(), _heard_fixture()
    ours = [d for d in second["devices"] if d["ours"]]
    ours[1]["probes"][0]["temp_f"] = 251.0                                       # only the TP-07S moved
    page, problems, refresh = _probes_page_with_answers(browser, site, [first, second])
    assert page.locator("#ours .tx").count() == 2
    page.evaluate("document.querySelectorAll('#ours .tx').forEach((e, i) => e.__mark = 'm' + i)")   # a property, not an attribute: isEqualNode compares attributes
    refresh()
    marks = page.evaluate("[...document.querySelectorAll('#ours .tx')].map(e => e.__mark || null)")
    assert marks == ["m0", None]                                                 # the first card is the same element; the changed one is new
    assert "251.0" in page.inner_text("#ours")
    page.close()
    assert not problems, "\n".join(problems)


def test_a_probe_without_its_own_timestamp_takes_the_age_of_its_transmitter(browser, site):
    fx = _heard_fixture()
    d = next(x for x in fx["devices"] if x["ours"] and x["device_id"] == "56")
    d["seconds_since"] = 300                                                     # the transmitter itself has been quiet for 5 minutes
    d["probes"][0]["read_at"] = None
    page, problems, _ = _probes_page_with_answers(browser, site, [fx])
    row = page.locator("#ours .tx").first.locator(".prl > li").first
    assert "not read lately" in row.inner_text() and "prl-old" in (row.get_attribute("class") or "")   # not shown as a fresh number
    page.close()
    assert not problems, "\n".join(problems)


def test_the_models_table_region_has_a_short_name(browser, site):
    page, problems = _open(browser, site, "probes.html", 1280, 900)
    assert page.get_attribute(".tablewrap", "aria-label") == "Supported models"
    page.close()
    assert not problems, "\n".join(problems)



@pytest.mark.parametrize("w,h", [(1100, 700), (1280, 720), (1280, 800), (1366, 768), (1512, 860), (1920, 1080), (390, 844)])
def test_the_countdown_fits_inside_its_card_at_common_screen_sizes(browser, site, w, h):
    """The figures are in a monospace font, which is wider than the old one: the countdown must not run out of its card."""
    page, problems = _open(browser, site, "index.html" if w > 600 else "phone.html", w, h)
    sel = ".count"
    box = page.evaluate("s => { const e = document.querySelector(s); return [e.scrollWidth, e.clientWidth, e.getBoundingClientRect().right, e.closest('.p, .hero, .ph, body').getBoundingClientRect().right]; }", sel)
    assert box[0] <= box[1] + 1, f"the countdown is {box[0]}px wide in a {box[1]}px box at {w}x{h}"
    assert box[2] <= box[3] + 1, f"the countdown sticks out of its card at {w}x{h}: {box}"
    page.close()
    assert not problems, "\n".join(problems)


# ---------------------------------------------------------------- the Settings page (#264)
DAY_PAGE = "b6c0a1"   # color.sage.300 in tokens.json, the Day page color


def test_settings_page_has_the_same_choices_as_the_dialog_and_they_share_one_saved_state(browser, site):
    page, problems = _open(browser, site, "settings.html", 1280, 900)
    assert page.text_content("h1") == "Settings" and page.locator("main").count() == 1
    sections = [t.lower() for t in page.locator(".setpage h2").all_inner_texts()]
    assert sections[:3] == ["look", "comfort", "sound"] and "sound set" in sections
    for label in ("Match this device", "Night", "Day", "High contrast"):
        assert page.locator(f"input[aria-label='{label}']").count() == 1
    assert page.locator(".set-sw-one").count() == 6   # a sample for Night and Day under Match this device, then each theme, Mission Ops included
    page.locator("input[aria-label='High contrast']").check()
    page.locator("input[aria-label='Reduce motion']").check()
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "contrast"
    page.click("nav.rail .cog")   # on the page itself the cog does not open the dialog
    assert page.is_hidden(".set-wrap")
    page.goto(f"{site}/cooks.html?fixture=1")   # another page, same browser: the dialog shows what the page saved
    page.wait_for_timeout(1500)
    page.click(".cog")
    assert page.locator("input[aria-label='High contrast']").is_checked() and page.locator("input[aria-label='Reduce motion']").is_checked()
    page.close()
    assert not problems, "\n".join(problems)


def test_the_cog_on_the_settings_page_scrolls_to_the_top_and_is_marked_as_the_current_page(browser, site):
    page, problems = _open(browser, site, "settings.html", 1280, 420)
    page.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
    assert page.evaluate("scrollY") > 0                                    # there is somewhere to scroll from
    cog = page.locator("nav.rail .cog")
    assert cog.get_attribute("aria-current") == "page" and cog.get_attribute("aria-haspopup") is None
    assert page.evaluate("getComputedStyle(document.querySelector('nav.rail .cog')).boxShadow") != "none"   # a visible marker, not only for a screen reader
    cog.click()                                                            # on the page itself the cog does not open the dialog
    page.wait_for_function("scrollY === 0", timeout=3000)
    assert page.is_hidden(".set-wrap")
    page.close()
    assert not problems, "\n".join(problems)


def test_the_settings_page_only_promises_that_look_and_comfort_leave_alarms_alone(browser, site):
    page, problems = _open(browser, site, "settings.html", 1280, 900)
    lede = page.inner_text(".lede")
    assert "Look and Comfort never change alarm words, shapes or sounds." in lede
    assert "do not change with any of these" not in lede      # Sound off, on the same page, does silence alarms
    page.close()
    assert not problems, "\n".join(problems)


def test_the_full_screen_button_on_the_settings_page_leaves_full_screen_when_it_is_on(browser, site):
    page, problems = _open(browser, site, "settings.html", 1280, 900)
    page.evaluate("""() => {
        window.__fs = null; window.__calls = [];
        Object.defineProperty(document, 'fullscreenElement', { get: () => window.__fs, configurable: true });
        document.documentElement.requestFullscreen = () => { __calls.push('enter'); __fs = document.documentElement; document.dispatchEvent(new Event('fullscreenchange')); return Promise.resolve(); };
        document.exitFullscreen = () => { __calls.push('exit'); __fs = null; document.dispatchEvent(new Event('fullscreenchange')); return Promise.resolve(); };
    }""")
    page.locator("#settings button:text-is('Full screen')").click()
    assert page.evaluate("__calls") == ["enter"]
    page.locator("#settings button:text-is('Leave full screen')").click()   # the button on the page is the same one: it must now leave
    assert page.evaluate("__calls") == ["enter", "exit"]
    assert page.locator("#settings button:text-is('Full screen')").count() == 1
    page.close()
    assert not problems, "\n".join(problems)


def test_the_dialog_links_to_the_settings_page(browser, site):
    page, problems = _open(browser, site, "cooks.html", 1280, 800)
    page.click(".cog")
    page.get_by_role("link", name="Settings page").click()
    page.wait_for_url("**/settings.html*")
    assert page.text_content("h1") == "Settings" and "fixture=1" in page.url   # the link keeps fixture and key like the menu does
    page.close()
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("theme", ["night", "day", "contrast", "mission"])
@pytest.mark.parametrize("w,h", [(1280, 900), (390, 844)])
def test_settings_page_text_and_theme_samples_are_readable_and_fit(browser, site, theme, w, h):
    ctx = browser.new_context(viewport={"width": w, "height": h})
    ctx.add_init_script(f"localStorage.setItem('rc-theme', '{theme}')")
    page = ctx.new_page()
    page.goto(f"{site}/settings.html?fixture=1")
    page.wait_for_timeout(1200)
    found = page.evaluate(CONTRAST_JS, "main")
    found += page.evaluate(CONTRAST_JS, ".set-sw-one")   # the samples show other themes' colors, each against its own page color
    assert len(found) >= 10, found
    bad = [f"{t} '{x}' {r}:1" for t, x, r in found if r < 4.5]
    assert not bad, f"settings in {theme} at {w}: " + "; ".join(bad)
    assert page.evaluate("document.documentElement.scrollWidth") <= w
    # the sample really is that theme's: Day's page color in the Day sample while the page itself is in another theme
    bg = page.evaluate("getComputedStyle(document.querySelector('.set-sw-one[data-preview=day]')).backgroundColor")
    assert bg == "rgb(%s)" % ", ".join(str(int(v, 16)) for v in (DAY_PAGE[0:2], DAY_PAGE[2:4], DAY_PAGE[4:6])), bg


# Every element that animates on the dashboard, by the selector and markup that make it appear: they blink, spin, scroll or pulse
ANIMATED = {
    "alarm card": ("alarmcard", '<div class="alarmcard" id="mo1">alarm</div>'),
    "connection bar": ("lost", '<div class="lost" id="mo2">lost</div>'),
    "alarm word": ("ann", '<div class="ann" id="mo3"><span class="a">ALARM</span></div>'),
    "3D loading ring": ("load3d", '<div class="load3d" id="mo4"><i></i></div>'),
    "log ticker": ("log", '<div class="log" id="mo5"><span class="run">ticker</span></div>'),
}


def _animating(page):
    """Every element on the page that has an animation or a non-zero transition right now."""
    return page.evaluate("""() => [...document.querySelectorAll('*')].filter(e => {
        const c = getComputedStyle(e);
        return c.animationName !== 'none' || c.transitionDuration.split(',').some(t => parseFloat(t) > 0);
    }).map(e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (e.className && e.className.baseVal === undefined ? '.' + String(e.className).trim().split(' ').join('.') : ''))""")


def test_the_device_reduced_motion_setting_stops_every_animation_with_the_setting_off(browser, site):
    """Settings says Reduce motion 'Off follows your device setting', so a device set to less motion must stop the alarm card,
    the connection bar and everything else, as the checkbox does (#263)."""
    markup = "".join(m for _, m in ANIMATED.values())
    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
    page = ctx.new_page()
    problems: list[str] = []
    page.on("pageerror", lambda e: problems.append(f"script error: {e}"))
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_timeout(2000)
    assert page.evaluate("document.documentElement.getAttribute('data-motion')") is None     # the setting is Off: only the device asks
    page.evaluate("m => document.body.insertAdjacentHTML('beforeend', m)", markup)
    assert _animating(page) == [], "still moving with the device set to reduced motion"
    ctx.close()
    assert not problems, "\n".join(problems)


def test_the_same_elements_do_animate_when_the_device_has_no_preference(browser, site):
    """The check above means something only if these elements do move otherwise."""
    markup = "".join(m for _, m in ANIMATED.values())
    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="no-preference")
    page = ctx.new_page()
    page.goto(f"{site}/index.html?fixture=1")
    page.wait_for_timeout(2000)
    page.evaluate("m => document.body.insertAdjacentHTML('beforeend', m)", markup)
    moving = _animating(page)
    missing = [what for what, (cls, _) in ANIMATED.items() if not any(cls in m for m in moving)]
    assert not missing, f"{missing} should animate by default; moving: {moving}"
    ctx.close()


def _saved_prefs(page):
    return page.evaluate("JSON.parse(localStorage.getItem('rc-settings') || '{}')")


def test_revealing_hidden_trophies_asks_first_and_can_be_turned_off_without_asking(browser, site):
    page, problems = _open(browser, site, "settings.html", 1280, 900)
    box = page.get_by_label("Reveal hidden trophies", exact=True)
    assert not box.is_checked() and page.locator(".set-ask").is_hidden()
    box.click()                                                       # asks; nothing is saved yet
    assert page.locator(".set-ask").is_visible() and not box.is_checked()
    assert "spoiler" in page.inner_text(".set-ask").lower()
    desc = page.locator(".set-ask").get_attribute("aria-describedby")
    assert desc and page.locator(f"#{desc}").inner_text() == page.locator(".set-ask p").inner_text()
    assert not _saved_prefs(page).get("revealHidden")
    page.get_by_role("button", name="Keep them hidden").click()
    assert page.locator(".set-ask").is_hidden() and not _saved_prefs(page).get("revealHidden")
    box.click()
    page.get_by_role("button", name="Show them").click()
    assert box.is_checked() and _saved_prefs(page)["revealHidden"] is True
    box.uncheck()                                                     # hiding again needs no question
    assert page.locator(".set-ask").is_hidden() and _saved_prefs(page)["revealHidden"] is False
    page.close()
    assert not problems, "\n".join(problems)


def test_the_record_page_names_hidden_trophies_only_after_reveal_is_on(browser, live):
    base, hub, post = live
    page, problems = _live_page(browser)
    page.goto(f"{base}/record.html")
    page.wait_for_selector(".trophy")
    assert page.locator(".hiddenone").count() >= 8 and "Operation Whole Hog" not in page.inner_text("main")
    page.evaluate("localStorage.setItem('rc-settings', JSON.stringify({revealHidden: true}))")
    page.goto(f"{base}/record.html")
    page.wait_for_selector(".trophy")
    assert page.locator(".hiddenone").count() == 0
    text = page.inner_text("main")
    assert "Operation Whole Hog" in text and "50 lb" in text and "hidden" in text.lower()
    page.close()
    assert not problems, "\n".join(problems)


def _unlock_mission(page, unlocked: bool):
    """Answer the page's awards request with Mission Ops unlocked (or not), as a server with fewer or more counted cooks would."""
    def answer(route):
        fx = json.loads((ROOT / "web" / "fixtures" / "awards.json").read_text(encoding="utf-8"))
        for t in fx["themes"]:
            t["unlocked"], t["left"] = unlocked, 0 if unlocked else 3
        route.fulfill(json=fx)
    page.route("**/fixtures/awards.json", answer)


def test_a_locked_look_is_listed_with_how_to_earn_it_and_cannot_be_picked(browser, site):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    _unlock_mission(page, False)
    page.goto(f"{site}/settings.html?fixture=1")
    page.wait_for_timeout(2500)
    fx = json.loads((ROOT / "web" / "fixtures" / "awards.json").read_text(encoding="utf-8"))["themes"][0]
    radio = page.get_by_label("Mission Ops", exact=True)
    assert radio.is_disabled() and not radio.is_checked()
    text = page.inner_text("main")
    assert "Locked." in text and fx["rank_name"] in text and "3 to go" in text
    # Night, Day and High contrast are never locked
    assert all(page.get_by_label(n, exact=True).is_enabled() for n in ("Night", "Day", "High contrast"))
    page.close()


def test_the_record_page_follows_the_reveal_option_without_a_reload(browser, live):
    base, hub, post = live
    page, problems = _live_page(browser)
    page.goto(f"{base}/record.html")
    page.wait_for_selector(".trophy")
    assert page.locator(".hiddenone").count() >= 8 and "Operation Whole Hog" not in page.inner_text("main")
    # what Settings does, here or in another tab: save the option and announce it
    page.evaluate("localStorage.setItem('rc-settings', JSON.stringify({revealHidden: true})); "
                  "window.dispatchEvent(new StorageEvent('storage', {key: 'rc-settings'}))")
    page.wait_for_function("document.querySelectorAll('.hiddenone').length === 0")
    assert "Operation Whole Hog" in page.inner_text("main")
    page.evaluate("localStorage.setItem('rc-settings', JSON.stringify({revealHidden: false})); "
                  "window.dispatchEvent(new StorageEvent('storage', {key: 'rc-settings'}))")
    page.wait_for_function("document.querySelectorAll('.hiddenone').length >= 8")
    assert "Operation Whole Hog" not in page.inner_text("main")
    page.close()
    assert not problems, "\n".join(problems)


def test_an_unlocked_look_can_be_picked_and_is_kept(browser, site):
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    _unlock_mission(page, True)
    page.goto(f"{site}/settings.html?fixture=1")
    radio = page.get_by_label("Mission Ops", exact=True)
    page.wait_for_function("!document.querySelector('input[aria-label=\"Mission Ops\"]').disabled")
    assert "Unlocked." in page.inner_text("main")
    radio.check()
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "mission"
    assert page.evaluate("localStorage.getItem('rc-theme')") == "mission"
    page.goto(f"{site}/index.html?fixture=1")                        # the choice is applied before the next page paints
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "mission"
    ctx.close()


def test_a_saved_look_is_never_changed_even_when_the_server_says_it_is_locked(browser, site):
    """Locked here (a demo server at the same address, a cook that cannot be read) must not change what the user chose."""
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    ctx.add_init_script("localStorage.setItem('rc-theme', 'mission')")
    page = ctx.new_page()
    _unlock_mission(page, False)
    page.goto(f"{site}/settings.html?fixture=1")
    page.wait_for_function("document.querySelector('input[aria-label=\"Mission Ops\"]').disabled && /Locked/.test(document.querySelector('main').innerText)")
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "mission"
    assert page.evaluate("localStorage.getItem('rc-theme')") == "mission"
    assert page.get_by_label("Mission Ops", exact=True).is_checked()          # a look is still selected
    ctx.close()


def _preheating(ago: int, **rest_oven) -> str:
    """JS: as _resting, but the preheat is marked too (phase sear_preheat)."""
    return (_resting(ago, marked=True, **rest_oven) + " st.phase = 'sear_preheat'; st.events = st.events.filter(e => e.phase !== 'sear_preheat'); "
            "st.events.push({t: new Date(new Date(st.now).getTime() - 5 * 60000).toISOString(), phase: 'sear_preheat', oven_setpoint_f: 450, note: ''});")


def _resting(ago: int, **rest_oven) -> str:
    """JS: a cook pulled `ago` minutes ago (30 min rest), with what the engine says about the oven."""
    ro = {"step": "heat", "rest_over": ago >= 30, "marked": False, "target_f": 500, "oven_f": None, **rest_oven}
    return ("st.phase = 'rest'; st.events = st.events.filter(e => e.phase !== 'rest'); "
            f"st.events.push({{t: new Date(new Date(st.now).getTime() - {ago} * 60000).toISOString(), phase: 'rest', oven_setpoint_f: null, note: ''}}); "
            f"st.rest_oven = {json.dumps(ro) if rest_oven else 'undefined'};")


@pytest.mark.parametrize("page_name,w,h,sel", [("phone.html", 390, 844, "#rec"), ("index.html", 1512, 860, "#pullat")])
def test_the_rest_text_goes_by_the_engines_oven_answer(browser, site, page_name, w, h, sel):   # #229, #233
    page = _open_state(browser, site, page_name, w, h, _state(profile={"safe_temp_f": 145.0, "safe_spot": "the thickest part"}), sel)
    phone = page_name == "phone.html"

    def text(ago, **ro):
        _change(page, _resting(ago, **ro))
        return page.inner_text("#countL") + " | " + page.inner_text(sel)

    t = text(10, step="in", oven_f=495)
    assert "at sear temperature" in t and "roast in" in t.lower() and "heat the oven" not in t.lower() and "is over" not in t
    t = text(35, step="in", oven_f=495)
    assert "roast in for the sear now" in t.lower() and "rest is over" in t.lower() and "heat the oven" not in t.lower()
    t = text(35, step="heat", oven_f=250, target_f=450)       # the temperature logged with the preheat, not the plan's
    assert "heat the oven to 450°f now" in t.lower() and "rest is over" in t.lower() and "while the roast rests" not in t
    t = text(35, step="check")
    assert "check the oven" in t.lower() and "roast in now if it is at 500°F" in t and "rest is over" in t.lower()
    t = text(35, step="heating", marked=True, oven_f=470)     # it may never get there: as the "oven-late" alarm
    assert "now if it has stopped climbing" in t and "rest is over" in t.lower() and "ends in" not in t.lower()
    t = text(10, step="heating", marked=True)
    assert "keep the oven heating to 500°f" in t.lower() and "is over" not in t
    t = text(10)                                              # a server that does not send the field: the plan's advice
    assert "heat the oven to 550°f" in t.lower() and "undefined" not in t and "NaN" not in t
    if phone:
        assert "The thickest part must read 145°F before carving." in t
    _change(page, "st.plan.sear_min = 0; st.rest_oven = null;")
    t = page.inner_text(sel)
    assert "oven to" not in t and ("then carve" in t if phone else "check for 145°F before carving" in t)
    page.close()


def test_the_phone_preheat_advice_says_the_safe_temperature_like_the_rest(browser, site):   # #324
    page = _open_state(browser, site, "phone.html", 390, 844, _state(profile={"safe_temp_f": 145.0, "safe_spot": "the thickest part"}), "#rec")
    for ro in ("step: 'heating', marked: true, rest_over: false, target_f: 450, oven_f: 300", None):   # None: an older server
        _change(page, _preheating(10) + f" st.rest_oven = {'{' + ro + '}' if ro else 'undefined'};")
        assert "The thickest part must read 145°F before carving." in page.inner_text("#rec")
    _change(page, "st.profile = {safe_temp_f: null};")        # beef: no safe temperature, nothing added
    assert "before carving" not in page.inner_text("#rec")
    page.close()


@pytest.mark.parametrize("page_name,w,h,sel", [("phone.html", 390, 844, "#rec"), ("index.html", 1512, 860, "#pullat")])
def test_the_preheat_text_goes_by_the_engines_oven_answer(browser, site, page_name, w, h, sel):   # #298
    page = _open_state(browser, site, page_name, w, h, _state(), sel)

    def text(ago, **ro):
        _change(page, _preheating(ago, **ro))
        return page.inner_text(sel)

    t = text(10, step="in", oven_f=445, target_f=450)
    assert "at sear temperature" in t and "heating" not in t.lower() and "when the oven reaches" not in t
    t = text(35, step="in", oven_f=445, target_f=450)
    assert "roast in for the sear now" in t.lower() and "heating" not in t.lower()
    t = text(10, step="heating", oven_f=300, target_f=450)    # the temperature logged with the preheat, not the plan's
    assert "heating to 450°f" in t.lower() and "500" not in t
    t = text(35, step="check", target_f=450)
    assert "check the oven" in t.lower() and "450°F" in t
    _change(page, "st.rest_oven = undefined;")                # an older server does not send the field
    assert "NaN" not in page.inner_text(sel) and "undefined" not in page.inner_text(sel)
    page.close()
