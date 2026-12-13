# Retro "90s CG" variant of the Roast Command standing rib roast.
# Low-ish poly, evenly faceted, flat shaded, per-face thermal vertex colors.
# Blender coords: X = length (spine axis), Y = across (+Y = rib-tip / fat-cap side), Z = up.
#
# Run inside Blender 4.x:  exec(open(r".../assets/build_roast_retro.py").read())
# Builds export objects in collection "RoastCommand" and the style-test preview rig in
# "RoastCommand_Preview" (scene "RoastCommand"; both collections are cleared first).
# Then call render_preview() / export_all() / save_blend_copy() (or set RUN_OUTPUT = True first).
import bpy, bmesh, math, json
from mathutils import Vector

OUT = "C:/Users/user0/Documents/Projects/roast-command/assets/"
L = 0.19              # 7.5 in: 3-rib, ~7 lb roast
N_RIBS = 3
N_PROF = 48           # profile points (~11 mm edges)
CAP_NX, CAP_NY = 15, 9  # end-cap Coons grid; 2*(CAP_NX+CAP_NY) must equal N_PROF
NX = 16               # main length intervals (even -> station at x = 0), ~10.6 mm
N_ROUND = 2           # chamfer stations per end
END_R = 0.010
TARGET_GIRTH = 21 * 0.0254

A, B_TOP, B_BOT, N_TOP, N_BOT = 0.088, 0.060, 0.046, 2.6, 3.4
FAT_T = 0.013
FAT_START, FAT_END = math.radians(-35), math.radians(165)
FAT_INSET = 0.0008

BONE_W, BONE_H, BONE_SEG, BONE_SEC, TIP_OUT, GAP = 0.025, 0.016, 16, 10, 0.035, 0.0015

# mid-cook thermal state used for the baked vertex colors / preview
T_CORE_F, T_SURF_F, N_BANDS = 95.0, 140.0, 8
RAMP = [(0.00, (0.02, 0.02, 0.45)), (0.18, (0.00, 0.25, 1.00)), (0.38, (0.00, 0.95, 1.00)),
        (0.56, (0.10, 1.00, 0.25)), (0.76, (1.00, 0.95, 0.00)), (0.90, (1.00, 0.45, 0.00)),
        (1.00, (1.00, 0.05, 0.05))]
BONE_RGB = (0.03, 0.06, 0.16)
WIRE_RGB = (0.15, 1.0, 0.9)
GHOST_DX = 0.13       # preview: removed half is pulled back along -X and drawn as wire only

SCALE_YZ = 1.0


def sgnpow(v, p):
    return math.copysign(abs(v) ** p, v)


def base_pt(t):
    c, s = math.cos(t), math.sin(t)
    y = A * sgnpow(c, 2 / (N_TOP if s >= 0 else N_BOT))
    z = B_TOP * sgnpow(s, 2 / N_TOP) * (1 + 0.10 * (-y / A)) if s >= 0 else B_BOT * sgnpow(s, 2 / N_BOT)
    return y, z


def meat_pt(t, x):
    y, z = base_pt(t)
    w = 1 + 0.010 * math.sin(3 * t + 1.0) + 0.006 * math.sin(5 * t + 18 * x)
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


def outer_profile(x):
    p, n = profile(x)
    return offset(p, n, [fat_thick(t) for t in TS]), p, n


def perimeter(pts):
    return sum(math.dist(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts)))


for _ in range(3):  # calibrate outer girth at x = 0
    SCALE_YZ *= TARGET_GIRTH / perimeter(outer_profile(0.0)[0])

allp = []
for xx in (-L / 2, 0, L / 2):
    o, p, _ = outer_profile(xx)
    allp += o + p
CY = (max(q[0] for q in allp) + min(q[0] for q in allp)) / 2
CZ = (max(q[1] for q in allp) + min(q[1] for q in allp)) / 2


def sh(pts):
    return [(p[0] - CY, p[1] - CZ) for p in pts]


def stations():
    x0 = L / 2 - END_R
    st = []
    for j in range(N_ROUND, 0, -1):
        phi = math.pi / 2 * j / N_ROUND
        st.append((-(x0 + END_R * math.sin(phi)), END_R * (1 - math.cos(phi))))
    st += [(-x0 + 2 * x0 * i / NX, 0.0) for i in range(NX + 1)]
    for j in range(1, N_ROUND + 1):
        phi = math.pi / 2 * j / N_ROUND
        st.append((x0 + END_R * math.sin(phi), END_R * (1 - math.cos(phi))))
    return st


ST = stations()

# ---------------- thermal depth field (distance below the meat+fat outline) ----------------
OUTER0 = sh(outer_profile(0.0)[0])
MEAT0 = sh(profile(0.0)[0])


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


def temp_f(d):
    return T_CORE_F + (T_SURF_F - T_CORE_F) * thermal_v(d)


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
    rings = [(x, ring_pts(x, ins)) for x, ins in sts]
    vr = [[bm.verts.new((x + dx, p[0], p[1])) for p in pts] for x, pts in rings]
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
    for x, ins in sts:
        p, n = profile(x)
        xs = x + math.copysign(0.0002, x) if abs(x) > L / 2 - 1e-6 else x
        outer = [(p[k][0] + n[k][0] * (fat_thick(TS[k]) - ins), p[k][1] + n[k][1] * (fat_thick(TS[k]) - ins)) for k in FAT_K]
        inner = [(p[k][0] - n[k][0] * (FAT_INSET + ins), p[k][1] - n[k][1] * (FAT_INSET + ins)) for k in FAT_K]
        vr.append([bm.verts.new((xs + dx, q[0], q[1])) for q in sh(outer + inner[::-1])])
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


Z_BOTTOM = min(q[1] for q in MEAT0)
Y_MIN = min(q[0] for q in MEAT0)
Y_MAX_OUT = max(q[0] for q in OUTER0)
Y0 = Y_MIN + 0.18 * (Y_MAX_OUT - Y_MIN)
Y1 = Y_MAX_OUT + TIP_OUT


def bone_path(n=BONE_SEG):
    pts = []
    for i in range(n + 1):
        y = Y0 + (Y1 - Y0) * i / n
        z = Z_BOTTOM - BONE_H / 2 - GAP + 3.0 * max(0.0, y - (Y0 + 0.55 * (Y1 - Y0))) ** 2 \
            + 2.0 * max(0.0, (Y0 + 0.2 * (Y1 - Y0)) - y) ** 2
        pts.append((y, z))
    return pts


BPATH = bone_path()


def add_bone(bm, xc, dx=0.0):
    sec = []
    for i in range(BONE_SEC):
        a = 2 * math.pi * i / BONE_SEC
        sec.append((BONE_W / 2 * sgnpow(math.cos(a), 2 / 3.0), BONE_H / 2 * sgnpow(math.sin(a), 2 / 3.0)))
    xc += dx
    n = len(BPATH)
    rings = []
    for i, (y, z) in enumerate(BPATH):
        a, b = BPATH[max(0, i - 1)], BPATH[min(n - 1, i + 1)]
        l = math.hypot(b[0] - a[0], b[1] - a[1])
        ny, nz = -(b[1] - a[1]) / l, (b[0] - a[0]) / l
        knob = 1.0 + 0.18 * max(0.0, (i - (n - 3)) / 2)
        rings.append([(xc + sx * knob, y + ny * sz * knob, z + nz * sz * knob) for sx, sz in sec])

    def cap(end):
        i, j = (0, 1) if end == 0 else (n - 1, n - 2)
        y, z = BPATH[i]
        l = math.hypot(y - BPATH[j][0], z - BPATH[j][1])
        ty, tz = (y - BPATH[j][0]) / l, (z - BPATH[j][1]) / l
        base = rings[0] if end == 0 else rings[-1]
        extra = [[(xc + (p[0] - xc) * 0.6, y + (p[1] - y) * 0.6 + ty * 0.005, z + (p[2] - z) * 0.6 + tz * 0.005) for p in base]]
        return extra, (xc, y + ty * 0.008, z + tz * 0.008)
    e0, t0 = cap(0)
    e1, t1 = cap(1)
    vr = [[bm.verts.new(p) for p in r] for r in e0[::-1] + rings + e1]
    m = len(sec)
    for a, b in zip(vr[:-1], vr[1:]):
        for k in range(m):
            bm.faces.new((a[k], a[(k + 1) % m], b[(k + 1) % m], b[k]))
    for ring, tip in ((vr[0], t0), (vr[-1], t1)):
        c = bm.verts.new(tip)
        for k in range(m):
            bm.faces.new((ring[k], ring[(k + 1) % m], c))


def rib_x(i, n, length=L):
    return -length / 2 + (i + 0.5) * length / n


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
bone_color = lambda x, y, z: BONE_RGB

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
bm = bmesh.new()
for i in range(N_RIBS):
    add_bone(bm, rib_x(i, N_RIBS))
bones = finish(bm, "Roast_Bones", MAT, coll, bone_color)
bm = bmesh.new(); add_bone(bm, 0.0)
rib = finish(bm, "Roast_Rib", MAT, coll, bone_color)
root = bpy.data.objects.new("Roast", None)
root.empty_display_type = "PLAIN_AXES"
root.empty_display_size = 0.05
coll.objects.link(root)
for ob in (meat, fat, bones, rib):
    ob.parent = root
EXPORT_OBJS = (root, meat, fat, bones, rib)
for ob in EXPORT_OBJS:
    ob.hide_render = True
    ob.hide_viewport = True

REPORT = {ob.name: dict(tris=tri_count(ob), verts=len(ob.data.vertices), nonmanifold=nonmanifold(ob),
                        dims=[round(v, 4) for v in ob.dimensions]) for ob in (meat, fat, bones, rib)}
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
    rp = ring_pts(0.0, 0.0)
    fine = []
    for k in range(N_PROF):
        a, b = rp[k], rp[(k + 1) % N_PROF]
        fine += [(a[0] + (b[0] - a[0]) * s / F, a[1] + (b[1] - a[1]) * s / F) for s in range(F)]
    bm = bmesh.new(); coons(bm, None, fine, 0.0, CAP_NX * F, CAP_NY * F, normal_sign=-1)
    out["cap"] = finish(bm, "Prev_CutCapThermal", FILL, pcoll, meat_color)
    bm = bmesh.new(); coons(bm, None, rp, -0.0002, CAP_NX, CAP_NY, normal_sign=-1)
    capw = finish(bm, "Prev_CutCapGrid", FILL, pcoll, meat_color)
    bm = bmesh.new(); build_fat(bm, half_hi)
    out["fat"] = finish(bm, "Prev_FatHalf", FILL, pcoll, meat_color)
    bm = bmesh.new()
    for i in range(N_RIBS):
        if rib_x(i, N_RIBS) > -1e-6:
            add_bone(bm, rib_x(i, N_RIBS))
    out["bones"] = finish(bm, "Prev_Bones", FILL, pcoll, bone_color)
    # removed half, pulled back and drawn as wire only
    bm = bmesh.new(); build_meat(bm, half_lo, dx=-GHOST_DX)
    gm = finish(bm, "Prev_GhostMeat", FILL, pcoll, meat_color)
    bm = bmesh.new(); build_fat(bm, half_lo, dx=-GHOST_DX)
    gf = finish(bm, "Prev_GhostFat", FILL, pcoll, meat_color)
    bm = bmesh.new()
    for i in range(N_RIBS):
        if rib_x(i, N_RIBS) < -1e-6:
            add_bone(bm, rib_x(i, N_RIBS), dx=-GHOST_DX)
    gb = finish(bm, "Prev_GhostBones", FILL, pcoll, bone_color)

    for key in ("meat", "fat", "bones"):
        wire_of(out[key], out[key].name + "_Wire", WIRE_RGB, 6.0, 0.0006)
    wire_of(capw, "Prev_CutCapGrid_Wire", WIRE_RGB, 3.0, 0.0004)
    capw.hide_render = capw.hide_viewport = True
    for g in (gm, gf, gb):
        wire_of(g, g.name + "_Wire", WIRE_RGB, 2.0, 0.0004)
        g.hide_render = g.hide_viewport = True

    z_floor = min((out["bones"].matrix_world @ v.co).z for v in out["bones"].data.vertices)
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
    ys = [min(q[0] for q in OUTER0), max(q[0] for q in BPATH) + 0.01]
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
    cu.materials.append(emission_mat("Retro_Bracket", (1.0, 0.75, 0.1), 3.0))
    pcoll.objects.link(br)

    # core crosshair on the cut face + probe in the ghost half
    cm = emission_mat("Retro_Probe", (1.0, 0.2, 0.9), 6.0)
    cu = bpy.data.curves.new("Prev_CoreMark", "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = 0.0006
    r = 0.009
    sp = cu.splines.new("POLY")
    sp.points.add(15)
    for i in range(16):
        a = 2 * math.pi * i / 16
        sp.points[i].co = (-0.0012, CORE_Y + r * math.cos(a), CORE_Z + r * math.sin(a), 1)
    sp.use_cyclic_u = True
    for dy, dz in ((1, 0), (0, 1)):
        sp = cu.splines.new("POLY")
        sp.points.add(1)
        sp.points[0].co = (-0.0012, CORE_Y - 1.8 * r * dy, CORE_Z - 1.8 * r * dz, 1)
        sp.points[1].co = (-0.0012, CORE_Y + 1.8 * r * dy, CORE_Z + 1.8 * r * dz, 1)
    cu.materials.append(cm)
    pcoll.objects.link(bpy.data.objects.new("Prev_CoreMark", cu))
    px = -0.03 - GHOST_DX
    top = Vector((px, CORE_Y - 0.02, zs[1] + 0.06))
    tip = Vector((px, CORE_Y, CORE_Z))
    cu = bpy.data.curves.new("Prev_Probe", "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = 0.0016
    cu.bevel_resolution = 1
    sp = cu.splines.new("POLY")
    sp.points.add(1)
    sp.points[0].co = (*top, 1)
    sp.points[1].co = (*tip, 1)
    cu.materials.append(emission_mat("Retro_ProbeShaft", (0.9, 0.95, 1.0), 4.0))
    pcoll.objects.link(bpy.data.objects.new("Prev_Probe", cu))
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=1, radius=0.007)
    me = bpy.data.meshes.new("Prev_ProbeTip"); bm.to_mesh(me); bm.free()
    me.materials.append(cm)
    tipo = bpy.data.objects.new("Prev_ProbeTipSrc", me)
    tipo.location = tip
    pcoll.objects.link(tipo)
    t = wire_of(tipo, "Prev_ProbeTip", (1.0, 0.2, 0.9), 6.0, 0.0006)
    tipo.hide_render = tipo.hide_viewport = True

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
    lab.location = Vector((t.x, 0.0, max(q[1] for q in OUTER0) + 0.05)) + Vector(label_offset)


CAM, LABEL = build_preview()
place_camera((-0.62, 0.72, 0.42), 0.74, target=(-GHOST_DX / 2, 0.01, -0.02))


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
        kw = dict(export_format="GLB", use_selection=True, export_yup=True, export_apply=True,
                  export_vertex_color="ACTIVE", export_materials="EXPORT", export_cameras=False,
                  export_lights=False, export_extras=False)
        for o in (root, meat, fat, bones):
            o.select_set(True)
        bpy.ops.export_scene.gltf(filepath=OUT + "roast_retro.glb", **kw)
        for o in vl.objects:
            o.select_set(False)
        rib.select_set(True)
        bpy.ops.export_scene.gltf(filepath=OUT + "roast_retro_rib.glb", **kw)
        rib.select_set(False)
    finally:
        for o in EXPORT_OBJS:
            o.hide_viewport = True
        win.scene = prev
    data = {
        "units": "meters",
        "point_format": "[u, v]: u = Blender +Y = three.js -Z; v = Blender +Z = three.js +Y",
        "to_threejs": "(0, v, -u)",
        "reference": {"length_m": L, "girth_m": round(perimeter(OUTER0), 5), "girth_in": round(perimeter(OUTER0) / 0.0254, 2),
                      "ribs": N_RIBS, "rib_x_positions": [round(rib_x(i, N_RIBS), 5) for i in range(N_RIBS)]},
        "thermal_center": {"u": round(CORE_Y, 5), "v": round(CORE_Z, 5), "max_depth_m": round(DMAX, 5)},
        "baked_colors": {"t_core_f": T_CORE_F, "t_surface_f": T_SURF_F, "bands": N_BANDS,
                         "v_of_depth": "v = (1 - min(1, depth / max_depth)) ** 1.6;  T = t_core + (t_surface - t_core) * v",
                         "ramp": [[a, list(c)] for a, c in RAMP]},
        "polygons": {"outer": [[round(a, 5), round(b, 5)] for a, b in OUTER0],
                     "meat": [[round(a, 5), round(b, 5)] for a, b in MEAT0]},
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
