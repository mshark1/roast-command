"""Check a 3D look against the spec in ROAST_MODEL.md ("What the viewer needs"). Standard library only.

    python assets/check_model.py chicken        # assets/chicken.glb + assets/chicken_cross_section.json
    python assets/check_model.py roast_retro

Prints every check and exits 1 if one fails. It can't judge looks: see docs/NEW_PROFILE.md for that.
"""
import json
import math
import struct
import sys
from collections import Counter
from pathlib import Path

MAX_TRIS = 12_000
U_MAX, V_MAX = 0.105, 0.068       # half size of the cut-face texture in web/roast3d/roast3d.js (`bounds`)
DEFAULT_VIEW = {"body_length_m": 0.196, "probe2_tip": [0.016, -0.022]}      # VIEW in roast3d.js
failed = False


def check(ok, text):
    global failed
    failed |= not ok
    print("ok  " if ok else "FAIL", text)


def load_glb(path):
    """{node name: [triangle, ...]} in three.js axes; a triangle is three (x, y, z) rounded to 1 um."""
    raw = path.read_bytes()
    n = struct.unpack_from("<I", raw, 12)[0]
    g, blob = json.loads(raw[20:20 + n]), raw[28 + n:]

    def read(i):
        a = g["accessors"][i]
        view = g["bufferViews"][a["bufferView"]]
        size = {"SCALAR": 1, "VEC3": 3}[a["type"]]
        code = {5126: "f", 5125: "I", 5123: "H", 5121: "B"}[a["componentType"]]
        v = struct.unpack_from(f"<{a['count'] * size}{code}", blob, view.get("byteOffset", 0) + a.get("byteOffset", 0))
        return v if size == 1 else [tuple(round(c, 6) for c in v[j:j + 3]) for j in range(0, len(v), 3)]
    meshes, moved = {}, []
    for node in g["nodes"]:
        if {"translation", "rotation", "scale", "matrix"} & node.keys():
            moved.append(node["name"])
        if "mesh" in node:
            tris = meshes.setdefault(node["name"], [])
            for prim in g["meshes"][node["mesh"]]["primitives"]:
                pos, idx = read(prim["attributes"]["POSITION"]), read(prim["indices"])
                tris += [tuple(pos[k] for k in idx[j:j + 3]) for j in range(0, len(idx), 3)]
    return {n["name"] for n in g["nodes"]}, meshes, moved


def volume(tris):
    return sum(a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
               + a[2] * (b[0] * c[1] - b[1] * c[0]) for a, b, c in tris) / 6


def pairs(poly):
    return list(zip(poly, poly[1:] + poly[:1]))


def inside(p, poly):
    return sum((a[1] > p[1]) != (b[1] > p[1]) and p[0] < (b[0] - a[0]) * (p[1] - a[1]) / (b[1] - a[1]) + a[0]
               for a, b in pairs(poly)) % 2 == 1


def dist(p, segs):
    best = math.inf
    for a, b in segs:
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ((dx * dx + dy * dy) or 1)))
        best = min(best, math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy))
    return best


def slice_at(tris, x0):
    """The cut through the mesh at x = x0, as segments in (u, v) = (-z, y)."""
    segs = set()       # a set: two triangles that share an edge lying in the plane give it once
    for t in tris:
        pts = set()
        for a, b in pairs(list(t)):
            da, db = a[0] - x0, b[0] - x0
            if da == 0:
                pts.add((-a[2], a[1]))
            if da * db < 0:
                f = da / (da - db)
                pts.add((-(a[2] + f * (b[2] - a[2])), a[1] + f * (b[1] - a[1])))
        if len(pts) == 2:
            segs.add(tuple(sorted(pts)))
    return segs


def main(name):
    here = Path(__file__).resolve().parent
    xs = json.loads((here / f"{name}_cross_section.json").read_text(encoding="utf-8"))
    nodes, meshes, moved = load_glb(here / f"{name}.glb")

    check("Roast" in nodes and "Roast_Meat" in meshes, f"nodes Roast and Roast_Meat (have: {', '.join(sorted(nodes))})")
    extra = set(meshes) - {"Roast_Meat", "Roast_FatCap", "Roast_Twine"}
    check(not extra, f"no mesh the viewer would ignore {sorted(extra) or ''}")
    check(not moved, f"transforms applied {moved or ''}")
    total = sum(map(len, meshes.values()))
    check(total <= MAX_TRIS, f"{total:,} triangles (limit {MAX_TRIS:,})")
    for m, tris in sorted(meshes.items()):
        edges = Counter(e for t in tris for e in pairs(list(t)))
        bad = sum(c != 1 or edges[b, a] != 1 for (a, b), c in edges.items())
        check(bad == 0, f"{m}: {len(tris):,} triangles, closed, 2-manifold, consistent winding ({bad} bad edges)")
        check(volume(tris) > 0, f"{m}: normals face out, volume {volume(tris) * 1000:.2f} L")
    body = meshes.get("Roast_Meat", []) + meshes.get("Roast_FatCap", [])
    lo, hi = ([f(p[i] for t in body for p in t) for i in range(3)] for f in (min, max))
    print("     body size, x length / y up / z across: " + " x ".join(f"{(b - a) / 0.0254:.1f}" for a, b in zip(lo, hi)) + " in")

    ref, outer, center = xs["reference"], xs["polygons"]["outer"], xs["thermal_center"]
    for k in ("outer", "meat"):
        area = sum(a[0] * b[1] - b[0] * a[1] for a, b in pairs(xs["polygons"][k])) / 2
        check(area > 0, f"polygon {k}: counter-clockwise, {area * 1e4:.0f} cm2")
    girth = sum(math.dist(a, b) for a, b in pairs(outer))
    check(abs(girth - ref["girth_m"]) < 0.005 * girth, f"girth of outer {girth:.4f} m = reference.girth_m; length_m {ref['length_m']}")
    u, v = max(abs(p[0]) for p in outer), max(abs(p[1]) for p in outer)
    check(u < U_MAX and v < V_MAX, f"outer fits the viewer's cut face: |u| {u:.3f} < {U_MAX}, |v| {v:.3f} < {V_MAX}")
    cut = slice_at(body, 0.0)
    off = max(dist(p, cut) for p in outer) if cut else math.inf
    check(off < 0.0015, f"outer matches the mesh at x = 0 (worst point {off * 1000:.1f} mm off)")
    check(abs(ref["pan_level_v"] - lo[1]) < 0.001, f"pan_level_v {ref['pan_level_v']} = lowest vertex {lo[1]:.4f}")
    tip = (center["u"], center["v"])
    depth = dist(tip, pairs(outer)) if inside(tip, outer) else 0
    check(abs(depth - center["max_depth_m"]) < 0.0005, f"probe 1 tip is {depth:.4f} m deep = max_depth_m {center['max_depth_m']}")
    view = DEFAULT_VIEW | xs.get("view", {})
    reach = -2 * lo[0]
    check(abs(view["body_length_m"] - reach) < 0.02 * reach, f"view.body_length_m {view['body_length_m']} = twice the solid half ({reach:.4f})")
    y, z, x = (*view["probe2_tip"], 0)[:3]
    segs = slice_at(meshes.get("Roast_Meat", []), x)
    hits = sum((a[1] > y) != (b[1] > y) and -z < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0] for a, b in segs)
    check(x <= 0 and hits % 2 == 1, f"probe 2 tip {view['probe2_tip']} is in the meat, in the solid half (x <= 0)")
    print("FAILED" if failed else "All checks passed")
    return int(failed)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
