// Setup page: new-cook form, live plan preview (GET /api/plan_preview), start / resume.
import { store, KEY, FIXTURE } from './state.js';
import { startCook, resumeCook, planPreview, getProfiles } from './commands.js';
import { MIN, T, $, p2, esc, ampm, durHM, withKey, postPullMin, hasSear } from './util.js';

// Example measurements, replaced by the chosen cut's until the cook enters their own. The method fields (METHOD) are filled in from the chosen cook profile.
const st = { weight: 9.6, ribs: 4, length: 9.5, girth: 23, start: 38 };
const METHOD = { bone: 'bone_in', pull: 'pull_temp_f', cold: 'cold_start', oven: 'low_oven_f', rest: 'rest_min', uncovered: 'rest_uncovered', searF: 'sear_oven_f', pre: 'sear_preheat_min', sear: 'sear_min', buffer: 'buffer_min', conv: 'convection' };
const SIZE = ['weight', 'length', 'girth'], typed = new Set();   // typed: measurements the cook has entered
const NUM = ['weight', 'length', 'girth', 'start', 'oven', 'rest', 'searF', 'pre', 'sear', 'buffer'];
NUM.forEach(k => { $(k).value = st[k] ?? ''; $(k).addEventListener('input', () => { const v = parseFloat($(k).value); if (!isNaN(v)) { st[k] = v; typed.add(k); changed(); } }); });
$('dinner').addEventListener('input', changed);
// button groups: the element id is also the st key
const press = id => $(id).querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', parseFloat(b.dataset.v) === st[id]));
const fillSeg = (id, opts, unit = '') => { $(id).innerHTML = opts.map(v => `<button type="button" data-v="${esc(v)}">${esc(v)}${unit}</button>`).join(''); };
fillSeg('ribs', [2, 3, 4, 5, 6, 7]); press('ribs');
['ribs', 'pull', 'bone', 'conv', 'cold', 'uncovered'].forEach(id => $(id).addEventListener('click', e => {
  const b = e.target.closest('button'); if (!b) return;
  st[id] = parseFloat(b.dataset.v); press(id);
  if (id === 'ribs') { st.length = Math.round(st.ribs * 2.25 * 2 + 2) / 2; $('length').value = st.length; }
  changed();
}));

// ---------------------------------------------------------------- cook profiles
let profiles = [], prof = null, loading = false, loadFailed = false;  // prof: the chosen profile, null until loaded
const doneness = () => ((prof ? prof.pull_options : []).find(o => o[0] === st.pull) || [])[1] || '';
const restStyle = () => (st.uncovered ? 'uncovered' : 'tented');
function useProfile(p) {
  prof = p;
  fillSeg('pull', p.pull_options.map(o => o[0]), '°');
  for (const [k, f] of Object.entries(METHOD)) { st[k] = Number(p[f]); if (NUM.includes(k)) $(k).value = st[k]; else press(k); }
  SIZE.forEach((k, i) => { if (!typed.has(k)) { st[k] = p.example[i]; $(k).value = st[k]; } });
  if (p.has_ribs && !typed.has('weight')) { st.ribs = 4; press('ribs'); }
  $('probeHint').textContent = `Probe it before it goes in, ${p.probe_hint}`;
  $('ovenLabel').textContent = hasSear(p) ? 'Low oven set point' : 'Oven set point';
  document.querySelectorAll('[data-sear]').forEach(el => el.toggleAttribute('hidden', !hasSear(p)));
  $('lengthHint').textContent = p.length_hint ? `: ${p.length_hint}` : '';
  $('girthHint').textContent = p.girth_hint ? `Measure ${p.girth_hint}. ` : '';
  $('profile').value = p.id; $('profileHint').textContent = p.description;
  $('oven').min = p.oven_min_f; $('oven').max = p.oven_max_f;
  $('ovenHint').textContent = `Planner may move it within ${p.oven_min_f}–${p.oven_max_f} °F`;
  document.querySelectorAll('[data-ribs]').forEach(el => el.toggleAttribute('hidden', !p.has_ribs));
  document.querySelectorAll('[data-noribs]').forEach(el => el.toggleAttribute('hidden', p.has_ribs));
}
$('profile').addEventListener('change', () => { const p = profiles.find(x => x.id === $('profile').value); if (p) { useProfile(p); changed(); } });
async function loadProfiles() {
  if (loading || prof) return;
  loading = true;
  try {
    const c = await getProfiles();
    profiles = c.profiles;
    $('profile').innerHTML = profiles.map(p => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('');
    useProfile(profiles.find(p => p.id === c.default) || profiles[0]);
    $('profile').disabled = false;
    if (loadFailed) { loadFailed = false; msg(''); }
    render(null); fetchPreview();
  } catch (e) {
    console.error(e); prof = null; loadFailed = true;
    $('profile').innerHTML = '<option>Not available</option>';
    msg('Could not load the cook profiles, so a cook can\'t be started yet. Check that the server is running, then reload this page.', true);
  }
  loading = false;
  gate();
}
$('backLink').href = withKey('./');

// dinner "HH:MM" -> ms (today, or tomorrow if already past), from the server clock when known
function dinnerMs() {
  const v = $('dinner').value; if (!v) return null;
  const [h, m] = v.split(':').map(Number);
  const now = store.view.state ? store.view.now() : Date.now();
  const d = new Date(now); d.setHours(h, m || 0, 0, 0);
  if (d.getTime() < now) d.setDate(d.getDate() + 1);
  return d.getTime();
}
function isoLocal(ms) {
  const d = new Date(ms), o = -d.getTimezoneOffset(), s = o >= 0 ? '+' : '-';
  return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}T${p2(d.getHours())}:${p2(d.getMinutes())}:00${s}${p2(Math.floor(Math.abs(o) / 60))}:${p2(Math.abs(o) % 60)}`;
}
// rough stand-in when the planner endpoint is unreachable (fixture / static hosting)
function localPreview(din) {
  const R = st.girth / (2 * Math.PI);
  const est = oven => { const p50 = 41 * R * R * Math.log((oven - st.start) / Math.max(1, oven - st.pull)) * (st.conv ? 0.85 : 1) * (st.bone ? 1 : 0.93) + (st.cold ? 15 : 0); return [p50 * 0.88, p50, p50 * 1.15]; };
  const tgt = din != null ? din - (postPullMin(body().plan) + st.buffer) * MIN : null;
  const row = oven => { const [p10, p50, p90] = est(oven); return { oven_f: oven, p10, p50, p90, put_in_by: tgt != null ? new Date(tgt - (p50 + 0.5 * (p90 - p50)) * MIN).toISOString() : null }; };
  const main = row(st.oven);
  const table = []; for (let o = prof.oven_min_f; o <= prof.oven_max_f; o += 10) table.push(row(o));
  return { prior_minutes: { p10: main.p10, p50: main.p50, p90: main.p90 }, put_in_by: main.put_in_by, table };
}

let timer = 0, seq = 0;
function changed() { render(lastPreview, true); clearTimeout(timer); timer = setTimeout(fetchPreview, 350); }
let lastPreview = null, offline = false;
async function fetchPreview() {
  if (!prof) return;
  const my = ++seq, din = dinnerMs();
  const b = body();  // same fields as Start cook, so the estimate is for the cook you'd get
  const params = { ...b.roast, ...b.plan, dinner_time: din != null ? isoLocal(din) : '' };
  let pv;
  try { if (FIXTURE) throw new Error('fixture'); pv = await planPreview(params); offline = false; }
  catch (e) { pv = localPreview(din); offline = true; }
  if (my !== seq) return;
  lastPreview = pv; render(pv, false);
}

function render(pv, stale) {
  $('pullHint').textContent = doneness();
  $('restLabel').textContent = prof ? `Rest (${restStyle()})` : 'Rest';
  drawPic();
  if (!pv || !prof) return;
  $('offline').hidden = !offline;
  document.querySelector('.big').style.opacity = stale ? .6 : 1;
  const din = dinnerMs();
  const { p10, p50, p90 } = pv.prior_minutes || {};
  const put = T(pv.put_in_by);
  const latest = din != null ? din - postPullMin(body().plan) * MIN : null;
  const seared = st.sear > 0, roast = seared ? 'low roast' : 'roast';
  const verb = st.cold ? 'Into the cold oven, turn it on to' : 'Into the preheated oven at';
  if (put != null) {
    $('ans').innerHTML = `${ampm(put)} <span>at ${st.oven}°F</span>`;
    $('ansP').innerHTML = `${verb} <b>${st.oven}°F</b> by <b>${ampm(put)}</b>. Expected ${roast} <b>${durHM(p50)}</b> to ${st.pull}°F; planned on the slow side so the pull lands by <b>${ampm(latest - st.buffer * MIN)}</b>, ${st.buffer} min ahead of the latest pull.`;
  } else {
    $('ans').innerHTML = `${durHM(p50)} <span>at ${st.oven}°F</span>`;
    $('ansP').innerHTML = `Expected ${roast} <b>${durHM(p50)}</b> to ${st.pull}°F. Set a dinner time to get a put-in time.`;
  }
  $('stats').innerHTML = `<div>${seared ? 'Low roast' : 'Roast'}<b>${durHM(p50)}</b></div><div>Latest pull<b>${latest != null ? ampm(latest) : '--'}</b></div><div>80% range<b>${durHM(p10).replace(/m$/, '')}–${durHM(p90)}</b></div>`;
  const base = put ?? Date.now();
  if (p10 != null) {
    const a = base + p10 * MIN - 20 * MIN, b = Math.max(base + p90 * MIN, latest ?? 0) + 20 * MIN, x = v => ((v - a) / (b - a) * 100).toFixed(1) + '%';
    $('range').innerHTML = `<div class="track"></div><div class="band" style="left:${x(base + p10 * MIN)};width:calc(${x(base + p90 * MIN)} - ${x(base + p10 * MIN)})"></div><div class="med" style="left:${x(base + p50 * MIN)}"></div>` + (latest != null ? `<div class="med" style="left:${x(latest)};background:var(--warn)"></div>` : '');
    $('rl').innerHTML = `<span>Pull likely ${ampm(base + p10 * MIN)} – ${ampm(base + p90 * MIN)} (80%)</span>` + (latest != null ? `<span style="color:var(--warn)">| latest ${ampm(latest)}</span>` : '');
  }
  $('tbl').innerHTML = (pv.table || []).map(r => `<tr data-o="${r.oven_f}" class="${r.oven_f === st.oven ? 'sel' : ''}"><td>${r.oven_f}°F</td><td>${durHM(r.p50)}</td><td>${durHM(r.p10)}–${durHM(r.p90)}</td><td>${r.put_in_by ? ampm(T(r.put_in_by)) : '--'}</td></tr>`).join('');
  if (put != null) {
    const pull = put + p50 * MIN;
    const rows = [['key', put, seared ? 'Roast goes in' : 'Into the oven', st.cold ? `Probes in, roast into the cold oven, turn it on to ${st.oven}°F` : `Oven at ${st.oven}°F, ambient probe clipped at roast height, meat probe ${esc(prof.probe_hint)}${prof.probe2_hint ? `; second probe ${esc(prof.probe2_hint)}` : ''}`],
      ['key', pull, 'Planned pull', `Core reaches ${st.pull}°F · ${esc(doneness())}`],
      ['', pull, `Rest, ${restStyle()}`, `${st.rest} min in a warm spot, probe left in: its peak is the final temp`]];
    if (seared) rows.push(['', pull, 'Sear preheat', `Oven to ${st.searF}°F during the rest · about ${st.pre} min`],
      ['', pull + Math.max(st.rest, st.pre) * MIN, 'Sear', `${st.sear} min at ${st.searF}°F for the crust`]);
    if (!seared || prof.safe_temp_f) rows.push(['', pull + postPullMin(body().plan) * MIN, 'Carve', prof.safe_temp_f ? `Only once ${esc(prof.safe_spot || 'the thickest part')} reached ${prof.safe_temp_f}°F` : 'After the rest']);
    if (!st.cold) rows.push(['', put - 30 * MIN, 'Preheat the oven', `Set ${st.oven}°F so the air is stable`]);
    if (latest != null) rows.push(['dl', latest, 'Latest pull for on-time dinner', 'Past this, the planner will suggest raising the oven']);
    if (din != null) rows.push(['din', din, 'Dinner', 'Carve and serve']);
    rows.sort((p, q) => p[1] - q[1]);
    $('sched').innerHTML = rows.map(([c, t, n, d]) => `<div class="row ${c}"><time>${ampm(t)}</time><i class="dot"></i><div><b>${n}</b><span>${d}</span></div></div>`).join('');
  } else $('sched').innerHTML = '<p class="sub">Set a dinner time to back-plan the day.</p>';
}
$('tbl').addEventListener('click', e => { const tr = e.target.closest('tr'); if (!tr) return; st.oven = parseFloat(tr.dataset.o); $('oven').value = st.oven; changed(); });

function drawPic() {
  const ribs = prof && prof.has_ribs ? st.ribs : 0, L = Math.min(300, 60 + st.length * 15), H = 30 + st.girth * 2.6;
  const rack = prof && prof.cut === 'pork_rib_roast', top = 130 - H - (rack ? 22 : 0);   // the length goes above the bone tips
  let s = `<ellipse cx="${60 + L / 2}" cy="150" rx="${L / 2 + 30}" ry="10" fill="#000" opacity=".4"/>
  <rect x="60" y="${140 - H}" width="${L}" height="${H}" rx="${H / 2.2}" fill="#8a4a28"/>
  <rect x="64" y="${144 - H}" width="${L - 8}" height="${H * .35}" rx="${H / 5}" fill="#a5673d" opacity=".6"/>`;
  if (st.bone) for (let i = 0; i < ribs; i++) { const x = 60 + (i + .5) * L / ribs; s += `<path d="M${x - 5},${140 - H * .2} q2,30 -4,34 q-6,2 -6,-4 q1,-14 -2,-28z" fill="#efe4cc" stroke="#8a7656" transform="translate(6,0)"/>`; }
  s += `<g stroke="#a3afbd" fill="#a3afbd" font-size="14"><line x1="60" y1="${top}" x2="${60 + L}" y2="${top}"/><path d="M60,${top} l7,-4 v8z M${60 + L},${top} l-7,-4 v8z"/></g>
  <text x="${60 + L / 2}" y="${top - 8}" text-anchor="middle" fill="#eef2f6" font-size="15" font-weight="600">${st.length} in${ribs ? ` · ${ribs} ribs` : ''}</text>
  <ellipse cx="${60 + L * .55}" cy="${140 - H / 2}" rx="7" ry="${H / 2 + 6}" fill="none" stroke="#ffd36a" stroke-width="2.5" stroke-dasharray="6 4"/>
  <text x="${70 + L}" y="${140 - H / 2 + 24}" fill="#ffd36a" font-size="15" font-weight="600">girth ${st.girth} in</text>
  <text x="${70 + L}" y="${140 - H / 2 + 5}" fill="#eef2f6" font-size="15" font-weight="600">${st.weight} lb</text>`;
  $('pic').innerHTML = prof && prof.cut === 'chicken' ? chickenPic(L, H) : rack ? rackPic(L) + s : s;
}

// bare rib tips behind the meat, about one per inch; the roast is drawn over them
function rackPic(L) {
  const n = Math.max(2, Math.round(st.length)), H = 30 + st.girth * 2.6;
  return Array.from({ length: n }, (_, i) => { const x = 60 + (i + .5) * L / n; return `<path d="M${x},${140 - H * .6} q-2,${-H * .4} 7,${-H * .4 - 20}" fill="none" stroke="#efe4cc" stroke-width="7" stroke-linecap="round"/>`; }).join('');
}

// whole bird from the side, breast up, neck on the right; same box and labels as the roast
function chickenPic(L, H) {
  const x0 = 60, y0 = 140 - H, X = f => (x0 + f * L).toFixed(1), Y = f => (y0 + f * H).toFixed(1);
  return `<ellipse cx="${x0 + L / 2}" cy="150" rx="${L / 2 + 30}" ry="10" fill="#000" opacity=".4"/>
  <path d="M${X(0)},${Y(.72)} C${X(.1)},${Y(.2)} ${X(.35)},${Y(0)} ${X(.66)},${Y(0)} C${X(.9)},${Y(.02)} ${X(1.04)},${Y(.3)} ${X(1)},${Y(.6)} C${X(.96)},${Y(.95)} ${X(.75)},${Y(1)} ${X(.45)},${Y(1)} C${X(.2)},${Y(1)} ${X(.03)},${Y(.95)} ${X(0)},${Y(.72)}Z" fill="#b06a35"/>
  <path d="M${X(.5)},${Y(.52)} C${X(.56)},${Y(.86)} ${X(.3)},${Y(.98)} ${X(.18)},${Y(.74)} L${X(-.1)},${Y(.5)} q-9,2 -9,-6 q0,-7 8,-6 q1,-9 8,-6 q5,3 2,9 L${X(.22)},${Y(.46)} C${X(.34)},${Y(.34)} ${X(.46)},${Y(.36)} ${X(.5)},${Y(.52)}Z" fill="#8f4f26"/>
  <path d="M${X(.86)},${Y(.48)} C${X(.8)},${Y(.36)} ${X(.64)},${Y(.46)} ${X(.6)},${Y(.6)} C${X(.66)},${Y(.74)} ${X(.84)},${Y(.72)} ${X(.86)},${Y(.48)}Z" fill="#9b5a2c"/>
  <g stroke="#a3afbd" fill="#a3afbd"><line x1="${x0}" y1="${y0 - 10}" x2="${x0 + L}" y2="${y0 - 10}"/><path d="M${x0},${y0 - 10} l7,-4 v8z M${x0 + L},${y0 - 10} l-7,-4 v8z"/></g>
  <text x="${x0 + L / 2}" y="${y0 - 18}" text-anchor="middle" fill="#eef2f6" font-size="15" font-weight="600">${st.length} in, neck to tail</text>
  <ellipse cx="${x0 + L * .55}" cy="${140 - H / 2}" rx="7" ry="${H / 2 + 6}" fill="none" stroke="#ffd36a" stroke-width="2.5" stroke-dasharray="6 4"/>
  <text x="${80 + L}" y="${140 - H / 2 + 24}" fill="#ffd36a" font-size="15" font-weight="600">girth ${st.girth} in</text>
  <text x="${80 + L}" y="${140 - H / 2 + 5}" fill="#eef2f6" font-size="15" font-weight="600">${st.weight} lb</text>`;
}

// ---------------------------------------------------------------- start / resume
let armed = false;
function msg(t, err) { $('msg').textContent = t; $('msg').className = 'msg' + (err ? ' err' : ''); }
function body() {
  const label = $('label').value.trim();
  return {
    roast: { weight_lb: st.weight, length_in: st.length, girth_in: st.girth, bone_in: !!st.bone, ribs: prof.has_ribs ? st.ribs : null, start_temp_f: st.start, cut: prof.cut },
    plan: { profile: prof.id, pull_temp_f: st.pull, dinner_time: $('dinner').value || null, low_oven_f: st.oven, cold_start: !!st.cold, rest_min: st.rest, rest_uncovered: !!st.uncovered, sear_oven_f: st.searF, sear_preheat_min: st.pre, sear_min: st.sear, buffer_min: st.buffer, convection: !!st.conv },
    ...(label ? { label } : {}),
  };
}
$('startBtn').addEventListener('click', async () => {
  const s = store.view.state;
  if (s && s.cook_id && s.phase !== 'done' && !armed) { armed = true; $('startBtn').textContent = 'Replace active cook?'; msg(`Cook ${s.cook_id} is in progress (${s.phase}). Click again to start a new one.`, true); return; }
  armed = false; $('startBtn').textContent = 'Starting…';
  const r = await startCook(body());
  if (r.ok && !FIXTURE) { location.href = withKey('./'); return; }
  $('startBtn').textContent = 'Start cook';
  msg(r.message || (r.ok ? 'ok' : 'failed'), !r.ok);
});
$('resumeBtn').addEventListener('click', async () => {
  const r = await resumeCook();
  if (r.ok && !FIXTURE) { location.href = withKey('./'); return; }
  msg(r.message || (r.ok ? 'ok' : 'failed'), !r.ok);
});
// Start needs control and a loaded profile; resume only control.
function gate() {
  const v = store.view, can = v.canControl;
  $('startBtn').disabled = !can || !prof; $('resumeBtn').disabled = !can;
  $('ctlChip').textContent = can ? 'Control' : 'View only';
  if (v.state && !can && !$('msg').textContent) msg(KEY ? 'This key does not grant control.' : 'Open the control URL (…/?key=…) printed by the server to start a cook.', true);
}
store.subscribe((v, why) => {
  gate();
  if (why === 'conn' && v.conn === 'live') loadProfiles();  // retry once the server is back
  const s = v.state;
  $('hdr').textContent = 'Pre-cook setup · ' + new Date(v.now()).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' }) + (s && s.cook_id ? ` · active cook ${s.cook_id} (${s.phase})` : '');
});
store.start();
render(null); loadProfiles();
