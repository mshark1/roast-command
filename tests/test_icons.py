"""The icon set (web/js/icons.js, web/icons) fits the app: theme colors, the app's cuts, and a favicon on every page in web/."""
import json
import re
from pathlib import Path

import pytest

from roastcmd.profiles import CUTS

WEB = Path(__file__).resolve().parents[1] / "web"
JS = (WEB / "js" / "icons.js").read_text(encoding="utf-8")
ICONS_JS, CUTS_JS = JS.split("export const CUTS", 1)
PAGES = sorted(p for p in WEB.glob("*.html"))
COLORS = json.loads((WEB / "tokens" / "tokens.json").read_text(encoding="utf-8"))["color"]

# The core tokens each file in web/icons is drawn with. These files cannot read the page's CSS variables.
APP_ICON = {"black", "red.700", "phosphor.500", "phosphor.600", "phosphor.300"}   # page, first cell, lit cells, dim cells, roast
FILE_TOKENS = {
    "app-icon.svg": APP_ICON,
    "app-icon-maskable.svg": APP_ICON,
    "favicon.svg": {"black", "red.700", "phosphor.500"},
}


def test_icons_have_no_color_of_their_own():
    """A fixed color would not follow Night, Day and High contrast."""
    assert set(re.findall(r'fill="([^"]+)"', JS)) <= {"currentColor", "none"}
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", JS)


def _token(name):
    node = COLORS
    for part in name.split("."):
        node = node[part]
    return node["$value"].lower()


def test_every_standalone_icon_has_its_tokens_listed():
    assert {p.name for p in (WEB / "icons").glob("*.svg")} == set(FILE_TOKENS)


@pytest.mark.parametrize("name", FILE_TOKENS)
def test_standalone_icons_use_exactly_their_token_colors(name):
    """A token change fails here instead of leaving the app icon and favicon behind."""
    svg = (WEB / "icons" / name).read_text(encoding="utf-8")
    used = {c.lower() for c in re.findall(r'(?<=fill=")[^"]+|(?<=stroke=")[^"]+|#[0-9a-fA-F]{3,8}\b', svg)}
    assert used == {_token(t) for t in FILE_TOKENS[name]}, "recolor the SVG, then redraw the PNG and ICO files (docs/DESIGN_SYSTEM.md, Icons)"


def test_cut_pictures_are_named_by_real_cut_ids():
    drawn = set(re.findall(r"^  (\w+): 'M", CUTS_JS, re.M))
    assert drawn and drawn <= set(CUTS)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_every_page_has_a_favicon_that_exists(page):
    links = re.findall(r'<link rel="(?:apple-touch-)?icon" href="([^"]+)"', page.read_text(encoding="utf-8"))
    assert len(links) == 3
    assert [h for h in links if not (page.parent / h).is_file()] == []
