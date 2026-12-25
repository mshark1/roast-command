"""Cook profiles: the one place a cooking method's defaults are written down.

A profile is a starting point. The CLI and the setup page fill in their questions from it, the
cook may change any value, and the final values are copied into the cook's own CookPlan. Editing a
profile later therefore never changes a saved cook. Only the display information (name, cut,
3D look) is looked up again by id, via `display_info`.

To add a prime rib variation, add a Profile to PROFILES. A new cut also needs an entry in CUTS.
`sear_min` 0 means no sear: roast, rest, serve.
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
    safe_temp_f: float | None = None  # must be reached before serving (poultry, pork); None = no check
    safe_spot: str = "the thickest part"  # what must reach safe_temp_f: "Check ... before carving"
    # Rise during the rest to count on, instead of the model's estimate. The model is a solid cylinder,
    # so for a hollow bird it predicts several times the real rise: wrong in the unsafe direction.
    carryover_f: float | None = None
    # Starting surface heat (W/m2K) in a conventional oven, instead of physics.H_CONVENTIONAL.
    surface_h: float | None = None
    # True = logged cooks, or simulated ones that follow the oven advice, back the roast times. Otherwise the range
    # shown before the cook stays cautious and wide (planner.setup_range_minutes). A new cut has to opt in.
    timing_checked: bool = False
    # Planning from a serving temperature (CookPlan.serve_temp_f): the share of the model's rise in the rest to
    # count on, or carryover_f if that is more, but never more than the model's rise. None = this cut can't have a
    # serving temperature, so a new cut has to opt in. PROVISIONAL for pork: on the one hot-oven rest logged
    # (2026-12-20, 12 min) the probes rose 0.74 and 0.52 times the model, and no pork rest has been logged to its
    # peak (#128).
    serve_rise_share: float | None = None
    # The lowest pull temp the engine may choose for a serving temperature. Food safety; provisional too (#128).
    serve_min_pull_f: float | None = None
    probe_hint: str = "in the center of the thickest part"
    # A second probe in a different muscle: a gap between the two is then normal, not a badly placed probe.
    probe2_hint: str | None = None
    # How to measure, for a cut where it isn't obvious. Each follows "Length: " or "Girth: ".
    length_hint: str | None = None
    girth_hint: str | None = None
    example: tuple[float, float, float] = (9.6, 9.5, 23.0)  # weight lb, length in, girth in: setup page start values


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
    # Min early to aim for the pull. 0 for a long roast: the put-in time already allows for a slow one, and oven advice can
    # win time back. A short cook has too little time left for that, so chicken and tri-tip set 10 (#243).
    # Not CookPlan's own default, which stays 20 for plans saved without a buffer.
    buffer_min: float = 0.0
    convection: bool = False
    cold_start: bool = False
    cut: str = "prime_rib"
    bone_in: bool = True
    visual: str = "rib_roast"


CUTS = {c.id: c for c in (
    Cut("prime_rib", "prime rib", has_ribs=True, serve_rise_share=1.0,
        timing_checked=True),
    Cut("chicken", "whole chicken", safe_temp_f=165.0, carryover_f=5.0,
        # H_CONVENTIONAL comes from beef and pork at 220-375 F. No bird is logged, and 14 fits the published times.
        surface_h=14.0, safe_spot="the thickest breast and thigh",
        length_hint="the body only, neck to tail, without the legs",
        probe_hint="deep in the thickest part of the breast, not touching bone",
        probe2_hint="in the inner thigh, close to the body, not touching bone", example=(4.5, 8.0, 17.0)),
    # Boneless strip loin. No safe_temp_f, like prime rib: medium-rare is below the USDA minimum by choice.
    Cut("top_loin", "top loin roast", serve_rise_share=1.0, timing_checked=True,
        probe_hint="from the side at half the height, with the tip in the center",
        example=(4.8, 7.5, 18.5)),
    # Center-cut rack of pork. Not has_ribs: that asks for beef ribs, over 2 in each, and bone-in or boneless.
    Cut("pork_rib_roast", "bone-in pork rib roast", safe_temp_f=145.0, carryover_f=5.0, timing_checked=True,
        serve_rise_share=0.5, serve_min_pull_f=135.0,
        probe_hint="in the center of the thickest part of the meat, between two ribs and not touching bone",
        length_hint="along the backbone",
        girth_hint="around the meat and the ribs against it, with the tape under any untrimmed bone ends, "
                   "not around their tips", example=(5.0, 8.0, 15.5)),
    # Boneless center-cut loin: lean, long and even. The example is a 4.2 lb roast at the thickness of the
    # 3-4 lb, 8-9 in roasts America's Test Kitchen asks for. Its roundness is 0.90: a loin is nearly round, so a
    # tape pulled tight or a short length soon reads past 1, where the engine ignores the weight. Hence the hints.
    Cut("pork_loin", "boneless pork loin roast", safe_temp_f=145.0, carryover_f=5.0, timing_checked=True,
        serve_rise_share=0.5, serve_min_pull_f=135.0,
        probe_hint="halfway along its length, with the tip in the center of the thickest part",
        length_hint="end to end, the whole piece and not only the tied part",
        girth_hint="around the middle, between two loops of twine if it is tied, with the tape snug but not "
                   "pressing in", example=(4.2, 10.0, 12.5)),
    # Bottom sirloin tri-tip: a boomerang-shaped plate about 2 in thick that tapers to a point. No safe_temp_f, like the
    # other beef: medium-rare is below the USDA minimum by choice. Roundness is 0.42 for the example, below the 0.62
    # the model allows, so the engine sizes it from the girth alone (physics.py): for a 2 in thick piece that is about
    # the radius of a plate, which is why it is experimental (#158). The probe goes into the thickest part, from the side.
    # The model's full rise for a serving temperature, like the other beef: that inherits the same doubt (#158).
    Cut("tri_tip", "tri-tip roast", serve_rise_share=1.0, timing_checked=True,
        probe_hint="from the side into the thickest part, with the tip halfway up",
        length_hint="tip to tip, along the longest side", girth_hint="around the thickest part, near the wide end",
        example=(2.5, 11.0, 13.5)),
)}

_COLD_START = Profile(
    id="prime-rib-cold-start",
    name="Prime rib, medium-rare",
    description="Alton Brown's method: into a cold oven, low roast, uncovered rest, hot sear.",
    pull_options=((115.0, "Rare after rest and sear"),
                  (118.0, "Medium-rare after carryover"),
                  (120.0, "Medium-rare"),
                  (125.0, "Medium-rare to medium"),
                  (130.0, "Medium")),
    pull_temp_f=118.0, low_oven_f=250.0, oven_min_f=200.0, oven_max_f=300.0,
    rest_min=30.0, rest_uncovered=True, sear_oven_f=550.0, sear_preheat_min=15.0, sear_min=10.0,
    cold_start=True)

_LOW_AND_SLOW = replace(
    _COLD_START, id="prime-rib-preheated", name="Prime rib, low and slow",
    description="Into a preheated 200-degree oven for a longer, gentler roast, then a tented rest and hot sear.",
    low_oven_f=200.0, oven_min_f=170.0, oven_max_f=250.0, cold_start=False,
    rest_uncovered=False, sear_oven_f=500.0, sear_min=8.0)

# Roast time to the pull at each profile's example size: profile_check's 3D simulation against the app's own p50
# (planner.prior_cook_minutes), run on Windows 11 with Python 3.14, 2026-12-22. Both are simulations.
#
#     profile                simulation   app p50
#     prime-rib-cold-start      173 min   177 min
#     prime-rib-preheated       216 min   209 min
#     top-loin-low-slow         153 min   150 min
#     pork-rib-roast            171 min   178 min
#     pork-loin                 134 min   146 min
#
# With the textbook surface heat of 14 the app was 11-20% earlier for every profile. The logged cooks point the same
# way. At 10 (physics.H_CONVENTIONAL) it is 3% earlier to 9% later. Do not tune a profile to close the gap.
PROFILES = (
    _COLD_START,
    replace(_COLD_START, id="prime-rib-rare", name="Prime rib, rare", pull_temp_f=115.0,
            description="The same cold-start method, pulled earlier."),
    replace(_COLD_START, id="prime-rib-medium", name="Prime rib, medium", pull_temp_f=130.0,
            description="The same cold-start method, pulled later."),
    _LOW_AND_SLOW,
    # No sear (sear_min=0): the skin browns during the roast. bone_in=False because that flag adds the
    # shielding of a rib rack, which a bird doesn't have; without it the model's times fit a chicken.
    Profile(
        id="roast-chicken",
        name="Roast chicken",
        description="Experimental: the timing has not been checked against a real bird, so go by the probe. "
                    "Whole bird in a hot oven, then a short rest. No sear: the skin browns as it roasts.",
        pull_options=((160.0, "Rises to 165 while it rests: check before carving (recommended)"),
                      (165.0, "Already at the USDA safe minimum when it comes out")),
        pull_temp_f=160.0, low_oven_f=425.0, oven_min_f=375.0, oven_max_f=450.0,
        rest_min=15.0, rest_uncovered=True, sear_oven_f=425.0, sear_preheat_min=0.0, sear_min=0.0,
        buffer_min=10.0, cut="chicken", bone_in=False, visual="chicken"),
    # A shorter rest and sear than prime rib: the roast is only about 2.5 in thick, so its center is done
    # rising sooner (profile_check.py) and a long sear overcooks it.
    replace(_LOW_AND_SLOW, id="top-loin-low-slow", name="Top loin, low and slow",
            description="Experimental: the timing has been checked against only one real top loin, so go by the probe. "
                        "Boneless strip roast in a preheated 200-degree oven, a tented rest, then a short hot sear.",
            rest_min=20.0, sear_min=5.0, cut="top_loin", bone_in=False, visual="top_loin"),
    Profile(
        id="pork-rib-roast",
        name="Bone-in pork rib roast",
        description="Experimental: the timing has been checked against only one real pork rib roast, so go by the probe. "
                    "Rack of pork in a preheated 250-degree oven, a tented rest, then a short hot sear to brown it.",
        # The "ends about" figures are profile_check's, at 3.5 to 8 lb; no real cook has checked them yet.
        pull_options=((140.0, "Simulated to end about 155 to 165 after the rest and sear, not yet checked on a real "
                              "roast. Check that it passed 145 before carving"),
                      (145.0, "Already at the USDA safe minimum when it comes out. Simulated to end about 160 to 170")),
        pull_temp_f=140.0, low_oven_f=250.0, oven_min_f=220.0, oven_max_f=425.0,
        # USDA asks for 145 F and then a 3 min rest. The app checks only the temperature; this rest covers the 3 min.
        rest_min=30.0, rest_uncovered=False, sear_oven_f=500.0, sear_preheat_min=15.0, sear_min=8.0,
        cut="pork_rib_roast", visual="pork_rack"),
    # oven_max_f is 425 for both pork profiles so a hotter oven can be set. profile_check with the oven at 400
    # (2026-12-20) rose about 25 F in the rest (140 pull -> about 172 at carving), while the app assumes 5 F: issue #120.
    # The same oven as the pork rib roast, so both can cook together. A shorter rest than the rack: the loin is thinner.
    # The rest is set for the typical 4.2 lb roast; a loin under about 3 lb settles in about 20 min (profile_check).
    Profile(
        id="pork-loin",
        name="Boneless pork loin roast",
        description="Experimental: the timing has been checked against only one real pork loin, so go by the probe. "
                    "Boneless loin in a preheated 250-degree oven, a tented rest, then a short hot sear to brown it.",
        # The "ends about" figures are profile_check's, at 2.5 to 6 lb; no real cook has checked them yet.
        pull_options=((140.0, "Simulated to end about 155 to 165 after the rest and sear, not yet checked on a real "
                              "roast. Check that it passed 145 before carving"),
                      (145.0, "Already at the USDA safe minimum when it comes out. Simulated to end about 160 to 170")),
        pull_temp_f=140.0, low_oven_f=250.0, oven_min_f=220.0, oven_max_f=425.0,
        # USDA asks for 145 F and then a 3 min rest. The app checks only the temperature; this rest covers the 3 min.
        rest_min=25.0, rest_uncovered=False, sear_oven_f=500.0, sear_preheat_min=15.0, sear_min=8.0,
        cut="pork_loin", bone_in=False, visual="pork_loin"),
    Profile(
        id="tri-tip",
        name="Tri-tip, reverse sear",
        description="Experimental: the timing has been checked against only two real tri-tips, so go by the probe. "
                    "Tri-tip in a preheated 250-degree oven, a short uncovered rest, then a hot sear.",
        # The "about" figures are profile_check's for a piece 2 in thick (--size 3.56 11 12.9: its section is the weight
        # divided by the length, so the example's own size simulates a tapered piece as 1.2 in thick all through).
        # The thin ends of a real tri-tip come out warmer: simulated as 1.2 in thick, the 110 pull carves at about 128.
        # Two real ones (2026-12-22, out at 114-116) peaked at 124 and 125, 4-5 F under the 115 figure.
        pull_options=((105.0, "Rare: about 122 at carving, after the rest and sear"),
                      (110.0, "Medium-rare: about 125 at carving, the thin ends warmer (recommended)"),
                      (115.0, "Medium-rare: about 129 at carving"),
                      (120.0, "Medium-rare to medium: about 133 at carving"),
                      (125.0, "Medium: about 137 at carving")),
        pull_temp_f=110.0, low_oven_f=250.0, oven_min_f=220.0, oven_max_f=300.0,
        # The rest is as long as the oven takes to heat up for the sear; the center stops rising after about 10 min.
        # A 3 min sear, not the 5-10 of the thicker roasts: in a 5 min sear at 500 F the 2 in piece rose to about 131 (128-137).
        rest_min=15.0, rest_uncovered=True, sear_oven_f=500.0, sear_preheat_min=15.0, sear_min=3.0,
        buffer_min=10.0, cut="tri_tip", bone_in=False, visual="tri_tip"),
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
    within the profile's range don't count: the planner suggests those during a normal cook. Nor does the pull
    temp when there is a serving temperature: the engine works it out and it moves all through the cook."""
    method = ("cold_start", "rest_uncovered", "sear_oven_f", "sear_min") + (
        ("pull_temp_f",) if plan.serve_temp_f is None else ())
    return (any(getattr(plan, k) != getattr(p, k) for k in method)
            or not p.oven_min_f <= plan.low_oven_f <= p.oven_max_f)


def cut_name(cut: str) -> str:
    c = CUTS.get(cut)
    return c.name if c else cut.replace("_", " ")


def safe_temp_f(cut: str) -> float | None:
    c = CUTS.get(cut)
    return c.safe_temp_f if c else None


def safe_spot(cut: str) -> str:
    c = CUTS.get(cut)
    return c.safe_spot if c else Cut.safe_spot


def fixed_carryover_f(cut: str) -> float | None:
    c = CUTS.get(cut)
    return c.carryover_f if c else None


def serve_rise_share(cut: str) -> float | None:
    c = CUTS.get(cut)
    return c.serve_rise_share if c else None


def timing_checked(cut: str) -> bool:
    c = CUTS.get(cut)
    return c.timing_checked if c else False


def serve_min_pull_f(cut: str) -> float | None:
    c = CUTS.get(cut)
    return c.serve_min_pull_f if c else None


def two_spots(cut: str) -> bool:
    c = CUTS.get(cut)
    return bool(c and c.probe2_hint)


def display_info(roast: Roast, plan: CookPlan) -> dict[str, Any]:
    """What the pages need to label and draw a cook. Works for cooks saved before profiles
    existed and for profiles that have since been removed (id / name None, standard look)."""
    p = _BY_ID.get(plan.profile or "")
    name = p.name + (" (changed)" if is_changed(p, plan) else "") if p else None
    return {"id": p.id if p else None, "name": name,
            "cut": roast.cut, "cut_name": cut_name(roast.cut), "safe_temp_f": safe_temp_f(roast.cut),
            "safe_spot": safe_spot(roast.cut), "visual": p.visual if p else DEFAULT_PROFILE.visual}


_CUT_FIELDS = ("has_ribs", "safe_temp_f", "safe_spot", "probe_hint", "probe2_hint", "length_hint", "girth_hint", "example")


def catalog() -> dict[str, Any]:
    """Everything the setup page needs to offer the profiles (GET /api/profiles)."""
    return {"default": DEFAULT_PROFILE.id,
            "profiles": [{**asdict(p), "cut_name": cut_name(p.cut),
                          **{k: getattr(CUTS[p.cut], k) for k in _CUT_FIELDS}}
                         for p in PROFILES]}
