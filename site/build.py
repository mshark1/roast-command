"""Assemble the landing page into `_site/`: `python site/build.py [OUT]`.

The page needs the 3D viewer, the models and a few screenshots from elsewhere in the repo. They are copied
into one folder at build time instead of being kept twice, so the page always shows the models the app has.
Preview it with `python -m http.server -d _site`.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCREENS = ("index-live.png", "phone-live.png", "setup-fixture.png", "cooks-fixture.png")
MODELS = ("roast_retro", "top_loin", "tri_tip", "pork_rack", "pork_loin", "chicken")


def build(out: Path) -> Path:
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for f in (ROOT / "site").iterdir():
        if f.suffix in {".html", ".css", ".js"}:
            shutil.copy2(f, out / f.name)
    shutil.copytree(ROOT / "web" / "roast3d", out / "roast3d", ignore=shutil.ignore_patterns("screens", "tools", "demo.html", "*.md"))
    shutil.copytree(ROOT / "web" / "vendor", out / "vendor", ignore=shutil.ignore_patterns("*.md"))
    (out / "assets").mkdir()
    for m in MODELS:
        shutil.copy2(ROOT / "assets" / f"{m}.glb", out / "assets")
        shutil.copy2(ROOT / "assets" / f"{m}_cross_section.json", out / "assets")
    (out / "screens").mkdir()
    for s in SCREENS:
        shutil.copy2(ROOT / "web" / "screens" / s, out / "screens")
    (out / ".nojekyll").write_text("", encoding="utf-8")   # serve the folders as they are
    return out


if __name__ == "__main__":
    dest = build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "_site")
    print(f"built {dest}")
