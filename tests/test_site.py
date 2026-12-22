"""The landing page (site/): it builds into one folder and everything it points at is in it."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _build(tmp_path: Path) -> Path:
    spec = importlib.util.spec_from_file_location("site_build", ROOT / "site" / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.build(tmp_path / "_site")


def test_every_local_file_the_page_names_is_in_the_build(tmp_path):
    out = _build(tmp_path)
    html = (out / "index.html").read_text(encoding="utf-8")
    refs = re.findall(r'(?:src|href)="([^"#:]+?)"', html)          # relative links only: no scheme, no anchor
    refs = [r for r in refs if not r.startswith(("data", "http"))]
    assert "site.css" in refs and "screens/index-live.png" in refs
    for r in refs:
        assert (out / r).is_file(), r


def test_the_viewer_cuts_use_models_that_are_built_and_that_the_dashboard_has(tmp_path):
    out = _build(tmp_path)
    js = (out / "site.js").read_text(encoding="utf-8")
    files = re.findall(r"(?:glb|json): '([^']+)'", js)
    assert len(files) == 12
    for f in files:
        assert (out / f).is_file(), f
    looks = (ROOT / "web" / "js" / "looks.js").read_text(encoding="utf-8")
    for f in files:   # the same files as the dashboard's table (which names them with a leading slash)
        assert "/" + f in looks, f
    assert (out / "roast3d" / "roast3d.js").is_file() and (out / "vendor" / "three" / "LICENSE").is_file()
    assert (out / ".nojekyll").is_file()


def test_the_build_leaves_out_what_the_page_does_not_use(tmp_path):
    out = _build(tmp_path)
    assert not (out / "roast3d" / "screens").exists() and not (out / "roast3d" / "demo.html").exists()
    assert not list(out.rglob("*.md"))
