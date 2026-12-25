"""web/css/tokens.css is generated from web/tokens/tokens.json; the two must not drift."""
import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("build_tokens", ROOT / "scripts" / "build_tokens.py")
build_tokens = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_tokens)


def test_tokens_css_is_up_to_date():
    assert (ROOT / "web" / "css" / "tokens.css").read_text(encoding="utf-8") == build_tokens.build(), "run: python scripts/build_tokens.py"


def test_the_tokens_studio_file_is_up_to_date_and_has_both_themes():
    text = (ROOT / "web" / "tokens" / "tokens.studio.json").read_text(encoding="utf-8")
    assert text == build_tokens.build_studio(), "run: python scripts/build_tokens.py"
    data = json.loads(text)
    assert [t["name"] for t in data["$themes"]] == ["Night", "Day"]
    assert data["day"]["semantic"]["bg"]["page"]["$value"] != data["night"]["semantic"]["bg"]["page"]["$value"]


def test_every_reference_resolves_to_a_token():
    css = build_tokens.build()
    defined = set(re.findall(r"^\s+(--[\w-]+):", css, re.M))
    for ref in re.findall(r"var\((--[\w-]+)\)", css):
        assert ref in defined, ref


def test_every_page_loads_the_tokens_before_its_own_styles():
    for page in (ROOT / "web").glob("*.html"):
        html = page.read_text(encoding="utf-8")
        links = re.findall(r'href="(css/[\w.-]+\.css)"', html)
        if links:
            assert "css/tokens.css" in links, page.name
            assert links.index("css/tokens.css") < min(links.index(x) for x in links if x not in ("css/tokens.css", "fonts/fonts.css")) if len(links) > 2 else True, page.name


def test_the_source_is_valid_w3c_token_json():
    data = json.loads((ROOT / "web" / "tokens" / "tokens.json").read_text(encoding="utf-8"))
    assert {"color", "semantic", "font", "type", "space", "radius", "shadow", "z", "breakpoint"} <= set(data)


def _resolve(theme):
    """Every semantic token of a theme as a hex string, following {references}."""
    data = json.loads((ROOT / "web" / "tokens" / "tokens.json").read_text(encoding="utf-8"))
    flat_base = {".".join(p): v for p, v in build_tokens.walk(data["color"], ("color",))}
    sem = {".".join(p): v for p, v in build_tokens.walk(data["semantic"], ("semantic",))}   # walk() drops the "semantic" prefix
    if theme != "night":
        sem.update({".".join(p): v for p, v in build_tokens.flat(data["themes"][theme])})

    def val(ref):
        while isinstance(ref, str) and ref.startswith("{"):
            name = ref[1:-1]
            ref = sem[name] if name in sem else flat_base[name]
        return ref
    return {k: val(v) for k, v in sem.items()}


def _lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _ratio(a, b):
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


TEXT_PAIRS = (
    [(t, b) for t in ("text.primary", "text.hi", "text.secondary", "text.muted", "accent") for b in ("bg.page", "bg.card", "bg.raised")]
    + [(s, b) for s in ("status.good", "status.warn", "status.crit", "status.info") for b in ("bg.page", "bg.card", "bg.raised")]
    + [(s, b) for s in ("status.good", "status.warn", "status.crit", "status.info", "text.primary", "text.secondary") for b in ("tint.good", "tint.warn", "tint.crit", "tint.info") if s.startswith("text") or s.split(".")[1] == b.split(".")[1]]
    + [("status.good", "tint.good"), ("status.warn", "tint.warn"), ("status.crit", "tint.crit"), ("status.info", "tint.info")]
    + [(s, b) for s in ("series.probe1", "series.probe2", "series.probe3", "series.oven", "series.pull") for b in ("bg.card", "bg.raised")]   # chart labels are drawn in these
    + [("text.on-accent", "accent-solid"), ("text.on-crit", "status.crit-solid"), ("text.on-warn", "status.warn")]
)


def test_every_text_pair_passes_wcag_aa_in_both_themes():
    data = json.loads((ROOT / "web" / "tokens" / "tokens.json").read_text(encoding="utf-8"))
    for theme in ("night", *data["themes"]):   # a new theme is checked as soon as it is added to the file
        tok = _resolve(theme)
        for fg, bg in TEXT_PAIRS:
            r = _ratio(tok[fg], tok[bg])
            assert r >= 4.5, f"{theme}: {fg} {tok[fg]} on {bg} {tok[bg]} is {r:.2f}:1"
