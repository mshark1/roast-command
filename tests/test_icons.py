"""The icon set (web/js/icons.js, web/icons) fits the app: theme colors, the app's cuts, and a favicon on every page in web/."""
import re
from pathlib import Path

import pytest

from roastcmd.profiles import CUTS

WEB = Path(__file__).resolve().parents[1] / "web"
JS = (WEB / "js" / "icons.js").read_text(encoding="utf-8")
ICONS_JS, CUTS_JS = JS.split("export const CUTS", 1)
PAGES = sorted(p for p in WEB.glob("*.html"))


def test_icons_have_no_color_of_their_own():
    """A fixed color would not follow Night, Day and High contrast."""
    assert set(re.findall(r'fill="([^"]+)"', JS)) <= {"currentColor", "none"}
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", JS)


def test_cut_pictures_are_named_by_real_cut_ids():
    drawn = set(re.findall(r"^  (\w+): 'M", CUTS_JS, re.M))
    assert drawn and drawn <= set(CUTS)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_every_page_has_a_favicon_that_exists(page):
    links = re.findall(r'<link rel="(?:apple-touch-)?icon" href="([^"]+)"', page.read_text(encoding="utf-8"))
    assert len(links) == 3
    assert [h for h in links if not (page.parent / h).is_file()] == []
