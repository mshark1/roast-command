# Retro "90s CG" variant of the Roast Command rib roast: boneless, tied with butcher's twine.
# Low-ish poly, evenly faceted, flat shaded, per-face thermal vertex colors.
# Blender coords: X = length (spine axis), Y = across (+Y = fat-cap / tapering side), Z = up.
#
# Run inside Blender 4.x:  OUT = r".../assets/"; exec(open(OUT + "build_roast_retro.py").read())
# Builds export objects in collection "RoastCommand" and the style-test preview rig in
# "RoastCommand_Preview" (scene "RoastCommand"; both collections are cleared first).
# Then call render_preview() / export_all() / save_blend_copy() (or set RUN_OUTPUT = True first).
import bpy, bmesh, math, json, os
from mathutils import Vector

# Output folder (trailing slash). Set OUT before exec(), where __file__ is undefined.
OUT = globals().get("OUT") or os.path.dirname(os.path.abspath(__file__)).replace("\\", "/") + "/"
L = 0.19              # 7.5 in: 3-rib-equivalent, ~7 lb roast
N_RIBS = 3            # reference only (boneless model)
N_PROF = 48           # profile points (~11 mm edges)
CAP_NX, CAP_NY = 15, 9  # end-cap Coons grid; 2*(CAP_NX+CAP_NY) must equal N_PROF
H = L / 24            # station spacing along X (7.9 mm); twine loops land on stations
END_R = 2 * H         # end rounding radius (15.8 mm)
X0 = L / 2 - END_R
ROUND_PHI = (30, 60, 90)
END_JIT = 0.003       # irregularity of the rounded ends (m)
TARGET_GIRTH = 21 * 0.0254

# teardrop end view: fuller on -Y, tapering toward +Y, slightly concave bottom
A, B_TOP, B_BOT = 0.088, 0.060, 0.046
N_FULL, N_TIP, N_BOTE = 2.7, 2.2, 3.4
TAPER_TOP, TAPER_BOT = 0.20, 0.10
CONCAVE, CONCAVE_W, CONCAVE_Y = 0.011, 0.048, -0.005
FAT_T = 0.013
FAT_START, FAT_END = math.radians(-35), math.radians(165)
FAT_INSET = 0.0008

# twine
N_TWINE = 6
TWINE_X = [-L / 2 + (i + 0.5) * L / N_TWINE for i in range(N_TWINE)]   # = +-2H, +-6H, +-10H
TW_R, TW_SIDES, TW_EMBED = 0.0028, 8, 0.25    # tube radius, sides, fraction of radius sunk in
PINCH, BULGE, PINCH_SIG = 0.0040, 0.0010, 0.007

# mid-cook thermal state used for the baked vertex colors / preview
T_CORE_F, T_SURF_F, N_BANDS = 95.0, 140.0, 8
RAMP = [(0.00, (0.02, 0.02, 0.45)), (0.18, (0.00, 0.25, 1.00)), (0.38, (0.00, 0.95, 1.00)),
        (0.56, (0.10, 1.00, 0.25)), (0.76, (1.00, 0.95, 0.00)), (0.90, (1.00, 0.45, 0.00)),
        (1.00, (1.00, 0.05, 0.05))]
TWINE_RGB = (1.0, 0.42, 0.03)
WIRE_RGB = (0.15, 1.0, 0.9)
GHOST_DX = 0.13       # preview: removed half is pulled back along -X and drawn as wire only

SCALE_YZ = 1.0


def sgnpow(v, p):
    return math.copysign(abs(v) ** p, v)


def base_pt(t):
    c, s = math.cos(t), math.sin(t)
    n = N_TIP if c >= 0 else N_FULL
    if s >= 0:
        y = A * sgnpow(c, 2 / n)
        z = B_TOP * sgnpow(s, 2 / n) * (1 - TAPER_TOP * y / A)
    else:
        nb = (n + N_BOTE) / 2
        y = A * sgnpow(c, 2 / nb)
        z = B_BOT * sgnpow(s, 2 / nb) * (1 - TAPER_BOT * y / A)
        z += CONCAVE * math.exp(-((y - CONCAVE_Y) / CONCAVE_W) ** 2) * min(1.0, -s * 3)
    return y, z


def meat_pt(t, x):
    y, z = base_pt(t)
    w = 1 + 0.008 * math.sin(3 * t + 1.0) + 0.005 * math.sin(5 * t + 18 * x)
    return y * w * SCALE_YZ, z * w * SCALE_YZ


def fat_thick(t):
    if t < FAT_START or t > FAT_END:
        return 0.0
    u = (t - FAT_START) / (FAT_END - FAT_START)
    w = min(1.0, u / 0.18, (1 - u) / 0.18)
    w = w * w * (3 - 2 * w)
    return max(0.0015, FAT_T * w * (0.85 + 0.3 * math.sin(math.pi * min(1, u * 1.3)))) * SCALE_YZ


def build_ts():
    M = 4000
    ts = [-math.pi / 2 + 2 * math.pi * i / M for i in range(M + 1)]
    pts = [base_pt(t) for t in ts]
    acc = [0.0]
    for i in range(M):
        acc.append(acc[-1] + math.dist(pts[i], pts[i + 1]))
    out, j = [], 0
    for k in range(N_PROF):
        target = acc[-1] * k / N_PROF
        while acc[j + 1] < target:
            j += 1
        f = (target - acc[j]) / (acc[j + 1] - acc[j])
        out.append(ts[j] + f * (ts[j + 1] - ts[j]))
    return out


TS = build_ts()
FAT_K = [k for k, t in enumerate(TS) if FAT_START <= t <= FAT_END]


def profile(x):
    pts = [meat_pt(t, x) for t in TS]
    n = len(pts)
    nrm = []
    for k in range(n):
        a, b = pts[(k - 1) % n], pts[(k + 1) % n]
        l = math.hypot(b[0] - a[0], b[1] - a[1])
        nrm.append(((b[1] - a[1]) / l, -(b[0] - a[0]) / l))
    return pts, nrm


def offset(pts, nrm, d):
    if isinstance(d, (int, float)):
        d = [d] * len(pts)
    return [(p[0] + n[0] * dd, p[1] + n[1] * dd) for p, n, dd in zip(pts, nrm, d)]


def scallop(x):
    """Inset (m) of the surface: pinched under each twine loop, slightly bulged between."""
    g = max(math.exp(-((x - xt) / PINCH_SIG) ** 2) for xt in TWINE_X)
    return PINCH * g - BULGE * (1 - g)


def outer_profile(x, ins=0.0):
    p, n = profile(x)
    return offset(p, n, [fat_thick(t) - ins for t in TS]), p, n


def perimeter(pts):
    return sum(math.dist(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts)))


for _ in range(3):  # calibrate outer girth at the cut (x = 0, between loops)
    SCALE_YZ *= TARGET_GIRTH / perimeter(outer_profile(0.0, scallop(0.0))[0])

allp = []
for xx in (-L / 2, 0, L / 2):
    o, p, _ = outer_profile(xx)
    allp += o + p
CY = (max(q[0] for q in allp) + min(q[0] for q in allp)) / 2
CZ = (max(q[1] for q in allp) + min(q[1] for q in allp)) / 2


def sh(pts):
    return [(p[0] - CY, p[1] - CZ) for p in pts]


def stations():
    """(x, total inset, end-rounding fraction 0..1)."""
    rnd = [(X0 + END_R * math.sin(math.radians(a)), END_R * (1 - math.cos(math.radians(a))),
            1 - math.cos(math.radians(a))) for a in ROUND_PHI]
    st = [(-x, i, r) for x, i, r in rnd[::-1]] + [(j * H, 0.0, 0.0) for j in range(-10, 11)] + rnd
    return [(x, i + scallop(x), r) for x, i, r in st]


ST = stations()


def end_jit(x, r, k):
    if r <= 0:
        return 0.0
    ph = 1.3 if x > 0 else 4.1
    return math.copysign(1, x) * END_JIT * r * (math.sin(3 * TS[k] + ph) - 0.5 + 0.5 * math.sin(5 * TS[k] + 2 * ph))


# ---------------- thermal depth field (distance below the meat+fat outline) ----------------
_INS0 = scallop(0.0)
OUTER0 = sh(outer_profile(0.0, _INS0)[0])
_p0, _n0 = profile(0.0)
MEAT0 = sh(offset(_p0, _n0, -_INS0))


def _inside(y, z, poly):
    c, n = False, len(poly)
    for i in range(n):
        (y1, z1), (y2, z2) = poly[i], poly[(i + 1) % n]
        if (z1 > z) != (z2 > z) and y < (y2 - y1) * (z - z1) / (z2 - z1) + y1:
            c = not c
    return c


def _dseg(y, z, a, b):
    vy, vz = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((y - a[0]) * vy + (z - a[1]) * vz) / (vy * vy + vz * vz)))
    return math.hypot(y - a[0] - t * vy, z - a[1] - t * vz)


def depth2(y, z):
    if not _inside(y, z, OUTER0):
        return 0.0
    n = len(OUTER0)
    return min(_dseg(y, z, OUTER0[i], OUTER0[(i + 1) % n]) for i in range(n))


_best = (0.0, 0.0, 0.0)
ys = [q[0] for q in OUTER0]
zs = [q[1] for q in OUTER0]
for i in range(61):
    for j in range(41):
        y = min(ys) + (max(ys) - min(ys)) * i / 60
        z = min(zs) + (max(zs) - min(zs)) * j / 40
        d = depth2(y, z)
        if d > _best[0]:
            _best = (d, y, z)
DMAX, CORE_Y, CORE_Z = _best


def depth3(x, y, z):
    return min(depth2(y, z), max(0.0, L / 2 - abs(x)))


def thermal_v(d):           # 1 = surface temp, 0 = core temp
    return (1 - min(1.0, d / DMAX)) ** 1.6


def ramp(v):
    for (a, ca), (b, cb) in zip(RAMP[:-1], RAMP[1:]):
        if v <= b:
            f = (v - a) / (b - a)
            return tuple(ca[i] + (cb[i] - ca[i]) * f for i in range(3))
    return RAMP[-1][1]


def thermal_rgb(d):
    q = min(N_BANDS - 1, int(thermal_v(d) * N_BANDS))
    return ramp(q / (N_BANDS - 1))


# ---------------- mesh builders ----------------
def coons(bm, ring_v, ring_p, x, nx, ny, normal_sign=0):
    """Quad grid filling a closed ring (len 2(nx+ny)), ring index 0 = bottom centre."""
    N = len(ring_p)
    start = nx // 2

    def bidx(i, j):
        if j == 0:
            b = i
        elif i == nx:
            b = nx + j
        elif j == ny:
            b = nx + ny + (nx - i)
        else:
            b = 2 * nx + ny + (ny - j)
        return (b - start) % N

    P = lambda i, j: ring_p[bidx(i, j)]
    c00, c10, c01, c11 = P(0, 0), P(nx, 0), P(0, ny), P(nx, ny)
    V = {}
    for i in range(nx + 1):
        for j in range(ny + 1):
            if i in (0, nx) or j in (0, ny):
                V[i, j] = ring_v[bidx(i, j)] if ring_v else None
                if V[i, j] is None:
                    q = P(i, j)
                    V[i, j] = bm.verts.new((x, q[0], q[1]))
                continue
            s, t = i / nx, j / ny
            q = []
            for c in range(2):
                q.append((1 - t) * P(i, 0)[c] + t * P(i, ny)[c] + (1 - s) * P(0, j)[c] + s * P(nx, j)[c]
                         - ((1 - s) * (1 - t) * c00[c] + s * (1 - t) * c10[c] + (1 - s) * t * c01[c] + s * t * c11[c]))
            V[i, j] = bm.verts.new((x, q[0], q[1]))
    for i in range(nx):
        for j in range(ny):
            f = [V[i, j], V[i + 1, j], V[i + 1, j + 1], V[i, j + 1]]   # +X normal
            bm.faces.new(f[::-1] if normal_sign < 0 else f)


def ring_pts(x, ins):
    p, n = profile(x)
    return sh(offset(p, n, -ins))


def build_meat(bm, sts, cap_lo=True, cap_hi=True, dx=0.0):
    rings = [(x, ring_pts(x, ins), r) for x, ins, r in sts]
    vr = [[bm.verts.new((x + dx + end_jit(x, r, k), p[0], p[1])) for k, p in enumerate(pts)] for x, pts, r in rings]
    for a, b in zip(vr[:-1], vr[1:]):
        for k in range(N_PROF):
            k2 = (k + 1) % N_PROF
            bm.faces.new((a[k], a[k2], b[k2], b[k]))
    if cap_lo:
        coons(bm, vr[0], rings[0][1], rings[0][0] + dx, CAP_NX, CAP_NY)
    if cap_hi:
        coons(bm, vr[-1], rings[-1][1], rings[-1][0] + dx, CAP_NX, CAP_NY)


def build_fat(bm, sts, cap_lo=True, cap_hi=True, dx=0.0):
    vr = []
    for x, ins, r in sts:
        p, n = profile(x)
        xs = x + math.copysign(0.0002, x) if abs(x) > L / 2 - 1e-6 else x
        outer = [(p[k][0] + n[k][0] * (fat_thick(TS[k]) - ins), p[k][1] + n[k][1] * (fat_thick(TS[k]) - ins)) for k in FAT_K]
        inner = [(p[k][0] - n[k][0] * (FAT_INSET + ins), p[k][1] - n[k][1] * (FAT_INSET + ins)) for k in FAT_K]
        ks = FAT_K + FAT_K[::-1]
        vr.append([bm.verts.new((xs + dx + end_jit(x, r, k), q[0], q[1])) for k, q in zip(ks, sh(outer + inner[::-1]))])
    for a, b in zip(vr[:-1], vr[1:]):
        n = len(a)
        for k in range(n):
            k2 = (k + 1) % n
            bm.faces.new((a[k], a[k2], b[k2], b[k]))
    M = len(FAT_K)
    for ring, on in ((vr[0], cap_lo), (vr[-1], cap_hi)):
        if on:
            for i in range(M - 1):
                bm.faces.new((ring[i], ring[i + 1], ring[2 * M - 2 - i], ring[2 * M - 1 - i]))


def build_twine(bm, xs, dx=0.0):
    """One closed tube per loop, riding on the pinched outer (meat+fat) surface."""
    for xt in xs:
        ins = scallop(xt)
        p, n = profile(xt)
        surf = sh(offset(p, n, [fat_thick(t) - ins for t in TS]))
        c = [(q[0] + nn[0] * TW_R * (1 - TW_EMBED), q[1] + nn[1] * TW_R * (1 - TW_EMBED)) for q, nn in zip(surf, n)]
        rings = []
        for k in range(N_PROF):
            a, b = c[(k - 1) % N_PROF], c[(k + 1) % N_PROF]
            l = math.hypot(b[0] - a[0], b[1] - a[1])
            ny, nz = (b[1] - a[1]) / l, -(b[0] - a[0]) / l
            rings.append([bm.verts.new((xt + dx + TW_R * math.cos(2 * math.pi * s / TW_SIDES),
                                        c[k][0] + ny * TW_R * math.sin(2 * math.pi * s / TW_SIDES),
                                        c[k][1] + nz * TW_R * math.sin(2 * math.pi * s / TW_SIDES)))
                          for s in range(TW_SIDES)])
        for k in range(N_PROF):
            a, b = rings[k], rings[(k + 1) % N_PROF]
            for s in range(TW_SIDES):
                s2 = (s + 1) % TW_SIDES
                bm.faces.new((a[s], a[s2], b[s2], b[s]))


# ---------------- materials ----------------
def emission_mat(name, rgb, strength):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    e = nt.nodes.new("ShaderNodeEmission")
    e.inputs["Color"].default_value = (*rgb, 1)
    e.inputs["Strength"].default_value = strength
    o = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(e.outputs[0], o.inputs["Surface"])
    m.diffuse_color = (*rgb, 1)
    return m


def thermal_export_mat():
    """Plain Principled with base color = vertex color 'Col' (exports as COLOR_0 x white)."""
    m = bpy.data.materials.get("Retro_Thermal") or bpy.data.materials.new("Retro_Thermal")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    ca = nt.nodes.new("ShaderNodeVertexColor")
    ca.layer_name = "Col"
    b = nt.nodes.new("ShaderNodeBsdfPrincipled")
    b.inputs["Roughness"].default_value = 0.8
    o = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(ca.outputs["Color"], b.inputs["Base Color"])
    nt.links.new(b.outputs[0], o.inputs["Surface"])
    return m


def preview_fill_mat():
    """Flat-lit diffuse + self-illumination of the thermal vertex color (preview only)."""
    m = bpy.data.materials.get("Retro_Fill") or bpy.data.materials.new("Retro_Fill")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    ca = nt.nodes.new("ShaderNodeVertexColor")
    ca.layer_name = "Col"
    d = nt.nodes.new("ShaderNodeBsdfDiffuse")
    e = nt.nodes.new("ShaderNodeEmission")
    e.inputs["Strength"].default_value = 0.45
    add = nt.nodes.new("ShaderNodeAddShader")
    o = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(ca.outputs["Color"], d.inputs["Color"])
    nt.links.new(ca.outputs["Color"], e.inputs["Color"])
    nt.links.new(d.outputs[0], add.inputs[0])
    nt.links.new(e.outputs[0], add.inputs[1])
    nt.links.new(add.outputs[0], o.inputs["Surface"])
    return m


def finish(bm, name, mat, coll, color_fn):
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)
    if all(e.is_manifold for e in bm.edges):
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    attr = me.color_attributes.new("Col", "BYTE_COLOR", "CORNER")
    for p in me.polygons:
        p.use_smooth = False
        c = p.center
        rgb = color_fn(c.x, c.y, c.z)
        for li in p.loop_indices:
            attr.data[li].color_srgb = (*rgb, 1.0)
    me.color_attributes.active_color = attr
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    return ob


def tri_count(ob):
    return sum(len(p.vertices) - 2 for p in ob.data.polygons)


def nonmanifold(ob):
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    n = sum(1 for e in bm.edges if not e.is_manifold)
    bm.free()
    return n


meat_color = lambda x, y, z: thermal_rgb(depth3(x, y, z))
twine_color = lambda x, y, z: TWINE_RGB

# ---------------- scene / collections (cleared) ----------------
scn = bpy.data.scenes.get("RoastCommand") or bpy.data.scenes.new("RoastCommand")


def get_coll(name):
    c = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    if c.name not in scn.collection.children:
        scn.collection.children.link(c)
    for ob in list(c.objects):
        data = ob.data
        bpy.data.objects.remove(ob)
        if data is not None and data.users == 0:
            for T, kind in ((bpy.types.Mesh, bpy.data.meshes), (bpy.types.Curve, bpy.data.curves),
                            (bpy.types.Camera, bpy.data.cameras), (bpy.types.Light, bpy.data.lights)):
                if isinstance(data, T):
                    kind.remove(data)
                    break
    return c


coll = get_coll("RoastCommand")
pcoll = get_coll("RoastCommand_Preview")
MAT = thermal_export_mat()

# ---------------- export objects (full roast) ----------------
bm = bmesh.new(); build_meat(bm, ST)
meat = finish(bm, "Roast_Meat", MAT, coll, meat_color)
bm = bmesh.new(); build_fat(bm, ST)
fat = finish(bm, "Roast_FatCap", MAT, coll, meat_color)
bm = bmesh.new(); build_twine(bm, TWINE_X)
twine = finish(bm, "Roast_Twine", MAT, coll, twine_color)
root = bpy.data.objects.new("Roast", None)
root.empty_display_type = "PLAIN_AXES"
root.empty_display_size = 0.05
coll.objects.link(root)
for ob in (meat, fat, twine):
    ob.parent = root
EXPORT_OBJS = (root, meat, fat, twine)
for ob in EXPORT_OBJS:
    ob.hide_render = True
    ob.hide_viewport = True


def _bbox(obs):
    vs = [ob.matrix_world @ v.co for ob in obs for v in ob.data.vertices]
    return [round(min(v[i] for v in vs), 4) for i in range(3)], [round(max(v[i] for v in vs), 4) for i in range(3)]


REPORT = {ob.name: dict(tris=tri_count(ob), verts=len(ob.data.vertices), nonmanifold=nonmanifold(ob),
                        bbox=_bbox([ob])) for ob in (meat, fat, twine)}
REPORT["total_tris"] = sum(tri_count(o) for o in (meat, fat, twine))
print(json.dumps(REPORT))
print("girth", perimeter(OUTER0), "DMAX", DMAX, "core", CORE_Y, CORE_Z, "SCALE_YZ", SCALE_YZ)

# ---------------- preview rig ----------------
FILL = preview_fill_mat()


def wire_of(ob, name, rgb, strength, thick):
    w = bpy.data.objects.new(name, ob.data)
    pcoll.objects.link(w)
    w.location = ob.location
    w.material_slots[0].link = "OBJECT"
    w.material_slots[0].material = emission_mat("Retro_Wire_%s" % name, rgb, strength)
    mod = w.modifiers.new("wire", "WIREFRAME")
    mod.thickness = thick
    mod.use_even_offset = True
    mod.use_relative_offset = False
    mod.offset = 0.0
    return w


def build_preview():
    half_hi = [s for s in ST if s[0] >= -1e-9]
    half_lo = [s for s in ST if s[0] <= 1e-9]
    out = {}
    bm = bmesh.new(); build_meat(bm, half_hi, cap_lo=False)
    out["meat"] = finish(bm, "Prev_MeatHalf", FILL, pcoll, meat_color)
    # fine thermal cap at the cut (x = 0), 4x denser than the wire grid, faces -X
    F = 4
    rp = ring_pts(0.0, _INS0)
    fine = []
    for k in range(N_PROF):
        a, b = rp[k], rp[(k + 1) % N_PROF]
        fine += [(a[0] + (b[0] - a[0]) * s / F, a[1] + (b[1] - a[1]) * s / F) for s in range(F)]
    bm = bmesh.new(); coons(bm, None, fine, 0.0, CAP_NX * F, CAP_NY * F, normal_sign=-1)
    finish(bm, "Prev_CutCapThermal", FILL, pcoll, meat_color)
    bm = bmesh.new(); coons(bm, None, rp, -0.0002, CAP_NX, CAP_NY, normal_sign=-1)
    capw = finish(bm, "Prev_CutCapGrid", FILL, pcoll, meat_color)
    bm = bmesh.new(); build_fat(bm, half_hi)
    out["fat"] = finish(bm, "Prev_FatHalf", FILL, pcoll, meat_color)
    tw_mat = emission_mat("Retro_Twine", (1.0, 0.32, 0.0), 1.8)
    bm = bmesh.new(); build_twine(bm, [x for x in TWINE_X if x > 0])
    finish(bm, "Prev_Twine", tw_mat, pcoll, twine_color)
    # removed half, pulled back and drawn as wire only
    bm = bmesh.new(); build_meat(bm, half_lo, dx=-GHOST_DX)
    gm = finish(bm, "Prev_GhostMeat", FILL, pcoll, meat_color)
    bm = bmesh.new(); build_fat(bm, half_lo, dx=-GHOST_DX)
    gf = finish(bm, "Prev_GhostFat", FILL, pcoll, meat_color)
    bm = bmesh.new(); build_twine(bm, [x for x in TWINE_X if x < 0], dx=-GHOST_DX)
    gt = finish(bm, "Prev_GhostTwine", tw_mat, pcoll, twine_color)

    for key in ("meat", "fat"):
        wire_of(out[key], out[key].name + "_Wire", WIRE_RGB, 3.0, 0.0006)
    wire_of(capw, "Prev_CutCapGrid_Wire", WIRE_RGB, 3.0, 0.0004)
    capw.hide_render = capw.hide_viewport = True
    for g in (gm, gf):
        wire_of(g, g.name + "_Wire", WIRE_RGB, 2.0, 0.0004)
        g.hide_render = g.hide_viewport = True

    z_floor = min(q[1] for q in OUTER0 + MEAT0)
    # glowing grid floor
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=48, y_segments=48, size=0.6)
    me = bpy.data.meshes.new("Prev_Grid"); bm.to_mesh(me); bm.free()
    gridsrc = bpy.data.objects.new("Prev_GridSrc", me)
    gridsrc.location = (0, 0, z_floor - 0.001)
    me.materials.append(FILL)
    g = wire_of(gridsrc, "Prev_Grid", (0.1, 1.0, 0.35), 0.7, 0.0006)
    g.location = gridsrc.location
    bpy.data.objects.remove(gridsrc)

    # bounding-box corner brackets
    xs = [-L / 2 - GHOST_DX, L / 2]
    ys = [min(q[0] for q in OUTER0) - TW_R, max(q[0] for q in OUTER0) + TW_R]
    zs = [z_floor, max(q[1] for q in OUTER0)]
    cu = bpy.data.curves.new("Prev_Brackets", "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = 0.0007
    for cx in xs:
        for cy in ys:
            for cz in zs:
                c = Vector((cx, cy, cz))
                for axis, lo, hi in ((0, *xs), (1, *ys), (2, *zs)):
                    e = c.copy()
                    e[axis] += (0.12 if c[axis] == lo else -0.12) * (hi - lo)
                    sp = cu.splines.new("POLY")
                    sp.points.add(1)
                    sp.points[0].co = (*c, 1)
                    sp.points[1].co = (*e, 1)
    br = bpy.data.objects.new("Prev_Brackets", cu)
    cu.materials.append(emission_mat("Retro_Bracket", (0.8, 0.85, 1.0), 2.5))
    pcoll.objects.link(br)

    # probe: enters the top of the kept half, drawn in section on the cut face, tip at the core crosshair
    cm = emission_mat("Retro_Probe", (1.0, 0.2, 0.9), 6.0)
    XF = -0.0012
    cu = bpy.data.curves.new("Prev_CoreMark", "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = 0.0006
    r = 0.009
    sp = cu.splines.new("POLY")
    sp.points.add(15)
    for i in range(16):
        a = 2 * math.pi * i / 16
        sp.points[i].co = (XF, CORE_Y + r * math.cos(a), CORE_Z + r * math.sin(a), 1)
    sp.use_cyclic_u = True
    for dy, dz in ((1, 0), (0, 1)):
        sp = cu.splines.new("POLY")
        sp.points.add(1)
        sp.points[0].co = (XF, CORE_Y - 1.8 * r * dy, CORE_Z - 1.8 * r * dz, 1)
        sp.points[1].co = (XF, CORE_Y + 1.8 * r * dy, CORE_Z + 1.8 * r * dz, 1)
    cu.materials.append(cm)
    pcoll.objects.link(bpy.data.objects.new("Prev_CoreMark", cu))
    tip = Vector((XF, CORE_Y, CORE_Z))
    top = Vector((XF, CORE_Y + 0.025, zs[1] + 0.06))
    cu = bpy.data.curves.new("Prev_Probe", "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = 0.0014
    cu.bevel_resolution = 1
    sp = cu.splines.new("POLY")
    sp.points.add(1)
    sp.points[0].co = (*top, 1)
    sp.points[1].co = (*tip, 1)
    cu.materials.append(emission_mat("Retro_ProbeShaft", (0.9, 0.95, 1.0), 4.0))
    pcoll.objects.link(bpy.data.objects.new("Prev_Probe", cu))
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=1, radius=0.0035)
    me = bpy.data.meshes.new("Prev_ProbeTip"); bm.to_mesh(me); bm.free()
    me.materials.append(cm)
    tipo = bpy.data.objects.new("Prev_ProbeTip", me)
    tipo.location = tip
    pcoll.objects.link(tipo)

    # label
    txt = bpy.data.curves.new("Prev_Label", "FONT")
    txt.body = "PROBE 1   CORE %.0f\u00b0F   SURFACE %.0f\u00b0F" % (T_CORE_F, T_SURF_F)
    txt.size = 0.011
    txt.align_x = "CENTER"
    txt.materials.append(emission_mat("Retro_Label", (0.15, 1.0, 0.9), 3.0))
    lab = bpy.data.objects.new("Prev_Label", txt)
    pcoll.objects.link(lab)

    # camera, light, world, render settings
    cam = bpy.data.objects.new("Retro_Cam", bpy.data.cameras.new("Retro_Cam"))
    cam.data.lens = 40
    pcoll.objects.link(cam)
    sun = bpy.data.objects.new("Retro_Sun", bpy.data.lights.new("Retro_Sun", "SUN"))
    sun.data.energy = 2.5
    sun.rotation_euler = (math.radians(50), math.radians(-25), math.radians(-60))
    pcoll.objects.link(sun)
    scn.camera = cam
    w = bpy.data.worlds.get("Retro_World") or bpy.data.worlds.new("Retro_World")
    w.use_nodes = True
    bgn = next(n for n in w.node_tree.nodes if n.type == "BACKGROUND")
    bgn.inputs["Color"].default_value = (0, 0, 0, 1)
    bgn.inputs["Strength"].default_value = 0.0
    scn.world = w
    try:
        scn.render.engine = "BLENDER_EEVEE_NEXT"
    except TypeError:
        scn.render.engine = "BLENDER_EEVEE"
    scn.eevee.taa_render_samples = 32
    scn.render.resolution_x, scn.render.resolution_y, scn.render.resolution_percentage = 1600, 900, 100
    scn.render.film_transparent = False
    scn.view_settings.view_transform = "Standard"
    scn.view_settings.look = "None"
    scn.use_nodes = True
    nt = scn.node_tree
    nt.nodes.clear()
    rl = nt.nodes.new("CompositorNodeRLayers")
    gl = nt.nodes.new("CompositorNodeGlare")
    gl.glare_type = "FOG_GLOW"
    for k, v in (("Threshold", 0.7), ("Strength", 0.6), ("Size", 0.6)):
        if k in gl.inputs:
            gl.inputs[k].default_value = v
    co = nt.nodes.new("CompositorNodeComposite")
    nt.links.new(rl.outputs["Image"], gl.inputs["Image"])
    nt.links.new(gl.outputs["Image"], co.inputs["Image"])
    return cam, lab


def place_camera(direction, dist, target=(-0.03, 0.0, -0.01), label_offset=(0, 0, 0.0)):
    cam, lab = scn.objects["Retro_Cam"], scn.objects["Prev_Label"]
    t = Vector(target)
    cam.location = t + Vector(direction).normalized() * dist
    cam.rotation_euler = (t - cam.location).to_track_quat("-Z", "Y").to_euler()
    lab.rotation_euler = cam.rotation_euler
    lab.location = Vector((t.x, 0.0, max(q[1] for q in OUTER0) + 0.08)) + Vector(label_offset)


CAM, LABEL = build_preview()
place_camera((-0.62, 0.72, 0.42), 0.66, target=(-GHOST_DX / 2, 0.0, -0.01))


def render_preview(path=OUT + "preview_retro.png"):
    scn.render.filepath = path
    scn.render.image_settings.file_format = "PNG"
    with bpy.context.temp_override(scene=scn):
        bpy.ops.render.render(write_still=True, scene=scn.name)
    print("wrote", path)


def export_all():
    win = bpy.context.window
    prev = win.scene
    win.scene = scn
    vl = scn.view_layers[0]
    try:
        for o in vl.objects:
            o.select_set(False)
        for o in EXPORT_OBJS:
            o.hide_viewport = False
            o.hide_set(False)
            o.select_set(True)
        bpy.ops.export_scene.gltf(filepath=OUT + "roast_retro.glb", export_format="GLB", use_selection=True,
                                  export_yup=True, export_apply=True, export_vertex_color="ACTIVE",
                                  export_materials="EXPORT", export_cameras=False, export_lights=False,
                                  export_extras=False)
        for o in EXPORT_OBJS:
            o.select_set(False)
    finally:
        for o in EXPORT_OBJS:
            o.hide_viewport = True
        win.scene = prev
    if os.path.exists(OUT + "roast_retro_rib.glb"):   # boneless now
        os.remove(OUT + "roast_retro_rib.glb")
    r2 = lambda pts: [[round(a, 5), round(b, 5)] for a, b in pts]
    zmin = min(q[1] for q in OUTER0 + MEAT0)
    data = {
        "units": "meters",
        "point_format": "[u, v]: u = Blender +Y = three.js -Z; v = Blender +Z = three.js +Y",
        "to_threejs": "(0, v, -u)",
        "reference": {"length_m": L, "girth_m": round(perimeter(OUTER0), 5), "girth_in": round(perimeter(OUTER0) / 0.0254, 2),
                      "rib_equivalent": N_RIBS, "boneless": True, "pan_level_v": round(zmin, 5),
                      "twine_x": [round(x, 5) for x in TWINE_X]},
        "thermal_center": {"u": round(CORE_Y, 5), "v": round(CORE_Z, 5), "max_depth_m": round(DMAX, 5)},
        "baked_colors": {"t_core_f": T_CORE_F, "t_surface_f": T_SURF_F, "bands": N_BANDS,
                         "v_of_depth": "v = (1 - min(1, depth / max_depth)) ** 1.6;  T = t_core + (t_surface - t_core) * v",
                         "ramp": [[a, list(c)] for a, c in RAMP]},
        "polygons": {"outer": r2(OUTER0), "meat": r2(MEAT0)},
        "notes": "Section at x = 0 (between twine loops). Teardrop: fuller on -u, tapering toward +u (fat side); "
                 "bottom is slightly concave near u = 0. Under a twine loop the surface is ~3.5 mm further in.",
    }
    with open(OUT + "roast_retro_cross_section.json", "w") as f:
        json.dump(data, f, indent=1)
    print("exported glb + json")


def save_blend_copy(path=OUT + "roast_retro.blend"):
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    print("saved", path)


if globals().get("RUN_OUTPUT"):
    render_preview()
    export_all()
    save_blend_copy()
