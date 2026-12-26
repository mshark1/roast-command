"""The cook's own ovens: data/cookers/<id>/cooker.json, next to data/cooks/ (docs/adr/0001-cooks-cookers-probes.md, #22).

A cook names the oven it uses by id (`CookPlan.cookers`). So far this only records which oven a cook was in, so a
learned oven profile (#135) knows whose readings it has: no prediction uses it.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .models import Cooker, CookerKind, Phase
from .store import CookStore, _write_whole

NAME_MAX = 40
_ID = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


class CookerExists(ValueError):
    """There is already a cooker with this name."""


def cookers_dir(store: CookStore) -> Path:
    """`data/cookers/` next to `data/cooks/`."""
    return store.root.parent / "cookers"


def cooker_to_dict(c: Cooker) -> dict[str, Any]:
    return {**asdict(c), "kind": c.kind.value}


def _name(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ValueError("name must be text")
    name = " ".join(raw.split())
    if not name or not name.isprintable():
        raise ValueError("give the oven a name")
    if len(name) > NAME_MAX:
        raise ValueError(f"name is too long (at most {NAME_MAX} characters)")
    return name


class CookerStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)   # made with the first oven, not before
        self._mx = threading.Lock()

    def get(self, cooker_id: Any) -> Cooker | None:
        """A saved cooker, or None. Ids also come from request bodies and saved plans, so only a plain one is joined
        to the folder; a file that does not read as a cooker counts as not there."""
        if not isinstance(cooker_id, str) or not _ID.fullmatch(cooker_id):
            return None
        try:
            d = json.loads((self.root / cooker_id / "cooker.json").read_text(encoding="utf-8"))
            return Cooker(id=cooker_id, name=_name(d["name"]), kind=CookerKind(d.get("kind", "oven")),
                          temp_min_f=d.get("temp_min_f"), temp_max_f=d.get("temp_max_f"),
                          convection=bool(d.get("convection", False)))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def list(self) -> list[Cooker]:
        if not self.root.is_dir():
            return []
        found = (self.get(p.name) for p in self.root.iterdir())
        return sorted((c for c in found if c), key=lambda c: c.name.casefold())

    def add_oven(self, raw_name: Any) -> Cooker:
        """Save a new oven. The id comes from the name and never changes, since cooks point at it."""
        name = _name(raw_name)
        with self._mx:
            if any(c.name.casefold() == name.casefold() for c in self.list()):
                raise CookerExists(f"there is already an oven called {name}")
            # "Top" -> "top-oven": readable in a saved plan, and never a name Windows reserves ("con", "nul")
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
            base = slug if "oven" in slug else f"{slug}-oven".strip("-")
            cid, i = base, 2
            while (self.root / cid).exists():
                cid, i = f"{base}-{i}", i + 1
            c = Cooker(id=cid, name=name)
            (self.root / cid).mkdir(parents=True)
            _write_whole(self.root / cid / "cooker.json", json.dumps(cooker_to_dict(c), indent=2))
            return c

    def for_plan(self, cookers: tuple[tuple[Phase, str], ...]) -> dict[str, dict[str, str]]:
        """Name and kind of each saved cooker a plan names, by id. One with no record here is left out."""
        found = {cid: self.get(cid) for _, cid in cookers}
        return {cid: {"name": c.name, "kind": c.kind.value} for cid, c in found.items() if c}
