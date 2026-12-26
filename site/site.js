// The landing page's 3D viewer: the same roast3d module the dashboard uses, driven by an illustrative cook.
import { createRoastViewer } from './roast3d/roast3d.js';

const $ = id => document.getElementById(id);
const PORK_STOPS = [{ f: 35, color: '#05054d' }, { f: 58, color: '#0040ff' }, { f: 88, color: '#00f0ff' }, { f: 116, color: '#1aff40' },
  { f: 140, color: '#fff200' }, { f: 158, color: '#ff7300' }, { f: 188, color: '#ff0d0d' }];
const CHICKEN_STOPS = [{ f: 35, color: '#05054d' }, { f: 60, color: '#0040ff' }, { f: 95, color: '#00f0ff' }, { f: 130, color: '#1aff40' },
  { f: 160, color: '#fff200' }, { f: 180, color: '#ff7300' }, { f: 215, color: '#ff0d0d' }];

// Keep in step with web/js/looks.js (the dashboard's table): the same models, in the layout `site/build.py` makes.
// `size` is the model's reference length and girth in inches; `pull` is a typical pull temperature.
export const CUTS = [
  { id: 'rib_roast', name: 'Prime rib', glb: 'assets/roast_retro.glb', json: 'assets/roast_retro_cross_section.json', pull: 118, size: [7.5, 21] },
  { id: 'top_loin', name: 'Top loin', glb: 'assets/top_loin.glb', json: 'assets/top_loin_cross_section.json', pull: 118, size: [7.5, 18.5], experimental: true },
  { id: 'tri_tip', name: 'Tri-tip', glb: 'assets/tri_tip.glb', json: 'assets/tri_tip_cross_section.json', pull: 110, size: [11, 13.5], experimental: true },
  { id: 'pork_rack', name: 'Pork rib roast', glb: 'assets/pork_rack.glb', json: 'assets/pork_rack_cross_section.json', pull: 140, size: [8, 15.5], stops: PORK_STOPS, experimental: true },
  { id: 'pork_loin', name: 'Pork loin', glb: 'assets/pork_loin.glb', json: 'assets/pork_loin_cross_section.json', pull: 140, size: [10, 12.5], stops: PORK_STOPS, experimental: true },
  { id: 'chicken', name: 'Roast chicken', glb: 'assets/chicken.glb', json: 'assets/chicken_cross_section.json', pull: 160, size: [8, 17], stops: CHICKEN_STOPS, experimental: true },
];

// A plausible reverse-sear cook (low oven, rest, sear) as a function of t in [0, 1]; chicken is a hot oven then a rest.
function cook(cut, t) {
  const PULL = cut.pull;
  if (cut.id === 'chicken') {
    const s = Math.min(1, t / 0.8), r = Math.max(0, t - 0.8) / 0.2;
    const core = 38 + 122 * Math.pow(s, 1.3) + 6 * r, surf = 38 + 262 * (1 - Math.exp(-s * 4)) - 90 * r, n = 4 - 2.2 * s;
    const at = f => core + (surf - core) * Math.pow(1 - f, n);
    return { phase: t < 0.8 ? 'low_roast' : t < 0.97 ? 'rest' : 'done', core, surf, probe2: core + 4,
      profile: Array.from({ length: 21 }, (_, i) => [i / 20, +at(i / 20).toFixed(1)]) };
  }
  // the carryover through the rest and sear: pork ends about 155 to 165 F after a 140 F pull (profiles.py)
  const pork = cut.pull >= 140, SKIN = PULL + (pork ? 45 : 52), rise = pork ? 20 : 9;
  const searEnd = SKIN - 45 + 150 * (1 - Math.exp(-4));
  let phase, core, surf, n;
  if (t < 0.72) { const s = t / 0.72; phase = 'low_roast';
    core = 38 + (PULL - 38) * Math.pow(s, 1.25); surf = 38 + (SKIN - 38) * (1 - Math.exp(-s * 5)); n = 5 - 3.4 * s; }
  else if (t < 0.84) { const r = (t - 0.72) / 0.12; phase = 'rest';
    core = PULL + 0.67 * rise * r; surf = SKIN - 45 * r; n = 1.6 - 0.4 * r; }
  else if (t < 0.97) { const r = (t - 0.84) / 0.13; phase = 'sear';
    core = PULL + 0.67 * rise + 0.33 * rise * r; surf = SKIN - 45 + 150 * (1 - Math.exp(-r * 4)); n = 8; }
  else { const r = (t - 0.97) / 0.03; phase = 'done'; core = PULL + rise; surf = searEnd - 40 * r; n = 2; }
  const at = f => core + (surf - core) * Math.pow(1 - f, n);
  return { phase, core, surf, probe2: at(0.55), profile: Array.from({ length: 21 }, (_, i) => [i / 20, +at(i / 20).toFixed(1)]) };
}

const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
let viewer = null, current = CUTS[0], building = null;

function legend(v) {
  const cs = v.colorScale;
  $('lbar').style.background = `linear-gradient(90deg,${cs.stops.map(s => `${s.color} ${((s.f - cs.minF) / (cs.maxF - cs.minF) * 100).toFixed(1)}%`).join(',')})`;
  $('lticks').innerHTML = cs.stops.filter((_, i) => i % 2 === 0 || i === cs.stops.length - 1).map(s => `<span>${s.f}°F</span>`).join('');
}

function push() {
  if (!viewer) return;
  const t = $('t').value / 1000, c = cook(current, t);
  viewer.update({
    roast: { length_in: current.size[0], girth_in: current.size[1] },
    profile: c.profile, pullTempF: current.pull, phase: c.phase,
    probes: [
      { probe_id: 'p1', role: 'meat', label: 'probe 1', temp_f: +c.core.toFixed(1), stale: false },
      { probe_id: 'p2', role: 'meat', label: 'probe 2', temp_f: +c.probe2.toFixed(1), stale: false },
    ],
  });
  const mins = Math.round(t * 330);
  $('tl').textContent = `T+${Math.floor(mins / 60)}:${String(mins % 60).padStart(2, '0')}`;
  const word = current.id === 'chicken' && c.phase === 'low_roast' ? 'roast' : c.phase;   // a chicken has no low roast
  $('hud').textContent = `PHASE ${word.toUpperCase()}  CORE ${Math.round(c.core)}°F  SURFACE ${Math.round(c.surf)}°F  PULL ${current.pull}°F`;
}

async function show(cut) {
  current = cut;
  const mine = building = Symbol();
  for (const b of document.querySelectorAll('#cuts button')) {
    const on = b.dataset.id === cut.id;
    b.setAttribute('aria-selected', String(on));
    b.tabIndex = on ? 0 : -1;
  }
  try {
    const v = await createRoastViewer($('view'), {
      glbUrl: cut.glb, crossSectionUrl: cut.json, ...(cut.stops ? { stops: cut.stops } : {}),   // an explicit undefined would replace the viewer's default scale
      twine: 'none', autoRotate: !reduced, quality: 'auto', autoScan: !reduced, padding: { top: 30, bottom: 44 },
    });
    if (building !== mine) { v.dispose(); return; }   // another cut was picked while this one loaded
    if (viewer) viewer.dispose();
    viewer = v;
    legend(v);
    push();
  } catch (e) {
    $('hud').textContent = 'The 3D view could not start in this browser (it needs WebGL). The screenshots below show the same thing.';
    console.error(e);
  }
}

const tabs = $('cuts');
tabs.setAttribute('role', 'tablist');
for (const cut of CUTS) {
  const b = document.createElement('button');
  b.type = 'button'; b.setAttribute('role', 'tab'); b.setAttribute('aria-controls', 'view'); b.dataset.id = cut.id;
  b.textContent = cut.name;
  if (cut.experimental) { const s = document.createElement('span'); s.className = 'tag'; s.textContent = 'experimental'; b.append(s); }
  b.onclick = () => show(cut);
  tabs.append(b);
}
tabs.addEventListener('keydown', e => {
  const i = CUTS.indexOf(current), step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
  if (!step) return;
  e.preventDefault();
  const next = CUTS[(i + step + CUTS.length) % CUTS.length];
  show(next);
  tabs.querySelector(`[data-id="${next.id}"]`).focus();
});
$('t').addEventListener('input', push);

// copy buttons
for (const b of document.querySelectorAll('.copy')) {
  b.onclick = async () => {
    try { await navigator.clipboard.writeText($(b.dataset.copy).textContent); b.textContent = 'Copied'; }
    catch { b.textContent = 'Select and copy'; }
    setTimeout(() => { b.textContent = 'Copy'; }, 1800);
  };
}

// start the viewer when it scrolls near, so the page's first paint is not held by a 700 KB model
const wrap = document.querySelector('.viewer-wrap');
if ('IntersectionObserver' in window) {
  new IntersectionObserver((es, o) => { if (es.some(e => e.isIntersecting)) { o.disconnect(); show(CUTS[0]); } }, { rootMargin: '300px' }).observe(wrap);
} else show(CUTS[0]);
