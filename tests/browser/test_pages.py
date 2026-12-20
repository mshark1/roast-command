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
import os
import threading
from functools import partial
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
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


@pytest.fixture(scope="module")
def site():
    handler = partial(_Handler, directory=str(ROOT / "web"))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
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
    ("sounds.html", 1280, 900),
]


def _open(browser, site, page_name, w, h):
    page = browser.new_page(viewport={"width": w, "height": h})
    problems: list[str] = []
    page.on("pageerror", lambda e: problems.append(f"script error: {e}"))
    page.on("console", lambda m: problems.append(f"console error: {m.text}") if m.type == "error" else None)
    page.on("response", lambda r: problems.append(f"{r.status} {r.url}") if r.status >= 400 and not r.url.endswith("favicon.ico") else None)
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
    # each level carries a word, not only a colour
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
