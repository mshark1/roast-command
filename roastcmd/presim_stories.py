"""What the cooking stories (scenarios/stories/) do to a practice cook (presim.py; proof of concept).

A story is about somebody else's roast. A practice cook keeps the user's roast and plan and borrows only what goes wrong.
The stories know nothing about the app, so the translation lives here, not in scenarios/. Times are shares of the
expected roast time, so that an outage two fifths into Ruth's roast lands two fifths into any other.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

STORY_DIR = Path(__file__).resolve().parent.parent / "scenarios" / "stories"


@dataclass(frozen=True)
class Twist:
    yours: str                                  # what it means for the user's roast, shown next to the story
    oven_off_f: float | None = None             # oven air against the dial, in place of the usual small error
    starts_late_min: float = 0.0
    heat_out: tuple[float, float, float] | None = None   # (share, minutes the power is out, minutes more until noticed)
    ajar: tuple[float, float] | None = None     # (share, minutes) the oven door is not quite shut
    dinner: tuple[tuple[float, float], ...] = ()         # (share, minutes later than first planned)
    slip: tuple[float, float] | None = None     # (degrees below the pull when the probe slips, degrees it then adds)
    doubts_slip: bool = False                   # somebody checks it with a second thermometer even without the app
    probe_dies: float | None = None             # share
    away: tuple[float, float] | None = None     # (share, share): nobody can change the oven between these
    hears_late_min: float = 0.0                 # the roast stays in this long after it is due, app or not
    looks_late_min: float = 0.0                 # the same, but only without the app's alarm


TWISTS: dict[str, Twist] = {
    "163-the-late-guests": Twist("Two thirds of the way through, dinner moves 45 minutes later.", dinner=((0.66, 45),)),
    "168-suspicious-reading": Twist(
        "Close to the end your probe slips and suddenly reads 31°F too high. Without the app, the cook believes it.",
        slip=(22, 31)),
    "176-lights-out": Twist(
        "The power goes out for 45 minutes, two fifths of the way through. The oven stays off after that until somebody "
        "notices: 25 minutes later, or when the app has them change the oven.", heat_out=(0.42, 45, 25)),
    "177-the-handoff": Twist(
        "Your probe's battery dies near the end. Without the app, the cook goes by the clock. With it, they check with "
        "another thermometer when the app says to.", probe_dies=0.8),
    "178-the-dinner-that-kept-moving": Twist(
        "Dinner moves three times: 30 minutes earlier, then an hour later than first planned, then back to 30 minutes "
        "later.", dinner=((0.45, -30), (0.85, 60), (0.98, 30))),
    "171-the-old-hand": Twist("Your oven runs about 40°F cooler than its dial, and nobody knows.", oven_off_f=-40),
    "166-too-fast": Twist("Your oven runs about 35°F hotter than its dial.", oven_off_f=35),
    "172-too-late-to-fix": Twist(
        "The cook is on a long call when the roast is ready. Without the app's alarm, they look 20 minutes late.",
        looks_late_min=20),
    "173-the-beep-nobody-heard": Twist(
        "The alarm sounds and nobody hears it. The roast stays in 15 minutes too long, with or without the app.",
        hears_late_min=15),
    "174-the-recital": Twist(
        "The cook is out for most of the roast. Somebody at home can take it out, but nobody changes the oven.",
        away=(0.08, 1.0)),
    "175-two-on-the-grill": Twist("The heat dies a quarter of the way through and is out for 20 minutes.",
                                  heat_out=(0.28, 20, 0)),
    "180-the-first-turkey": Twist(
        "It goes in 30 minutes late, the oven door is left open an inch for 45 minutes, and near the end somebody moves "
        "the probe to a spot that reads 19°F too high. The cook checks that with a second thermometer.",
        starts_late_min=30, ajar=(0.3, 45), slip=(16, 19), doubts_slip=True),
    "169-ordinary-sunday": Twist("Nothing goes wrong."),
}
# Stories that can be read but not cooked yet
NOT_COOKED = {
    "165-the-roast-that-stopped-cooking": "A smoker stall: the heat model has no stall yet.",
    "167-two-roasts-one-oven": "Two roasts in one oven: a practice cook has one.",
    "170-ice-in-the-middle": "A frozen middle: the heat model has no thawing.",
    "179-brisket-for-forty": "An overnight smoker cook with a stall: the heat model has no stall yet.",
}


def _parse(text: str) -> dict:
    """Title, fields and sections of a story file (its format: scenarios/WRITING.md)."""
    parts = re.split(r"^## (.+)$", text.replace("\r\n", "\n"), flags=re.M)
    sections = {parts[i].strip(): [p.strip() for p in parts[i + 1].strip().split("\n\n") if p.strip()]
                for i in range(1, len(parts), 2)}
    return {"title": re.search(r"^# Scenario: (.+)$", parts[0], re.M).group(1).strip(),
            "fields": dict(re.findall(r"^- \*\*(.+?):\*\* (.+)$", parts[0], re.M)),
            "story": sections["Story"], "good_outcome": sections["Good outcome"],
            "behind": sections.get("Behind the scenes", [])}


@lru_cache(maxsize=1)
def stories() -> list[dict]:
    """The stories in the order they are cooked, then the ones that can't be. Empty without the scenarios folder."""
    out = []
    for sid in (*TWISTS, *NOT_COOKED):
        f = STORY_DIR / f"{sid}.md"
        if f.exists():
            t = TWISTS.get(sid)
            out.append({"id": sid, **_parse(f.read_text(encoding="utf-8")), "yours": t.yours if t else None,
                        "not_cooked": NOT_COOKED.get(sid)})
    return out
