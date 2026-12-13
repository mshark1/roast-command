// Setup page: new-cook form, live plan preview (GET /api/plan_preview), start / resume.
import { store, KEY, FIXTURE } from './state.js';
import { startCook, resumeCook, planPreview } from './commands.js';
import { MIN, T, $, p2, ampm, durHM, withKey } from './util.js';

const st = { weight: 9.6, ribs: 4, length: 9.5, girth: 23, start: 38, bone: 1, pull: 118, cold: 1, oven: 250, rest: 30, searF: 550, pre: 15, sear: 10, buffer: 20, conv: 0 };
const NUM = ['weight', 'length', 'girth', 'start', 'oven', 'rest', 'searF', 'pre', 'sear', 'buffer'];
NUM.forEach(k => { $(k).value = st[k]; $(k).addEventListener('input', () => { const v = parseFloat($(k).value); if (!isNaN(v)) { st[k] = v; changed(); } }); });
$('dinner').addEventListener('input', changed);
const segGroup = (id, opts, key, fmt) => {
  const el = $(id);
  if (opts) el.innerHTML = opts.map(v => `<button type="button" data-v="${v}" aria-pressed="${v === st[key]}">${fmt ? fmt(v) : v}</button>`).join('');
  el.addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    st[key] = parseFloat(b.dataset.v);
    el.querySelectorAll('button').forEach(x => x.setAttribute('aria-pressed', x === b));
    if (key === 'ribs') { st.length = Math.round(st.ribs * 2.25 * 2 + 2) / 2; $('length').value = st.length; }
    changed();
  });
};
segGroup('ribs', [2, 3, 4, 5, 6, 7], 'ribs');
segGroup('pull', [115, 118, 120, 125, 130], 'pull', v => v + '°');
segGroup('bone', null, 'bone'); segGroup('conv', null, 'conv'); segGroup('cold', null, 'cold');
const DONE = { 115: 'Rare after rest and sear', 118: 'Medium-rare after carryover (recommended)', 120: 'Medium-rare', 125: 'Medium-rare to medium', 130: 'Medium' };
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
  const tgt = din != null ? din - (st.rest + st.pre + st.sear + st.buffer) * MIN : null;
  const row = oven => { const [p10, p50, p90] = est(oven); return { oven_f: oven, p10, p50, p90, put_in_by: tgt != null ? new Date(tgt - (p50 + 0.5 * (p90 - p50)) * MIN).toISOString() : null }; };
  const main = row(st.oven);
  const table = []; for (let o = 200; o <= 300; o += 10) table.push(row(o));
  return { prior_minutes: { p10: main.p10, p50: main.p50, p90: main.p90 }, put_in_by: main.put_in_by, table };
}

let timer = 0, seq = 0;
function changed() { render(lastPreview, true); clearTimeout(timer); timer = setTimeout(fetchPreview, 350); }
let lastPreview = null, offline = false;
async function fetchPreview() {
  const my = ++seq, din = dinnerMs();
  const params = { weight_lb: st.weight, length_in: st.length, girth_in: st.girth, ribs: st.ribs, start_temp_f: st.start, low_oven_f: st.oven, cold_start: st.cold ? 1 : 0, dinner_time: din != null ? isoLocal(din) : '' };
  let pv;
  try { if (FIXTURE) throw new Error('fixture'); pv = await planPreview(params); offline = false; }
  catch (e) { pv = localPreview(din); offline = true; }
  if (my !== seq) return;
  lastPreview = pv; render(pv, false);
}

function render(pv, stale) {
  $('pullHint').textContent = DONE[st.pull] || '';
  drawPic();
  if (!pv) return;
  $('offline').hidden = !offline;
  document.querySelector('.big').style.opacity = stale ? .6 : 1;
  const din = dinnerMs();
  const { p10, p50, p90 } = pv.prior_minutes || {};
  const put = T(pv.put_in_by);
  const latest = din != null ? din - (st.rest + st.pre + st.sear) * MIN : null;
  const verb = st.cold ? 'Into the cold oven, turn it on to' : 'Into the preheated oven at';
  if (put != null) {
    $('ans').innerHTML = `${ampm(put)} <span>at ${st.oven}°F</span>`;
    $('ansP').innerHTML = `${verb} <b>${st.oven}°F</b> by <b>${ampm(put)}</b>. Expected low roast <b>${durHM(p50)}</b> to ${st.pull}°F; planned on the slow side so the pull lands by <b>${ampm(latest - st.buffer * MIN)}</b>, ${st.buffer} min ahead of the latest pull.`;
  } else {
    $('ans').innerHTML = `${durHM(p50)} <span>at ${st.oven}°F</span>`;
    $('ansP').innerHTML = `Expected low roast <b>${durHM(p50)}</b> to ${st.pull}°F. Set a dinner time to get a put-in time.`;
  }
  $('stats').innerHTML = `<div>Low roast<b>${durHM(p50)}</b></div><div>Latest pull<b>${latest != null ? ampm(latest) : '--'}</b></div><div>80% range<b>${durHM(p10).replace(/m$/, '')}–${durHM(p90)}</b></div>`;
  const base = put ?? Date.now();
  if (p10 != null) {
    const a = base + p10 * MIN - 20 * MIN, b = Math.max(base + p90 * MIN, latest ?? 0) + 20 * MIN, x = v => ((v - a) / (b - a) * 100).toFixed(1) + '%';
    $('range').innerHTML = `<div class="track"></div><div class="band" style="left:${x(base + p10 * MIN)};width:calc(${x(base + p90 * MIN)} - ${x(base + p10 * MIN)})"></div><div class="med" style="left:${x(base + p50 * MIN)}"></div>` + (latest != null ? `<div class="med" style="left:${x(latest)};background:var(--warn)"></div>` : '');
    $('rl').innerHTML = `<span>Pull likely ${ampm(base + p10 * MIN)} – ${ampm(base + p90 * MIN)} (80%)</span>` + (latest != null ? `<span style="color:var(--warn)">| latest ${ampm(latest)}</span>` : '');
  }
  $('tbl').innerHTML = (pv.table || []).map(r => `<tr data-o="${r.oven_f}" class="${r.oven_f === st.oven ? 'sel' : ''}"><td>${r.oven_f}°F</td><td>${durHM(r.p50)}</td><td>${durHM(r.p10)}–${durHM(r.p90)}</td><td>${r.put_in_by ? ampm(T(r.put_in_by)) : '--'}</td></tr>`).join('');
  if (put != null) {
    const pull = put + p50 * MIN;
    const rows = [['key', put, 'Roast goes in', st.cold ? `Probes in, roast into the cold oven, turn it on to ${st.oven}°F` : `Oven at ${st.oven}°F, probes in, ambient probe clipped at roast height`],
      ['key', pull, 'Planned pull', `Core reaches ${st.pull}°F · ${DONE[st.pull] || ''}`],
      ['', pull, 'Rest, uncovered', `${st.rest} min in a warm spot, probe left in: its peak is the final temp`],
      ['', pull + st.rest * MIN, 'Sear preheat', `Oven to ${st.searF}°F · about ${st.pre} min`],
      ['', pull + (st.rest + st.pre) * MIN, 'Sear', `${st.sear} min at ${st.searF}°F for the crust`]];
    if (!st.cold) rows.push(['', put - 30 * MIN, 'Preheat the oven', `Set ${st.oven}°F so the air is stable`]);
    if (latest != null) rows.push(['dl', latest, 'Latest pull for on-time dinner', 'Past this, the planner will suggest raising the oven']);
    if (din != null) rows.push(['din', din, 'Dinner', 'Carve and serve']);
    rows.sort((p, q) => p[1] - q[1]);
    $('sched').innerHTML = rows.map(([c, t, n, d]) => `<div class="row ${c}"><time>${ampm(t)}</time><i class="dot"></i><div><b>${n}</b><span>${d}</span></div></div>`).join('');
  } else $('sched').innerHTML = '<p class="sub">Set a dinner time to back-plan the day.</p>';
}
$('tbl').addEventListener('click', e => { const tr = e.target.closest('tr'); if (!tr) return; st.oven = parseFloat(tr.dataset.o); $('oven').value = st.oven; changed(); });

function drawPic() {
  const ribs = st.ribs, L = Math.min(300, 60 + st.length * 15), H = 30 + st.girth * 2.6;
  let s = `<ellipse cx="${60 + L / 2}" cy="150" rx="${L / 2 + 30}" ry="10" fill="#000" opacity=".4"/>
  <rect x="60" y="${140 - H}" width="${L}" height="${H}" rx="${H / 2.2}" fill="#8a4a28"/>
  <rect x="64" y="${144 - H}" width="${L - 8}" height="${H * .35}" rx="${H / 5}" fill="#a5673d" opacity=".6"/>`;
  if (st.bone) for (let i = 0; i < ribs; i++) { const x = 60 + (i + .5) * L / ribs; s += `<path d="M${x - 5},${140 - H * .2} q2,30 -4,34 q-6,2 -6,-4 q1,-14 -2,-28z" fill="#efe4cc" stroke="#8a7656" transform="translate(6,0)"/>`; }
  s += `<g stroke="#a3afbd" fill="#a3afbd" font-size="14"><line x1="60" y1="${130 - H}" x2="${60 + L}" y2="${130 - H}"/><path d="M60,${130 - H} l7,-4 v8z M${60 + L},${130 - H} l-7,-4 v8z"/></g>
  <text x="${60 + L / 2}" y="${122 - H}" text-anchor="middle" fill="#eef2f6" font-size="15" font-weight="600">${st.length} in · ${ribs} ribs</text>
  <ellipse cx="${60 + L * .55}" cy="${140 - H / 2}" rx="7" ry="${H / 2 + 6}" fill="none" stroke="#ffd36a" stroke-width="2.5" stroke-dasharray="6 4"/>
  <text x="${70 + L}" y="${140 - H / 2 + 24}" fill="#ffd36a" font-size="15" font-weight="600">girth ${st.girth} in</text>
  <text x="${70 + L}" y="${140 - H / 2 + 5}" fill="#eef2f6" font-size="15" font-weight="600">${st.weight} lb</text>`;
  $('pic').innerHTML = s;
}

// ---------------------------------------------------------------- start / resume
let armed = false;
function msg(t, err) { $('msg').textContent = t; $('msg').className = 'msg' + (err ? ' err' : ''); }
function body() {
  const label = $('label').value.trim();
  return {
    roast: { weight_lb: st.weight, length_in: st.length, girth_in: st.girth, bone_in: !!st.bone, ribs: st.ribs, start_temp_f: st.start },
    plan: { pull_temp_f: st.pull, dinner_time: $('dinner').value || null, low_oven_f: st.oven, cold_start: !!st.cold, rest_min: st.rest, sear_oven_f: st.searF, sear_preheat_min: st.pre, sear_min: st.sear, buffer_min: st.buffer, convection: !!st.conv },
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
store.subscribe(v => {
  const can = v.canControl;
  $('startBtn').disabled = $('resumeBtn').disabled = !can;
  $('ctlChip').textContent = can ? 'Control' : 'View only';
  if (!can && !$('msg').textContent) msg(KEY ? 'This key does not grant control.' : 'Open the control URL (…/?key=…) printed by the server to start a cook.', true);
  const s = v.state;
  $('hdr').textContent = 'Pre-cook setup · ' + new Date(v.now()).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' }) + (s && s.cook_id ? ` · active cook ${s.cook_id} (${s.phase})` : '');
});
store.start();
render(null); fetchPreview();
