# Proof of concept: the roast goes into the oven, marking the move from `setup` to `low_roast`.
# Retro look of assets/preview_retro.png and web/roast3d: faceted meat on the false-color scale, cyan wire,
# green grid, white brackets, bloom. Uses the meat, fat cap and twine of assets/roast_retro.glb unchanged.
#
# Run headless in Blender 4.5 (see README.md here):
#   blender --background --factory-startup --python build_oven_entry.py -- OUT_DIR [frames] [scale%] [options]
#   frames: "1-180", "1,60,120" or "none"; options: "blend" saves OUT_DIR/oven_entry.blend,
#   "encode" joins OUT_DIR/f_####.png into OUT_DIR/oven_entry.mp4
# Blender coords: X = oven width, -Y = oven front, Z = up. Meters; the oven is drawn smaller than a real one.
import bpy, bmesh, math, os, sys
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__)).replace("\\", "/")
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = os.path.abspath(argv[0]).replace("\\", "/") if argv else HERE
FRAMES = argv[1] if len(argv) > 1 else "none"
SCALE = int(argv[2]) if len(argv) > 2 else 100
OPTS = argv[3:]
FPS, END = 30, 180

# story beats (frames)
OPEN0, OPEN1 = 8, 38            # door swings down
IN0, IN1 = 40, 96               # roast glides in
SHUT0, SHUT1 = 98, 124          # door swings up
SCAN0, SCAN1 = 126, 156         # scan sweep; the phase flips here

CYAN, GREEN, WHITE = (0.15, 1.0, 0.9), (0.1, 1.0, 0.35), (0.8, 0.85, 1.0)
HOT = (1.0, 0.13, 0.01)
# the beef scale in web/roast3d/roast3d.js (STOPS)
STOPS = [(35, "05054d"), (55, "0040ff"), (80, "00f0ff"), (100, "1aff40"), (118, "fff200"), (135, "ff7300"), (160, "ff0d0d")]

# oven: outer box, cavity, door hinge height
W, D, TOP = 0.56, 0.44, 0.56
CX, CZ0, CZ1, WALL = 0.22, 0.105, 0.425, 0.05   # cavity half width, bottom, top; back wall thickness
FY, BY = -D / 2, D / 2
HINGE = 0.075
DOOR_H = 0.375
RACK_Z = 0.155
TWINE = False                   # the viewer hides the twine by default too (its pinch in the meat stays)

bpy.ops.wm.read_factory_settings(use_empty=True)
scn = bpy.context.scene
scn.name = "OvenEntry"
scn.frame_start, scn.frame_end, scn.render.fps = 1, END, FPS


def lin(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in c)


# ---------------------------------------------------------------- materials
def emission(name, rgb, strength, alpha=1.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (*rgb, 1)
    em.inputs["Strength"].default_value = strength
    if alpha < 1:                                   # glow added over what is behind it
        add, tr = nt.nodes.new("ShaderNodeAddShader"), nt.nodes.new("ShaderNodeBsdfTransparent")
        em.inputs["Strength"].default_value = strength * alpha
        nt.links.new(em.outputs[0], add.inputs[0])
        nt.links.new(tr.outputs[0], add.inputs[1])
        nt.links.new(add.outputs[0], out.inputs["Surface"])
        m.surface_render_method = "BLENDED"
    else:
        nt.links.new(em.outputs[0], out.inputs["Surface"])
    return m


def strength_of(mat):
    return next(n for n in mat.node_tree.nodes if n.type == "EMISSION").inputs["Strength"]


def keys(owner, path, pairs, interp="BEZIER", index=-1):
    """Key owner.path at (frame, value) pairs."""
    for f, v in pairs:
        if index >= 0:
            getattr(owner, path)[index] = v
        else:
            setattr(owner, path, v)
        owner.keyframe_insert(path, frame=f, index=index)
    ad = owner.id_data.animation_data
    for layer in ad.action.layers:
        for strip in layer.strips:
            for fc in strip.channelbag(ad.action_slot).fcurves:
                if fc.data_path == owner.path_from_id(path):
                    for k in fc.keyframe_points:
                        k.interpolation = interp


def thermal_material(name, fat):
    """Faceted false color in 10 F bands: T = base + spread * heat, where heat is a per-face attribute."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    N, L = nt.nodes.new, nt.links.new

    def op(kind, a, b):
        n = N("ShaderNodeMath")
        n.operation = kind
        for i, v in enumerate((a, b)):
            if isinstance(v, (int, float)):
                n.inputs[i].default_value = v
            elif v is not None:
                L(v, n.inputs[i])
        return n.outputs[0]

    at = N("ShaderNodeAttribute")
    at.attribute_name = "heat"
    base, spread = N("ShaderNodeValue"), N("ShaderNodeValue")
    keys(base.outputs[0], "default_value", [(1, 46), (IN0 + 25, 46), (SCAN0, 52), (END, 62)])
    keys(spread.outputs[0], "default_value", [(1, 6), (IN0 + 25, 6), (SCAN0, 38), (END, 78)])
    t = op("ADD", base.outputs[0], op("MULTIPLY", spread.outputs[0], at.outputs["Fac"]))
    tq = op("MULTIPLY", op("ADD", op("FLOOR", op("DIVIDE", t, 10), None), 0.5), 10)
    ramp = N("ShaderNodeValToRGB")
    cr = ramp.color_ramp
    lo, hi = STOPS[0][0], STOPS[-1][0]
    while len(cr.elements) < len(STOPS):
        cr.elements.new(0.5)
    for e, (f, h) in zip(cr.elements, STOPS):
        e.position = (f - lo) / (hi - lo)
    for e, (f, h) in zip(cr.elements, STOPS):
        e.color = (*lin(h), 1)
    L(op("DIVIDE", op("SUBTRACT", tq, lo), hi - lo), ramp.inputs[0])
    col = ramp.outputs[0]
    if fat:                                         # the viewer draws fat paler than meat
        mix = N("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.inputs[0].default_value = 0.3
        rgba = [s for s in mix.inputs if s.type == "RGBA"]
        L(col, rgba[0])
        rgba[1].default_value = (0.62, 0.66, 0.72, 1)
        col = next(s for s in mix.outputs if s.type == "RGBA")
    dif, em, add, out = N("ShaderNodeBsdfDiffuse"), N("ShaderNodeEmission"), N("ShaderNodeAddShader"), N("ShaderNodeOutputMaterial")
    L(col, dif.inputs["Color"])
    L(col, em.inputs["Color"])
    em.inputs["Strength"].default_value = 0.5
    L(dif.outputs[0], add.inputs[0])
    L(em.outputs[0], add.inputs[1])
    L(add.outputs[0], out.inputs["Surface"])
    return m


FILL = emission("Oven_Fill", (0.002, 0.012, 0.014), 1.0)
M_WIRE = emission("Wire_Cyan", CYAN, 1.5)
M_WIRE_DIM = emission("Wire_Cyan_Dim", CYAN, 0.22)
M_EDGE = emission("Edge_Cyan", CYAN, 2.4)
M_WHITE = emission("White", WHITE, 2.2)
M_RACK = emission("Rack", (0.75, 0.9, 1.0), 0.75)
M_COIL = emission("Coil", HOT, 9.0)
M_GRID = emission("Grid", GREEN, 0.45)
M_BRACKET = emission("Bracket", WHITE, 2.2)
M_TWINE = emission("Twine", lin("ff3cf0"), 1.3)
M_GLASS = emission("Glass", CYAN, 1.0, alpha=0.02)
M_HEATWIRE = emission("Wall_Wire", (1.0, 0.35, 0.05), 0.35)


# ---------------------------------------------------------------- mesh helpers
def link(ob, parent=None):
    scn.collection.objects.link(ob)
    ob.parent = parent
    return ob


def empty(name, loc=(0, 0, 0), parent=None):
    ob = link(bpy.data.objects.new(name, None), parent)
    ob.location = loc
    return ob


def mesh(name, verts, faces, mat, parent=None):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.materials.append(mat)
    return link(bpy.data.objects.new(name, me), parent)


def wire(ob, mat, thick, name=None):
    w = link(bpy.data.objects.new(name or ob.name + "_Wire", ob.data.copy()), ob.parent)
    w.matrix_local = ob.matrix_local
    w.data.materials.clear()
    w.data.materials.append(mat)
    mod = w.modifiers.new("wire", "WIREFRAME")
    mod.thickness, mod.offset = thick, 0.0
    mod.use_even_offset = mod.use_relative_offset = False
    return w


def patch(o, u, v, nu, nv):
    """Grid of quads from corner o along u and v: (verts, faces)."""
    o, u, v = Vector(o), Vector(u), Vector(v)
    vs = [o + u * i / nu + v * j / nv for j in range(nv + 1) for i in range(nu + 1)]
    fs = [(j * (nu + 1) + i, j * (nu + 1) + i + 1, (j + 1) * (nu + 1) + i + 1, (j + 1) * (nu + 1) + i)
          for j in range(nv) for i in range(nu)]
    return vs, fs


def join(parts):
    V, F = [], []
    for vs, fs in parts:
        F += [tuple(i + len(V) for i in f) for f in fs]
        V += vs
    return V, F


def box(lo, hi, n=(1, 1, 1)):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    X, Y, Z = (x1 - x0, 0, 0), (0, y1 - y0, 0), (0, 0, z1 - z0)
    return join([patch((x0, y0, z0), X, Z, n[0], n[2]), patch((x0, y1, z0), X, Z, n[0], n[2]),
                 patch((x0, y0, z0), Y, Z, n[1], n[2]), patch((x1, y0, z0), Y, Z, n[1], n[2]),
                 patch((x0, y0, z0), X, Y, n[0], n[1]), patch((x0, y0, z1), X, Y, n[0], n[1])])


def tubes(name, lines, r, mat, parent=None, cyclic=False):
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions, cu.bevel_depth, cu.bevel_resolution = "3D", r, 1
    for pts in lines:
        sp = cu.splines.new("POLY")
        sp.points.add(len(pts) - 1)
        for p, q in zip(sp.points, pts):
            p.co = (*q, 1)
        sp.use_cyclic_u = cyclic
    cu.materials.append(mat)
    return link(bpy.data.objects.new(name, cu), parent)


def rect(x0, x1, z0, z1, y):
    return [(x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1)]


def box_edges(lo, hi):
    c = [[(lo, hi)[(k >> a) & 1][a] for a in range(3)] for k in range(8)]
    return [(c[k], c[k | 1 << a]) for k in range(8) for a in range(3) if not k >> a & 1]


# ---------------------------------------------------------------- oven body
X = W / 2
body = join([
    patch((-X, BY, 0), (W, 0, 0), (0, 0, TOP), 8, 8),                       # back
    patch((-X, FY, 0), (0, D, 0), (0, 0, TOP), 6, 8), patch((X, FY, 0), (0, D, 0), (0, 0, TOP), 6, 8),
    patch((-X, FY, TOP), (W, 0, 0), (0, D, 0), 8, 6),
    patch((-X, FY, 0), (W, 0, 0), (0, 0, CZ0), 8, 1),                       # front frame around the mouth
    patch((-X, FY, CZ1), (W, 0, 0), (0, 0, TOP - CZ1), 8, 2),
    patch((-X, FY, CZ0), (X - CX, 0, 0), (0, 0, CZ1 - CZ0), 1, 5),
    patch((CX, FY, CZ0), (X - CX, 0, 0), (0, 0, CZ1 - CZ0), 1, 5)])
shell = mesh("Oven_Body", *body, FILL)
wire(shell, M_WIRE_DIM, 0.0009)
tubes("Oven_Edges", box_edges((-X, FY, 0), (X, BY, TOP)) + [((-X, FY, CZ1 + 0.03), (X, FY, CZ1 + 0.03))], 0.0013, M_EDGE)
tubes("Oven_Mouth", [rect(-CX, CX, CZ0, CZ1, FY - 0.001)], 0.0013, M_EDGE, cyclic=True)

# cavity: faceted walls, hotter near the elements at the top and bottom
CB = BY - WALL
cd, ch = CB - FY, CZ1 - CZ0
cav = join([patch((-CX, CB, CZ0), (2 * CX, 0, 0), (0, 0, ch), 12, 8),
            patch((-CX, FY, CZ0), (0, cd, 0), (0, 0, ch), 9, 8), patch((CX, FY, CZ0), (0, cd, 0), (0, 0, ch), 9, 8),
            patch((-CX, FY, CZ0), (2 * CX, 0, 0), (0, cd, 0), 12, 9), patch((-CX, FY, CZ1), (2 * CX, 0, 0), (0, cd, 0), 12, 9)])
M_WALL = bpy.data.materials.new("Cavity_Wall")
M_WALL.use_nodes = True
nt = M_WALL.node_tree
nt.nodes.clear()
a, e, o = nt.nodes.new("ShaderNodeAttribute"), nt.nodes.new("ShaderNodeEmission"), nt.nodes.new("ShaderNodeOutputMaterial")
a.attribute_name = "glow"
nt.links.new(a.outputs["Color"], e.inputs["Color"])
nt.links.new(e.outputs[0], o.inputs["Surface"])
walls = mesh("Oven_Cavity", *cav, M_WALL)
glow = walls.data.attributes.new("glow", "FLOAT_COLOR", "FACE")
for p in walls.data.polygons:
    k = min(1.0, abs(p.center.z - (CZ0 + CZ1) / 2) / (ch / 2))          # 0 at mid height, 1 at floor and roof
    k = math.floor(k * 5) / 5 * (0.55 + 0.45 * (p.center.y - FY) / cd)  # banded, darker toward the mouth
    glow.data[p.index].color = (0.05 + 0.42 * k, 0.004 + 0.06 * k * k, 0.004, 1)
wire(walls, M_HEATWIRE, 0.0008)
keys(strength_of(M_WALL), "default_value", [(1, 0.8), (OPEN1, 1.0), (SHUT1, 0.75), (END, 1.0)])


def coil(z, n=6):
    pts, x = [], CX - 0.035
    for i in range(n):
        y = FY + 0.06 + (cd - 0.10) * i / (n - 1)
        pts += [(-x, y, z), (x, y, z)] if i % 2 == 0 else [(x, y, z), (-x, y, z)]
    return pts


tubes("Oven_Coils", [coil(CZ0 + 0.012), coil(CZ1 - 0.012)], 0.0032, M_COIL)
rack = [((-CX, FY + 0.02, RACK_Z), (CX, FY + 0.02, RACK_Z)), ((-CX, CB - 0.01, RACK_Z), (CX, CB - 0.01, RACK_Z))]
rack += [((x, FY + 0.02, RACK_Z), (x, CB - 0.01, RACK_Z)) for x in [-CX + 0.02 + i * (2 * CX - 0.04) / 16 for i in range(17)]]
tubes("Oven_Rack", rack, 0.0011, M_RACK)

# control strip
kz = (CZ1 + 0.03 + TOP) / 2
for x in (-0.225, -0.165, 0.165, 0.225):
    ring = [(x + 0.017 * math.cos(t * math.pi / 8), FY - 0.004, kz + 0.017 * math.sin(t * math.pi / 8)) for t in range(16)]
    tubes("Oven_Knob", [ring], 0.0012, M_EDGE, cyclic=True)
    tubes("Oven_KnobMark", [((x, FY - 0.004, kz), (x + 0.008, FY - 0.004, kz + 0.012))], 0.0014, M_WHITE)
tubes("Oven_Display", [rect(-0.112, 0.112, kz - 0.027, kz + 0.027, FY - 0.003)], 0.0009, M_EDGE, cyclic=True)

# door: origin on the hinge, built upright
door = empty("Oven_Door", (0, FY - 0.006, HINGE))
DX, T, M = X - 0.012, 0.022, 0.055
frame = join([box((-DX, -T, 0), (DX, 0, M), (8, 1, 1)), box((-DX, -T, DOOR_H - M - 0.012), (DX, 0, DOOR_H), (8, 1, 1)),
              box((-DX, -T, M), (-DX + M, 0, DOOR_H - M - 0.012), (1, 1, 5)), box((DX - M, -T, M), (DX, 0, DOOR_H - M - 0.012), (1, 1, 5))])
wire(mesh("Door_Frame", *frame, FILL, door), M_WIRE_DIM, 0.0009)
tubes("Door_Edges", box_edges((-DX, -T, 0), (DX, 0, DOOR_H)), 0.0012, M_EDGE, door)
wx, wz0, wz1 = DX - M, M, DOOR_H - M - 0.012
tubes("Door_WindowEdge", [rect(-wx, wx, wz0, wz1, -T - 0.001)], 0.0012, M_EDGE, door, cyclic=True)
mesh("Door_Glass", rect(-wx, wx, wz0, wz1, -T / 2), [(0, 1, 2, 3)], M_GLASS, door)
hz = DOOR_H - 0.03
tubes("Door_Handle", [((-DX + 0.05, -T, hz), (-DX + 0.05, -T - 0.026, hz), (DX - 0.05, -T - 0.026, hz), (DX - 0.05, -T, hz))], 0.0042, M_WHITE, door)
OPEN = math.radians(90)
keys(door, "rotation_euler", [(1, 0), (OPEN0, 0), (OPEN1 - 6, OPEN * 1.03), (OPEN1, OPEN), (SHUT0, OPEN), (SHUT1 - 4, 0), (SHUT1, 0)], index=0)

# ---------------------------------------------------------------- roast on its pan
load = empty("Load")
bpy.ops.import_scene.gltf(filepath=HERE + "/../../roast_retro.glb")
parts = [ob for ob in bpy.context.selected_objects if ob.type == "MESH"]
PAN_V, LIFT = -0.0609, 0.012
for ob in parts:
    kind = next(k for k in ("Meat", "FatCap", "Twine") if k in ob.name)
    if kind == "Twine" and not TWINE:
        bpy.data.objects.remove(ob)
        continue
    mw = ob.matrix_world.copy()
    ob.parent = load
    ob.matrix_parent_inverse.identity()
    ob.matrix_basis.identity()
    ob.data.transform(mw)
    ob.data.transform(__import__("mathutils").Matrix.Translation((0, 0, LIFT - PAN_V)))
    ob.name = "Load_" + kind
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
    bmesh.ops.join_triangles(bm, faces=bm.faces, angle_face_threshold=0.7, angle_shape_threshold=0.7)
    bm.to_mesh(ob.data)
    bm.free()
    ob.data.materials.clear()
    for p in ob.data.polygons:
        p.use_smooth = False
    if kind == "Twine":
        ob.data.materials.append(M_TWINE)
        continue
    ob.data.materials.append(thermal_material("Thermal_" + kind, kind == "FatCap"))
    heat = ob.data.attributes.new("heat", "FLOAT", "FACE")
    for p in ob.data.polygons:                     # ends, top and bottom warm first; the middle of the sides last
        c, n = p.center, p.normal
        heat.data[p.index].value = min(1, 0.55 * (abs(c.x) / 0.095) ** 2 + 0.45 * abs(n.z) ** 1.5 + 0.06 * math.sin(c.x * 170 + c.y * 90))
    wire(ob, M_WIRE, 0.0006)

px, py = 0.128, 0.112
pan = join([patch((-px, -py, 0.002), (2 * px, 0, 0), (0, 2 * py, 0), 10, 8)] +
           [patch(q, u, (0, 0, 0.02), n, 1) for q, u, n in (((-px, -py, 0.002), (2 * px, 0, 0), 10), ((-px, py, 0.002), (2 * px, 0, 0), 10),
                                                         ((-px, -py, 0.002), (0, 2 * py, 0), 8), ((px, -py, 0.002), (0, 2 * py, 0), 8))])
wire(mesh("Load_Pan", *pan, FILL, load), M_WIRE_DIM, 0.0009)
tubes("Load_PanRim", [[(-px, -py, 0.022), (px, -py, 0.022), (px, py, 0.022), (-px, py, 0.022)]], 0.0016, M_WHITE, load, cyclic=True)

M_GRIP = emission("Probe_Grip", (0.55, 0.62, 0.66), 0.8)
for x, y, lx in ((-0.036, -0.02, -0.22), (0.04, 0.0, 0.2)):   # clear of the loops of twine
    d = Vector((lx, -0.12, 1)).normalized()
    tip = Vector((x, y, 0.075 + LIFT))
    tubes("Load_Probe", [(tip, tip + d * 0.085)], 0.0016, M_WHITE, load)
    tubes("Load_ProbeGrip", [(tip + d * 0.085, tip + d * 0.115)], 0.0036, M_GRIP, load)

START_Y, REST_Y = -0.82, (FY + CB) / 2
keys(load, "location", [(1, START_Y), (IN0, START_Y), (IN1, REST_Y)], index=1)
keys(load, "location", [(1, 0.16), (12, 0.172), (24, 0.16), (IN0, 0.168), (IN0 + 14, 0.19), (IN1 - 12, 0.185), (IN1, RACK_Z + 0.001)], index=2)
keys(load, "rotation_euler", [(1, -0.5), (IN0 + 16, 0.0)], index=2)

# ---------------------------------------------------------------- floor grid, guide chevrons, brackets
nt = M_GRID.node_tree                               # fade to black with distance, like the viewer's fog
geo, dist, fade = nt.nodes.new("ShaderNodeNewGeometry"), nt.nodes.new("ShaderNodeVectorMath"), nt.nodes.new("ShaderNodeMapRange")
dist.operation = "LENGTH"
for k, v in (("From Min", 0.5), ("From Max", 1.75), ("To Min", 0.45), ("To Max", 0.0)):
    fade.inputs[k].default_value = v
nt.links.new(geo.outputs["Position"], dist.inputs[0])
nt.links.new(dist.outputs["Value"], fade.inputs["Value"])
nt.links.new(fade.outputs["Result"], strength_of(M_GRID))
gm = mesh("GridSrc", *patch((-1.8, -1.8, -0.001), (3.6, 0, 0), (0, 3.6, 0), 80, 80), M_GRID)
wire(gm, M_GRID, 0.0011, "Floor_Grid")
bpy.data.objects.remove(gm)

for i in range(5):                                  # light up in turn, pointing into the oven
    y = -1.12 + i * 0.085
    m = emission("Chevron_%d" % i, GREEN, 0.0)
    tubes("Chevron_%d" % i, [((-0.09, y, 0.002), (0, y + 0.05, 0.002), (0.09, y, 0.002))], 0.0028, m)
    pairs = [(1, 0.15)]
    for start in range(4, IN1 - 22, 22):
        pairs += [(start + i * 3, 0.15), (start + i * 3 + 4, 3.0), (start + i * 3 + 14, 0.15)]
    keys(strength_of(m), "default_value", pairs + [(IN1 + 10, 0.0)])


def brackets(name, lo, hi, arm):
    L = []
    for k in range(8):
        c = [(lo, hi)[(k >> i) & 1][i] for i in range(3)]
        for i in range(3):
            q = list(c)
            q[i] += arm * (-1 if (k >> i) & 1 else 1)
            L.append((c, q))
    return L


# around the roast while it waits; then a second set closes in on the oven after the door shuts
b = tubes("Brackets_Load", brackets("", (-0.16, -0.14, -0.012), (0.16, 0.14, 0.185), 0.035), 0.0012, M_BRACKET, load)
keys(b, "scale", [(IN0 + 6, 1.0), (IN0 + 20, 0.0)], index=0)
keys(b, "scale", [(IN0 + 6, 1.0), (IN0 + 20, 0.0)], index=1)
keys(b, "scale", [(IN0 + 6, 1.0), (IN0 + 20, 0.0)], index=2)
piv = empty("Bracket_Pivot", (0, 0, TOP / 2))
b = tubes("Brackets_Oven", brackets("", (-X - 0.04, FY - 0.07, -TOP / 2), (X + 0.04, BY + 0.04, TOP / 2 + 0.03), 0.07), 0.0017, M_BRACKET, piv)
for i in range(3):
    keys(piv, "scale", [(SHUT1 - 8, 1.7), (SHUT1 + 10, 1.0)], index=i)
for f, h in ((1, True), (SHUT1 - 8, False)):
    b.hide_render = b.hide_viewport = h
    b.keyframe_insert("hide_render", frame=f)
    b.keyframe_insert("hide_viewport", frame=f)

# ---------------------------------------------------------------- scan sweep, as in the viewer
M_SCAN, M_SCANEDGE = emission("Scan", CYAN, 1.0, alpha=0.10), emission("Scan_Edge", CYAN, 5.0)
scan = empty("Scan_Plane", (-X - 0.02, 0, 0))
sq = [(0, FY - 0.05, 0.0), (0, BY + 0.03, 0.0), (0, BY + 0.03, TOP + 0.03), (0, FY - 0.05, TOP + 0.03)]
s1, s2 = mesh("Scan_Fill", sq, [(0, 1, 2, 3)], M_SCAN, scan), tubes("Scan_Edges", [sq], 0.0018, M_SCANEDGE, scan, cyclic=True)
keys(scan, "location", [(SCAN0, -X - 0.02), (SCAN1, X + 0.02)], index=0)
for ob in (s1, s2):
    for f, h in ((1, True), (SCAN0, False), (SCAN1 + 1, True)):
        ob.hide_render = ob.hide_viewport = h
        ob.keyframe_insert("hide_render", frame=f)
        ob.keyframe_insert("hide_viewport", frame=f)
keys(strength_of(M_EDGE), "default_value", [(SCAN1 - 8, 2.4), (SCAN1, 5.5), (SCAN1 + 16, 2.4)])   # lock-in flash

# ---------------------------------------------------------------- phase text on the oven's display
# The phase names are the app's (roastcmd/models.py). No temperature: the set point differs per cook.
FLIP = (SCAN0 + SCAN1) // 2
for text, rgb, on, off in (("SETUP", CYAN, 1, FLIP), ("LOW ROAST", (1.0, 0.42, 0.03), FLIP, None)):
    cu = bpy.data.curves.new("Text_" + text, "FONT")
    cu.body, cu.size, cu.align_x, cu.align_y = text, 0.032, "CENTER", "CENTER"
    cu.materials.append(emission("Text_" + text, rgb, 3.0))
    t = link(bpy.data.objects.new("Text_" + text, cu))
    t.location, t.rotation_euler = (0, FY - 0.005, kz), (math.radians(90), 0, 0)
    for f, h in ((0, True), (on, False), (off, True)):
        if f is not None:
            t.hide_render = t.hide_viewport = h
            t.keyframe_insert("hide_render", frame=f)
            t.keyframe_insert("hide_viewport", frame=f)

# ---------------------------------------------------------------- light, camera, render
sun = link(bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN")))
sun.data.energy = 2.2
sun.data.use_shadow = False
sun.rotation_euler = (math.radians(42), 0, math.radians(28))
lamp = link(bpy.data.objects.new("Oven_Glow", bpy.data.lights.new("Oven_Glow", "POINT")))
lamp.data.energy, lamp.data.color, lamp.data.shadow_soft_size = 1.2, (1.0, 0.3, 0.08), 0.1
lamp.location = (0, FY + 0.05, CZ1 - 0.04)

cam = link(bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera")))
cam.data.lens = 40
aim = empty("Camera_Aim")
con = cam.constraints.new("TRACK_TO")
con.target, con.track_axis, con.up_axis = aim, "TRACK_NEGATIVE_Z", "UP_Y"
shots = [(1, (1.10, -1.86, 0.98), (0.0, -0.27, 0.225)), (IN0, (1.03, -1.84, 0.92), (0.0, -0.26, 0.225)),
         (IN1, (0.80, -1.76, 0.72), (0.0, -0.17, 0.255)), (SHUT1 + 6, (0.60, -1.72, 0.62), (0.0, -0.06, 0.285)),
         (END, (0.48, -1.64, 0.57), (0.0, -0.05, 0.288))]
for i in range(3):
    keys(cam, "location", [(f, p[i]) for f, p, _ in shots], index=i)
    keys(aim, "location", [(f, q[i]) for f, _, q in shots], index=i)
scn.camera = cam

w = bpy.data.worlds.new("Black")
w.use_nodes = True
bg = next(n for n in w.node_tree.nodes if n.type == "BACKGROUND")
bg.inputs["Color"].default_value, bg.inputs["Strength"].default_value = (0, 0, 0, 1), 0.0
scn.world = w
r = scn.render
r.engine = "BLENDER_EEVEE_NEXT"
scn.eevee.taa_render_samples = 24
r.resolution_x, r.resolution_y, r.resolution_percentage = 1600, 900, SCALE
scn.view_settings.view_transform, scn.view_settings.look = "Standard", "None"
scn.use_nodes = True
nt = scn.node_tree
nt.nodes.clear()
rl, gl, co = (nt.nodes.new("CompositorNode" + k) for k in ("RLayers", "Glare", "Composite"))
gl.glare_type = "FOG_GLOW"
for k, v in (("Threshold", 0.8), ("Strength", 0.45), ("Size", 0.5)):
    gl.inputs[k].default_value = v
nt.links.new(rl.outputs["Image"], gl.inputs["Image"])
nt.links.new(gl.outputs["Image"], co.inputs["Image"])

os.makedirs(OUT, exist_ok=True)
if "blend" in OPTS:
    bpy.ops.wm.save_as_mainfile(filepath=OUT + "/oven_entry.blend", compress=True)
if FRAMES != "none":
    todo = range(int(FRAMES.split("-")[0]), int(FRAMES.split("-")[1]) + 1) if "-" in FRAMES else [int(f) for f in FRAMES.split(",")]
    r.image_settings.file_format = "PNG"
    for f in todo:
        scn.frame_set(f)
        r.filepath = "%s/f_%04d.png" % (OUT, f)
        bpy.ops.render.render(write_still=True)
if "encode" in OPTS:
    vs = bpy.data.scenes.new("Encode")
    vs.frame_start, vs.frame_end, vs.render.fps = 1, END, FPS
    strip = vs.sequence_editor_create().strips.new_image("frames", OUT + "/f_0001.png", 1, 1)
    for f in range(2, END + 1):
        strip.elements.append("f_%04d.png" % f)
    strip.frame_final_duration = END
    v = vs.render
    v.resolution_x, v.resolution_y, v.resolution_percentage = 1600 * SCALE // 100, 900 * SCALE // 100, 100
    vs.view_settings.view_transform = "Standard"
    v.image_settings.file_format = "FFMPEG"
    v.ffmpeg.format, v.ffmpeg.codec, v.ffmpeg.constant_rate_factor, v.ffmpeg.gopsize = "MPEG4", "H264", "MEDIUM", 15
    v.filepath = OUT + "/oven_entry.mp4"
    bpy.ops.render.render(animation=True, scene=vs.name)
print("DONE", FRAMES)
