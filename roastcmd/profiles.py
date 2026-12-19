"""Cook profiles: the one place a cooking method's defaults are written down.

A profile is a starting point. The CLI and the setup page fill in their questions from it, the
cook may change any value, and the final values are copied into the cook's own CookPlan. Editing a
profile later therefore never changes a saved cook. Only the display information (name, cut,
3D look) is looked up again by id, via `display_info`.

To add a prime rib variation, add a Profile to PROFILES. A new cut also needs an entry in CUTS.
`visual` names a 3D look in web/js/looks.js; unknown names fall back to the standard roast.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
from typing import Any

from .models import CookPlan, Roast


@dataclass(frozen=True)
class Cut:
    id: str
    name: str               # lower case, for use in a sentence: "4-bone prime rib"
    has_ribs: bool = False  # ask for the rib count and bone-in / boneless


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    description: str
    # (pull temp, what it gives you): the choices offered, coolest first
    pull_options: tuple[tuple[float, str], ...]
    # CookPlan defaults. The names match the CookPlan fields; plan_for copies them over.
    pull_temp_f: float
    low_oven_f: float
    oven_min_f: float
    oven_max_f: float
    rest_min: float
    rest_uncovered: bool
    sear_oven_f: float
    sear_preheat_min: float
    sear_min: float
    buffer_min: float = 20.0
    convection: bool = False
    cold_start: bool = False
    cut: str = "prime_rib"
    bone_in: bool = True
    visual: str = "rib_roast"


CUTS = {c.id: c for c in (
    Cut("prime_rib", "prime rib", has_ribs=True),
)}

_COLD_START = Profile(
    id="prime-rib-cold-start",
    name="Prime rib, medium-rare",
    description="Alton Brown's method: into a cold oven, low roast, uncovered rest, hot sear.",
    pull_options=((115.0, "Rare after rest and sear"),
                  (118.0, "Medium-rare after carryover (recommended)"),
                  (120.0, "Medium-rare"),
                  (125.0, "Medium-rare to medium"),
                  (130.0, "Medium")),
    pull_temp_f=118.0, low_oven_f=250.0, oven_min_f=200.0, oven_max_f=300.0,
    rest_min=30.0, rest_uncovered=True, sear_oven_f=550.0, sear_preheat_min=15.0, sear_min=10.0,
    cold_start=True)

PROFILES = (
    _COLD_START,
    replace(_COLD_START, id="prime-rib-rare", name="Prime rib, rare", pull_temp_f=115.0,
            description="The same cold-start method, pulled earlier."),
    replace(_COLD_START, id="prime-rib-medium", name="Prime rib, medium", pull_temp_f=130.0,
            description="The same cold-start method, pulled later."),
    replace(_COLD_START, id="prime-rib-preheated", name="Prime rib, low and slow",
            description="Into a preheated 200-degree oven for a longer, gentler roast, then a tented rest and hot sear.",
            low_oven_f=200.0, oven_min_f=170.0, oven_max_f=250.0, cold_start=False,
            rest_uncovered=False, sear_oven_f=500.0, sear_min=8.0),
)
DEFAULT_PROFILE = PROFILES[0]
_BY_ID = {p.id: p for p in PROFILES}
_PLAN_FIELDS = [f.name for f in fields(CookPlan) if f.name in {g.name for g in fields(Profile)}]


def get_profile(profile_id: str | None = None) -> Profile:
    """The profile with this id (default: the first one). ValueError if there is none."""
    if profile_id is not None and not isinstance(profile_id, str):
        raise ValueError("profile must be a profile id (text)")
    if not profile_id:
        return DEFAULT_PROFILE
    try:
        return _BY_ID[profile_id]
    except KeyError:
        raise ValueError(f"unknown profile {profile_id!r} (have: {', '.join(_BY_ID)})") from None


def plan_for(profile_id: str | None = None, **overrides: Any) -> CookPlan:
    """A CookPlan with the profile's defaults, then any CookPlan field the cook changed."""
    p = get_profile(profile_id)
    return CookPlan(**{**{k: getattr(p, k) for k in _PLAN_FIELDS}, "profile": p.id, **overrides})


def check_cut(cut: Any) -> None:
    """ValueError for a cut the app doesn't know: it would be timed as a rib roast whatever it is."""
    if not isinstance(cut, str) or cut not in CUTS:
        raise ValueError(f"unknown cut {cut!r} (have: {', '.join(CUTS)})")


def is_changed(p: Profile, plan: CookPlan) -> bool:
    """True if the cook no longer follows the method its profile names. Timing settings and oven moves
    within the profile's range don't count: the planner suggests those during a normal cook."""
    method = ("pull_temp_f", "cold_start", "rest_uncovered", "sear_oven_f", "sear_min")
    return (any(getattr(plan, k) != getattr(p, k) for k in method)
            or not p.oven_min_f <= plan.low_oven_f <= p.oven_max_f)


def cut_name(cut: str) -> str:
    c = CUTS.get(cut)
    return c.name if c else cut.replace("_", " ")


def display_info(roast: Roast, plan: CookPlan) -> dict[str, Any]:
    """What the pages need to label and draw a cook. Works for cooks saved before profiles
    existed and for profiles that have since been removed (id / name None, standard look)."""
    p = _BY_ID.get(plan.profile or "")
    name = p.name + (" (changed)" if is_changed(p, plan) else "") if p else None
    return {"id": p.id if p else None, "name": name,
            "cut": roast.cut, "cut_name": cut_name(roast.cut),
            "visual": p.visual if p else DEFAULT_PROFILE.visual}


def catalog() -> dict[str, Any]:
    """Everything the setup page needs to offer the profiles (GET /api/profiles)."""
    return {"default": DEFAULT_PROFILE.id,
            "profiles": [{**asdict(p), "cut_name": cut_name(p.cut), "has_ribs": CUTS[p.cut].has_ribs}
                         for p in PROFILES]}
