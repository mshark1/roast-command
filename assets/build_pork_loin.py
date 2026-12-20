# Roast Command: low-poly boneless center-cut pork loin roast for the 3D viewer (look "pork_loin" in web/js/looks.js).
# Blender coords: X = length, Y = across, Z = up (fat cap up).
# Same conventions as build_top_loin.py; see "Pork loin" in ROAST_MODEL.md.
#
# Builds in a temporary scene and writes pork_loin.glb and pork_loin_cross_section.json next to this file.
import bpy, bmesh, json, math, os

OUT = os.path.dirname(os.path.abspath(__file__))
SCENE = "RoastCommand_PorkLoin"
LENGTH = 10.0 * 0.0254         # a 4.2 lb center-cut roast, about 10 x 4.3 x 3.4 in
GIRTH = 12.5 * 0.0254          # around the meat and the fat cap at the cut (x = 0), between two loops of twine
HALF_W, HALF_H = 0.0540, 0.0425
SQ_TOP, SQ_BOT = 2.15, 2.6      # superellipse exponents: 2 = ellipse; the bottom is flatter where it sits on the pan
M = 16                         # points on the top half of a ring, and on the bottom half (~10 mm edges)
END_R = 0.012                  # rounding of the two cut ends
FAT_T = 0.0045                 # the fat cap at its thickest: a thin, trimmed cap
FAT_K = range(3, M - 2)        # ring points under the fat cap
FAT_INSET = 0.0008             # the cap reaches this far into the meat, so that no gap shows
N_TWINE = 6                    # butcher's twine, evenly spaced; x = 0 lies halfway between two loops
LOOP = LENGTH / N_TWINE
TWINE_X = [-LENGTH / 2 + (i + 0.5) * LOOP for i in range(N_TWINE)]
PINCH = 0.0030                 # the surface is pulled in this much under a loop
PINCH_SIG = 0.0045
BULGE = 0.0008                 # and swells this much halfway between loops
TWINE_R = 0.0022               # twine tube radius
TWINE_SIDES = 6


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


def tie(x):
    """How far the surface is pulled in at x by the twine: pinched under each loop, swollen between them."""
    d = min(abs(x - t) for t in TWINE_X)
    return PINCH * math.exp(-(d / PINCH_SIG) ** 2) - BULGE * math.sin(math.pi * min(d, LOOP / 2) / LOOP) ** 2


def outline(x, cut=0.0):
    """Outer outline (y, z) at x, pulled in by `cut`: counter-clockwise, top from +Y to -Y, then the bottom back."""
    w = HALF_W * (1 + 0.010 * math.sin(48 * x + 0.6)) - cut
    h = HALF_H - cut

    def point(t):
        c, s = math.cos(t), math.sin(t)
        q = SQ_TOP if s > 0 else SQ_BOT
        y, e = w * sgnpow(c, 2 / q), sgnpow(s, 2 / q)
        # a little fuller on the -Y side, as a loin is, and soft lumps across. The lumps follow the ring point,
        # not y, and the twine gives the wave along X: mixing the two twists the quads and draws their diagonals.
        full = 1 + 0.04 * (-c) * max(s, 0)
        lump = 0.0008 * math.sin(120 * HALF_W * c + 1.0)
        return y, (h * full + lump) * e if s > 0 else h * e
    dense = [point(math.pi * i / 600) for i in range(1201)]
    return resample(dense[:601], M)[:-1] + resample(dense[600:], M)[:-1]


S = 1.0
for _ in range(4):                                                # exact girth at the cut, twine bulge included
    S = GIRTH / perimeter(outline(0.0, tie(0.0) / S))
ZMID = sum(f(p[1] for p in outline(0.0, tie(0.0) / S)) for f in (min, max)) / 2 * S


def outer_ring(x, cut=0.0):
    return [(y * S, z * S - ZMID) for y, z in outline(x, cut + tie(x) / S)]


def fat_thick(k):
    if k not in FAT_K:
        return 0.0
    f = (k - FAT_K[0]) / (len(FAT_K) - 1)
    return max(0.0012, FAT_T * math.sin(math.pi * f) ** 0.5)


def offset(ring, d):
    """Each ring point moved inward by d[k]."""
    out = []
    for k, p in enumerate(ring):
        a, b = ring[k - 1], ring[(k + 1) % len(ring)]
        n = math.dist(a, b)
        out.append((p[0] - (b[1] - a[1]) / n * d[k], p[1] + (b[0] - a[0]) / n * d[k]))
    return out


def meat_ring(ring, more=0.0):
    return offset(ring, [fat_thick(k) + more if fat_thick(k) else 0.0 for k in range(len(ring))])


# stations along X: a quarter of the loop spacing apart (~10.6 mm), so that each loop and x = 0 have one,
# then the rounded ends
H = LOOP / 4
INNER = LENGTH / 2 - END_R
STATIONS = [(i * H, 0.0) for i in range(-10, 11)]
STATIONS = [(-INNER, 0.0)] + STATIONS + [(INNER, 0.0)]
for d in (0.0065, 0.0022, 0.0):                                   # distance from the end face
    c = END_R - math.sqrt(END_R ** 2 - (END_R - d) ** 2)
    STATIONS = [(-LENGTH / 2 + d, c)] + STATIONS + [(LENGTH / 2 - d, c)]
RINGS = [(x, outer_ring(x, c)) for x, c in STATIONS]
assert all(any(abs(x - t) < 1e-9 for x, _ in STATIONS) for t in TWINE_X)


def tube(bm, rings):
    vs = [[bm.verts.new(p) for p in r] for r in rings]
    n = len(vs[0])
    for a, b in zip(vs, vs[1:]):
        for k in range(n):
            bm.faces.new((a[k], a[(k + 1) % n], b[(k + 1) % n], b[k]))
    return vs


def build_meat(bm):
    vs = tube(bm, [[(x, *p) for p in meat_ring(r)] for x, r in RINGS])
    for ring, side in ((vs[0], -1), (vs[-1], 1)):                 # the cut ends, as a grid that bulges a little
        rows = 4
        cols = [[ring[0]]]
        for k in range(1, M):
            top, bot = ring[k], ring[2 * M - k]
            col = [top]
            for j in range(1, rows):
                f = j / rows
                p = top.co.lerp(bot.co, f)
                e = math.sin(math.pi * f) * math.sin(math.pi * k / M) ** 0.5
                p.x += side * e * (0.0025 + 0.0010 * math.sin(110 * p.y + 160 * p.z))
                col.append(bm.verts.new(p))
            cols.append(col + [bot])
        cols.append([ring[M]])
        for a, b in zip(cols, cols[1:]):
            for j in range(rows):
                if len(a) == 1 or len(b) == 1:
                    tip, col = (a[0], b) if len(a) == 1 else (b[0], a)
                    bm.faces.new((tip, col[j], col[j + 1]))
                else:
                    bm.faces.new((a[j], a[j + 1], b[j + 1], b[j]))


def build_fat(bm):
    rings = []
    for x, r in RINGS:
        under = meat_ring(r, FAT_INSET)
        rings.append([(x, *r[k]) for k in FAT_K] + [(x, *under[k]) for k in reversed(FAT_K)])
    vs = tube(bm, rings)
    n = len(vs[0])
    for ring in (vs[0], vs[-1]):
        for k in range(len(FAT_K) - 1):
            bm.faces.new((ring[k], ring[k + 1], ring[n - 2 - k], ring[n - 1 - k]))


def build_twine(bm):
    """One closed tube per loop, lying in the groove: its center is half a radius outside the surface."""
    for xt in TWINE_X:
        ring = outer_ring(xt)
        n = len(ring)
        normals = []
        for k in range(n):
            a, b = ring[k - 1], ring[(k + 1) % n]
            d = math.dist(a, b)
            normals.append(((b[1] - a[1]) / d, -(b[0] - a[0]) / d))   # outward for a counter-clockwise ring
        vs = []
        for p, nv in zip(ring, normals):
            loop = []
            for j in range(TWINE_SIDES):
                t = 2 * math.pi * j / TWINE_SIDES
                r = TWINE_R * 0.5 + TWINE_R * math.sin(t)
                loop.append(bm.verts.new((xt + TWINE_R * math.cos(t), p[0] + nv[0] * r, p[1] + nv[1] * r)))
            vs.append(loop)
        for k in range(n):
            a, b = vs[k], vs[(k + 1) % n]
            for j in range(TWINE_SIDES):
                bm.faces.new((a[j], b[j], b[(j + 1) % TWINE_SIDES], a[(j + 1) % TWINE_SIDES]))


old = bpy.data.scenes.get(SCENE)
if old:
    for o in list(old.objects):
        bpy.data.objects.remove(o)
    bpy.data.scenes.remove(old)
scn = bpy.data.scenes.new(SCENE)
vl = scn.view_layers[0]
mat = bpy.data.materials.get("PorkLoin") or bpy.data.materials.new("PorkLoin")
root = bpy.data.objects.new("Roast", None)                        # the viewer looks for these node names
scn.collection.objects.link(root)
REPORT = {}


def add(name, build):
    bm = bmesh.new()
    build(bm)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    REPORT[name] = {"tris": len(bm.faces), "nonmanifold": sum(not e.is_manifold for e in bm.edges),
                    "volume_l": round(bm.calc_volume(signed=True) * 1000, 3)}
    me = bpy.data.meshes.new("PorkLoin_" + name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat)
    o = bpy.data.objects.new(name, me)
    o.parent = root
    scn.collection.objects.link(o)
    return o


BODY = [add("Roast_Meat", build_meat), add("Roast_FatCap", build_fat)]
TWINE = add("Roast_Twine", build_twine)
VOLUME = sum(REPORT[o.name]["volume_l"] for o in BODY)
assert all(REPORT[o.name]["nonmanifold"] == 0 for o in BODY + [TWINE])
assert 1.45 < VOLUME < 2.18, f"wrong volume for 4.2 lb: {VOLUME:.2f} L"


# ---------------- section data ----------------
def depth(y, z, poly):
    best = 9.0
    for a, b in zip(poly, poly[1:] + poly[:1]):
        vy, vz = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((y - a[0]) * vy + (z - a[1]) * vz) / (vy * vy + vz * vz)))
        best = min(best, math.hypot(y - a[0] - t * vy, z - a[1] - t * vz))
    return best


OUTER = outer_ring(0.0)
TIP = max(((y / 1000, z / 1000) for y in range(-20, 21) for z in range(-15, 16)), key=lambda p: depth(*p, OUTER))
DMAX = depth(*TIP, OUTER)
verts = [v.co for o in BODY for v in o.data.vertices]
REPORT["bbox_in"] = [round((max(v[i] for v in verts) - min(v[i] for v in verts)) / 0.0254, 2) for i in range(3)]
REPORT["tip"], REPORT["scale"], REPORT["total_tris"] = TIP, round(S, 3), sum(r["tris"] for r in REPORT.values() if isinstance(r, dict))
SIDE, TOP = max(abs(p[0]) for p in OUTER), max(p[1] for p in OUTER)
r2 = lambda pts: [[round(a, 5), round(b, 5)] for a, b in pts]
data = {
    "units": "meters",
    "point_format": "[u, v]: u = Blender +Y = three.js -Z; v = Blender +Z = three.js +Y",
    "to_threejs": "(0, v, -u)",
    "reference": {"length_m": LENGTH, "girth_m": round(perimeter(OUTER), 5),
                  "pan_level_v": round(min(v.z for v in verts), 5), "twine_x": [round(x, 5) for x in TWINE_X]},
    "thermal_center": {"u": round(TIP[0], 5), "v": round(TIP[1], 5), "max_depth_m": round(DMAX, 5)},
    # probe 1 goes in from the top at a slant, probe 2 from the side at about half the height. Both tips are on the
    # cut face, 30 mm apart. Points are (y, z[, x]) in three.js.
    "view": {"body_length_m": round(-2 * min(v.x for v in verts), 4),
             "probe1_entry": [round(TOP + 0.040, 5), round(-TIP[0] + 0.040, 5)], "probe1_anchor": 1,
             "probe2_tip": [round(TIP[1], 5), round(-TIP[0] - 0.030, 5)],
             "probe2_entry": [round(TIP[1] + 0.006, 5), round(-SIDE - 0.040, 5)], "probe2_anchor": 0},
    "polygons": {"outer": r2(OUTER), "meat": r2(meat_ring(OUTER))},
    "notes": "Section at x = 0, halfway between two loops of twine. 'meat' is the outline under the fat cap, which covers the top.",
}
with open(os.path.join(OUT, "pork_loin_cross_section.json"), "w", newline="\n") as f:
    json.dump(data, f, indent=1)

win = bpy.context.window_manager.windows[0]
prev = win.scene
win.scene = scn
try:
    with bpy.context.temp_override(window=win, scene=scn, view_layer=vl):
        bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, "pork_loin.glb"), export_format="GLB", use_active_scene=True,
                                  export_yup=True, export_apply=True, export_cameras=False, export_lights=False)
finally:
    win.scene = prev
print(json.dumps(REPORT))

for o in list(scn.objects):
    bpy.data.objects.remove(o)
bpy.data.scenes.remove(scn)
for coll in (bpy.data.meshes, bpy.data.materials):
    for d in list(coll):
        if d.users == 0 and d.name.startswith("PorkLoin"):
            coll.remove(d)
