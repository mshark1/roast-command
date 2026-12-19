# Roast Command: retro low-poly whole chicken for the 3D viewer (look "chicken" in web/js/looks.js).
# Blender coords: X = length (tail at -X, neck at +X), Y = across, Z = up (breast up).
# Same conventions as build_roast_retro.py; see "Chicken" in ROAST_MODEL.md.
#
# Run inside Blender 4.x:
#   p = r".../assets/build_chicken.py"; exec(compile(open(p).read(), p, "exec"), {"__file__": p})
# Builds in a temporary scene, writes chicken.glb and chicken_cross_section.json next to this
# file, then removes the scene again. Set KEEP = True in the exec globals to keep it.
import bpy, bmesh, json, math, os
from mathutils import Vector

OUT = os.path.dirname(os.path.abspath(__file__))
SCENE = "RoastCommand_Chicken"
LENGTH = 8.0 * 0.0254          # measured body length this model stands for, neck to tail: 4.5 lb bird
DRAWN = 7.0 * 0.0254           # drawn shorter than that on purpose: at true length it looks like a tube
GIRTH = 17.0 * 0.0254          # around the breast at the cut (x = 0)
N = 40                         # points per body ring (~11 mm edges)
SKIN = 0.002                   # drawn as a duller rim on the cut face
GROOVE, GROOVE_W = 0.009, 0.014   # the dip along the breastbone, between the two breast lobes

# body stations: x, half width, height above and below the ring center, ring center z
BODY = [(-0.1000, .016, .012, .010, .006), (-0.0920, .031, .022, .020, .004), (-0.0800, .043, .030, .031, .002),
        (-0.0660, .053, .038, .038, 0), (-0.0520, .060, .045, .042, 0), (-0.0390, .066, .050, .044, 0),
        (-0.0260, .071, .0545, .045, 0), (-0.0130, .075, .058, .046, 0), (0.0000, .078, .0605, .046, 0),
        (0.0130, .080, .062, .046, 0), (0.0260, .0805, .0625, .045, 0), (0.0390, .079, .061, .044, 0),
        (0.0520, .075, .057, .042, 0), (0.0650, .067, .049, .038, 0), (0.0780, .054, .037, .031, 0),
        (0.0890, .038, .024, .022, 0), (0.0970, .020, .012, .012, 0)]
# body cavity: an ellipsoid inside the body, below the breast
CAV_C, CAV_R = (-0.012, 0.0, -0.009), (0.070, 0.043, 0.026)

# limbs, +Y side (mirrored for the other side): (x, y, z, radius) along the limb
DRUM = [(-0.026, .066, -.004, .006), (-0.029, .068, -.004, .019), (-0.038, .070, -.003, .0275), (-0.053, .067, .001, .0275),
        (-0.070, .060, .006, .0225), (-0.087, .051, .011, .0165), (-0.103, .042, .015, .0115), (-0.118, .034, .018, .0085),
        (-0.128, .029, .020, .0085), (-0.133, .026, .021, .0125), (-0.141, .022, .022, .0125), (-0.146, .020, .023, .006)]
THIGH = [(-0.080, .040, -.020, .008), (-0.074, .046, -.019, .021), (-0.060, .054, -.017, .0275),
         (-0.044, .059, -.014, .0275), (-0.031, .062, -.011, .020), (-0.025, .063, -.010, .008)]
# the wing in two pieces: as one tube it folds through itself at the elbow, which breaks the union
WING = [(0.072, .046, .014, .006), (0.070, .052, .011, .0135), (0.058, .064, .003, .0150), (0.044, .073, -.007, .0135),
        (0.033, .077, -.015, .0130), (0.026, .079, -.020, .007)]
WINGTIP = [(0.022, .077, -.024, .006), (0.029, .077, -.025, .0120), (0.041, .075, -.027, .0115), (0.055, .070, -.028, .0105),
           (0.068, .062, -.027, .0085), (0.079, .054, -.025, .0045)]


def sgnpow(v, p):
    return math.copysign(abs(v) ** p, v)


def ring(w, top, bot, zc, groove=1.0):
    """Body outline (y, z), counter-clockwise from the bottom center."""
    pts = []
    for k in range(N):
        t = -math.pi / 2 + 2 * math.pi * k / N
        c, s = math.cos(t), math.sin(t)
        n = 2.0 if s > 0 else 2.9          # domed breast, flat back
        y = w * sgnpow(c, 2 / n)
        z = (top if s > 0 else bot) * sgnpow(s, 2 / n)
        if s > 0:
            z -= groove * GROOVE * math.exp(-(y / GROOVE_W) ** 2) * min(1, w / 0.06)
        pts.append((y, z + zc))
    return pts


def perimeter(p):
    return sum(math.dist(p[i], p[(i + 1) % len(p)]) for i in range(len(p)))


SECTION = next(b for b in BODY if b[0] == 0.0)
S = GIRTH / perimeter(ring(*SECTION[1:]))                  # cross-section scale: exact girth at the cut
OUTER = [(y * S, z * S) for y, z in ring(*SECTION[1:])]
ZMID = (max(p[1] for p in OUTER) + min(p[1] for p in OUTER)) / 2
OUTER = [(y, z - ZMID) for y, z in OUTER]
SX = DRAWN / (BODY[-1][0] - BODY[0][0])                   # body length, without the legs
X = lambda x: x * SX
YZ = lambda y, z: (y * S, z * S - ZMID)


def loft(bm, rings):
    """Closed tube through equal-length rings of 3D points, ends closed with a fan."""
    vs = [[bm.verts.new(p) for p in r] for r in rings]
    n = len(vs[0])
    for a, b in zip(vs[:-1], vs[1:]):
        for k in range(n):
            bm.faces.new((a[k], a[(k + 1) % n], b[(k + 1) % n], b[k]))
    for r in (vs[0], vs[-1]):
        c = bm.verts.new(sum((v.co for v in r), Vector()) / n)
        for k in range(n):
            bm.faces.new((r[k], r[(k + 1) % n], c))


def limb(bm, path, side, n=12, flat=1.0):
    pts = [Vector((X(x), *YZ(y * side, z))) for x, y, z, _ in path]
    rings = []
    for i, p in enumerate(pts):
        d = (pts[min(i + 1, len(pts) - 1)] - pts[max(i - 1, 0)]).normalized()
        u = d.cross(Vector((0, 0, 1))).normalized()
        v = u.cross(d)
        r = path[i][3] * S
        rings.append([p + u * (r * flat * math.cos(2 * math.pi * k / n)) + v * (r * math.sin(2 * math.pi * k / n))
                      for k in range(n)])
    loft(bm, rings)


old = bpy.data.scenes.get(SCENE)
if old:
    for o in list(old.objects):
        bpy.data.objects.remove(o)
    bpy.data.scenes.remove(old)
scn = bpy.data.scenes.new(SCENE)


def obj(name, build):
    bm = bmesh.new()
    build(bm)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new(name, me)
    scn.collection.objects.link(o)
    return o


def build_cavity(bm):
    bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=12, radius=1.0)
    for v in bm.verts:    # sphere axis along X
        x, y, z = v.co.z, v.co.x, v.co.y
        v.co = (X(CAV_C[0] + x * CAV_R[0]), *YZ(CAV_C[1] + y * CAV_R[1], CAV_C[2] + z * CAV_R[2]))


body = obj("Chicken_Meat", lambda bm: loft(bm, [[(X(x), *YZ(*p)) for p in ring(w, t, b, zc)] for x, w, t, b, zc in BODY]))
tools = [obj("limb", lambda bm, a=a: limb(bm, *a)) for side in (1, -1)
         for a in ((THIGH, side), (DRUM, side), (WING, side, 10), (WINGTIP, side, 9))]
cavity = obj("cavity", build_cavity)

# one closed surface: legs and wings joined on, cavity cut out
for o, op in [(t, "UNION") for t in tools] + [(cavity, "DIFFERENCE")]:
    m = body.modifiers.new(op, "BOOLEAN")
    m.object, m.operation, m.solver = o, op, "EXACT"
vl = scn.view_layers[0]
vl.update()
dg = vl.depsgraph
dg.update()
me = bpy.data.meshes.new_from_object(body.evaluated_get(dg))
body.modifiers.clear()
body.data = me
for o in tools + [cavity]:
    bpy.data.objects.remove(o)

bm = bmesh.new()
bm.from_mesh(me)
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=2e-4)
bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
# no recalc_face_normals here: it would turn the cavity wall outward, and the viewer's cut face would fill it in
NONMANIFOLD = sum(not e.is_manifold for e in bm.edges)
VOLUME = bm.calc_volume(signed=True)
bm.to_mesh(me)
bm.free()
for p in me.polygons:
    p.use_smooth = False
mat = bpy.data.materials.get("Chicken") or bpy.data.materials.new("Chicken")
mat.use_nodes = True
bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
bsdf.inputs["Base Color"].default_value = (0.55, 0.22, 0.06, 1)
bsdf.inputs["Roughness"].default_value = 0.6
me.materials.clear()
me.materials.append(mat)
root = bpy.data.objects.new("Roast", None)      # the viewer looks for these two names
scn.collection.objects.link(root)
body.name = "Roast_Meat"
body.parent = root


# ---------------- section data ----------------
def inside(y, z, poly):
    c = False
    for (y1, z1), (y2, z2) in zip(poly, poly[1:] + poly[:1]):
        if (z1 > z) != (z2 > z) and y < (y2 - y1) * (z - z1) / (z2 - z1) + y1:
            c = not c
    return c


def depth(y, z, poly):
    best = 9.0
    for a, b in zip(poly, poly[1:] + poly[:1]):
        vy, vz = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((y - a[0]) * vy + (z - a[1]) * vz) / (vy * vy + vz * vz)))
        best = min(best, math.hypot(y - a[0] - t * vy, z - a[1] - t * vz))
    return best if inside(y, z, poly) else 0.0


def inset(poly, d):
    out = []
    for i, p in enumerate(poly):
        a, b = poly[i - 1], poly[(i + 1) % len(poly)]
        l = math.dist(a, b)
        out.append((p[0] - (b[1] - a[1]) / l * d, p[1] + (b[0] - a[0]) / l * d))
    return out


k = math.sqrt(1 - ((0 - CAV_C[0]) / CAV_R[0]) ** 2)        # the cavity's size at x = 0
CAVITY = [YZ(CAV_R[1] * k * math.cos(2 * math.pi * i / 32), CAV_C[2] + CAV_R[2] * k * math.sin(2 * math.pi * i / 32))
          for i in range(32)]
# Probe 1: the middle of a breast lobe, on the cut face. Deeper points (against the cavity)
# are drawn at the same temperature, because the engine's model has no cavity. Probe 2: the inner thigh.
TIP = YZ(0.031, 0.030)
THIGH_TIP, THIGH_ENTRY = (-0.053, -0.052, -0.014), (-0.062, -0.088, 0.080)
DMAX = depth(*TIP, OUTER)
assert inside(*TIP, OUTER) and not inside(*TIP, CAVITY) and NONMANIFOLD == 0
assert 1.4e-3 < VOLUME < 2.0e-3, f"wrong volume, check the booleans: {VOLUME * 1000:.2f} L"

verts = [v.co for v in me.vertices]
REPORT = {"tris": sum(len(p.vertices) - 2 for p in me.polygons), "nonmanifold": NONMANIFOLD,
          "volume_l": round(VOLUME * 1000, 2), "girth_in": round(perimeter(OUTER) / 0.0254, 2),
          "bbox": [[round(f(v[i] for v in verts), 4) for i in range(3)] for f in (min, max)], "max_depth_m": round(DMAX, 4)}
def probe(p):
    y, z = YZ(p[1], p[2])
    return [round(z, 5), round(-y, 5), round(X(p[0]), 5)]


r2 = lambda pts: [[round(a, 5), round(b, 5)] for a, b in pts]
data = {
    "units": "meters",
    "point_format": "[u, v]: u = Blender +Y = three.js -Z; v = Blender +Z = three.js +Y",
    "to_threejs": "(0, v, -u)",
    "reference": {"length_m": LENGTH, "girth_m": round(perimeter(OUTER), 5),
                  "pan_level_v": round(min(v.z for v in verts), 5), "twine_x": []},
    "thermal_center": {"u": round(TIP[0], 5), "v": round(TIP[1], 5), "max_depth_m": round(DMAX, 5)},
    # body_length_m: twice the reach of the kept (leg) half. Probes: (y, z, x) in three.js; anchor 0 / 1 puts
    # the label right / left of the handle.
    "view": {"body_length_m": round(-2 * min(v.x for v in verts), 4),
             "probe1_entry": [0.098, round(-TIP[0] - 0.025, 5), 0], "probe1_anchor": 0,
             "probe2_tip": probe(THIGH_TIP), "probe2_entry": probe(THIGH_ENTRY), "probe2_anchor": 1},
    "polygons": {"outer": r2(OUTER), "meat": r2(inset(OUTER, SKIN)), "cavity": r2(CAVITY)},
    "notes": "Section at x = 0, through the breast. 'meat' is the outline inside the skin; 'cavity' is empty.",
}
with open(os.path.join(OUT, "chicken_cross_section.json"), "w", newline="\n") as f:
    json.dump(data, f, indent=1)

win = bpy.context.window_manager.windows[0]
prev = win.scene
win.scene = scn
try:
    with bpy.context.temp_override(window=win, scene=scn, view_layer=vl):
        bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, "chicken.glb"), export_format="GLB", use_active_scene=True,
                                  export_yup=True, export_apply=True, export_cameras=False, export_lights=False)
finally:
    win.scene = prev
print(json.dumps(REPORT))

if not globals().get("KEEP"):
    for o in list(scn.objects):
        bpy.data.objects.remove(o)
    bpy.data.scenes.remove(scn)
    for coll in (bpy.data.meshes, bpy.data.materials):
        for d in list(coll):
            if d.users == 0 and d.name.split(".")[0] in ("Chicken_Meat", "limb", "cavity", "Chicken"):
                coll.remove(d)
