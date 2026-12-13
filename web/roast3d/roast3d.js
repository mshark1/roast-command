// Roast Command: retro 3D roast viewer (three.js r187, vendored, no build step).
// See README.md in this folder for the API. Model conventions: assets/ROAST_MODEL.md ("Retro variant").
import * as THREE from '../vendor/three/build/three.module.js';
import { GLTFLoader } from '../vendor/three/examples/jsm/loaders/GLTFLoader.js';
import { EffectComposer } from '../vendor/three/examples/jsm/postprocessing/EffectComposer.js';
import { RenderPass } from '../vendor/three/examples/jsm/postprocessing/RenderPass.js';
import { UnrealBloomPass } from '../vendor/three/examples/jsm/postprocessing/UnrealBloomPass.js';
import { OutputPass } from '../vendor/three/examples/jsm/postprocessing/OutputPass.js';
import { LineSegments2 } from '../vendor/three/examples/jsm/lines/LineSegments2.js';
import { LineSegmentsGeometry } from '../vendor/three/examples/jsm/lines/LineSegmentsGeometry.js';
import { LineMaterial } from '../vendor/three/examples/jsm/lines/LineMaterial.js';

// ---------------------------------------------------------------- constants
const REF_LEN_M = 0.19, REF_GIRTH_M = 0.5334, IN = 0.0254;
const GAP = 0.13;                 // ghost pull-back (reference units, scaled with length)
const PROFILE_N = 64;
const BAND_F = 10;                // quantized thermal bands (°F)
const WIRE = new THREE.Color(0x26ffe6);
const WIRE_HOT = new THREE.Color(0xff4a12);
const WIRE_DONE = new THREE.Color(0x46ff86);
// Twine: magenta. It is off the blue->red thermal ramp, unlike warm white it can't be read as
// "hottest", and it is distinct from the cyan wire, green grid and white brackets/needle.
const TWINE = 0xff3cf0;

// Absolute false-color scale. 38 °F start = deep blue, ~95 °F mid-cook core = cyan/green,
// 118-130 °F pull/finish = yellow/orange, hot surface >= 155 °F = red.
const STOPS = [
  { f: 35, color: '#05054d' }, { f: 55, color: '#0040ff' }, { f: 80, color: '#00f0ff' },
  { f: 100, color: '#1aff40' }, { f: 118, color: '#fff200' }, { f: 135, color: '#ff7300' },
  { f: 160, color: '#ff0d0d' },
];
const MIN_F = STOPS[0].f, MAX_F = STOPS[STOPS.length - 1].f;

function rampHex(f) {
  const c = rampColor(f);
  return '#' + c.getHexString(THREE.SRGBColorSpace);
}
function rampColor(f, out = new THREE.Color()) {   // linear-space Color
  f = Math.min(MAX_F, Math.max(MIN_F, f));
  let i = 0;
  while (i < STOPS.length - 2 && f > STOPS[i + 1].f) i++;
  const a = STOPS[i], b = STOPS[i + 1], t = (f - a.f) / (b.f - a.f);
  const ca = new THREE.Color(a.color), cb = new THREE.Color(b.color);
  return out.copy(ca).lerp(cb, t);
}
const bandF = f => (Math.floor(f / BAND_F) + 0.5) * BAND_F;

const reducedMQ = typeof matchMedia === 'function' ? matchMedia('(prefers-reduced-motion: reduce)') : null;
const easeOut = t => 1 - Math.pow(1 - t, 3);
const easeInOut = t => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

// ---------------------------------------------------------------- helpers
function sdfTexture(outer, meat, bounds, W, H) {
  // RG half-float texture: signed distance (m, negative inside) to the outer and meat polygons.
  const data = new Uint16Array(W * H * 2);
  const segDist = (px, py, poly) => {
    let best = Infinity, inside = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const [ax, ay] = poly[j], [bx, by] = poly[i];
      const dx = bx - ax, dy = by - ay;
      const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)));
      const ex = ax + dx * t - px, ey = ay + dy * t - py;
      best = Math.min(best, ex * ex + ey * ey);
      if ((ay > py) !== (by > py) && px < ax + (py - ay) * dx / dy) inside = !inside;
    }
    return inside ? -Math.sqrt(best) : Math.sqrt(best);
  };
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const u = bounds.u0 + (x + 0.5) / W * (bounds.u1 - bounds.u0);
    const v = bounds.v0 + (y + 0.5) / H * (bounds.v1 - bounds.v0);
    const k = (y * W + x) * 2;
    data[k] = THREE.DataUtils.toHalfFloat(segDist(u, v, outer));
    data[k + 1] = THREE.DataUtils.toHalfFloat(segDist(u, v, meat));
  }
  const tex = new THREE.DataTexture(data, W, H, THREE.RGFormat, THREE.HalfFloatType);
  tex.minFilter = tex.magFilter = THREE.LinearFilter;
  tex.needsUpdate = true;
  return tex;
}

function rampTexture() {
  const N = 256, data = new Uint8Array(N * 4), c = new THREE.Color();
  for (let i = 0; i < N; i++) {
    rampColor(MIN_F + (i + 0.5) / N * (MAX_F - MIN_F), c);
    const s = c.clone().convertLinearToSRGB();
    data.set([s.r * 255, s.g * 255, s.b * 255, 255], i * 4);
  }
  const tex = new THREE.DataTexture(data, N, 1, THREE.RGBAFormat);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.minFilter = tex.magFilter = THREE.LinearFilter;
  tex.needsUpdate = true;
  return tex;
}

function resampleProfile(profile, out) {
  const pts = profile.filter(p => Array.isArray(p) && isFinite(p[0]) && isFinite(p[1]))
    .map(p => [Math.min(1, Math.max(0, +p[0])), +p[1]]).sort((a, b) => a[0] - b[0]);
  if (!pts.length) return false;
  for (let i = 0; i < PROFILE_N; i++) {
    const f = i / (PROFILE_N - 1);
    let j = 0;
    while (j < pts.length - 1 && pts[j + 1][0] < f) j++;
    const a = pts[j], b = pts[Math.min(j + 1, pts.length - 1)];
    out[i] = (f <= a[0] || b === a) ? a[1] : f >= b[0] ? b[1] : a[1] + (b[1] - a[1]) * (f - a[0]) / (b[0] - a[0]);
  }
  return true;
}

function cylinderBetween(a, b, r, mat) {
  const len = a.distanceTo(b);
  const g = new THREE.CylinderGeometry(r, r, len, 8, 1);
  g.translate(0, len / 2, 0);
  const m = new THREE.Mesh(g, mat);
  m.position.copy(a);
  m.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), b.clone().sub(a).normalize());
  return m;
}

function makeLabel() {
  const canvas = document.createElement('canvas');
  canvas.width = 640; canvas.height = 88;
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.minFilter = THREE.LinearFilter;
  const mat = new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: false, depthWrite: false, toneMapped: false });
  const sprite = new THREE.Sprite(mat);
  sprite.center.set(0, 0);
  sprite.renderOrder = 20;
  let last = '';
  sprite.userData.set = (text, swatch, dim) => {
    const key = text + swatch + dim;
    if (key === last) return;
    last = key;
    const g = canvas.getContext('2d');
    g.clearRect(0, 0, canvas.width, canvas.height);
    g.font = 'bold 46px "Consolas","Lucida Console","Cascadia Mono",monospace';
    g.textBaseline = 'middle';
    g.fillStyle = 'rgba(0,0,0,0.55)';
    const w = Math.min(canvas.width, g.measureText(text).width + 74);
    g.fillRect(0, 8, w, 72);
    g.strokeStyle = dim ? '#3d6b66' : '#26ffe6'; g.lineWidth = 2; g.strokeRect(1, 9, w - 2, 70);
    g.fillStyle = swatch; g.fillRect(14, 30, 28, 28);
    g.shadowColor = dim ? 'transparent' : '#26ffe6'; g.shadowBlur = 10;
    g.fillStyle = dim ? '#6f8f8b' : '#c8fff8';
    g.fillText(text, 56, 46);
    tex.needsUpdate = true;
  };
  return sprite;
}

// ---------------------------------------------------------------- viewer
export async function createRoastViewer(container, opts = {}) {
  const o = Object.assign({
    glbUrl: '/assets/roast_retro.glb', crossSectionUrl: '/assets/roast_retro_cross_section.json',
    twine: 'line', autoRotate: true, quality: 'auto', autoScan: true,
  }, opts);

  const [gltf, xs] = await Promise.all([
    new GLTFLoader().loadAsync(o.glbUrl),
    fetch(o.crossSectionUrl).then(r => { if (!r.ok) throw new Error('cross-section ' + r.status); return r.json(); }),
  ]);

  // ---- renderer
  const renderer = new THREE.WebGLRenderer({ antialias: false, stencil: true, powerPreference: 'high-performance' });
  renderer.setClearColor(0x000000, 1);
  renderer.localClippingEnabled = true;
  const canvas = renderer.domElement;
  canvas.style.cssText = 'display:block;width:100%;height:100%;touch-action:pan-y;cursor:grab';
  if (getComputedStyle(container).position === 'static') container.style.position = 'relative';
  container.appendChild(canvas);

  const scene = new THREE.Scene();
  scene.fog = new THREE.Fog(0x000000, 1, 3);
  const camera = new THREE.PerspectiveCamera(30, 1, 0.01, 20);
  scene.add(new THREE.AmbientLight(0xffffff, 0.55));
  const sun = new THREE.DirectionalLight(0xffffff, 1.6);
  sun.position.set(-0.4, 1, 0.7);
  scene.add(sun);

  const stage = new THREE.Group();          // turntable
  scene.add(stage);
  const keptRoot = new THREE.Group();       // solid half, scaled (sx, sg, sg)
  const ghostRoot = new THREE.Group();      // wire ghost half, same scale
  const probeRoot = new THREE.Group();      // unscaled, follows keptRoot position
  stage.add(keptRoot, ghostRoot, probeRoot);

  // ---- geometry from the glb, baked into Roast-local coordinates
  const root = gltf.scene.getObjectByName('Roast') || gltf.scene;
  root.updateMatrixWorld(true);
  const inv = root.matrixWorld.clone().invert();
  const geo = {};
  root.traverse(n => {
    if (!n.isMesh) return;
    const g = n.geometry.clone();
    g.applyMatrix4(inv.clone().multiply(n.matrixWorld));
    g.deleteAttribute('color'); g.deleteAttribute('uv');
    const key = /Meat/i.test(n.name) ? 'meat' : /Fat/i.test(n.name) ? 'fat' : /Twine/i.test(n.name) ? 'twine' : n.name;
    geo[key] = g;
  });
  if (!geo.meat || !geo.fat) throw new Error('roast glb: Roast_Meat / Roast_FatCap not found');

  // ---- clipping planes (world space, recomputed each frame from local)
  const keptPlane = new THREE.Plane(), ghostPlane = new THREE.Plane();
  let cutX = 0;                              // local x of the cut (reference units)

  // fill
  const fillMat = {
    meat: new THREE.MeshLambertMaterial({ flatShading: true, clippingPlanes: [keptPlane], polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 }),
    fat: new THREE.MeshLambertMaterial({ flatShading: true, clippingPlanes: [keptPlane], polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 }),
  };
  const wireMat = new THREE.LineBasicMaterial({ color: WIRE.clone(), transparent: true, opacity: 0.5, blending: THREE.AdditiveBlending, depthWrite: false, clippingPlanes: [keptPlane], toneMapped: false });
  const ghostMat = new THREE.LineBasicMaterial({ color: WIRE.clone(), transparent: true, opacity: 0.3, blending: THREE.AdditiveBlending, depthWrite: false, clippingPlanes: [ghostPlane], toneMapped: false });

  // stencil cap (three.js webgl_clipping_stencil technique)
  const stBase = new THREE.MeshBasicMaterial({ depthWrite: false, depthTest: false, colorWrite: false, stencilWrite: true, stencilFunc: THREE.AlwaysStencilFunc, clippingPlanes: [keptPlane] });
  const stBack = stBase.clone(); stBack.side = THREE.BackSide; stBack.clippingPlanes = [keptPlane];   // clone() copies planes
  stBack.stencilFail = stBack.stencilZFail = stBack.stencilZPass = THREE.IncrementWrapStencilOp;
  const stFront = stBase.clone(); stFront.side = THREE.FrontSide; stFront.clippingPlanes = [keptPlane];
  stFront.stencilFail = stFront.stencilZFail = stFront.stencilZPass = THREE.DecrementWrapStencilOp;

  const disposables = [stBase, stBack, stFront, wireMat, ghostMat, fillMat.meat, fillMat.fat];
  for (const k of ['meat', 'fat']) {
    const g = geo[k];
    const edges = new THREE.EdgesGeometry(g, 1);
    disposables.push(g, edges);
    const fill = new THREE.Mesh(g, fillMat[k]); fill.renderOrder = 3;
    const sb = new THREE.Mesh(g, stBack); sb.renderOrder = 1;
    const sf = new THREE.Mesh(g, stFront); sf.renderOrder = 1;
    const wire = new THREE.LineSegments(edges, wireMat); wire.renderOrder = 4;
    const ghost = new THREE.LineSegments(edges, ghostMat); ghost.renderOrder = 4;
    keptRoot.add(sb, sf, fill, wire);
    ghostRoot.add(ghost);
  }

  // cross-section textures
  const P = xs.polygons, maxDepth = xs.thermal_center.max_depth_m;
  const bounds = { u0: -0.105, u1: 0.105, v0: -0.068, v1: 0.068 };
  const sdfTex = sdfTexture(P.outer, P.meat, bounds, 160, 104);
  const rampTex = rampTexture();
  const profCur = new Float32Array(PROFILE_N).fill(38), profTgt = new Float32Array(PROFILE_N).fill(38);
  const profData = new Uint16Array(PROFILE_N);
  const profTex = new THREE.DataTexture(profData, PROFILE_N, 1, THREE.RedFormat, THREE.HalfFloatType);
  profTex.minFilter = profTex.magFilter = THREE.LinearFilter;
  const uploadProfile = () => { for (let i = 0; i < PROFILE_N; i++) profData[i] = THREE.DataUtils.toHalfFloat(profCur[i]); profTex.needsUpdate = true; };
  uploadProfile();
  disposables.push(sdfTex, rampTex, profTex);

  const capU = {
    uSdf: { value: sdfTex }, uRamp: { value: rampTex }, uProf: { value: profTex },
    uBounds: { value: new THREE.Vector4(bounds.u0, bounds.v0, bounds.u1 - bounds.u0, bounds.v1 - bounds.v0) },
    uMaxDepth: { value: maxDepth }, uRange: { value: new THREE.Vector2(MIN_F, MAX_F) },
    uBand: { value: BAND_F }, uPull: { value: -1 }, uGlow: { value: 0 }, uDim: { value: 1 },
  };
  const capMat = new THREE.ShaderMaterial({
    uniforms: capU, side: THREE.DoubleSide,
    stencilWrite: true, stencilRef: 0, stencilFunc: THREE.NotEqualStencilFunc,
    stencilFail: THREE.ReplaceStencilOp, stencilZFail: THREE.ReplaceStencilOp, stencilZPass: THREE.ReplaceStencilOp,
    vertexShader: /* glsl */`
      varying vec3 vL;
      void main(){ vL = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }`,
    fragmentShader: /* glsl */`
      uniform sampler2D uSdf, uRamp, uProf; uniform vec4 uBounds; uniform vec2 uRange;
      uniform float uMaxDepth, uBand, uPull, uGlow, uDim;
      varying vec3 vL;
      float aaLine(float x, float w){ float d = abs(fract(x - 0.5) - 0.5) / max(fwidth(x), 1e-5); return 1.0 - clamp(d - w, 0.0, 1.0); }
      void main(){
        vec2 uv = (vec2(-vL.z, vL.y) - uBounds.xy) / uBounds.zw;
        vec2 sd = texture2D(uSdf, uv).rg;
        float depth = max(-sd.r, 0.0);
        float f = clamp(depth / uMaxDepth, 0.0, 1.0);
        float T = texture2D(uProf, vec2((f * ${PROFILE_N - 1}.0 + 0.5) / ${PROFILE_N}.0, 0.5)).r;
        float Tq = (floor(T / uBand) + 0.5) * uBand;
        vec3 col = texture2D(uRamp, vec2(clamp((Tq - uRange.x) / (uRange.y - uRange.x), 0.0, 1.0), 0.5)).rgb;
        if (sd.g > 0.0005) col = mix(col, vec3(dot(col, vec3(0.3, 0.5, 0.2))), 0.45) * 0.8;   // fat cap
        col *= 0.72 * uDim;
        float grid = max(aaLine(vL.z / 0.012, 0.0), aaLine(vL.y / 0.012, 0.0));
        col = mix(col, vec3(0.55, 1.0, 0.95), grid * 0.28);
        col *= 1.0 - 0.45 * aaLine(T / uBand, 0.2);                       // band contours
        if (uPull > 0.0) {                                                 // pull-temp isotherm
          float p = abs(T - uPull) / max(fwidth(T), 1e-4);
          col = mix(col, vec3(1.05), (1.0 - clamp(p - 0.5, 0.0, 1.0)) * 0.9);
        }
        float rim = 1.0 - smoothstep(0.0, max(2.0 * fwidth(depth), 1e-5), depth);
        col += vec3(0.15, 1.0, 0.9) * rim * 0.6 + vec3(0.1, 0.5, 0.45) * uGlow;
        gl_FragColor = vec4(col, 1.0);
        #include <tonemapping_fragment>
        #include <colorspace_fragment>
      }`,
  });
  const capGeo = new THREE.PlaneGeometry(0.23, 0.15).rotateY(Math.PI / 2);
  const cap = new THREE.Mesh(capGeo, capMat);
  cap.renderOrder = 2;
  cap.onAfterRender = r => r.clearStencil();
  keptRoot.add(cap);
  disposables.push(capGeo, capMat);

  // scan plane visual
  const scanMat = new THREE.MeshBasicMaterial({ color: 0x26ffe6, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide, toneMapped: false });
  const scanEdgeMat = new THREE.LineBasicMaterial({ color: new THREE.Color(0x26ffe6).multiplyScalar(2), transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, toneMapped: false });
  const scanGeo = new THREE.PlaneGeometry(0.26, 0.17).rotateY(Math.PI / 2);
  const scanEdges = new THREE.EdgesGeometry(scanGeo);
  const scanPlane = new THREE.Group();
  scanPlane.add(new THREE.Mesh(scanGeo, scanMat), new THREE.LineSegments(scanEdges, scanEdgeMat));
  scanPlane.children.forEach(c => (c.renderOrder = 6));
  scanPlane.position.y = 0;
  keptRoot.add(scanPlane);
  disposables.push(scanMat, scanEdgeMat, scanGeo, scanEdges);

  // ---- twine
  const twineXs = (xs.reference && xs.reference.twine_x) || [-0.0792, -0.0475, -0.0158, 0.0158, 0.0475, 0.0792];
  const twineLoops = [];          // {x, kept: LineSegments2, ghost: LineSegments2}
  const twineLineMat = new LineMaterial({ color: new THREE.Color(TWINE).multiplyScalar(1.7), linewidth: 3, transparent: true, toneMapped: false, depthWrite: true });
  const twineTubeKept = new THREE.MeshBasicMaterial({ color: new THREE.Color(TWINE).multiplyScalar(1.4), clippingPlanes: [keptPlane], toneMapped: false });
  const twineTubeGhost = new THREE.MeshBasicMaterial({ color: new THREE.Color(TWINE), transparent: true, opacity: 0.55, blending: THREE.AdditiveBlending, depthWrite: false, clippingPlanes: [ghostPlane], toneMapped: false });
  disposables.push(twineLineMat, twineTubeKept, twineTubeGhost);
  let tubeKept = null, tubeGhost = null;
  if (geo.twine) {
    disposables.push(geo.twine);
    tubeKept = new THREE.Mesh(geo.twine, twineTubeKept); tubeKept.renderOrder = 3;
    tubeGhost = new THREE.Mesh(geo.twine, twineTubeGhost); tubeGhost.renderOrder = 5;
    keptRoot.add(tubeKept); ghostRoot.add(tubeGhost);
    // centerline loops: angular bins of tube vertices around each loop's centroid
    const pos = geo.twine.attributes.position, BINS = 96;
    const groups = twineXs.map(() => ({ sx: 0, sy: 0, sz: 0, n: 0, pts: [] }));
    for (let i = 0; i < pos.count; i++) {
      const x = pos.getX(i);
      let k = 0;
      for (let j = 1; j < twineXs.length; j++) if (Math.abs(twineXs[j] - x) < Math.abs(twineXs[k] - x)) k = j;
      const G = groups[k]; G.sx += x; G.sy += pos.getY(i); G.sz += pos.getZ(i); G.n++; G.pts.push(i);
    }
    groups.forEach((G, k) => {
      if (!G.n) return;
      const cx = G.sx / G.n, cy = G.sy / G.n, cz = G.sz / G.n;
      // per-bin outermost radius (the tube's outer edge), filled and smoothed around the loop
      const mx = new Float32Array(BINS).fill(-1);
      for (const i of G.pts) {
        const dy = pos.getY(i) - cy, dz = pos.getZ(i) - cz;
        const b = Math.floor(((Math.atan2(dy, dz) / (2 * Math.PI)) + 1) % 1 * BINS) % BINS;
        mx[b] = Math.max(mx[b], Math.hypot(dy, dz));
      }
      for (let b = 0; b < BINS; b++) if (mx[b] < 0) {
        let l = 1; while (mx[(b - l + BINS) % BINS] < 0 && l < BINS) l++;
        mx[b] = mx[(b - l + BINS) % BINS];
      }
      const ring = [];
      for (let b = 0; b < BINS; b++) {
        let r = 0; for (let d = -3; d <= 3; d++) r += mx[(b + d + BINS) % BINS]; r = r / 7 - 0.0012;
        const a = (b + 0.5) / BINS * 2 * Math.PI;
        ring.push([cx, cy + r * Math.sin(a), cz + r * Math.cos(a)]);
      }
      const seg = [];
      for (let i = 0; i < ring.length; i++) seg.push(...ring[i], ...ring[(i + 1) % ring.length]);
      const lg = new LineSegmentsGeometry().setPositions(seg);
      disposables.push(lg);
      const kept = new LineSegments2(lg, twineLineMat), ghost = new LineSegments2(lg, twineLineMat);
      kept.renderOrder = ghost.renderOrder = 5;
      keptRoot.add(kept); ghostRoot.add(ghost);
      twineLoops.push({ x: cx, kept, ghost });
    });
  }
  let twineStyle = o.twine;

  // ---- floor grid, brackets
  const gridMat = new THREE.LineBasicMaterial({ color: 0x1aff59, transparent: true, opacity: 0.3, blending: THREE.AdditiveBlending, depthWrite: false, fog: true });
  const grid = new THREE.GridHelper(1.6, 56, 0x1aff59, 0x1aff59);
  grid.material.dispose(); grid.material = gridMat;
  stage.add(grid);
  const bracketMat = new THREE.LineBasicMaterial({ color: new THREE.Color(0xffffff).multiplyScalar(1.3), transparent: true, opacity: 0.9, depthWrite: false, toneMapped: false });
  const brackets = new THREE.LineSegments(new THREE.BufferGeometry(), bracketMat);
  stage.add(brackets);
  disposables.push(gridMat, grid.geometry, bracketMat);

  // ---- probes
  const needleMat = new THREE.MeshBasicMaterial({ color: new THREE.Color(0xffffff).multiplyScalar(0.8), toneMapped: false });
  const gripMat = new THREE.MeshBasicMaterial({ color: 0x8a9aa0 });
  disposables.push(needleMat, gripMat);
  const PROBE_SLOTS = [   // tip (y, z) in reference units, entry point above
    { tip: [xs.thermal_center.v, -xs.thermal_center.u], entry: [0.098, -xs.thermal_center.u + 0.035], anchor: 1 },
    { tip: [0.016, -0.022], entry: [0.092, -0.05], anchor: 0 },
  ];
  const probeObjs = PROBE_SLOTS.map(() => {
    const g = new THREE.Group();
    const xh = new THREE.Group();
    const xhMat = new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, depthTest: false, toneMapped: false });
    const ringG = new THREE.RingGeometry(0.0075, 0.0095, 32).rotateY(Math.PI / 2);
    const barG = new THREE.PlaneGeometry(0.0014, 0.032).rotateY(Math.PI / 2);
    const bar2G = barG.clone().rotateX(Math.PI / 2);
    xh.add(new THREE.Mesh(ringG, xhMat), new THREE.Mesh(barG, xhMat), new THREE.Mesh(bar2G, xhMat));
    xh.children.forEach(c => (c.renderOrder = 15));
    disposables.push(xhMat, ringG, barG, bar2G);
    const label = makeLabel();
    g.add(xh, label);
    probeRoot.add(g);
    return { g, xh, xhMat, label, needle: null, slot: null };
  });

  // ---- state
  const S = {
    sx: 1, sg: 1, phase: null, pull: null, probes: [], hadData: false,
    yaw: 0, dragYaw: 0, userUntil: 0, auto: !!o.autoRotate,
    scanT: 1, scanning: false, heat: 0, heatTgt: 0, done: 0, doneTgt: 0,
    reduced: !!(reducedMQ && reducedMQ.matches),
  };
  const BASE_YAW = -0.62;

  function layout() {
    keptRoot.scale.set(S.sx, S.sg, S.sg);
    ghostRoot.scale.set(S.sx, S.sg, S.sg);
    const gap = GAP * S.sx, L = 0.196 * S.sx;
    keptRoot.position.x = probeRoot.position.x = -gap / 2;
    ghostRoot.position.x = gap / 2;
    const pan = xs.reference ? xs.reference.pan_level_v : -0.0609;
    grid.position.y = pan * S.sg - 0.0005;
    // brackets around the pair
    const x1 = L / 2 + gap / 2 + 0.02, y0 = pan * S.sg, y1 = 0.075 * S.sg, z1 = 0.105 * S.sg;
    const a = 0.03 * Math.min(S.sx, S.sg) + 0.012, v = [];
    for (const sx of [-1, 1]) for (const sy of [0, 1]) for (const sz of [-1, 1]) {
      const p = [sx * x1, sy ? y1 : y0, sz * z1];
      v.push(...p, p[0] - sx * a, p[1], p[2]);
      v.push(...p, p[0], p[1] + (sy ? -a : a), p[2]);
      v.push(...p, p[0], p[1], p[2] - sz * a);
    }
    brackets.geometry.setAttribute('position', new THREE.Float32BufferAttribute(v, 3));
    brackets.geometry.computeBoundingSphere();
    // probes: needles from entry to tip, in scaled kept-local coordinates
    probeObjs.forEach((p, i) => {
      const s = PROBE_SLOTS[i];
      if (p.needle) { p.g.remove(p.needle); p.needle.traverse(n => n.geometry && n.geometry.dispose()); }
      const tip = new THREE.Vector3(0, s.tip[0] * S.sg, s.tip[1] * S.sg);
      const top = new THREE.Vector3(0, s.entry[0] * S.sg, s.entry[1] * S.sg);
      const dir = top.clone().sub(tip).normalize();
      const n = new THREE.Group();
      n.add(cylinderBetween(tip, top, 0.0013, needleMat));
      n.add(cylinderBetween(top, top.clone().addScaledVector(dir, 0.022), 0.0032, gripMat));
      p.g.add(n); p.needle = n;
      p.xh.position.copy(tip);
      p.label.position.copy(top).addScaledVector(dir, 0.026);
      p.label.center.set(s.anchor, 0);
      const h = 0.016 * (0.6 + 0.4 * S.sg);
      p.label.scale.set(h * 640 / 88, h, 1);
    });
    fit();
  }

  // ---- camera fit
  let W = 1, H = 1;
  function fit() {
    const gap = GAP * S.sx, L = 0.196 * S.sx;
    const hx = L / 2 + gap / 2 + 0.02, hz = 0.105 * S.sg, hy = 0.07 * S.sg;
    const R = Math.hypot(hx, hz, hy * 0.6);
    const vf = THREE.MathUtils.degToRad(camera.fov) / 2;
    const hf = Math.atan(Math.tan(vf) * camera.aspect);
    const d = R / Math.sin(Math.min(vf, hf)) * 0.86;
    const elev = THREE.MathUtils.degToRad(27);
    const ty = 0.0 * S.sg;
    camera.position.set(0, ty + d * Math.sin(elev), d * Math.cos(elev));
    camera.lookAt(0, ty - 0.012, 0);
    camera.near = d * 0.05; camera.far = d * 6;
    scene.fog.near = d * 0.9; scene.fog.far = d * 1.9;
    camera.updateProjectionMatrix();
  }

  // ---- quality / composer
  let tier = o.quality === 'low' ? 2 : 0, composer = null, bloom = null;
  function buildComposer() {
    if (composer) { composer.renderTarget1.dispose(); composer.renderTarget2.dispose(); bloom && bloom.dispose(); composer = bloom = null; }
    const pr = Math.min(window.devicePixelRatio || 1, 2) * (tier >= 3 ? 0.75 : tier >= 1 ? Math.min(1, 1.25 / (window.devicePixelRatio || 1)) : 1);
    renderer.setPixelRatio(pr);
    renderer.setSize(W, H, false);
    if (tier >= 2) return;
    const rt = new THREE.WebGLRenderTarget(W * pr, H * pr, { type: THREE.HalfFloatType, stencilBuffer: true, depthBuffer: true, samples: tier === 0 ? 4 : 0 });
    composer = new EffectComposer(renderer, rt);
    composer.setPixelRatio(pr);
    composer.setSize(W, H);
    composer.addPass(new RenderPass(scene, camera));
    bloom = new UnrealBloomPass(new THREE.Vector2(W, H), 0.45, 0.35, 0.85);
    composer.addPass(bloom);
    composer.addPass(new OutputPass());
  }
  function resize() {
    const w = Math.max(1, container.clientWidth | 0), h = Math.max(1, container.clientHeight | 0);
    W = w; H = h;
    camera.aspect = W / H;
    renderer.setSize(W, H, false);
    if (composer) { composer.setSize(W, H); } else if (tier < 2) buildComposer();
    fit();
  }
  W = Math.max(1, container.clientWidth | 0); H = Math.max(1, container.clientHeight | 0);
  camera.aspect = W / H;
  buildComposer();
  const ro = new ResizeObserver(() => resize());
  ro.observe(container);

  // ---- interaction
  let drag = null;
  const onDown = e => { drag = { x: e.clientX, yaw: S.dragYaw }; canvas.style.cursor = 'grabbing'; S.userUntil = Infinity; canvas.setPointerCapture?.(e.pointerId); };
  const onMove = e => { if (drag) S.dragYaw = drag.yaw + (e.clientX - drag.x) / Math.max(200, W) * 3; };
  const onUp = () => { if (!drag) return; drag = null; canvas.style.cursor = 'grab'; S.userUntil = clock.elapsedTime + 8; };
  canvas.addEventListener('pointerdown', onDown);
  canvas.addEventListener('pointermove', onMove);
  canvas.addEventListener('pointerup', onUp);
  canvas.addEventListener('pointercancel', onUp);
  const onReduced = () => { S.reduced = reducedMQ.matches; };
  reducedMQ && reducedMQ.addEventListener?.('change', onReduced);

  // ---- update API
  const tmpC = new THREE.Color();
  function surfaceF() { return profCur[0]; }
  function applyProbes() {
    const meat = (S.probes || []).filter(p => p && (p.role === 'meat' || p.role == null));
    probeObjs.forEach((p, i) => {
      const d = meat[i];
      p.g.visible = !!d;
      if (!d) return;
      const name = (d.label || `probe ${i + 1}`).toUpperCase();
      const t = d.temp_f;
      const has = t != null && isFinite(t);
      const stale = !!d.stale || !has;
      const txt = stale ? `${name} ${has ? Math.round(t) + '°F ' : ''}STALE` : `${name} ${i === 0 ? 'CORE ' : ''}${Math.round(t)}°F`;
      const sw = stale ? '#555555' : rampHex(t);
      p.label.userData.set(txt, sw, stale);
      p.xhMat.color.set(stale ? 0x666666 : 0xffffff).multiplyScalar(stale ? 1 : 0.8);   // temp color lives in the label swatch
      p.stale = stale;
    });
  }

  function update(st = {}) {
    let changed = false;
    if (st.roast) {
      const L = +st.roast.length_in, G = +st.roast.girth_in;
      const sx = L > 0 ? THREE.MathUtils.clamp(L * IN / REF_LEN_M, 0.5, 2.5) : S.sx;
      const sg = G > 0 ? THREE.MathUtils.clamp(G * IN / REF_GIRTH_M, 0.7, 1.4) : S.sg;
      if (Math.abs(sx - S.sx) > 1e-3 || Math.abs(sg - S.sg) > 1e-3) { S.sx = sx; S.sg = sg; layout(); }
    }
    if (Array.isArray(st.profile) && resampleProfile(st.profile, profTgt)) {
      changed = true;
      if (!S.hadData || S.reduced) { profCur.set(profTgt); uploadProfile(); }
    }
    if (st.pullTempF !== undefined) { S.pull = st.pullTempF; capU.uPull.value = st.pullTempF > 0 ? st.pullTempF : -1; }
    if (st.probes) { S.probes = st.probes; applyProbes(); }
    if (st.phase !== undefined && st.phase !== S.phase) {
      const first = S.phase === null;
      S.phase = st.phase;
      S.heatTgt = st.phase === 'sear' ? 1 : st.phase === 'sear_preheat' ? 0.35 : 0;
      S.doneTgt = st.phase === 'done' ? 1 : 0;
      capU.uDim.value = st.phase === 'setup' ? 0.6 : 1;
      if (!first && o.autoScan) scan();
    }
    if (changed && !S.hadData) { S.hadData = true; if (o.autoScan) scan(); }
  }

  function scan() {
    if (S.reduced) { S.scanT = 1; return; }
    S.scanT = 0; S.scanning = true;
  }

  function setTwine(style) {
    twineStyle = ['line', 'tube', 'none'].includes(style) ? style : 'line';
  }

  // ---- frame loop
  const clock = { t0: performance.now(), last: performance.now(), elapsedTime: 0,
    getDelta() { const n = performance.now(), d = (n - this.last) / 1000; this.last = n; this.elapsedTime = (n - this.t0) / 1000; return d; } };
  let raf = 0, visible = true, frames = 0, fpsT0 = 0, fps = 60, lastTierChange = 0;
  const io = new IntersectionObserver(es => { visible = es[0].isIntersecting; });
  io.observe(container);
  const SCAN_DUR = 2.6;
  let flickerAt = 3, flickerUntil = 0;

  function frame() {
    raf = requestAnimationFrame(frame);
    if (!visible || document.hidden) { clock.getDelta(); return; }
    const dt = Math.min(clock.getDelta(), 0.1), t = clock.elapsedTime;

    // profile tween
    let md = 0;
    const k = S.reduced ? 1 : 1 - Math.exp(-dt / 0.5);
    for (let i = 0; i < PROFILE_N; i++) { const d = profTgt[i] - profCur[i]; profCur[i] += d * k; md = Math.max(md, Math.abs(d)); }
    if (md > 0.02) uploadProfile();

    // phase blends
    const pk = S.reduced ? 1 : 1 - Math.exp(-dt / 0.8);
    S.heat += (S.heatTgt - S.heat) * pk;
    S.done += (S.doneTgt - S.done) * pk;

    // turntable sway (keeps the cut face toward the viewer); pauses on interaction, stops when done
    if (!S.reduced && S.auto && t > S.userUntil) {
      S.dragYaw *= Math.exp(-dt / 1.5);
      S.yaw += dt * (2 * Math.PI / 48) * (1 - S.done) * (S.phase === 'rest' ? 0.6 : 1);
    }
    const sway = S.reduced ? 0 : 0.5 * Math.sin(S.yaw) * (1 - 0.7 * S.done);
    stage.rotation.y = BASE_YAW + sway + S.dragYaw;

    // scan sweep: plane runs from the far end to the cut (stage 1), then the ghost slides back
    let ghostK = 1, probeK = 1;
    if (S.scanning) {
      S.scanT = Math.min(1, S.scanT + dt / SCAN_DUR);
      if (S.scanT >= 1) S.scanning = false;
    }
    const st = S.scanT;
    const s1 = Math.min(1, st / 0.62), s2 = Math.max(0, (st - 0.62) / 0.38);
    cutX = st < 1 ? THREE.MathUtils.lerp(0.1, 0, easeInOut(s1)) : 0;
    ghostK = st < 1 ? easeOut(s2) : 1;
    probeK = st < 1 ? Math.max(0, (st - 0.75) / 0.25) : 1;
    const gap = GAP * S.sx;
    ghostRoot.position.x = -gap / 2 + gap * ghostK;
    scanPlane.position.x = cutX;
    const scanA = st < 1 ? Math.sin(Math.PI * Math.min(1, st / 0.75)) : 0;
    scanMat.opacity = 0.16 * scanA; scanEdgeMat.opacity = scanA;
    scanPlane.visible = scanA > 0.001;
    cap.position.x = cutX;
    capU.uGlow.value = scanA * 0.2;
    probeObjs.forEach(p => { p.g.position.x = cutX * S.sx + 0.0012; p.label.material.opacity = probeK; p.xhMat.opacity = probeK; });
    probeRoot.visible = probeK > 0.01;

    // twine visibility
    for (const L of twineLoops) {
      L.kept.visible = twineStyle === 'line' && L.x < cutX;
      L.ghost.visible = twineStyle === 'line' && L.x > cutX;
    }
    if (tubeKept) tubeKept.visible = tubeGhost.visible = twineStyle === 'tube';

    // colors: exterior = surface temp; sear heats the rim, done settles to green
    const sf = surfaceF();
    rampColor(bandF(sf), tmpC);
    fillMat.meat.color.copy(tmpC).multiplyScalar(0.55);
    fillMat.meat.emissive.copy(tmpC).multiplyScalar(0.22 + 0.25 * S.heat);
    const fatC = tmpC.clone().lerp(new THREE.Color(0.5, 0.45, 0.35), 0.4);
    fillMat.fat.color.copy(fatC).multiplyScalar(0.6);
    fillMat.fat.emissive.copy(fatC).multiplyScalar(0.2 + 0.3 * S.heat);
    wireMat.color.copy(WIRE).lerp(WIRE_HOT, 0.75 * S.heat).lerp(WIRE_DONE, 0.6 * S.done).multiplyScalar(1.0 + 0.5 * S.heat);
    ghostMat.color.copy(WIRE).lerp(WIRE_DONE, 0.5 * S.done);

    // idle: grid shimmer, label flicker (both off with reduced motion)
    if (!S.reduced) {
      gridMat.opacity = 0.3 + 0.04 * Math.sin(t * 1.3) + 0.02 * Math.sin(t * 7.1);
      if (t > flickerAt) { flickerUntil = t + 0.09; flickerAt = t + 4 + Math.random() * 6; }
      const fl = t < flickerUntil && S.done < 0.5 ? 0.55 : 1;
      probeObjs.forEach(p => (p.label.material.opacity = probeK * fl * (p.stale ? 0.7 : 1)));
    }

    // clipping planes in world space
    scene.updateMatrixWorld();
    keptPlane.set(new THREE.Vector3(-1, 0, 0), cutX).applyMatrix4(keptRoot.matrixWorld);
    ghostPlane.set(new THREE.Vector3(1, 0, 0), -cutX).applyMatrix4(ghostRoot.matrixWorld);

    if (composer) composer.render(dt); else renderer.render(scene, camera);

    // adaptive quality
    frames++;
    if (t - fpsT0 >= 2) {
      fps = frames / (t - fpsT0); frames = 0; fpsT0 = t;
      if (o.quality === 'auto' && t > 4 && fps < 40 && tier < 3 && t - lastTierChange > 4) {
        tier++; lastTierChange = t; buildComposer();
      }
    }
  }
  layout();
  update({ profile: [[0, 38], [1, 38]] }); S.hadData = false;
  frame();

  return {
    update,
    scan,
    setTwine,
    resize,
    setAutoRotate(on) { S.auto = !!on; },
    get _internals() { return { scene, camera, renderer, cap, keptRoot, ghostRoot, probeRoot }; },
    get stats() { return { fps: Math.round(fps), tier, bloom: !!composer }; },
    colorScale: {
      minF: MIN_F, maxF: MAX_F, bandF: BAND_F, stops: STOPS.map(s => ({ ...s })),
      colorAt: rampHex,
    },
    twineColor: '#' + new THREE.Color(TWINE).getHexString(),
    dispose() {
      cancelAnimationFrame(raf);
      ro.disconnect(); io.disconnect();
      reducedMQ && reducedMQ.removeEventListener?.('change', onReduced);
      canvas.removeEventListener('pointerdown', onDown);
      canvas.removeEventListener('pointermove', onMove);
      canvas.removeEventListener('pointerup', onUp);
      canvas.removeEventListener('pointercancel', onUp);
      if (composer) { composer.renderTarget1.dispose(); composer.renderTarget2.dispose(); bloom.dispose(); }
      probeObjs.forEach(p => { p.label.material.map.dispose(); p.label.material.dispose(); p.needle && p.needle.traverse(n => n.geometry && n.geometry.dispose()); });
      brackets.geometry.dispose();
      disposables.forEach(d => d.dispose && d.dispose());
      renderer.dispose();
      canvas.remove();
    },
  };
}
