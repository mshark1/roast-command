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
    ("debrief.html", 1440, 900),
    ("debrief.html", 390, 844),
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
