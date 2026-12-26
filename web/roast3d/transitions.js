// Phase-change clips for the roast viewer: six seconds each, drawn live in a small oven scene of their own.
// Ported from the approved Blender clips (branch worktree-oven-entry-visual, assets/poc): same geometry, key frames,
// colors and camera moves. roast3d.js swaps this scene in for the length of a clip; see "Phase changes" in README.md.
//
// The clips show no probes, foil, slicing or temperatures: those differ per cook and could be read as advice.
// Heat is shown by embers, and by coils that pulse at searing heat. The surface colors are not a forecast.
//
// Scene coordinates follow Blender: X = oven width, -Y = oven front, Z = up, in meters (`root` turns them to Y up).
import * as THREE from '../vendor/three/build/three.module.js';
import { LineSegments2 } from '../vendor/three/examples/jsm/lines/LineSegments2.js';
import { LineSegmentsGeometry } from '../vendor/three/examples/jsm/lines/LineSegmentsGeometry.js';
import { LineMaterial } from '../vendor/three/examples/jsm/lines/LineMaterial.js';

const FPS = 30, END = 180;        // key frames count from 1 to END, as in the Blender scripts
export const CLIP_S = (END - 1) / FPS;
const PULSE = 30;                 // frames per beat of the coils at searing heat

// linear-space colors, as in the kit
const CYAN = [0.15, 1, 0.9], GREEN = [0.1, 1, 0.35], WHITE = [0.8, 0.85, 1], AMBER = [1, 0.42, 0.03], DONE = [0.06, 1, 0.24], HOT = [1, 0.13, 0.01];

// oven: outer box, cavity, door, rack
const W = 0.56, D = 0.44, TOP = 0.56, X = W / 2, FY = -D / 2, BY = D / 2;
const CX = 0.22, CZ0 = 0.105, CZ1 = 0.425, CB = BY - 0.05, HINGE = 0.075, DOOR_H = 0.375, RACK_Z = 0.155;
const KZ = (CZ1 + 0.03 + TOP) / 2;                     // middle of the control strip
const RACK = [0, (FY + CB) / 2, RACK_Z + 0.001], BOARD = [0, -0.82, 0.021], TURN = -0.5;   // where the roast stands
const LIFT = 0.012;                                    // roast above the bottom of its pan
const FIT = { x: 0.115, y: 0.098, h: 0.165 };          // half length, half width and height that clear the pan, rack and door

// camera: [position, point it looks at]
const WIDE = [[1.12, -2.10, 1.08], [0, -0.40, 0.185]], OVEN = [[0.48, -1.64, 0.57], [0, -0.05, 0.288]], SERVED_AT = [[0.80, -2.00, 0.66], [0, -0.58, 0.19]];
// meat surface [base, spread] in °F on the beef scale; other cuts get the same place on their own scale
const COLD = [46, 6], ROASTED = [112, 34], RESTED = [114, 18], SEARED = [138, 30], SERVED = [124, 30];

// ---------------------------------------------------------------- key frames
// Smooth through its keys without overshoot, flat at the ends and at turning points (Blender's auto-clamped handles).
// keys: [[frame, number or array], ...] in order.
export function track(keys, linear = false) {
  const n = keys.length, dim = Array.isArray(keys[0][1]) ? keys[0][1].length : 0;
  if (dim) {
    const parts = Array.from({ length: dim }, (_, i) => track(keys.map(([f, v]) => [f, v[i]]), linear));
    return f => parts.map(p => p(f));
  }
  const slope = i => (keys[i + 1][1] - keys[i][1]) / (keys[i + 1][0] - keys[i][0]);
  const m = keys.map((_, i) => {
    if (i === 0 || i === n - 1) return 0;
    const a = slope(i - 1), b = slope(i);
    return a * b <= 0 ? 0 : 2 * a * b / (a + b);
  });
  return f => {
    if (f <= keys[0][0]) return keys[0][1];
    if (f >= keys[n - 1][0]) return keys[n - 1][1];
    let i = 0;
    while (f >= keys[i + 1][0]) i++;
    const [f0, a] = keys[i], [f1, b] = keys[i + 1], h = f1 - f0, t = (f - f0) / h;
    if (linear) return a + (b - a) * t;
    const t2 = t * t, t3 = t2 * t;
    return (2 * t3 - 3 * t2 + 1) * a + (t3 - 2 * t2 + t) * h * m[i] + (3 * t2 - 2 * t3) * b + (t3 - t2) * h * m[i + 1];
  };
}
const on = v => () => v;

// ---------------------------------------------------------------- the clips
// Every field is a function of the frame, apart from: board (is it there), embers (list of runs), scan ([first, last]
// frame and what it sweeps), chevrons (first, last, dark by), text ([frame of the flip, color before, color after]).
const DOOR = (o0, o1, s0, s1) => track([[1, 0], [o0, 0], [o1 - 6, 1.03], [o1, 1], [s0, 1], [s1 - 4, 0], [s1, 0]]);
const shots = list => { const p = track(list.map(([f, s]) => [f, s[0]])), q = track(list.map(([f, s]) => [f, s[1]])); return f => [p(f), q(f)]; };
const flash = f1 => track([[f1 - 8, 2.4], [f1, 5.5], [f1 + 16, 2.4]]);

const CLIPS = {
  oven_entry: {                    // the cold roast goes into the hot oven
    from: 'setup', to: 'low_roast', board: false,
    door: DOOR(8, 38, 98, 124), heat: on(1), walls: track([[1, 0.8], [38, 1], [124, 0.75], [END, 1]]),
    temps: track([[1, COLD], [65, COLD], [126, [52, 38]], [END, [62, 78]]]),
    y: track([[1, BOARD[1]], [40, BOARD[1]], [96, RACK[1]]]),
    z: track([[1, 0.16], [12, 0.172], [24, 0.16], [40, 0.168], [54, 0.19], [84, 0.185], [96, RACK[2]]]),
    turn: track([[1, TURN], [56, 0]]),
    chevrons: [4, 74, 106], roastMarks: track([[46, 1], [60, 0]]), ovenMarks: [116, 134],
    scan: { at: [126, 156] }, edge: flash(156), text: [141, CYAN, AMBER],
    camera: shots([[1, [[1.10, -1.86, 0.98], [0, -0.27, 0.225]]], [40, [[1.03, -1.84, 0.92], [0, -0.26, 0.225]]],
      [96, [[0.80, -1.76, 0.72], [0, -0.17, 0.255]]], [130, [[0.60, -1.72, 0.62], [0, -0.06, 0.285]]], [END, OVEN]]),
  },
  pull: {                          // the roast comes out onto the board, and the oven goes dark
    from: 'low_roast', to: 'rest', board: true,
    door: DOOR(10, 40, 114, 140), heat: track([[1, 1], [114, 1], [152, 0]]), temps: on(ROASTED),
    y: track([[1, RACK[1]], [44, RACK[1]], [98, BOARD[1]]]),
    z: track([[1, RACK[2]], [38, RACK[2]], [52, 0.19], [92, 0.19], [112, BOARD[2]]]),   // down only once past the door
    turn: track([[1, 0], [64, 0], [98, TURN]]),
    embers: [{ f0: 98, f1: END + 60 }], roastMarks: f => (f < 136 ? 0 : track([[136, 1.6], [154, 1]])(f)),
    text: [112, AMBER, CYAN],
    camera: shots([[1, OVEN], [8, OVEN], [66, WIDE], [END, WIDE]]),
  },
  preheat: {                       // the empty oven climbs to searing heat while the roast rests outside
    from: 'rest', to: 'sear_preheat', board: true,
    door: on(0),
    heat: track([[1, 0], [24, 0], [36, 1.25], [41, 0.8], [46, 1.08], [52, 1], [86, 1], [96, 2.5], [101, 1.75], [106, 2.2], [112, 1.95], [120, 2]]),
    pulse: track([[102, 0], [120, 1]]),
    temps: track([[1, ROASTED], [8, ROASTED], [172, RESTED]]),
    y: on(BOARD[1]), z: on(BOARD[2]), turn: on(TURN),
    embers: [{ f0: -40, f1: 84 }, { f0: 70, f1: 172, n: 8, rise: 0.10 }],
    roastMarks: track([[10, 1], [26, 0]]), ovenMarks: [110, 130],
    scan: { at: [74, 108] }, edge: flash(108), text: [91, CYAN, AMBER],
    camera: shots([[1, WIDE], [14, WIDE], [82, [[0.98, -2.02, 0.78], [0, -0.40, 0.212]]], [112, [[0.98, -2.02, 0.78], [0, -0.40, 0.212]]], [168, WIDE]]),
  },
  sear: {                          // the rested roast goes back into the very hot oven
    from: 'sear_preheat', to: 'sear', board: true,
    door: track([[1, 0], [8, 0], [22, 1], [26, 0.96], [30, 1], [62, 1], [74, 0], [77, 0.035], [80, 0]]),
    heat: track([[1, 2], [8, 2], [22, 2.6], [74, 2], [93, 2], [138, 2.4], [146, 7], [154, 3.5], [170, 2]]), pulse: on(1),
    temps: track([[1, RESTED], [93, RESTED], [115, [114, 30]], [146, SEARED]]),
    y: track([[1, BOARD[1]], [28, BOARD[1]], [60, RACK[1]]]),
    z: track([[1, BOARD[2]], [16, BOARD[2]], [32, 0.20], [56, 0.185], [66, RACK[2]]]),
    turn: track([[1, TURN], [22, TURN], [46, 0]]),
    wire: track([[1, CYAN], [93, CYAN], [126, AMBER], [146, HOT], [152, HOT], [170, AMBER]]),
    embers: [{ f0: 88, f1: END + 40, rise: 0.10 }],      // low, to stay under the oven's roof
    ovenMarks: [134, 146], scan: { at: [82, 104] }, edge: flash(104), text: [93, AMBER, HOT],
    camera: shots([[1, WIDE], [8, WIDE], [74, [[0.60, -1.66, 0.62], [0, -0.08, 0.285]]], [93, [[0.50, -1.60, 0.57], [0, -0.05, 0.288]]],
      [132, [[0.41, -1.46, 0.52], [0, -0.04, 0.285]]], [152, OVEN]]),
  },
  served: {                        // the finished roast comes out of the hot oven
    from: 'sear', to: 'done', board: true,
    door: DOOR(8, 36, 98, 122), heat: track([[1, 2], [104, 2], [142, 0]]), pulse: track([[104, 1], [120, 0]]),
    temps: track([[1, SEARED], [86, SEARED], [142, SERVED]]),
    y: track([[1, RACK[1]], [42, RACK[1]], [86, BOARD[1]]]),
    z: track([[1, RACK[2]], [34, RACK[2]], [46, 0.195], [82, 0.195], [100, BOARD[2]]]),
    turn: track([[1, 0], [56, 0], [90, TURN]]),
    wire: track([[1, AMBER], [124, AMBER], [142, DONE]]), wireWide: track([[124, 1], [142, 2.2]]), boardWire: track([[1, CYAN], [124, CYAN], [142, DONE]]),
    embers: [{ f0: 112, f1: END + 40, n: 20 }], roastMarks: track([[1, 0], [124, 0], [138, 1.06], [142, 1]]),
    text: [133, HOT, DONE],
    camera: shots([[1, OVEN], [8, OVEN], [42, WIDE], [104, WIDE], [170, SERVED_AT]]),
  },
  served_no_sear: {                // no sear: the rested roast is finished on its board
    from: 'rest', to: 'done', board: true,
    door: on(0), heat: on(0), temps: on(ROASTED),
    y: on(BOARD[1]), z: track([[1, BOARD[2]], [86, BOARD[2]], [108, BOARD[2] + 0.035], [136, BOARD[2]]]), turn: on(TURN),
    wire: track([[1, CYAN], [56, CYAN], [90, DONE]]), wireWide: track([[56, 1], [90, 2.2]]), wireGlow: track([[76, 1], [92, 2], [136, 1]]),
    boardWire: track([[1, CYAN], [56, CYAN], [90, DONE]]),
    embers: [{ f0: -40, f1: 110 }, { f0: 80, f1: END + 40, n: 14 }],
    roastMarks: track([[1, 1], [10, 1], [34, 1.35], [130, 1.35], [141, 0.96], [146, 1]]), markGlow: track([[130, 2.2], [142, 5], [164, 2.2]]),
    scan: { at: [38, 86], roast: true }, text: [62, CYAN, DONE],
    camera: shots([[1, WIDE], [70, WIDE], [168, SERVED_AT]]),
  },
};
export const CLIP_NAMES = Object.keys(CLIPS);
// The clip for a phase change, or null: a step back (undo) or a skipped phase has none.
export const clipFor = (from, to) => CLIP_NAMES.find(k => CLIPS[k].from === from && CLIPS[k].to === to) || null;
const NAMES = { setup: 'Setup', low_roast: 'Low roast', rest: 'Rest', sear_preheat: 'Sear preheat', sear: 'Sear', done: 'Served' };

// ---------------------------------------------------------------- geometry helpers
const add = (a, b, k = 1) => a.map((v, i) => v + b[i] * k);
// a grid of quads from corner o along u and v, as { tri: positions, seg: positions }
function patch(o, u, v, nu, nv, out = { tri: [], seg: [] }) {
  const at = (i, j) => add(add(o, u, i / nu), v, j / nv);
  for (let j = 0; j < nv; j++) for (let i = 0; i < nu; i++) {
    const a = at(i, j), b = at(i + 1, j), c = at(i + 1, j + 1), d = at(i, j + 1);
    out.tri.push(...a, ...b, ...c, ...a, ...c, ...d);
  }
  for (let j = 0; j <= nv; j++) for (let i = 0; i < nu; i++) out.seg.push(...at(i, j), ...at(i + 1, j));
  for (let i = 0; i <= nu; i++) for (let j = 0; j < nv; j++) out.seg.push(...at(i, j), ...at(i, j + 1));
  return out;
}
function box([x0, y0, z0], [x1, y1, z1], [a, b, c], out) {
  const U = [x1 - x0, 0, 0], V = [0, y1 - y0, 0], Z = [0, 0, z1 - z0];
  for (const y of [y0, y1]) out = patch([x0, y, z0], U, Z, a, c, out);
  for (const x of [x0, x1]) patch([x, y0, z0], V, Z, b, c, out);
  for (const z of [z0, z1]) patch([x0, y0, z], U, V, a, b, out);
  return out;
}
const segs = (pts, closed) => pts.flatMap((p, i) => (i + 1 < pts.length ? [...p, ...pts[i + 1]] : closed ? [...p, ...pts[0]] : []));
const rect = (x0, x1, z0, z1, y) => [[x0, y, z0], [x1, y, z0], [x1, y, z1], [x0, y, z1]];
function corners(lo, hi, each) {       // calls each(corner, axis, which end) for the 8 corners and 3 axes
  const out = [];
  for (let k = 0; k < 8; k++) for (let a = 0; a < 3; a++) out.push(...each([0, 1, 2].map(i => (k >> i & 1 ? hi : lo)[i]), a, k >> a & 1));
  return out;
}
const boxEdges = (lo, hi) => corners(lo, hi, (c, a, end) => (end ? [] : [...c, ...c.map((v, i) => (i === a ? hi[a] : v))]));
const marks = (lo, hi, arm) => corners(lo, hi, (c, a, end) => [...c, ...c.map((v, i) => (i === a ? v + (end ? -arm : arm) : v))]);
// repeatable random numbers, so a clip looks the same every time
const rnd = (...n) => { const s = Math.sin(n.reduce((h, v, i) => h + (v + 1) * [12.9898, 78.233, 37.719][i], 0)) * 43758.5453; return s - Math.floor(s); };

// ---------------------------------------------------------------- the scene
// geo: { meat, fat } from the viewer (shared, not disposed here); panV: pan height in model coordinates;
// scale: the viewer's false-color scale; bandF: width of a color band.
export function createTransitions({ geo, panV, scale, bandF }) {
  const trash = [], keep = x => { trash.push(x); return x; };
  const scene = new THREE.Scene(), root = new THREE.Group();
  root.rotation.x = -Math.PI / 2;
  scene.add(root);
  const camera = new THREE.PerspectiveCamera(28, 16 / 9, 0.05, 12);

  const group = (parent = root, pos = [0, 0, 0]) => { const g = new THREE.Group(); g.position.set(...pos); parent.add(g); return g; };
  const setC = (mat, rgb, k = 1) => mat.color.setRGB(rgb[0] * k, rgb[1] * k, rgb[2] * k);
  const buffer = pos => keep(new THREE.BufferGeometry()).setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  const flatMat = (rgb, k = 1, extra = {}) => { const m = keep(new THREE.MeshBasicMaterial({ side: THREE.DoubleSide, toneMapped: false, ...extra })); setC(m, rgb, k); return m; };
  const GLOW = { transparent: true, blending: THREE.AdditiveBlending, depthWrite: false };
  const FILL = flatMat([0.002, 0.012, 0.014], 1, { polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
  const thinMat = (rgb, k, extra = {}) => { const m = keep(new THREE.LineBasicMaterial({ toneMapped: false, ...extra })); setC(m, rgb, k); return m; };
  const fatMats = [];                  // lines with a width: { m, r } (r = the radius in the Blender clip, m)
  const fatMat = (rgb, k, r) => { const m = keep(new LineMaterial({ linewidth: 2, toneMapped: false, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -6 })); setC(m, rgb, k); fatMats.push({ m, r }); return m; };
  const mesh = (pos, mat, parent = root) => { const o = new THREE.Mesh(buffer(pos), mat); parent.add(o); return o; };
  const thin = (pos, mat, parent = root) => { const o = new THREE.LineSegments(buffer(pos), mat); parent.add(o); return o; };
  const fat = (pos, mat, parent = root) => { const o = new LineSegments2(keep(new LineSegmentsGeometry()).setPositions(pos), mat); parent.add(o); return o; };
  const DIM = thinMat(CYAN, 0.1), EDGE = fatMat(CYAN, 2.4, 0.0013), WHITES = fatMat(WHITE, 2.2, 0.0014);

  // ---- oven body
  let b = patch([-X, BY, 0], [W, 0, 0], [0, 0, TOP], 8, 8);
  for (const x of [-X, X]) patch([x, FY, 0], [0, D, 0], [0, 0, TOP], 6, 8, b);
  patch([-X, FY, TOP], [W, 0, 0], [0, D, 0], 8, 6, b);
  patch([-X, FY, 0], [W, 0, 0], [0, 0, CZ0], 8, 1, b);
  patch([-X, FY, CZ1], [W, 0, 0], [0, 0, TOP - CZ1], 8, 2, b);
  for (const x of [-X, CX]) patch([x, FY, CZ0], [X - CX, 0, 0], [0, 0, CZ1 - CZ0], 1, 5, b);
  mesh(b.tri, FILL); thin(b.seg, DIM);
  fat([...boxEdges([-X, FY, 0], [X, BY, TOP]), -X, FY, CZ1 + 0.03, X, FY, CZ1 + 0.03, ...segs(rect(-CX, CX, CZ0, CZ1, FY - 0.001), true)], EDGE);

  // ---- cavity: walls in bands, hotter near the coils at the top and bottom, darker toward the mouth
  const cd = CB - FY, ch = CZ1 - CZ0;
  b = patch([-CX, CB, CZ0], [2 * CX, 0, 0], [0, 0, ch], 12, 8);
  for (const x of [-CX, CX]) patch([x, FY, CZ0], [0, cd, 0], [0, 0, ch], 9, 8, b);
  for (const z of [CZ0, CZ1]) patch([-CX, FY, z], [2 * CX, 0, 0], [0, cd, 0], 12, 9, b);
  const wallMat = flatMat([1, 1, 1], 1, { vertexColors: true, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
  const wallC = [];
  for (let i = 0; i < b.tri.length; i += 18) {         // 18 numbers = the two triangles of one quad
    const mid = a => { let lo = Infinity, hi = -Infinity; for (let j = i + a; j < i + 18; j += 3) { lo = Math.min(lo, b.tri[j]); hi = Math.max(hi, b.tri[j]); } return (lo + hi) / 2; };
    let k = Math.min(1, Math.abs(mid(2) - (CZ0 + CZ1) / 2) / (ch / 2));
    k = Math.floor(k * 5) / 5 * (0.55 + 0.45 * (mid(1) - FY) / cd);
    for (let j = 0; j < 6; j++) wallC.push(0.05 + 0.42 * k, 0.004 + 0.06 * k * k, 0.004);
  }
  mesh(b.tri, wallMat).geometry.setAttribute('color', new THREE.Float32BufferAttribute(wallC, 3));
  const wallWire = thinMat([1, 0.35, 0.05], 0.25);
  thin(b.seg, wallWire);
  const coilMat = fatMat(HOT, 9, 0.0032);
  const coil = z => segs(Array.from({ length: 6 }, (_, i) => {
    const y = FY + 0.06 + (cd - 0.10) * i / 5, x = (CX - 0.035) * (i % 2 ? 1 : -1);
    return [[x, y, z], [-x, y, z]];
  }).flat());
  fat([...coil(CZ0 + 0.012), ...coil(CZ1 - 0.012)], coilMat);
  const rack = [-CX, FY + 0.02, RACK_Z, CX, FY + 0.02, RACK_Z, -CX, CB - 0.01, RACK_Z, CX, CB - 0.01, RACK_Z];
  for (let i = 0; i < 17; i++) { const x = -CX + 0.02 + i * (2 * CX - 0.04) / 16; rack.push(x, FY + 0.02, RACK_Z, x, CB - 0.01, RACK_Z); }
  fat(rack, fatMat([0.75, 0.9, 1], 0.75, 0.0011));

  // ---- control strip and its display
  const knobs = [], ticks = [];
  for (const x of [-0.225, -0.165, 0.165, 0.225]) {
    knobs.push(...segs(Array.from({ length: 16 }, (_, t) => [x + 0.017 * Math.cos(t * Math.PI / 8), FY - 0.004, KZ + 0.017 * Math.sin(t * Math.PI / 8)]), true));
    ticks.push(x, FY - 0.004, KZ, x + 0.008, FY - 0.004, KZ + 0.012);
  }
  fat([...knobs, ...segs(rect(-0.112, 0.112, KZ - 0.027, KZ + 0.027, FY - 0.003), true)], EDGE);
  fat(ticks, WHITES);
  const textCanvas = document.createElement('canvas');
  textCanvas.width = 1024; textCanvas.height = 160;
  const textTex = keep(new THREE.CanvasTexture(textCanvas));
  const textMat = flatMat(CYAN, 2, { map: textTex, ...GLOW });
  const textMesh = new THREE.Mesh(keep(new THREE.PlaneGeometry(0.205, 0.205 * 160 / 1024)), textMat);
  textMesh.position.set(0, FY - 0.005, KZ); textMesh.rotation.x = Math.PI / 2;
  root.add(textMesh);
  let shown = '';
  function setText(s) {
    if (s === shown) return;
    shown = s;
    const g = textCanvas.getContext('2d');
    g.fillStyle = '#000'; g.fillRect(0, 0, 1024, 160);
    let px = 128;
    const font = () => (g.font = `bold ${px}px "Consolas","Lucida Console","Cascadia Mono",monospace`);
    font();
    px = Math.min(px, px * 1000 / g.measureText(s).width); font();
    g.fillStyle = '#fff'; g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillText(s, 512, 86);
    textTex.needsUpdate = true;
  }

  // ---- door, hinged at its bottom edge
  const door = group(root, [0, FY - 0.006, HINGE]);
  const DX = X - 0.012, T = 0.022, M = 0.055, w1 = DOOR_H - M - 0.012;
  b = box([-DX, -T, 0], [DX, 0, M], [8, 1, 1]);
  box([-DX, -T, w1], [DX, 0, DOOR_H], [8, 1, 1], b);
  box([-DX, -T, M], [-DX + M, 0, w1], [1, 1, 5], b);
  box([DX - M, -T, M], [DX, 0, w1], [1, 1, 5], b);
  mesh(b.tri, FILL, door); thin(b.seg, DIM, door);
  fat([...boxEdges([-DX, -T, 0], [DX, 0, DOOR_H]), ...segs(rect(-DX + M, DX - M, M, w1, -T - 0.001), true)], EDGE, door);
  mesh(patch([-DX + M, -T / 2, M], [2 * (DX - M), 0, 0], [0, 0, w1 - M], 1, 1).tri, flatMat(CYAN, 0.02, GLOW), door);
  const hz = DOOR_H - 0.03, hx = DX - 0.05;
  fat(segs([[-hx, -T, hz], [-hx, -T - 0.026, hz], [hx, -T - 0.026, hz], [hx, -T, hz]]), fatMat(WHITE, 1.6, 0.0036), door);

  // ---- board
  const board = group(root, [BOARD[0], BOARD[1], 0]);
  board.rotation.z = TURN;
  b = box([-0.165, -0.145, 0], [0.165, 0.145, 0.02], [10, 8, 1]);
  mesh(b.tri, FILL, board); thin(b.seg, DIM, board);
  const boardMat = fatMat(CYAN, 1.6, 0.0012);
  fat(boxEdges([-0.165, -0.145, 0], [0.165, 0.145, 0.02]), boardMat, board);

  // ---- roast on its pan. The pan keeps its size; a roast too big for it is drawn smaller.
  const load = group(), body = group(load);
  body.rotation.x = Math.PI / 2;                       // the model is Y up
  const px = 0.128, py = 0.112;
  b = patch([-px, -py, 0.002], [2 * px, 0, 0], [0, 2 * py, 0], 10, 8);
  for (const y of [-py, py]) patch([-px, y, 0.002], [2 * px, 0, 0], [0, 0, 0.02], 10, 1, b);
  for (const x of [-px, px]) patch([x, -py, 0.002], [0, 2 * py, 0], [0, 0, 0.02], 8, 1, b);
  mesh(b.tri, FILL, load); thin(b.seg, DIM, load);
  fat(segs([[-px, -py, 0.022], [px, -py, 0.022], [px, py, 0.022], [-px, py, 0.022]], true), WHITES, load);

  const meatWire = thinMat(CYAN, 1.5, { transparent: true, opacity: 0.5, depthWrite: false });
  const size = new THREE.Box3();
  const parts = ['meat', 'fat'].filter(k => geo[k]).map(k => {
    const g = keep(geo[k].index ? geo[k].toNonIndexed() : geo[k].clone());
    g.computeBoundingBox(); size.union(g.boundingBox);
    const col = new THREE.BufferAttribute(new Float32Array(g.attributes.position.count * 3), 3);
    g.setAttribute('color', col);
    const mat = keep(new THREE.MeshLambertMaterial({ vertexColors: true, flatShading: true, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 }));
    body.add(new THREE.Mesh(g, mat), new THREE.LineSegments(keep(new THREE.EdgesGeometry(geo[k], 1)), meatWire));
    return { g, col, fat: k === 'fat', heat: null };
  });
  const halfL = Math.max(-size.min.x, size.max.x), halfW = Math.max(-size.min.z, size.max.z);
  for (const p of parts) {                             // ends, top and bottom warm first; the middle of the sides last
    const a = p.g.attributes.position, n = a.count / 3, u = new THREE.Vector3(), v = new THREE.Vector3(), w = new THREE.Vector3();
    p.heat = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      u.fromBufferAttribute(a, i * 3); v.fromBufferAttribute(a, i * 3 + 1); w.fromBufferAttribute(a, i * 3 + 2);
      const cx = (u.x + v.x + w.x) / 3, cz = (u.z + v.z + w.z) / 3;
      const up = Math.abs(v.sub(u).cross(w.sub(u)).normalize().y);
      p.heat[i] = Math.min(1, 0.55 * (cx / halfL) ** 2 + 0.45 * up ** 1.5 + 0.06 * Math.sin(cx * 170 - cz * 90));
    }
  }
  // The clips' temperatures are places on the beef scale (35-160 °F); a cut with its own scale gets the same colors.
  const bands = new Map(), PALE = new THREE.Color(0.62, 0.66, 0.72);
  function band(i, pale) {
    const key = i * 2 + (pale ? 1 : 0);
    if (!bands.has(key)) {
      const c = scale.color(scale.minF + ((i + 0.5) * bandF - 35) / 125 * (scale.maxF - scale.minF), new THREE.Color());
      bands.set(key, pale ? c.lerp(PALE, 0.3) : c);
    }
    return bands.get(key);
  }
  let painted = '';
  function paint([base, spread]) {
    const key = base.toFixed(1) + '|' + spread.toFixed(1);
    if (key === painted) return;
    painted = key;
    for (const p of parts) {
      const out = p.col.array;
      for (let i = 0; i < p.heat.length; i++) {
        const c = band(Math.floor((base + spread * p.heat[i]) / bandF), p.fat);
        for (let j = i * 9; j < i * 9 + 9; j += 3) { out[j] = c.r; out[j + 1] = c.g; out[j + 2] = c.b; }
      }
      p.col.needsUpdate = true;
    }
  }
  const roastMat = fatMat(WHITE, 2.2, 0.0012);
  let roastMarks = null, half = [0.09, 0.09], top = 0.14;
  function setSize(sx, sg) {
    const h = (size.max.y - panV) * sg, k = Math.min(1, FIT.x / (halfL * sx), FIT.y / (halfW * sg), FIT.h / h);
    body.scale.set(sx * k, sg * k, sg * k);
    body.position.z = LIFT - panV * sg * k;
    half = [halfL * sx * k, halfW * sg * k]; top = LIFT + h * k;
    if (roastMarks) { load.remove(roastMarks); roastMarks.geometry.dispose(); }
    roastMarks = new LineSegments2(new LineSegmentsGeometry().setPositions(marks([-0.16, -0.14, -0.012], [0.16, 0.14, top + 0.015], 0.035)), roastMat);
    load.add(roastMarks);
  }
  setSize(1, 1);

  // ---- embers: specks that lift off the roast, shrinking as they rise
  const LIFE = 40, MAX = 60;
  const embers = new THREE.InstancedMesh(keep(new THREE.IcosahedronGeometry(0.0031, 1)), flatMat([1, 0.30, 0.04], 5), MAX);
  embers.frustumCulled = false;
  load.add(embers);
  trash.push(embers);
  const mtx = new THREE.Matrix4();
  function setEmbers(runs, f) {
    let c = 0;
    (runs || []).forEach(({ f0, f1, n = 40, rise = 0.18 }, r) => {
      for (let i = 0; i < n; i++) {
        const first = f0 + Math.floor(LIFE * i / n), trip = Math.floor((f - first) / LIFE), start = first + trip * LIFE;
        if (trip < 0 || start + LIFE > f1 || c >= MAX) continue;
        const R = k => rnd(i + r * 50, trip, k) * 2 - 1, t = (f - start) / (LIFE - 1);
        const x = R(0), y = R(1), s = Math.max(0, f - start < 5 ? (f - start) / 5 : 1 - (f - start - 5) / (LIFE - 6)) * (0.9 + 0.3 * R(2));
        const z = top + 0.012 - 0.055 * Math.max(Math.abs(x), Math.abs(y)) ** 2;     // follows the rounded top
        mtx.makeScale(s, s, s).setPosition(x * half[0] * 0.84 + 0.015 * R(3) * t, y * half[1] * 0.84 + 0.015 * R(4) * t, z + rise * (0.8 + 0.2 * R(5)) * t);
        embers.setMatrixAt(c++, mtx);
      }
    });
    embers.count = c; embers.visible = c > 0;
    embers.instanceMatrix.needsUpdate = true;
  }

  // ---- floor grid (fades out with distance), guide arrows, oven brackets, scan sweep
  const gridP = patch([-1.8, -1.8, -0.001], [3.6, 0, 0], [0, 3.6, 0], 80, 80).seg, gridC = [];
  for (let i = 0; i < gridP.length; i += 3) {
    const k = 0.32 * Math.min(1, Math.max(0, 1 - (Math.hypot(gridP[i], gridP[i + 1]) - 0.5) / 1.25));
    gridC.push(GREEN[0] * k, GREEN[1] * k, GREEN[2] * k);
  }
  thin(gridP, thinMat([1, 1, 1], 1, { vertexColors: true, ...GLOW })).geometry.setAttribute('color', new THREE.Float32BufferAttribute(gridC, 3));
  const arrows = Array.from({ length: 5 }, (_, i) => {
    const y = -1.12 + i * 0.085, m = fatMat(GREEN, 0, 0.0028);
    return { m, o: fat(segs([[-0.09, y, 0.002], [0, y + 0.05, 0.002], [0.09, y, 0.002]]), m) };
  });
  const ovenMarks = group(root, [0, 0, TOP / 2]);
  fat(marks([-X - 0.04, FY - 0.07, -TOP / 2], [X + 0.04, BY + 0.04, TOP / 2 + 0.03], 0.07), fatMat(WHITE, 2.2, 0.0017), ovenMarks);
  const scanFill = flatMat(CYAN, 0.10, GLOW), scanEdge = fatMat(CYAN, 5, 0.0018);
  function sweep(parent, y0, y1, z0, z1) {
    const g = group(parent);
    mesh(patch([0, y0, z0], [0, y1 - y0, 0], [0, 0, z1 - z0], 1, 1).tri, scanFill, g);
    fat(segs([[0, y0, z0], [0, y1, z0], [0, y1, z1], [0, y0, z1]], true), scanEdge, g);
    return g;
  }
  const scanOven = sweep(root, FY - 0.05, BY + 0.03, 0, TOP + 0.03), scanRoast = sweep(board, -0.165, 0.165, 0.003, 0.215);

  // ---- light: only the meat takes light, everything else glows by itself
  root.add(new THREE.AmbientLight(0xffffff, Math.PI * 0.5));
  const sun = new THREE.DirectionalLight(0xffffff, 2.2);
  sun.position.set(0.314, -0.591, 0.743);
  const lamp = new THREE.PointLight(new THREE.Color(1, 0.3, 0.08), 0, 0, 2);
  lamp.position.set(0, FY + 0.05, CZ1 - 0.04);
  root.add(sun, lamp);

  // ---- a clip at one frame
  const look = new THREE.Vector3();
  let clip = null, before = '', after = '', wireA = 0.3;
  function start(name, names = {}) {
    clip = CLIPS[name];
    [before, after] = [clip.from, clip.to].map(p => (names[p] || NAMES[p]).toUpperCase());
    board.visible = clip.board;
    seek(1);
  }
  function seek(f) {
    const c = clip;
    door.rotation.x = Math.PI / 2 * c.door(f);
    // oven heat: 0 = off, 1 = roasting, 2 = searing; at searing heat it throbs
    const h = c.heat(f), beat = (c.pulse ? c.pulse(f) : 0) * (1.15 * Math.sin(2 * Math.PI * (f - 1) / PULSE) - 0.55);
    const lvl = (off, roast, sear, k) => (h < 1 ? off + (roast - off) * h : roast + (sear - roast) * (h - 1)) * Math.exp(k * beat);
    setC(coilMat, HOT, lvl(0.12, 9, 16, 1));
    setC(wallMat, [1, 1, 1], lvl(0.07, 1, 2.1, 0.45) * (c.walls ? c.walls(f) : 1));
    setC(wallWire, [1, 0.35, 0.05], lvl(0.07, 0.25, 0.5, 0.45));
    lamp.intensity = lvl(0, 0.095, 0.19, 0.6);

    load.position.set(0, c.y(f), c.z(f));
    load.rotation.z = c.turn(f);
    paint(c.temps(f));
    setC(meatWire, c.wire ? c.wire(f) : CYAN, 1.5 * (c.wireGlow ? c.wireGlow(f) : 1));
    meatWire.opacity = Math.min(0.8, wireA * (c.wireWide ? c.wireWide(f) : 1));
    setC(boardMat, c.boardWire ? c.boardWire(f) : CYAN, 1.6);
    setEmbers(c.embers, f);

    const mk = c.roastMarks ? c.roastMarks(f) : 0;
    roastMarks.visible = mk > 0.001; roastMarks.scale.setScalar(Math.max(mk, 0.001));
    setC(roastMat, WHITE, c.markGlow ? c.markGlow(f) : 2.2);
    ovenMarks.visible = !!c.ovenMarks && f >= c.ovenMarks[0];
    if (ovenMarks.visible) ovenMarks.scale.setScalar(track([[c.ovenMarks[0], 1.7], [c.ovenMarks[1], 1]])(f));
    setC(EDGE, CYAN, c.edge ? c.edge(f) : 2.4);

    const s = c.scan, live = !!s && f >= s.at[0] && f <= s.at[1];
    scanOven.visible = live && !s.roast; scanRoast.visible = live && !!s.roast;
    if (live) { const g = s.roast ? scanRoast : scanOven, x = s.roast ? 0.19 : X + 0.02; g.position.x = track([[s.at[0], -x], [s.at[1], x]])(f); }

    arrows.forEach(({ m, o }, i) => {
      o.visible = !!c.chevrons && f < c.chevrons[2];
      if (!o.visible) return;
      let k = 0.15;
      for (let t0 = c.chevrons[0] + i * 3; t0 < c.chevrons[1] + i * 3; t0 += 22) if (f > t0 && f < t0 + 14) k = f < t0 + 4 ? 0.15 + 2.85 * (f - t0) / 4 : 3 - 2.85 * (f - t0 - 4) / 10;
      setC(m, GREEN, k * Math.min(1, (c.chevrons[2] - f) / 20));
    });

    setText(f < c.text[0] ? before : after);
    setC(textMat, f < c.text[0] ? c.text[1] : c.text[2], 2);

    const [p, q] = c.camera(f);
    camera.position.set(p[0], p[2], -p[1]);
    camera.lookAt(look.set(q[0], q[2], -q[1]));
  }

  // The clips were framed at 16:9. A wider view keeps their height, a narrower one their width.
  function resize(w, h) {
    camera.aspect = w / h;
    const tan = 18 / 40 / Math.min(camera.aspect, 16 / 9);
    camera.fov = THREE.MathUtils.radToDeg(2 * Math.atan(tan));
    camera.updateProjectionMatrix();
    // a 1 px line can't get thinner than the meat's fine wire should be on a small view, so it gets fainter
    wireA = Math.min(0.6, Math.max(0.12, 0.00042 * h / (2 * 2.1 * tan)));
    for (const { m, r } of fatMats) m.linewidth = Math.max(1.1, 2 * r * h / (2 * 2.1 * tan));
  }

  function dispose() {
    trash.forEach(d => d.dispose());
    roastMarks.geometry.dispose();
  }
  return { scene, camera, start, seek, resize, setSize, dispose };
}
