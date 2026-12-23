# Procedural bone-in standing rib roast for Roast Command.
# Blender coords: X = length (spine axis), Y = across (+Y = rib-tip / lateral side), Z = up.
import bpy, bmesh, math, json, os
from mathutils import Vector

# Output folder (trailing slash). Set OUT before exec(), where __file__ is undefined.
OUT = globals().get("OUT") or os.path.dirname(os.path.abspath(__file__)).replace("\\", "/") + "/"
L = 0.28            # reference length (m), 3 ribs
N_RIBS = 3
N_PROF = 80         # profile points
NX = 40             # main length intervals (even -> station at x=0)
N_ROUND = 4         # end-rounding stations per end
END_R = 0.010       # end edge rounding radius
CAP_RINGS = 9

# meat (rib-eye block) profile, before girth calibration
A = 0.088
B_TOP = 0.060
B_BOT = 0.046
N_TOP = 2.6
N_BOT = 3.4
FAT_T = 0.013
FAT_START = math.radians(-35)   # angle measured CCW from +Y
FAT_END = math.radians(165)
FAT_INSET = 0.0008               # fat inner surface tucked into meat
CRUST_OUT = 0.0008
CRUST_IN = 0.0025
TARGET_GIRTH = 22 * 0.0254

SCALE_YZ = 1.0  # set by calibration


def sgnpow(v, p):
    return math.copysign(abs(v) ** p, v)


def base_pt(t):
    c, s = math.cos(t), math.sin(t)
    y = A * sgnpow(c, 2 / (N_TOP if s >= 0 else N_BOT))
    if s >= 0:
        z = B_TOP * sgnpow(s, 2 / N_TOP) * (1 + 0.10 * (-y / A))   # taller on spine (-Y) side
    else:
        z = B_BOT * sgnpow(s, 2 / N_BOT)
    return y, z


def wob(t, x):
    return 1 + 0.010 * math.sin(3 * t + 1.0) + 0.006 * math.sin(5 * t + 18 * x) + 0.004 * math.sin(2 * t + 9 * x + 0.5)


def meat_pt(t, x):
    y, z = base_pt(t)
    w = wob(t, x)
    return y * w * SCALE_YZ, z * w * SCALE_YZ


def fat_thick(t):
    # thickness profile over the fat range, tapered at both ends, thicker on top/outer
    if t < FAT_START or t > FAT_END:
        return 0.0
    u = (t - FAT_START) / (FAT_END - FAT_START)
    ramp = 0.18
    w = min(1.0, u / ramp, (1 - u) / ramp)
    w = w * w * (3 - 2 * w)
    shape = 0.85 + 0.3 * math.sin(math.pi * min(1, u * 1.3))
    return max(0.0015, FAT_T * w * shape) * SCALE_YZ


# arc-length parameterization of base shape, starting at bottom (t=-90deg) going CCW
def build_ts():
    M = 4000
    ts = [-math.pi / 2 + 2 * math.pi * i / M for i in range(M + 1)]
    pts = [base_pt(t) for t in ts]
    acc = [0.0]
    for i in range(M):
        acc.append(acc[-1] + math.dist(pts[i], pts[i + 1]))
    tot = acc[-1]
    out = []
    j = 0
    for k in range(N_PROF):
        target = tot * k / N_PROF
        while acc[j + 1] < target:
            j += 1
        f = (target - acc[j]) / (acc[j + 1] - acc[j])
        out.append(ts[j] + f * (ts[j + 1] - ts[j]))
    return out


TS = build_ts()
FAT_K = [k for k, t in enumerate(TS) if FAT_START <= t <= FAT_END]


def profile(x, inset=0.0):
    """Return (meat_pts, normals) at station x."""
    pts = [meat_pt(t, x) for t in TS]
    n = len(pts)
    nrm = []
    for k in range(n):
        a, b = pts[(k - 1) % n], pts[(k + 1) % n]
        ty, tz = b[0] - a[0], b[1] - a[1]
        l = math.hypot(ty, tz)
        nrm.append((tz / l, -ty / l))
    return pts, nrm


def offset(pts, nrm, d):
    if isinstance(d, (int, float)):
        d = [d] * len(pts)
    return [(p[0] + n[0] * dd, p[1] + n[1] * dd) for p, n, dd in zip(pts, nrm, d)]


def stations():
    x0 = L / 2 - END_R
    main = [-x0 + 2 * x0 * i / NX for i in range(NX + 1)]
    st = []
    for j in range(N_ROUND, 0, -1):
        phi = math.pi / 2 * j / N_ROUND
        st.append((-(x0 + END_R * math.sin(phi)), END_R * (1 - math.cos(phi))))
    st += [(x, 0.0) for x in main]
    for j in range(1, N_ROUND + 1):
        phi = math.pi / 2 * j / N_ROUND
        st.append((x0 + END_R * math.sin(phi), END_R * (1 - math.cos(phi))))
    return st


def loft_closed(bm, rings, cap=True, closed_loop=True):
    """rings: list of (x, [(y,z),...]). Creates quads between rings; caps ends with concentric rings."""
    vr = [[bm.verts.new((x, p[0], p[1])) for p in pts] for x, pts in rings]
    for a, b in zip(vr[:-1], vr[1:]):
        n = len(a)
        for k in range(n if closed_loop else n - 1):
            k2 = (k + 1) % n
            bm.faces.new((a[k], a[k2], b[k2], b[k]))
    if cap:
        for idx in (0, -1):
            x, pts = rings[idx]
            cy = sum(p[0] for p in pts) / len(pts)
            cz = sum(p[1] for p in pts) / len(pts)
            prev = vr[idx]
            for j in range(1, CAP_RINGS):
                f = 1 - j / CAP_RINGS
                cur = [bm.verts.new((x, cy + (p[0] - cy) * f, cz + (p[1] - cz) * f)) for p in pts]
                n = len(cur)
                for k in range(n):
                    k2 = (k + 1) % n
                    bm.faces.new((prev[k], prev[k2], cur[k2], cur[k]))
                prev = cur
            c = bm.verts.new((x, cy, cz))
            n = len(prev)
            for k in range(n):
                bm.faces.new((prev[k], prev[(k + 1) % n], c))
    return vr


def finish(bm, name, mat, coll, flip_components=None):
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    return ob


def make_mat(name, srgb, rough):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.use_nodes = True
    bsdf = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    lin = [((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92 for c in srgb]
    bsdf.inputs["Base Color"].default_value = (*lin, 1.0)
    bsdf.inputs["Roughness"].default_value = rough
    for nm in ("Specular IOR Level", "Specular"):
        if nm in bsdf.inputs:
            bsdf.inputs[nm].default_value = 0.4
            break
    m.diffuse_color = (*lin, 1.0)
    return m


def outer_profile(x):
    pts, nrm = profile(x)
    return offset(pts, nrm, [fat_thick(t) for t in TS]), pts, nrm


def perimeter(pts):
    return sum(math.dist(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts)))


# ---- calibrate YZ so the outer (meat+fat) mid-length girth = 22 in ----
SCALE_YZ = 1.0
o, _, _ = outer_profile(0.0)
SCALE_YZ = TARGET_GIRTH / perimeter(o)
o, _, _ = outer_profile(0.0)
SCALE_YZ *= TARGET_GIRTH / perimeter(o)

# center offset: center of meat+fat bbox at mid station (geometry is ~prismatic)
allp = []
for x, _ in [(-L / 2, 0), (0, 0), (L / 2, 0)]:
    o, p, _ = outer_profile(x)
    allp += o + p
CY = (max(q[0] for q in allp) + min(q[0] for q in allp)) / 2
CZ = (max(q[1] for q in allp) + min(q[1] for q in allp)) / 2


def sh(pts):
    return [(p[0] - CY, p[1] - CZ) for p in pts]


# ---- scene / collection ----
scn = bpy.data.scenes.get("RoastCommand") or bpy.data.scenes.new("RoastCommand")
coll = bpy.data.collections.get("RoastCommand")
if coll is None:
    coll = bpy.data.collections.new("RoastCommand")
if coll.name not in scn.collection.children:
    scn.collection.children.link(coll)
for ob in list(coll.objects):
    me = ob.data
    bpy.data.objects.remove(ob)
    if me is not None and getattr(me, "users", 1) == 0:
        bpy.data.meshes.remove(me)

M_MEAT = make_mat("Roast_Meat_Raw", (0.70, 0.16, 0.17), 0.55)
M_FAT = make_mat("Roast_Fat", (0.95, 0.89, 0.74), 0.45)
M_CRUST = make_mat("Roast_Crust_Browned", (0.42, 0.21, 0.10), 0.7)
M_BONE = make_mat("Roast_Bone", (0.91, 0.86, 0.76), 0.5)

ST = stations()

# ---- meat ----
bm = bmesh.new()
rings = []
for x, ins in ST:
    p, n = profile(x)
    rings.append((x, sh(offset(p, n, -ins))))
loft_closed(bm, rings)
meat = finish(bm, "Roast_Meat", M_MEAT, coll)

# ---- fat cap (crescent loft, strip caps) ----
bm = bmesh.new()
vr = []
for si, (x, ins) in enumerate(ST):
    p, n = profile(x)
    if si in (0, len(ST) - 1):
        x = x + math.copysign(0.0002, x)
    outer = [(p[k][0] + n[k][0] * (fat_thick(TS[k]) - ins), p[k][1] + n[k][1] * (fat_thick(TS[k]) - ins)) for k in FAT_K]
    inner = [(p[k][0] - n[k][0] * (FAT_INSET + ins), p[k][1] - n[k][1] * (FAT_INSET + ins)) for k in FAT_K]
    loop = sh(outer + inner[::-1])
    vr.append([bm.verts.new((x, q[0], q[1])) for q in loop])
for a, b in zip(vr[:-1], vr[1:]):
    n = len(a)
    for k in range(n):
        k2 = (k + 1) % n
        bm.faces.new((a[k], a[k2], b[k2], b[k]))
M = len(FAT_K)
for ring in (vr[0], vr[-1]):
    for i in range(M - 1):
        o1, o2 = ring[i], ring[i + 1]
        i1, i2 = ring[2 * M - 1 - i], ring[2 * M - 2 - i]
        bm.faces.new((o1, o2, i2, i1))
fat = finish(bm, "Roast_FatCap", M_FAT, coll)

# ---- crust: thin closed tube (annulus at the ends so the cut ends show meat + fat) ----
bm = bmesh.new()
vo, vi = [], []
for idx, (x, ins) in enumerate(ST):
    p, n = profile(x)
    th = [fat_thick(t) for t in TS]
    xx = x if 0 < idx < len(ST) - 1 else x + math.copysign(0.0003, x)
    o = sh(offset(p, n, [t + CRUST_OUT - ins for t in th]))
    i_ = sh(offset(p, n, [t - CRUST_IN - ins for t in th]))
    vo.append([bm.verts.new((xx, q[0], q[1])) for q in o])
    vi.append([bm.verts.new((xx, q[0], q[1])) for q in i_])
for rings in (vo, vi):
    for a, b in zip(rings[:-1], rings[1:]):
        n = len(a)
        for k in range(n):
            k2 = (k + 1) % n
            bm.faces.new((a[k], a[k2], b[k2], b[k]))
for a, b in ((vo[0], vi[0]), (vo[-1], vi[-1])):
    n = len(a)
    for k in range(n):
        k2 = (k + 1) % n
        bm.faces.new((a[k], a[k2], b[k2], b[k]))
crust = finish(bm, "Roast_Crust", M_CRUST, coll)

# ---- bones ----
mid_pts = sh(profile(0.0)[0])
z_bottom = min(q[1] for q in mid_pts)
y_min = min(q[0] for q in mid_pts)
y_max_outer = max(q[0] for q in sh(outer_profile(0.0)[0]))
BONE_W = 0.028   # X width
BONE_H = 0.018
GAP = 0.0015
Y0 = y_min + 0.18 * (y_max_outer - y_min)
Y1 = y_max_outer + 0.035


def bone_path(n=36):
    pts = []
    for i in range(n + 1):
        u = i / n
        y = Y0 + (Y1 - Y0) * u
        z = z_bottom - BONE_H / 2 - GAP + 3.0 * max(0.0, y - (Y0 + 0.55 * (Y1 - Y0))) ** 2 \
            + 2.0 * max(0.0, (Y0 + 0.2 * (Y1 - Y0)) - y) ** 2
        pts.append((y, z))
    return pts


BPATH = bone_path()


def bone_section(m=16):
    out = []
    for i in range(m):
        a = 2 * math.pi * i / m
        c, s = math.cos(a), math.sin(a)
        out.append((BONE_W / 2 * sgnpow(c, 2 / 3.0), BONE_H / 2 * sgnpow(s, 2 / 3.0)))
    return out


def add_bone(bm, xc):
    sec = bone_section()
    rings = []
    n = len(BPATH)
    for i, (y, z) in enumerate(BPATH):
        a, b = BPATH[max(0, i - 1)], BPATH[min(n - 1, i + 1)]
        ty, tz = b[0] - a[0], b[1] - a[1]
        l = math.hypot(ty, tz)
        ty, tz = ty / l, tz / l
        ny, nz = -tz, ty
        # slight knob at frenched end
        knob = 1.0 + 0.15 * max(0.0, (i - (n - 5)) / 4)
        rings.append([(xc + sx * knob, y + ny * sz * knob, z + nz * sz * knob) for sx, sz in sec])
    # end caps: shrink rings outward along tangent
    def cap(end):
        i = 0 if end == 0 else n - 1
        j = 1 if end == 0 else n - 2
        y, z = BPATH[i]
        ty, tz = y - BPATH[j][0], z - BPATH[j][1]
        l = math.hypot(ty, tz)
        ty, tz = ty / l, tz / l
        base = rings[0] if end == 0 else rings[-1]
        extra = []
        for f, d in ((0.75, 0.004), (0.4, 0.0065)):
            extra.append([(xc + (p[0] - xc) * f, y + (p[1] - y) * f + ty * d, z + (p[2] - z) * f + tz * d) for p in base])
        tip = (xc, y + ty * 0.0075, z + tz * 0.0075)
        return extra, tip
    e0, t0 = cap(0)
    e1, t1 = cap(1)
    allr = e0[::-1] + rings + e1
    vr = [[bm.verts.new(p) for p in r] for r in allr]
    m = len(sec)
    for a, b in zip(vr[:-1], vr[1:]):
        for k in range(m):
            k2 = (k + 1) % m
            bm.faces.new((a[k], a[k2], b[k2], b[k]))
    for ring, tip in ((vr[0], t0), (vr[-1], t1)):
        c = bm.verts.new(tip)
        for k in range(m):
            bm.faces.new((ring[k], ring[(k + 1) % m], c))


def rib_x(i, n, length=L):
    return -length / 2 + (i + 0.5) * length / n


bm = bmesh.new()
for i in range(N_RIBS):
    add_bone(bm, rib_x(i, N_RIBS))
bones = finish(bm, "Roast_Bones", M_BONE, coll)

bm = bmesh.new()
add_bone(bm, 0.0)
rib = finish(bm, "Roast_Rib", M_BONE, coll)

root = bpy.data.objects.new("Roast", None)
root.empty_display_type = "PLAIN_AXES"
root.empty_display_size = 0.05
coll.objects.link(root)
for ob in (meat, fat, crust, bones, rib):
    ob.parent = root

# ---- report / stash data for JSON ----
p0, n0 = profile(0.0)
meat0 = sh(p0)
fat_outer0 = sh([(p0[k][0] + n0[k][0] * fat_thick(TS[k]), p0[k][1] + n0[k][1] * fat_thick(TS[k])) for k in FAT_K])
fat_inner0 = sh([p0[k] for k in FAT_K])
outer0 = sh(offset(p0, n0, [fat_thick(t) for t in TS]))
sec = bone_section()
bone_outline = []
for i, (y, z) in enumerate(BPATH):
    pass
DATA = dict(SCALE_YZ=SCALE_YZ, CY=CY, CZ=CZ, meat0=meat0, fat_outer0=fat_outer0, fat_inner0=fat_inner0,
            outer0=outer0, BPATH=BPATH, BONE_W=BONE_W, BONE_H=BONE_H, FAT_K=FAT_K)
bpy.app.driver_namespace["roast_data"] = DATA
for ob in (meat, fat, crust, bones, rib):
    print(ob.name, len(ob.data.vertices), "verts", sum(len(p.vertices) - 2 for p in ob.data.polygons), "tris", tuple(round(v, 4) for v in ob.dimensions))
print("SCALE_YZ", SCALE_YZ, "girth outer", perimeter(outer0), "meat perim", perimeter(meat0))
