# Roast Command: low-poly boneless top loin (strip) roast for the 3D viewer (look "top_loin" in web/js/looks.js).
# Blender coords: X = length, Y = across (+Y = the thinner edge), Z = up (fat cap up).
# Same conventions as build_chicken.py; see "Top loin" in ROAST_MODEL.md.
#
# Builds in a temporary scene and writes top_loin.glb and top_loin_cross_section.json next to this file.
import bpy, bmesh, json, math, os

OUT = os.path.dirname(os.path.abspath(__file__))
SCENE = "RoastCommand_TopLoin"
LENGTH = 7.5 * 0.0254          # a 4.8 lb roast, 7.5 x 7.5 x 2.5 in
GIRTH = 18.5 * 0.0254          # around the width and height at the cut (x = 0)
HALF_W, HALF_H = 0.0953, 0.0318
SQUARE = 4.0                   # superellipse exponent: 2 = ellipse, higher = squarer
TAPER = 0.26                   # how much lower the top is at the +Y edge
M = 25                         # points on the top half of a ring, and on the bottom half (~9 mm edges)
END_R = 0.012                  # rounding of the two cut ends
FAT_T = 0.009                  # fat cap at its thickest
FAT_K = range(2, M - 1)        # ring points under the fat cap
FAT_INSET = 0.0008             # the cap reaches this far into the meat, so that no gap shows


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


def outline(x, cut=0.0):
    """Outer outline (y, z) at x, pulled in by `cut`: counter-clockwise, top from +Y to -Y, then the bottom back."""
    w = HALF_W * (1 + 0.012 * math.sin(75 * x + 0.6)) - cut

    def point(t):
        c, s = math.cos(t), math.sin(t)
        y, e = w * sgnpow(c, 2 / SQUARE), sgnpow(s, 2 / SQUARE)
        a = (y / w + 1) / 2                                       # 0 at -Y, 1 at +Y
        top = HALF_H * (1.05 - TAPER * a * a * (3 - 2 * a)) - cut
        # soft lumps: a flat top has no edges for the viewer to draw. One term for x and one for y keeps the
        # quads flat, so that their diagonals are not drawn.
        lump = 0.0012 * math.sin(85 * x + 0.5) + 0.0010 * math.sin(110 * y + 1.0)
        return y, (top + lump if s > 0 else HALF_H - cut + 0.5 * lump) * e
    dense = [point(math.pi * i / 600) for i in range(1201)]
    return resample(dense[:601], M)[:-1] + resample(dense[600:], M)[:-1]


S = GIRTH / perimeter(outline(0.0))                               # exact girth at the cut
ZMID = sum(f(p[1] for p in outline(0.0)) for f in (min, max)) / 2 * S


def outer_ring(x, cut=0.0):
    return [(y * S, z * S - ZMID) for y, z in outline(x, cut)]


def fat_thick(k):
    if k not in FAT_K:
        return 0.0
    f = (k - FAT_K[0]) / (len(FAT_K) - 1)
    return max(0.0015, FAT_T * math.sin(math.pi * f) ** 0.6 * (0.8 + 0.3 * f))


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


# stations along X: even through the middle with one exactly at 0, then the rounded ends
INNER = LENGTH / 2 - END_R
STATIONS = [(INNER * i / 9, 0.0) for i in range(-9, 10)]
for d in (0.0065, 0.0022, 0.0):                                   # distance from the end face
    c = END_R - math.sqrt(END_R ** 2 - (END_R - d) ** 2)
    STATIONS = [(-LENGTH / 2 + d, c)] + STATIONS + [(LENGTH / 2 - d, c)]
RINGS = [(x, outer_ring(x, c)) for x, c in STATIONS]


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
        rows = 5
        cols = [[ring[0]]]
        for k in range(1, M):
            top, bot = ring[k], ring[2 * M - k]
            col = [top]
            for j in range(1, rows):
                f = j / rows
                p = top.co.lerp(bot.co, f)
                e = math.sin(math.pi * f) * math.sin(math.pi * k / M) ** 0.5
                p.x += side * e * (0.0030 + 0.0012 * math.sin(110 * p.y + 160 * p.z))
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


old = bpy.data.scenes.get(SCENE)
if old:
    for o in list(old.objects):
        bpy.data.objects.remove(o)
    bpy.data.scenes.remove(old)
scn = bpy.data.scenes.new(SCENE)
vl = scn.view_layers[0]
mat = bpy.data.materials.get("TopLoin") or bpy.data.materials.new("TopLoin")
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
    me = bpy.data.meshes.new("TopLoin_" + name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat)
    o = bpy.data.objects.new(name, me)
    o.parent = root
    scn.collection.objects.link(o)
    return o


OBJECTS = [add("Roast_Meat", build_meat), add("Roast_FatCap", build_fat)]
VOLUME = sum(REPORT[o.name]["volume_l"] for o in OBJECTS)
assert all(REPORT[o.name]["nonmanifold"] == 0 for o in OBJECTS)
assert 1.65 < VOLUME < 2.5, f"wrong volume for 4.8 lb: {VOLUME:.2f} L"


# ---------------- section data ----------------
def depth(y, z, poly):
    best = 9.0
    for a, b in zip(poly, poly[1:] + poly[:1]):
        vy, vz = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((y - a[0]) * vy + (z - a[1]) * vz) / (vy * vy + vz * vz)))
        best = min(best, math.hypot(y - a[0] - t * vy, z - a[1] - t * vz))
    return best


OUTER = outer_ring(0.0)
TIP = max(((y / 1000, z / 1000) for y in range(-15, 1) for z in range(-8, 9)), key=lambda p: depth(*p, OUTER))
DMAX = depth(*TIP, OUTER)
verts = [v.co for o in OBJECTS for v in o.data.vertices]
REPORT["bbox_in"] = [round((max(v[i] for v in verts) - min(v[i] for v in verts)) / 0.0254, 2) for i in range(3)]
REPORT["tip"], REPORT["scale"] = TIP, round(S, 3)
r2 = lambda pts: [[round(a, 5), round(b, 5)] for a, b in pts]
data = {
    "units": "meters",
    "point_format": "[u, v]: u = Blender +Y = three.js -Z; v = Blender +Z = three.js +Y",
    "to_threejs": "(0, v, -u)",
    "reference": {"length_m": LENGTH, "girth_m": round(perimeter(OUTER), 5),
                  "pan_level_v": round(min(v.z for v in verts), 5), "twine_x": []},
    "thermal_center": {"u": round(TIP[0], 5), "v": round(TIP[1], 5), "max_depth_m": round(DMAX, 5)},
    # the probes go in from opposite sides, and both tips are on the cut face. Points are (y, z[, x]) in three.js.
    "view": {"body_length_m": round(-2 * min(v.x for v in verts), 4),
             "probe1_entry": [0.020, 0.131], "probe1_anchor": 1,
             "probe2_tip": [round(TIP[1], 5), round(-TIP[0] - 0.045, 5)],
             "probe2_entry": [0.016, -0.131], "probe2_anchor": 0},
    "polygons": {"outer": r2(OUTER), "meat": r2(meat_ring(OUTER))},
    "notes": "Section at x = 0. 'meat' is the outline under the fat cap, which covers the top.",
}
with open(os.path.join(OUT, "top_loin_cross_section.json"), "w", newline="\n") as f:
    json.dump(data, f, indent=1)

win = bpy.context.window_manager.windows[0]
prev = win.scene
win.scene = scn
try:
    with bpy.context.temp_override(window=win, scene=scn, view_layer=vl):
        bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, "top_loin.glb"), export_format="GLB", use_active_scene=True,
                                  export_yup=True, export_apply=True, export_cameras=False, export_lights=False)
finally:
    win.scene = prev
print(json.dumps(REPORT))

for o in list(scn.objects):
    bpy.data.objects.remove(o)
bpy.data.scenes.remove(scn)
for coll in (bpy.data.meshes, bpy.data.materials):
    for d in list(coll):
        if d.users == 0 and d.name.startswith("TopLoin"):
            coll.remove(d)
