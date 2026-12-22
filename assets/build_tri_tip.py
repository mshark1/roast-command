# Roast Command: low-poly beef tri-tip (bottom sirloin) for the 3D viewer (look "tri_tip" in web/js/looks.js).
# Blender coords: X = length (tip to tip), Y = across (+Y = the convex edge with the corner), Z = up.
# Same conventions as build_top_loin.py; see "Tri-tip" in ROAST_MODEL.md.
#
# Seen from above the cut is a curved triangle (a boomerang): a long, slightly concave edge on -Y, a blunt
# corner on +Y at x = 0, a long thin arm toward -X that bends toward -Y and ends in a point, and a short wide
# arm toward +X. It is thickest at the corner (the cut at x = 0) and thins toward both ends.
#
# Builds in a temporary scene and writes tri_tip.glb and tri_tip_cross_section.json next to this file.
import bpy, bmesh, json, math, os

OUT = os.path.dirname(os.path.abspath(__file__))
SCENE = "RoastCommand_TriTip"
LENGTH = 11.0 * 0.0254         # a 2.5 lb tri-tip, 11 in tip to tip
GIRTH = 13.5 * 0.0254          # around the thickest part (x = 0)
W, H = 0.140, 0.0508           # width and height at x = 0 (5.5 x 2 in)
# per arm (-X long and pointed, +X short and wide): length from x = 0, rounding of the end, how blunt the end
# is (0 = straight sides to a point, 1 = the sides level off before the end), how far the end bends toward -Y,
# width and height at the end, how long the thickness holds
ARMS = {-1: dict(length=5.5 * 0.0254, r=0.010, blunt=0.0, bend=0.050, w_tip=0.022, h_tip=0.013, hp=2.0),
        +1: dict(length=LENGTH - 5.5 * 0.0254, r=0.024, blunt=1.0, bend=0.014, w_tip=0.050, h_tip=0.028, hp=3.0)}
for arm in ARMS.values():
    arm["end"] = arm["length"] - arm["r"]                         # last full ring before the rounded end
CORNER = 0.24                  # softness of the corner on the +Y edge
SQ_TOP, SQ_BOT = 2.7, 5.0      # superellipse exponents: rounded top edge, flat bottom
BOT = 0.32                     # height of the rounded bottom edge, as a part of the height
TAPER = 0.14                   # how much lower the top is at the +Y edge
SKIN = 0.002                   # `meat` is `outer` moved in by this much


def sgnpow(v, p):
    return math.copysign(abs(v) ** p, v)


def perimeter(p):
    return sum(math.dist(p[i], p[(i + 1) % len(p)]) for i in range(len(p)))


def resample(curve, n):
    """n + 1 points evenly spaced along an open curve."""
    at = [0.0]
    for a, b in zip(curve, curve[1:]):
        at.append(at[-1] + math.dist(a, b))
    out, j = [], 0
    for i in range(n + 1):
        s = at[-1] * i / n
        while j < len(at) - 2 and at[j + 1] < s:
            j += 1
        f = (s - at[j]) / (at[j + 1] - at[j])
        out.append(tuple(p + f * (q - p) for p, q in zip(curve[j], curve[j + 1])))
    return out


def plan(x):
    """(y of the -Y edge, y of the +Y edge, height) at x."""
    h = ARMS[-1 if x < 0 else 1]
    a = min(abs(x), h["end"]) / h["end"]
    corner = 1 - (math.hypot(a, CORNER) - CORNER) / (math.hypot(1, CORNER) - CORNER)   # 1 at x = 0, 0 at the tip
    width = h["w_tip"] + (W - h["w_tip"]) * ((1 - h["blunt"]) * corner + h["blunt"] * corner * corner * (2 - corner))
    lo = -W / 2 - h["bend"] * a * a
    return lo, lo + width, h["h_tip"] + (H - h["h_tip"]) * (1 - a ** h["hp"]) ** (1 + h["blunt"])


def outline(x, m):
    """Outline (y, z) at x with 2m points: counter-clockwise, top from +Y to -Y, then the bottom back."""
    lo, hi, h = plan(x)
    yc, hw, hb = (lo + hi) / 2, (hi - lo) / 2, BOT * h

    def point(t):
        c, s = math.cos(t), math.sin(t)
        sq = SQ_TOP if s >= 0 else SQ_BOT
        u, e = sgnpow(c, 2 / sq), sgnpow(s, 2 / sq)
        y = yc + hw * u
        if s < 0:
            return y, hb + hb * e
        a = (u + 1) / 2                                           # 0 at -Y, 1 at +Y
        # soft lumps: a flat top has no edges for the viewer to draw. One term for x and one for y keeps the
        # quads flat, so that their diagonals are not drawn.
        lump = 0.0011 * math.sin(80 * x + 0.5) + 0.0009 * math.sin(95 * y + 1.0)
        top = h * (1 - TAPER * a * a * (3 - 2 * a)) + lump
        return y, hb + (top - hb) * e
    dense = [point(math.pi * i / 600) for i in range(1201)]
    return resample(dense[:601], m)[:-1] + resample(dense[600:], m)[:-1]


M0 = 20                        # points per half ring at the middle (~9 mm edges); halved toward the tips
S = GIRTH / perimeter(outline(0.0, M0))                           # exact girth at the cut
ZMID = sum(f(p[1] for p in outline(0.0, M0)) for f in (min, max)) / 2 * S


def ring_points(x):
    """Points per half ring for the section at x: 20, or 10 toward the tips, so that edges stay 5-9 mm."""
    per = perimeter(outline(x, M0)) * S
    return M0 if per > 0.17 else M0 // 2


def outer_ring(x, m=M0):
    return [(y * S, z * S - ZMID) for y, z in outline(x, m)]


def offset(ring, d):
    """Each ring point moved inward by d."""
    out = []
    for k, p in enumerate(ring):
        a, b = ring[k - 1], ring[(k + 1) % len(ring)]
        n = math.dist(a, b)
        out.append((p[0] - (b[1] - a[1]) / n * d, p[1] + (b[0] - a[0]) / n * d))
    return out


# stations along X: even on each arm, with one exactly at 0, then two or three rings and a point to round
# each end
NA, NB = (round(ARMS[s]["end"] / 0.0093) for s in (-1, 1))
XS = [ARMS[-1]["end"] * i / NA for i in range(-NA, 0)] + [ARMS[1]["end"] * i / NB for i in range(NB + 1)]
RINGS = [(x, outer_ring(x, ring_points(x))) for x in XS]
for side, i in ((-1, 0), (1, -1)):
    x0, r = RINGS[i]
    R = ARMS[side]["r"]
    cy, cz = (sum(p[j] for p in r) / len(r) for j in (0, 1))
    caps = [(x0 + side * R * math.sin(t), [(cy + (y - cy) * math.cos(t), cz + (z - cz) * math.cos(t)) for y, z in r])
            for t in map(math.radians, (45, 75) if R < 0.02 else (25, 48, 70))]
    TIP_PT = (x0 + side * R, cy, cz)
    if side < 0:
        RINGS = caps[::-1] + RINGS
        START = TIP_PT
    else:
        RINGS = RINGS + caps
        END = TIP_PT


def bridge(bm, a, b):
    """Faces between ring a and the next ring b along +X; b may have half or twice the points of a."""
    if len(a) == len(b):
        n = len(a)
        for k in range(n):
            bm.faces.new((a[k], a[(k + 1) % n], b[(k + 1) % n], b[k]))
        return
    big, small, flip = (a, b, False) if len(a) == 2 * len(b) else (b, a, True)
    assert len(big) == 2 * len(small)
    n = len(small)
    for k in range(n):
        for f in ((big[2 * k], big[2 * k + 1], small[k]),
                  (big[2 * k + 1], big[(2 * k + 2) % (2 * n)], small[(k + 1) % n]),
                  (big[2 * k + 1], small[(k + 1) % n], small[k])):
            bm.faces.new(f[::-1] if flip else f)


def build_meat(bm):
    vs = [[bm.verts.new((x, *p)) for p in r] for x, r in RINGS]
    for a, b in zip(vs, vs[1:]):
        bridge(bm, a, b)
    for ring, tip in ((vs[0], START), (vs[-1], END)):             # close each tip with a fan
        c = bm.verts.new(tip)
        n = len(ring)
        for k in range(n):
            bm.faces.new((ring[(k + 1) % n], ring[k], c))


old = bpy.data.scenes.get(SCENE)
if old:
    for o in list(old.objects):
        bpy.data.objects.remove(o)
    bpy.data.scenes.remove(old)
scn = bpy.data.scenes.new(SCENE)
vl = scn.view_layers[0]
mat = bpy.data.materials.get("TriTip") or bpy.data.materials.new("TriTip")
root = bpy.data.objects.new("Roast", None)                        # the viewer looks for these node names
scn.collection.objects.link(root)
REPORT = {}


def add(name, build):
    bm = bmesh.new()
    build(bm)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="FIXED")   # the same diagonal everywhere
    REPORT[name] = {"tris": len(bm.faces), "nonmanifold": sum(not e.is_manifold for e in bm.edges),
                    "volume_l": round(bm.calc_volume(signed=True) * 1000, 3)}
    me = bpy.data.meshes.new("TriTip_" + name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat)
    o = bpy.data.objects.new(name, me)
    o.parent = root
    scn.collection.objects.link(o)
    return o


OBJECTS = [add("Roast_Meat", build_meat)]
VOLUME = sum(REPORT[o.name]["volume_l"] for o in OBJECTS)
assert all(REPORT[o.name]["nonmanifold"] == 0 for o in OBJECTS)
assert 0.82 < VOLUME < 1.24, f"wrong volume for 2.5 lb: {VOLUME:.2f} L"


# ---------------- section data ----------------
def depth(y, z, poly):
    best = 9.0
    for a, b in zip(poly, poly[1:] + poly[:1]):
        vy, vz = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((y - a[0]) * vy + (z - a[1]) * vz) / (vy * vy + vz * vz)))
        best = min(best, math.hypot(y - a[0] - t * vy, z - a[1] - t * vz))
    return best


OUTER = outer_ring(0.0)
TIP = max(((y / 1000, z / 1000) for y in range(-30, 11) for z in range(-8, 9)), key=lambda p: depth(*p, OUTER))
DMAX = depth(*TIP, OUTER)
SIDE = max(abs(p[0]) for p in OUTER)                               # half width of the section
verts = [v.co for o in OBJECTS for v in o.data.vertices]
REPORT["bbox_in"] = [round((max(v[i] for v in verts) - min(v[i] for v in verts)) / 0.0254, 2) for i in range(3)]
REPORT["tip"], REPORT["scale"], REPORT["volume_l"] = TIP, round(S, 3), VOLUME
r2 = lambda pts: [[round(a, 5), round(b, 5)] for a, b in pts]
data = {
    "units": "meters",
    "point_format": "[u, v]: u = Blender +Y = three.js -Z; v = Blender +Z = three.js +Y",
    "to_threejs": "(0, v, -u)",
    "reference": {"length_m": LENGTH, "girth_m": round(perimeter(OUTER), 5),
                  "pan_level_v": round(min(v.z for v in verts), 5), "twine_x": []},
    "thermal_center": {"u": round(TIP[0], 5), "v": round(TIP[1], 5), "max_depth_m": round(DMAX, 5)},
    # the probes go in from opposite sides at about half the height, and both tips are on the cut face.
    # Points are (y, z[, x]) in three.js.
    "view": {"body_length_m": round(-2 * min(v.x for v in verts), 4),
             "probe1_entry": [round(TIP[1] + 0.012, 4), round(SIDE + 0.040, 4)], "probe1_anchor": 1,
             "probe2_tip": [round(TIP[1], 5), round(-TIP[0] - 0.040, 5)],
             "probe2_entry": [round(TIP[1] + 0.010, 4), round(-SIDE - 0.040, 4)], "probe2_anchor": 0},
    "polygons": {"outer": r2(OUTER), "meat": r2(offset(OUTER, SKIN))},
    "notes": "Section at x = 0, the thickest part. No fat cap: 'meat' is 'outer' moved in 2 mm.",
}
with open(os.path.join(OUT, "tri_tip_cross_section.json"), "w", newline="\n") as f:
    json.dump(data, f, indent=1)

win = bpy.context.window_manager.windows[0]
prev = win.scene
win.scene = scn
try:
    with bpy.context.temp_override(window=win, scene=scn, view_layer=vl):
        bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, "tri_tip.glb"), export_format="GLB", use_active_scene=True,
                                  export_yup=True, export_apply=True, export_cameras=False, export_lights=False)
finally:
    win.scene = prev
print(json.dumps(REPORT))

for o in list(scn.objects):
    bpy.data.objects.remove(o)
bpy.data.scenes.remove(scn)
for coll in (bpy.data.meshes, bpy.data.materials):
    for d in list(coll):
        if d.users == 0 and d.name.startswith("TriTip"):
            coll.remove(d)
