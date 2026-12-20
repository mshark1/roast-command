# Roast Command: low-poly bone-in pork rib roast (rack of pork) for the 3D viewer (look "pork_rack" in web/js/looks.js).
# Blender coords: X = length along the backbone, Y = across (+Y = the rib side), Z = up (crust up).
# Same conventions as build_chicken.py; see "Pork rack" in ROAST_MODEL.md.
#
# Builds in a temporary scene and writes pork_rack.glb and pork_rack_cross_section.json next to this file.
import bpy, bmesh, json, math, os
from mathutils import Vector

OUT = os.path.dirname(os.path.abspath(__file__))
SCENE = "RoastCommand_PorkRack"
LENGTH = 8.0 * 0.0254          # a 5 lb center-cut roast
GIRTH = 15.5 * 0.0254          # around the meat at the cut (x = 0), which lies between two ribs
N = 40                         # points per body ring (~10 mm edges)
HALF_W, TOP, BOT = 0.0720, 0.0585, 0.0530
END_R = 0.012                  # rounding of the two cut ends
CRUST = 0.006                  # browned fat and crumbs over the top: drawn as a duller rim on the cut face
RIBS = 8                       # one per inch, none at x = 0
# one rib from the backbone end up the side of the meat and out to the bare tip: (y, z, radius)
RIB = [(0.040, -0.0470, .0065), (0.047, -0.0430, .0100), (0.058, -0.0290, .0100), (0.0645, -0.0100, .0090),
       (0.0660, 0.0100, .0095), (0.0680, 0.0300, .0100), (0.0750, 0.0460, .0090), (0.0860, 0.0590, .0072),
       (0.0990, 0.0690, .0066), (0.1100, 0.0760, .0078), (0.1180, 0.0805, .0082), (0.1215, 0.0822, .0055)]
FLAT = 0.62                    # a rib is a blade: thickness / width, with the width along X


def sgnpow(v, p):
    return math.copysign(abs(v) ** p, v)


def ring(x, cut=0.0):
    """Outline (y, z) of the meat at x, pulled in by `cut`: counter-clockwise from the bottom center."""
    pts = []
    for k in range(N):
        t = -math.pi / 2 + 2 * math.pi * k / N
        c, s = math.cos(t), math.sin(t)
        ny = 2.6 if c > 0 else 2.1                            # flat against the ribs, round on the loin side
        nz = 2.1 if s > 0 else 2.7                            # domed top, flatter bottom
        n = (ny + nz) / 2
        y = (HALF_W * (1 + 0.010 * math.sin(60 * x + 0.8)) - cut) * sgnpow(c, 2 / n)
        z = ((TOP if s > 0 else BOT) - cut) * sgnpow(s, 2 / n)
        if s > 0:                                             # lower toward the ribs, and a lumpy crust
            z *= 1 - 0.10 * y / HALF_W
            z += s * (0.0012 * math.sin(85 * x + 0.5) + 0.0010 * math.sin(115 * y + 1.0))
        pts.append((y, z))
    return pts


def perimeter(p):
    return sum(math.dist(p[i], p[(i + 1) % len(p)]) for i in range(len(p)))


S = GIRTH / perimeter(ring(0.0))                              # exact girth at the cut
ZMID = sum(f(p[1] for p in ring(0.0)) for f in (min, max)) / 2
YZ = lambda y, z: (y * S, (z - ZMID) * S)
OUTER = [YZ(*p) for p in ring(0.0)]

# stations along X: even through the middle with one exactly at 0, then the rounded ends
INNER = LENGTH / 2 - END_R
STATIONS = [(INNER * i / 10, 0.0) for i in range(-10, 11)]
for d in (0.0065, 0.0022, 0.0):                               # distance from the end face
    c = END_R - math.sqrt(END_R ** 2 - (END_R - d) ** 2)
    STATIONS = [(-LENGTH / 2 + d, c)] + STATIONS + [(LENGTH / 2 - d, c)]


def tube(bm, rings):
    vs = [[bm.verts.new(p) for p in r] for r in rings]
    n = len(vs[0])
    for a, b in zip(vs, vs[1:]):
        for k in range(n):
            bm.faces.new((a[k], a[(k + 1) % n], b[(k + 1) % n], b[k]))
    return vs


def close(bm, edge, rows=(), side=0):
    """Close a tube end with smaller copies of its ring and a fan; `rows` is (scale, bulge) from the rim in."""
    n, mid = len(edge), sum((v.co for v in edge), Vector()) / len(edge)
    for f, bulge in rows:
        new = []
        for v in edge_co(edge, mid, f):
            v.x += side * (bulge + 0.0012 * math.sin(110 * v.y + 1.0) * (1 - f) + 0.0010 * math.sin(130 * v.z))
            new.append(bm.verts.new(v))
        for k in range(n):
            bm.faces.new((edge[k], edge[(k + 1) % n], new[(k + 1) % n], new[k]))
        edge = new
    tip = bm.verts.new(sum((v.co for v in edge), Vector()) / n)
    for k in range(n):
        bm.faces.new((edge[k], edge[(k + 1) % n], tip))


def edge_co(edge, mid, f):
    """The ring scaled so that each call gives the same fraction of the first ring's size."""
    size = max((v.co - mid).length for v in edge)
    edge_co.full = max(getattr(edge_co, "full", 0.0), size)
    g = f * edge_co.full / size
    return [mid + (v.co - mid) * g for v in edge]


def build_meat(bm):
    vs = tube(bm, [[(x, *YZ(*p)) for p in ring(x, c)] for x, c in STATIONS])
    for edge, side in ((vs[0], -1), (vs[-1], 1)):
        edge_co.full = 0.0
        close(bm, edge, ((0.80, 0.0015), (0.55, 0.0030), (0.28, 0.0038)), side)


def build_rib(bm, i, n=8):
    x = (i - (RIBS - 1) / 2) * LENGTH / RIBS
    reach = 1 + 0.07 * math.sin(2.3 * i + 0.6)                # bare tips of slightly different lengths
    pts = []
    for y, z, r in RIB:
        out = max(0.0, (z - 0.030) / 0.052)                   # 0 in the meat, 1 at the tip
        y, z = 0.068 + (y - 0.068) * (1 + (reach - 1) * out), 0.030 + (z - 0.030) * (1 + (reach - 1) * out)
        pts.append((Vector((x + 0.004 * out * math.sin(1.7 * i), *YZ(y, z))), r * S))
    rings = []
    for k, (p, r) in enumerate(pts):
        d = (pts[min(k + 1, len(pts) - 1)][0] - pts[max(k - 1, 0)][0]).normalized()
        u = Vector((1, 0, 0))
        v = d.cross(u).normalized()
        rings.append([p + u * (r * math.cos(2 * math.pi * j / n)) + v * (FLAT * r * math.sin(2 * math.pi * j / n)) for j in range(n)])
    vs = tube(bm, rings)
    close(bm, vs[0])
    close(bm, vs[-1])


old = bpy.data.scenes.get(SCENE)
if old:
    for o in list(old.objects):
        bpy.data.objects.remove(o)
    bpy.data.scenes.remove(old)
scn = bpy.data.scenes.new(SCENE)
vl = scn.view_layers[0]


def obj(name, build):
    bm = bmesh.new()
    build(bm)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new("PorkRack_" + name)
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new(name, me)
    scn.collection.objects.link(o)
    return o


body = obj("meat", build_meat)
ribs = [obj("rib", lambda bm, i=i: build_rib(bm, i)) for i in range(RIBS)]
for t in ribs:                                                # one closed surface
    m = body.modifiers.new("rib", "BOOLEAN")
    m.object, m.operation, m.solver = t, "UNION", "EXACT"
vl.update()
dg = vl.depsgraph
dg.update()
me = bpy.data.meshes.new_from_object(body.evaluated_get(dg))
me.name = "PorkRack_joined"
body.modifiers.clear()
body.data = me
for o in ribs:
    bpy.data.objects.remove(o)

bm = bmesh.new()
bm.from_mesh(me)
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=2e-4)
bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
NONMANIFOLD = sum(not e.is_manifold for e in bm.edges)
VOLUME = bm.calc_volume(signed=True)
bm.to_mesh(me)
bm.free()
for p in me.polygons:
    p.use_smooth = False
mat = bpy.data.materials.new("PorkRack")
me.materials.clear()
me.materials.append(mat)
root = bpy.data.objects.new("Roast", None)                    # the viewer looks for these node names
scn.collection.objects.link(root)
body.name = "Roast_Meat"
body.parent = root


# ---------------- section data ----------------
def depth(y, z, poly):
    best = 9.0
    for a, b in zip(poly, poly[1:] + poly[:1]):
        vy, vz = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((y - a[0]) * vy + (z - a[1]) * vz) / (vy * vy + vz * vz)))
        best = min(best, math.hypot(y - a[0] - t * vy, z - a[1] - t * vz))
    return best


def inset(poly):
    """The outline under the crust: CRUST deep over the top, 1.5 mm elsewhere."""
    out = []
    for i, p in enumerate(poly):
        a, b = poly[i - 1], poly[(i + 1) % len(poly)]
        n = math.dist(a, b)
        d = 0.0015 + (CRUST - 0.0015) * min(1.0, max(0.0, p[1] / 0.03))
        out.append((p[0] - (b[1] - a[1]) / n * d, p[1] + (b[0] - a[0]) / n * d))
    return out


TIP = max(((y / 1000, z / 1000) for y in range(-20, 21) for z in range(-20, 21)), key=lambda p: depth(*p, OUTER))
DMAX = depth(*TIP, OUTER)
assert NONMANIFOLD == 0
assert 1.73e-3 < VOLUME < 2.59e-3, f"wrong volume for 5 lb: {VOLUME * 1000:.2f} L"
verts = [v.co for v in me.vertices]
REPORT = {"tris": sum(len(p.vertices) - 2 for p in me.polygons), "volume_l": round(VOLUME * 1000, 2), "scale": round(S, 3),
          "bbox": [[round(f(v[i] for v in verts), 4) for i in range(3)] for f in (min, max)], "tip": TIP, "max_depth_m": round(DMAX, 4)}
r2 = lambda pts: [[round(a, 5), round(b, 5)] for a, b in pts]
data = {
    "units": "meters",
    "point_format": "[u, v]: u = Blender +Y = three.js -Z; v = Blender +Z = three.js +Y",
    "to_threejs": "(0, v, -u)",
    "reference": {"length_m": LENGTH, "girth_m": round(perimeter(OUTER), 5),
                  "pan_level_v": round(min(v.z for v in verts), 5), "twine_x": []},
    "thermal_center": {"u": round(TIP[0], 5), "v": round(TIP[1], 5), "max_depth_m": round(DMAX, 5)},
    # both probes go in from the loin side and the top, away from the ribs. Points are (y, z[, x]) in three.js.
    "view": {"body_length_m": round(-2 * min(v.x for v in verts), 4),
             "probe1_entry": [0.096, round(-TIP[0] + 0.046, 5)], "probe1_anchor": 1,
             "probe2_tip": [round(TIP[1] - 0.004, 5), round(-TIP[0] + 0.026, 5)],
             "probe2_entry": [0.036, 0.108], "probe2_anchor": 1},
    "polygons": {"outer": r2(OUTER), "meat": r2(inset(OUTER))},
    "notes": "Section at x = 0, between two ribs. 'meat' is the outline under the crust. The ribs are outside 'outer'.",
}
with open(os.path.join(OUT, "pork_rack_cross_section.json"), "w", newline="\n") as f:
    json.dump(data, f, indent=1)

win = bpy.context.window_manager.windows[0]
prev = win.scene
win.scene = scn
try:
    with bpy.context.temp_override(window=win, scene=scn, view_layer=vl):
        bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, "pork_rack.glb"), export_format="GLB", use_active_scene=True,
                                  export_yup=True, export_apply=True, export_cameras=False, export_lights=False)
finally:
    win.scene = prev
print(json.dumps(REPORT))

for o in list(scn.objects):
    bpy.data.objects.remove(o)
bpy.data.scenes.remove(scn)
for coll in (bpy.data.meshes, bpy.data.materials):
    for d in list(coll):
        if d.users == 0 and d.name.startswith("PorkRack"):
            coll.remove(d)
