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
import { createTransitions, clipFor, CLIP_NAMES, CLIP_S } from './transitions.js';

// ---------------------------------------------------------------- constants
const IN = 0.0254;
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

// the false-color scale for a list of stops
function makeScale(stops) {
  const minF = stops[0].f, maxF = stops[stops.length - 1].f;
  const color = (f, out = new THREE.Color()) => {   // linear-space Color
    f = Math.min(maxF, Math.max(minF, f));
    let i = 0;
    while (i < stops.length - 2 && f > stops[i + 1].f) i++;
    const a = stops[i], b = stops[i + 1], t = (f - a.f) / (b.f - a.f);
    return out.copy(new THREE.Color(a.color)).lerp(new THREE.Color(b.color), t);
  };
  return { stops, minF, maxF, color, hex: f => '#' + color(f).getHexString(THREE.SRGBColorSpace) };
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

function rampTexture(scale) {
  const N = 256, data = new Uint8Array(N * 4), c = new THREE.Color();
  for (let i = 0; i < N; i++) {
    scale.color(scale.minF + (i + 0.5) / N * (scale.maxF - scale.minF), c);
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

function makeLabel(right = false) {   // right: the box hugs the canvas's right edge (anchor at right)
  const canvas = document.createElement('canvas');
  canvas.width = 640; canvas.height = 88;
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.minFilter = THREE.LinearFilter;
  // sizeAttenuation off: the label keeps a fixed on-screen size (set per resize in fitLabels)
  const mat = new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: false, depthWrite: false, toneMapped: false, sizeAttenuation: false });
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
    const w = Math.min(canvas.width, g.measureText(text).width + 74), x0 = right ? canvas.width - w : 0;
    sprite.userData.boxFrac = w / canvas.width;
    g.fillRect(x0, 8, w, 72);
    g.strokeStyle = dim ? '#3d6b66' : '#26ffe6'; g.lineWidth = 2; g.strokeRect(x0 + 1, 9, w - 2, 70);
    g.fillStyle = swatch; g.fillRect(x0 + 14, 30, 28, 28);
    g.shadowColor = dim ? 'transparent' : '#26ffe6'; g.shadowBlur = 10;
    g.fillStyle = dim ? '#6f8f8b' : '#c8fff8';
    g.fillText(text, x0 + 56, 46);
    tex.needsUpdate = true;
  };
  return sprite;
}

// ---------------------------------------------------------------- viewer
export async function createRoastViewer(container, opts = {}) {
  const o = Object.assign({
    glbUrl: '/assets/roast_retro.glb', crossSectionUrl: '/assets/roast_retro_cross_section.json',
    twine: 'none', autoRotate: true, quality: 'auto', autoScan: true,
    autoInspect: 0,          // minutes between automatic inspect moves (0 = off); also once per phase change
    padding: null,           // {top,right,bottom,left} px kept clear of the roast for page overlays
    stops: STOPS,            // false-color scale [{ f, color }], coolest first
    transitions: true,       // play a clip when the cook moves on to the next phase
    onTransition: null,      // called with true when a clip starts and false when it ends
  }, opts);
  const scale = makeScale(o.stops);

  const [gltf, xs] = await Promise.all([
    new GLTFLoader().loadAsync(o.glbUrl),
    fetch(o.crossSectionUrl).then(r => { if (!r.ok) throw new Error('cross-section ' + r.status); return r.json(); }),
  ]);

  // Reference size, and where to put things. `view` is optional; the defaults fit the rib roast.
  const REF_LEN_M = xs.reference.length_m, REF_GIRTH_M = xs.reference.girth_m;
  const VIEW = Object.assign({ body_length_m: 0.196, probe1_anchor: 1, probe2_tip: [0.016, -0.022], probe2_entry: [0.092, -0.05], probe2_anchor: 0 }, xs.view);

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
  if (!geo.meat) throw new Error('roast glb: Roast_Meat not found');   // Roast_FatCap and Roast_Twine are optional

  // ---- clipping planes (world space, recomputed each frame from local)
  // The mesh has an edge ring exactly at x = 0 plus a few edges that straddle it. Clipping the
  // wire overlays exactly at the cut made that ring flicker in and out and left the straddling
  // edges as loose stubs past the section line, so the wire planes keep a hair more than the fill.
  const keptPlane = new THREE.Plane(), ghostPlane = new THREE.Plane(), wirePlane = new THREE.Plane();
  const WIRE_EPS = 0.0008;
  let cutX = 0;                              // local x of the cut (reference units)

  // fill
  const fillMat = {
    meat: new THREE.MeshLambertMaterial({ flatShading: true, clippingPlanes: [keptPlane], polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 }),
    fat: new THREE.MeshLambertMaterial({ flatShading: true, clippingPlanes: [keptPlane], polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 }),
  };
  const wireMat = new THREE.LineBasicMaterial({ color: WIRE.clone(), transparent: true, opacity: 0.5, blending: THREE.AdditiveBlending, depthWrite: false, clippingPlanes: [wirePlane], toneMapped: false });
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
    if (!g) continue;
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
  const rampTex = rampTexture(scale);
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
    uMaxDepth: { value: maxDepth }, uRange: { value: new THREE.Vector2(scale.minF, scale.maxF) },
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
  const PROBE_SLOTS = [   // tip and entry point as (y, z[, x from the cut]) in reference units
    { tip: [xs.thermal_center.v, -xs.thermal_center.u], entry: VIEW.probe1_entry || [0.098, -xs.thermal_center.u + 0.035], anchor: VIEW.probe1_anchor },
    { tip: VIEW.probe2_tip, entry: VIEW.probe2_entry, anchor: VIEW.probe2_anchor },
  ];
  const probeObjs = PROBE_SLOTS.map(slot => {
    const g = new THREE.Group();
    const xh = new THREE.Group();
    const xhMat = new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, depthTest: false, toneMapped: false });
    const ringG = new THREE.RingGeometry(0.0075, 0.0095, 32).rotateY(Math.PI / 2);
    const barG = new THREE.PlaneGeometry(0.0014, 0.032).rotateY(Math.PI / 2);
    const bar2G = barG.clone().rotateX(Math.PI / 2);
    xh.add(new THREE.Mesh(ringG, xhMat), new THREE.Mesh(barG, xhMat), new THREE.Mesh(bar2G, xhMat));
    xh.children.forEach(c => (c.renderOrder = 15));
    disposables.push(xhMat, ringG, barG, bar2G);
    const label = makeLabel(slot.anchor === 1);
    g.add(xh, label);
    probeRoot.add(g);
    return { g, xh, xhMat, label, needle: null, slot: null };
  });

  // ---- state
  const S = {
    sx: 1, sg: 1, phase: null, pull: null, probes: [], hadData: false,
    cookId: undefined, ovenCook: true, phaseNames: {},
    yaw: 0, dragYaw: 0, userUntil: 0, auto: !!o.autoRotate,
    scanT: 1, scanning: false, heat: 0, heatTgt: 0, done: 0, doneTgt: 0,
    reduced: !!(reducedMQ && reducedMQ.matches) || document.documentElement.getAttribute('data-motion') === 'reduce',
  };
  // 3/4 view; the sway is kept to ±0.3 rad so the cut face never turns edge-on (>= ~30° to the view)
  const BASE_YAW = -0.85, SWAY = 0.3;

  function layout() {
    keptRoot.scale.set(S.sx, S.sg, S.sg);
    ghostRoot.scale.set(S.sx, S.sg, S.sg);
    const gap = GAP * S.sx, L = VIEW.body_length_m * S.sx;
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
      const tip = new THREE.Vector3((s.tip[2] || 0) * S.sx, s.tip[0] * S.sg, s.tip[1] * S.sg);
      const top = new THREE.Vector3((s.entry[2] || 0) * S.sx, s.entry[0] * S.sg, s.entry[1] * S.sg);
      const dir = top.clone().sub(tip).normalize();
      const n = new THREE.Group();
      n.add(cylinderBetween(tip, top, 0.0013, needleMat));
      n.add(cylinderBetween(top, top.clone().addScaledVector(dir, 0.022), 0.0032, gripMat));
      p.g.add(n); p.needle = n;
      p.xh.position.copy(tip);
      // label beside the grip's top end (probe 1 to the left, probe 2 to the right), not above it,
      // so the label row costs less height when the view zooms to fit
      p.label.position.copy(top).addScaledVector(dir, 0.02);
      p.label.center.set(s.anchor, 0.5);
    });
    fit();
  }

  // ---- camera fit
  // Zoom-to-fit: the solid half (the cut face is the hero) and the probe label anchors must fit the
  // container at every turntable angle; the ghost and the brackets may crop at the edges.
  // Solved per axis in camera space (exact for perspective): bisect the distance, center the window.
  let W = 1, H = 1;
  const clip = { view: null, on: null, t: 0, fresh: false, hold: 0, shade: document.createElement('div') };
  clip.shade.style.cssText = 'position:absolute;inset:0;background:#000;opacity:0;pointer-events:none';
  container.appendChild(clip.shade);
  const ELEV = THREE.MathUtils.degToRad(27);
  const camBack = new THREE.Vector3(0, Math.sin(ELEV), Math.cos(ELEV));
  const camRight = new THREE.Vector3(1, 0, 0), camUp = new THREE.Vector3(0, Math.cos(ELEV), -Math.sin(ELEV));
  const base = { target: new THREE.Vector3(), dir: camBack.clone(), dist: 1 };
  const outline = P.outer.filter((_, i) => i % 3 === 0);
  let labelPx = 30;
  function fitLabels() {
    // fixed on-screen size: about 8.5% of the view height, 32-54 px tall boxes
    labelPx = THREE.MathUtils.clamp(H * 0.085, 32, 54);
    const tv = Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2), h = labelPx * 2 * tv / H;
    probeObjs.forEach(p => p.label.scale.set(h * 640 / 88, h, 1));
  }
  function fit() {
    // wide containers have room to spare: take in the ghost's near half too if that costs <= 6% zoom
    fitLabels();
    const D0 = fitTo(false), D1 = fitTo(true);
    if (D1 > D0 * 1.06) fitTo(false);
    camera.updateProjectionMatrix();
  }
  function fitTo(ghost) {
    const gap = GAP * S.sx, L = VIEW.body_length_m * S.sx, pad = o.padding || {};
    const pts = [];
    for (const x of [-gap / 2 - L / 2, -gap / 2 - L / 4, -gap / 2, ...(ghost ? [gap / 2, gap / 2 + L / 4] : [])])
      for (const [u, v] of outline) pts.push([x, v * S.sg, -u * S.sg]);
    PROBE_SLOTS.forEach(s => pts.push([-gap / 2 + (s.entry[2] || 0) * S.sx, (s.entry[0] + 0.02) * S.sg, s.entry[1] * S.sg]));
    const tH = Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2) * camera.aspect, tV = Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2);
    // NDC window left for the roast after page overlays (o.padding, px) and the label row on top
    const xl = -1 + 2 * ((pad.left || 0) + 6) / W, xh = 1 - 2 * ((pad.right || 0) + 6) / W;
    const yl = -1 + 2 * ((pad.bottom || 0) + 6) / H, yh = 1 - 2 * ((pad.top || 0) + labelPx / 2 + 6) / H;
    const P3 = [];
    for (const yaw of [BASE_YAW - SWAY, BASE_YAW - SWAY / 2, BASE_YAW, BASE_YAW + SWAY / 2, BASE_YAW + SWAY]) {
      const c = Math.cos(yaw), s = Math.sin(yaw);
      for (const [x, y, z] of pts) {
        const wx = x * c + z * s, wz = -x * s + z * c;
        P3.push([wx, y * camUp.y + wz * camUp.z, y * camBack.y + wz * camBack.z]);
      }
    }
    const solve = D => {   // feasible center (cr, cu) at distance D, or null
      let rLo = -Infinity, rHi = Infinity, uLo = -Infinity, uHi = Infinity;
      for (const [r, u, b] of P3) {
        const dep = D - b;
        if (dep <= 0.01) return null;
        rLo = Math.max(rLo, r - xh * tH * dep); rHi = Math.min(rHi, r - xl * tH * dep);
        uLo = Math.max(uLo, u - yh * tV * dep); uHi = Math.min(uHi, u - yl * tV * dep);
      }
      return rLo <= rHi && uLo <= uHi ? [(rLo + rHi) / 2, (uLo + uHi) / 2] : null;
    };
    let lo = 0.05, hi = 8;
    for (let i = 0; i < 40; i++) { const m = (lo + hi) / 2; if (solve(m)) hi = m; else lo = m; }
    const [cr, cu] = solve(hi) || [0, 0];
    base.dist = hi; base.dir.copy(camBack);
    base.target.copy(camRight).multiplyScalar(cr).addScaledVector(camUp, cu);
    camera.near = hi * 0.03; camera.far = hi * 8;
    return hi;
  }

  // labels have a fixed pixel size, so the fit can't know their width: slide a label along its
  // own row (sprite.center.x) whenever its box would run off the left or right edge
  const lblV = new THREE.Vector3();
  function keepLabelsOnScreen() {
    camera.updateMatrixWorld();
    probeObjs.forEach((p, i) => {
      if (!p.g.visible) return;
      const a = PROBE_SLOTS[i].anchor, full = p.label.scale.x / p.label.scale.y * labelPx, box = (p.label.userData.boxFrac || 0.8) * full;
      p.label.getWorldPosition(lblV).project(camera);
      const x = (lblV.x + 1) / 2 * W, m = 4;
      let c = a;
      if (a === 0 && x + box > W - m) c = Math.min((x + box - (W - m)) / full, box / full);
      if (a === 1 && x - box < m) c = 1 - Math.min((m - (x - box)) / full, box / full);
      p.label.center.x = c;
    });
  }

  // ---- inspect: orbit + dolly to the cut face, hold, return (v.inspect())
  const INS = { IN: 4.2, HOLD: 5, OUT: 3.8 };
  const insp = { on: false, ph: 'in', t: 0, e: 0, e0: 0, resolve: [], next: Infinity };
  const insTarget = new THREE.Vector3(), insDir = new THREE.Vector3(), tmpV = new THREE.Vector3(), tmpQ = new THREE.Quaternion();
  function inspect() {
    if (clip.on) { endClip(); return Promise.resolve(false); }   // a tap during a clip skips it
    if (S.reduced) return Promise.resolve(false);
    return new Promise(res => {
      insp.resolve.push(res);
      if (!insp.on) { insp.on = true; insp.ph = 'in'; insp.t = 0; insp.e = 0; }
    });
  }
  function endInspect() {
    insp.on = false; insp.e = 0;
    insp.resolve.splice(0).forEach(r => r(true));
    if (o.autoInspect > 0) insp.next = clock.elapsedTime + o.autoInspect * 60;
  }
  function cancelInspect() { if (insp.on && insp.ph !== 'out') { insp.ph = 'out'; insp.t = 0; insp.e0 = insp.e; } }
  function stepInspect(dt) {
    if (!insp.on) return;
    insp.t += dt;
    if (insp.ph === 'in') { insp.e = easeInOut(Math.min(1, insp.t / INS.IN)); if (insp.t >= INS.IN) { insp.ph = 'hold'; insp.t = 0; } }
    else if (insp.ph === 'hold') { insp.e = 1; if (insp.t >= INS.HOLD) { insp.ph = 'out'; insp.t = 0; insp.e0 = 1; } }
    else { insp.e = insp.e0 * (1 - easeInOut(Math.min(1, insp.t / INS.OUT))); if (insp.t >= INS.OUT) endInspect(); }
  }
  function placeCamera() {
    const e = insp.e;
    if (e <= 0) {
      camera.position.copy(base.target).addScaledVector(base.dir, base.dist);
      camera.lookAt(base.target);
    } else {
      // cut-face pose in world space: center of the face, viewed ~22° off its normal and from a
      // little above, at the distance where the face fills ~85% of the view
      const face = keptRoot.localToWorld(tmpV.set(cutX, 0.004, 0));
      insTarget.copy(face);
      const n = new THREE.Vector3(1, 0, 0).applyQuaternion(stage.getWorldQuaternion(tmpQ)).setY(0).normalize();
      const swing = -0.38 + (insp.ph === 'hold' ? 0.12 * insp.t / INS.HOLD : insp.ph === 'out' ? 0.12 : 0);
      insDir.copy(n).applyAxisAngle(new THREE.Vector3(0, 1, 0), swing);
      insDir.y = 0.32; insDir.normalize();
      const tV = Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2), tH = tV * camera.aspect;
      const fw = 0.215 * S.sg, fh = 0.14 * S.sg;
      const dI = Math.max(fw / 2 / tH, fh / 2 / tV) / 0.85 + 0.02;
      // orbit: slerp the view direction, dolly: geometric blend of the distance
      const q = new THREE.Quaternion().setFromUnitVectors(base.dir, insDir);
      const dir = base.dir.clone().applyQuaternion(new THREE.Quaternion().slerp(q, e));
      const tgt = base.target.clone().lerp(insTarget, e);
      const dist = base.dist * Math.pow(dI / base.dist, e);
      camera.position.copy(tgt).addScaledVector(dir, dist);
      camera.lookAt(tgt);
    }
    scene.fog.near = base.dist * 0.9; scene.fog.far = base.dist * 2.1;
  }

  // ---- quality / composer
  let tier = o.quality === 'low' ? 2 : 0, composer = null, bloom = null, renderPass = null;
  function freeComposer() {
    if (composer) { composer.passes.forEach(p => p.dispose()); composer.dispose(); composer = bloom = null; }
  }
  function buildComposer() {
    freeComposer();
    const pr = Math.min(window.devicePixelRatio || 1, 2) * (tier >= 3 ? 0.75 : tier >= 1 ? Math.min(1, 1.25 / (window.devicePixelRatio || 1)) : 1);
    renderer.setPixelRatio(pr);
    renderer.setSize(W, H, false);
    if (tier >= 2) return;
    const rt = new THREE.WebGLRenderTarget(W * pr, H * pr, { type: THREE.HalfFloatType, stencilBuffer: true, depthBuffer: true, samples: tier === 0 ? 4 : 0 });
    composer = new EffectComposer(renderer, rt);
    composer.setPixelRatio(pr);
    composer.setSize(W, H);
    composer.addPass(renderPass = new RenderPass(scene, camera));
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
    if (clip.view) clip.view.resize(W, H);
  }
  W = Math.max(1, container.clientWidth | 0); H = Math.max(1, container.clientHeight | 0);
  camera.aspect = W / H;
  buildComposer();
  const ro = new ResizeObserver(() => resize());
  ro.observe(container);

  // ---- interaction
  let drag = null;
  // a tap (< 6 px of travel) is not an interaction, so a page can bind click -> inspect();
  // a real drag pauses the turntable and backs out of an inspect move
  const onDown = e => { drag = { x: e.clientX, yaw: S.dragYaw, moved: false, until: S.userUntil }; canvas.style.cursor = 'grabbing'; canvas.setPointerCapture?.(e.pointerId); };
  const onMove = e => {
    if (!drag) return;
    if (!drag.moved && Math.abs(e.clientX - drag.x) > 6) { drag.moved = true; S.userUntil = Infinity; cancelInspect(); }
    if (drag.moved) S.dragYaw = drag.yaw + (e.clientX - drag.x) / Math.max(200, W) * 3;
  };
  const onUp = () => { if (!drag) return; S.userUntil = drag.moved ? clock.elapsedTime + 8 : drag.until; drag = null; canvas.style.cursor = 'grab'; };
  canvas.addEventListener('pointerdown', onDown);
  canvas.addEventListener('pointermove', onMove);
  canvas.addEventListener('pointerup', onUp);
  canvas.addEventListener('pointercancel', onUp);
  const onReduced = () => { S.reduced = (reducedMQ && reducedMQ.matches) || document.documentElement.getAttribute('data-motion') === 'reduce'; if (S.reduced) endClip(); };
  window.addEventListener('rc-theme', onReduced);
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
      // temperature only; the swatch identifies the probe (d.color, e.g. the page's chart color,
      // else the temperature on the color scale). A stale probe is dimmed and marked.
      const t = d.temp_f;
      const has = t != null && isFinite(t);
      const stale = !!d.stale || !has;
      const txt = has ? `${Math.round(t)}°F${stale ? ' STALE' : ''}` : '--°F';
      const sw = d.color || (has ? scale.hex(t) : '#555555');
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
    if (st.phaseNames) S.phaseNames = st.phaseNames;
    if (st.ovenCook !== undefined) S.ovenCook = !!st.ovenCook;
    // another cook on the same view: its phase is where it already was, not a step it just took
    const newCook = st.cookId !== undefined && st.cookId !== S.cookId;
    if (newCook) { S.cookId = st.cookId; endClip(false); }
    if (st.phase !== undefined && st.phase !== S.phase) {
      const first = S.phase === null || newCook, name = first ? null : clipFor(S.phase, st.phase);
      S.phase = st.phase;
      S.heatTgt = st.phase === 'sear' ? 1 : st.phase === 'sear_preheat' ? 0.35 : 0;
      S.doneTgt = st.phase === 'done' ? 1 : 0;
      capU.uDim.value = st.phase === 'setup' ? 0.6 : 1;
      if (!name || !playClip(name)) { endClip(false); if (!first && o.autoScan) scan(); }
      if (!first && o.autoInspect > 0) insp.next = Math.min(insp.next, clock.elapsedTime + 3.5);
    }
    if (changed && !S.hadData) { S.hadData = true; if (o.autoScan) scan(); }
  }

  function scan() {
    if (S.reduced) { S.scanT = 1; return; }
    S.scanT = 0; S.scanning = true;
  }

  // ---- phase-change clips (transitions.js): their own scene, drawn instead of the cutaway for CLIP_S seconds.
  // Never under reduced motion, off screen, or for a cook that is not in an oven (the clips show one).
  function playClip(name, hold) {
    if (!o.transitions || S.reduced || !S.ovenCook || !visible || document.hidden || !CLIP_NAMES.includes(name)) return false;
    try {
      if (!clip.view) clip.view = createTransitions({ geo, panV: xs.reference.pan_level_v ?? -0.0609, scale, bandF: BAND_F });
      clip.view.setSize(S.sx, S.sg);
      clip.view.resize(W, H);
      clip.view.start(name, S.phaseNames);
    } catch (e) { console.error('phase clip failed', e); clip.on = null; return false; }   // the cutaway goes on
    const was = clip.on;
    if (insp.on) endInspect();
    clip.on = name; clip.t = 0; clip.fresh = true; clip.hold = hold;
    if (!was && o.onTransition) o.onTransition(true);
    return true;
  }
  function endClip(sweep = true) {
    if (!clip.on) return;
    clip.on = null; clip.shade.style.opacity = 0;
    if (o.onTransition) o.onTransition(false);
    if (sweep && o.autoScan) scan();                   // back to the cutaway with the usual sweep
    if (o.autoInspect > 0) insp.next = Math.max(insp.next, clock.elapsedTime + 3.5);
  }
  function stepClip(dt) {
    if (clip.fresh) clip.fresh = false; else clip.t += dt;   // building the scene must not eat the start of the clip
    if (clip.hold) clip.t = (clip.hold - 1) / 30;
    else if (clip.t >= CLIP_S) { endClip(); return false; }
    clip.view.seek(1 + clip.t * 30);
    // a short dip through black at both ends, since the cutaway and the oven are different places
    clip.shade.style.opacity = clip.hold ? 0 : Math.max(0, 1 - clip.t / 0.25, 1 - (CLIP_S - clip.t) / 0.25).toFixed(2);
    return true;
  }
  const onHidden = () => { if (document.hidden) endClip(); };
  document.addEventListener('visibilitychange', onHidden);

  function setTwine(style) {
    twineStyle = ['line', 'tube', 'none'].includes(style) ? style : 'line';
  }

  // ---- frame loop
  const clock = { t0: performance.now(), last: performance.now(), elapsedTime: 0,
    getDelta() { const n = performance.now(), d = (n - this.last) / 1000; this.last = n; this.elapsedTime = (n - this.t0) / 1000; return d; } };
  let raf = 0, visible = true, frames = 0, fpsT0 = 0, fps = 60, lastTierChange = 0;
  const io = new IntersectionObserver(es => { visible = es[0].isIntersecting; if (!visible) endClip(); });
  io.observe(container);
  const SCAN_DUR = 2.6;
  let flickerAt = 3, flickerUntil = 0;

  function frame() {
    raf = requestAnimationFrame(frame);
    if (!visible || document.hidden) { clock.getDelta(); return; }
    const real = clock.getDelta(), dt = Math.min(real, 0.1), t = clock.elapsedTime;
    if (clip.on && stepClip(Math.min(real, 0.5))) {    // real time, so that a slow machine drops frames and not seconds
      draw(clip.view.scene, clip.view.camera, dt);
      measure(t);
      return;
    }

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
    // inspect move: automatic cadence (after any scan, not while the user is dragging)
    if (o.autoInspect > 0 && !insp.on && !S.scanning && t >= insp.next && t > S.userUntil) inspect();
    stepInspect(dt);
    if (!S.reduced && S.auto && t > S.userUntil && !insp.on) {
      S.dragYaw *= Math.exp(-dt / 1.5);
      S.yaw += dt * (2 * Math.PI / 48) * (1 - S.done) * (S.phase === 'rest' ? 0.6 : 1);
    }
    const sway = S.reduced ? 0 : SWAY * Math.sin(S.yaw) * (1 - 0.7 * S.done);
    stage.rotation.y = BASE_YAW + sway + S.dragYaw;

    // scan sweep: plane runs from the far end to the cut (stage 1), then the ghost slides back
    let ghostK = 1, probeK = 1;
    if (S.scanning) {
      S.scanT = Math.min(1, S.scanT + dt / SCAN_DUR);
      if (S.scanT >= 1) S.scanning = false;
    }
    const st = S.scanT;
    const s1 = Math.min(1, st / 0.62), s2 = Math.max(0, (st - 0.62) / 0.38);
    cutX = st < 1 ? THREE.MathUtils.lerp(VIEW.body_length_m / 2 + 0.002, 0, easeInOut(s1)) : 0;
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
    scale.color(bandF(sf), tmpC);
    fillMat.meat.color.copy(tmpC).multiplyScalar(0.55);
    fillMat.meat.emissive.copy(tmpC).multiplyScalar(0.22 + 0.25 * S.heat);
    const fatC = tmpC.clone().lerp(new THREE.Color(0.5, 0.45, 0.35), 0.4);
    fillMat.fat.color.copy(fatC).multiplyScalar(0.6);
    fillMat.fat.emissive.copy(fatC).multiplyScalar(0.2 + 0.3 * S.heat);
    wireMat.color.copy(WIRE).lerp(WIRE_HOT, 0.75 * S.heat).lerp(WIRE_DONE, 0.6 * S.done).multiplyScalar(1.0 + 0.5 * S.heat);
    ghostMat.color.copy(WIRE).lerp(WIRE_DONE, 0.5 * S.done);
    // inspect: the ghost and brackets would sit between the camera and the face, so fade them
    const ik = 1 - Math.min(1, insp.e * 1.6);
    ghostMat.opacity = 0.3 * ik; bracketMat.opacity = 0.9 * ik; twineTubeGhost.opacity = 0.55 * ik;
    // a tip behind the cut would look like a point on the face: fade its crosshair too
    probeObjs.forEach((p, i) => { if (PROBE_SLOTS[i].tip[2]) p.xhMat.opacity = probeK * ik; });
    ghostRoot.visible = ik > 0.01; brackets.visible = ik > 0.01;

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
    wirePlane.set(new THREE.Vector3(-1, 0, 0), cutX + WIRE_EPS).applyMatrix4(keptRoot.matrixWorld);
    ghostPlane.set(new THREE.Vector3(1, 0, 0), -cutX + WIRE_EPS).applyMatrix4(ghostRoot.matrixWorld);

    placeCamera();
    keepLabelsOnScreen();
    draw(scene, camera, dt);
    measure(t);
  }
  function draw(sc, cam, dt) {
    if (!composer) { renderer.render(sc, cam); return; }
    renderPass.scene = sc; renderPass.camera = cam;
    bloom.strength = sc === scene ? 0.45 : 0.07; bloom.radius = sc === scene ? 0.35 : 0.1;   // the oven's lines are far brighter
    composer.render(dt);
  }
  function measure(t) {   // adaptive quality
    frames++;
    if (t - fpsT0 >= 2) {
      fps = frames / (t - fpsT0); frames = 0; fpsT0 = t;
      if (o.quality === 'auto' && t > 4 && fps < 40 && tier < 3 && t - lastTierChange > 4) {
        tier++; lastTierChange = t; buildComposer();
      }
    }
  }
  if (o.autoInspect > 0) insp.next = 20;   // first one shortly after load, then every autoInspect min
  layout();
  update({ profile: [[0, 38], [1, 38]] }); S.hadData = false;
  frame();

  return {
    update,
    scan,
    setTwine,
    resize,
    setAutoRotate(on) { S.auto = !!on; },
    inspect,
    playTransition: name => playClip(name),
    skipTransition: () => endClip(),
    get transition() { return clip.on; },
    setAutoInspect(min) { o.autoInspect = +min || 0; insp.next = o.autoInspect > 0 ? clock.elapsedTime + o.autoInspect * 60 : Infinity; },
    setPadding(p) { o.padding = p || null; fit(); },
    get _internals() { return { scene, camera, renderer, cap, keptRoot, ghostRoot, probeRoot, holdClip: playClip, clip }; },
    get stats() { return { fps: Math.round(fps), tier, bloom: !!composer }; },
    colorScale: {
      minF: scale.minF, maxF: scale.maxF, bandF: BAND_F, stops: scale.stops.map(s => ({ ...s })),
      colorAt: scale.hex,
    },
    twineColor: '#' + new THREE.Color(TWINE).getHexString(),
    dispose() {
      cancelAnimationFrame(raf);
      ro.disconnect(); io.disconnect();
      reducedMQ && reducedMQ.removeEventListener?.('change', onReduced);
      window.removeEventListener('rc-theme', onReduced);
      canvas.removeEventListener('pointerdown', onDown);
      canvas.removeEventListener('pointermove', onMove);
      canvas.removeEventListener('pointerup', onUp);
      canvas.removeEventListener('pointercancel', onUp);
      document.removeEventListener('visibilitychange', onHidden);
      if (clip.view) clip.view.dispose();
      clip.on = null; clip.shade.remove();
      insp.resolve.splice(0).forEach(r => r(false));
      freeComposer();
      probeObjs.forEach(p => { p.label.material.map.dispose(); p.label.material.dispose(); p.needle && p.needle.traverse(n => n.geometry && n.geometry.dispose()); });
      brackets.geometry.dispose();
      disposables.forEach(d => d.dispose && d.dispose());
      renderer.dispose();
      renderer.forceContextLoss();   // browsers limit live WebGL contexts: free it now, not at garbage collection
      canvas.remove();
    },
  };
}
