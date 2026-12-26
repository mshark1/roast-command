// Phone status view (mock-up mobile.html) on the shared data layer. Read-only unless the key grants control.
import { store, COOK, noticeHtml, watchCooks } from './state.js';
import { command, relinkButtons, bindRelinkButtons, relinkQuestions } from './commands.js';
import { initAlerts } from './alerts.js';
import { mountNav, setHere } from './nav.js';
import { initBanners } from './banners.js';
import { initWake } from './wake.js';
import { MIN, T, $, esc, planPieces, hm, ampm, hms, f0, f1, heat, line, cssVar, noteLevel, pullDue, pastPull, warnNotes, notYetSafe, phaseTimes, withKey, dinnerLine, restEnd, linkStatus, ageText, postPullMin, restStyle, hasSear, roastName, phaseName } from './util.js';
import { restOvenText } from './rest-oven.js';

const V = store.view, C = cssVar;
$('setupLink').href = withKey('setup.html'); $('cooksLink').href = withKey('cooks.html'); $('pastLink').href = withKey('debrief.html');

function derive() {
  const st = V.state, P = st.prediction || {}, plan = st.plan || {}, roast = st.roast || {};
  const pt = phaseTimes(st), now = V.now();
  const meat = (st.probes || []).filter(p => p.role === 'meat');
  const lastOf = id => { const s = V.series[id]; if (s && s.length) return s[s.length - 1][1]; const p = (st.probes || []).find(q => q.probe_id === id); return p ? p.last_temp_f : null; };
  const live = meat.filter(p => !p.stale && lastOf(p.probe_id) != null);
  const coreP = (live.length ? live : meat).reduce((b, p) => (lastOf(p.probe_id) != null && (b == null || lastOf(p.probe_id) < lastOf(b.probe_id)) ? p : b), null);
  const dinner = T(plan.dinner_time);
  const latest = dinner != null ? dinner - postPullMin(plan) * MIN : null;
  return { st, P, plan, roast, pt, now, meat, lastOf, coreP, core: coreP ? lastOf(coreP.probe_id) : null, pull: T(P.pull_time), lo: T(P.pull_time_lo), hi: T(P.pull_time_hi), dinner, latest, inAt: pt.actual.low_roast, phase: st.phase };
}
function target(d) {
  const t = d.pt.t;
  return { setup: ['Not in the oven yet', null], low_roast: [pullDue(d.P)?.since ? 'Pull is due · check the meat' : 'Pull from oven in', d.pull], rest: [hasSear(d.plan) ? restOvenText(d.st, restEnd(d.st, d.pt)).label : 'Rest ends in', restEnd(d.st, d.pt)], sear_preheat: ['Back in for the sear in', t.sear], sear: ['Out of the oven in', t.done], done: ['Served', null] }[d.phase] || ['--', null];
}
const STI = {
  behind: ['Behind', 'var(--rc-status-warn)', 'var(--rc-tint-warn)', 'var(--rc-edge-warn)', '<path d="M12 3 2 21h20L12 3z" fill="none" style="stroke:var(--rc-status-warn)" stroke-width="2"/><path d="M12 10v5M12 17.5v.5" style="stroke:var(--rc-status-warn)" stroke-width="2.2" stroke-linecap="round"/>'],
  on_track: ['On track', 'var(--rc-status-good)', 'var(--rc-tint-good)', 'var(--rc-edge-good)', '<circle cx="12" cy="12" r="10" fill="none" style="stroke:var(--rc-status-good)" stroke-width="2"/><path d="m7 12 3.5 3.5L17 9" fill="none" style="stroke:var(--rc-status-good)" stroke-width="2.2"/>'],
  ahead: ['Ahead', 'var(--rc-status-good)', 'var(--rc-tint-good)', 'var(--rc-edge-good)', '<circle cx="12" cy="12" r="10" fill="none" style="stroke:var(--rc-status-good)" stroke-width="2"/><path d="M12 7v10M7 12l5-5 5 5" fill="none" style="stroke:var(--rc-status-good)" stroke-width="2.2"/>'],
  insufficient_data: ['Learning', 'var(--ink2)', 'var(--rc-bg-raised)', 'var(--line)', '<circle cx="12" cy="12" r="10" fill="none" style="stroke:var(--ink2)" stroke-width="2"/><path d="M12 7v6M12 16v.5" style="stroke:var(--ink2)" stroke-width="2.2"/>'],
};
const NEXT = { setup: ['in', 'Roast is in · oven on'], low_roast: ['pull', 'Pulled the roast'], rest: ['preheat', 'Oven on for the sear'], sear_preheat: ['sear', 'Roast in for the sear'], sear: ['done', 'Out · served'] };

function render() {
  const st = V.state;
  $('lost').hidden = V.conn !== 'lost';
  const nc = (V.overview?.cooks || []).length; $('cooksLink').hidden = !(COOK || nc > 1);
  $('live').classList.toggle('off', V.conn === 'lost');
  if (!st) return;
  $('nocook').hidden = !!st.cook_id; $('main').hidden = !st.cook_id;
  $('foot').textContent = V.mode === 'live' ? (st.can_control ? 'Live · control enabled' : 'Live · view only') : V.mode === 'play' ? 'Fixture replay' : 'Fixture data';
  if (!st.cook_id) return;
  const d = derive(), { P, plan, roast } = d;
  $('cookName').textContent = st.cook_name || ''; $('cookName').hidden = !st.cook_name;
  $('chip').textContent = phaseName(st) + (st.oven_setpoint_f != null ? ' · ' + f0(st.oven_setpoint_f) + '°F' : '');
  $('countL').textContent = target(d)[0];
  $('pa').innerHTML = d.phase === 'low_roast' && pullDue(P)?.since ? `Due since about ${ampm(T(pullDue(P).since))} <span>at ${f0(plan.pull_temp_f)}°F</span>` : d.phase === 'low_roast' || d.phase === 'setup' ? `Pull at ${ampm(d.pull)} <span>at ${f0(plan.pull_temp_f)}°F</span>` : d.phase === 'done' ? 'Carve and enjoy' : `Pulled ${ampm(d.pt.actual.rest)}${st.peak_temp_f != null ? ` <span>· expected peak ${f1(st.peak_temp_f)}°F</span>` : ''}`;
  if (d.lo != null && d.hi != null && ['low_roast', 'setup'].includes(d.phase)) {
    const a = Math.min(d.lo, d.latest ?? d.lo) - 20 * MIN, b = Math.max(d.hi, d.latest ?? d.hi) + 20 * MIN, x = v => ((v - a) / (b - a) * 100).toFixed(1) + '%';
    $('rng').hidden = false;
    $('rng').innerHTML = `<div class="b" style="left:${x(d.lo)};width:calc(${x(d.hi)} - ${x(d.lo)})"></div><div class="m" style="left:${x(d.pull)}"></div>` + (d.latest != null ? `<div class="d" style="left:${x(d.latest)}"></div>` : '');
    $('rl').innerHTML = `<span>80% window ${hm(d.lo)}–${hm(d.hi)}</span>` + (d.latest != null ? `<span style="color:var(--warn)">| latest ${hm(d.latest)}</span>` : '');
  } else { $('rng').hidden = true; $('rl').innerHTML = ''; }
  const s = STI[P.status] || STI.insufficient_data, m = P.minutes_vs_target == null ? null : Math.round(Math.abs(P.minutes_vs_target));
  const el = $('st'); el.style.background = s[2]; el.style.borderColor = s[3];
  el.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${s[4]}</svg><div><b style="color:${s[1]}">${pastPull(pullDue(P)) || s[0]}${m != null && (P.status === 'behind' || P.status === 'ahead') ? ' ' + m + ' min' : ''}</b><span>${dinnerLine(st, d.dinner)}</span></div>`;
  $('core').innerHTML = f1(d.core) + '<sup>°F</sup>';
  $('coreS').textContent = d.core != null && d.phase === 'low_roast' ? (plan.pull_temp_f - d.core).toFixed(1) + '° to ' + f0(plan.pull_temp_f) + '°F' : notYetSafe(st) ? 'must reach ' + f0(st.profile.safe_temp_f) + '°F' + (st.peak_temp_f != null ? ' · expected ' + f1(st.peak_temp_f) + '°F' : '') : st.peak_temp_f != null ? 'expected peak ' + f1(st.peak_temp_f) + '°F' : st.profile?.safe_temp_f && ['rest', 'done'].includes(d.phase) ? 'must reach ' + f0(st.profile.safe_temp_f) + '°F' : 'pull at ' + f0(plan.pull_temp_f) + '°F';
  const s0 = roast.start_temp_f ?? 38;
  $('coreM').style.width = d.core != null ? Math.max(0, Math.min(100, (d.core - s0) / (plan.pull_temp_f - s0) * 100)).toFixed(1) + '%' : '0%';
  // slice
  const prof = (P.profile || []).slice().sort((a, b) => a[0] - b[0]);
  const FACE = 'M18,92 C8,58 22,22 62,14 C100,6 140,20 148,52 C154,80 142,104 112,110 C76,116 28,116 18,92Z';
  let sv = '';
  prof.forEach(([dd, t]) => { sv += `<path d="${FACE}" fill="${heat(t)}" transform="translate(82,64) scale(${Math.max(.02, 1 - dd).toFixed(3)}) translate(-82,-64)"/>`; });
  sv += `<path d="${FACE}" fill="none" stroke="#5a2f17" stroke-width="4"/>${roast.bone_in !== false ? '<ellipse cx="124" cy="96" rx="12" ry="7" fill="#efe4cc"/>' : ''}<circle cx="82" cy="64" r="4" fill="${C('--p1')}" stroke="var(--rc-bg-page)" stroke-width="2"/>`;
  $('slice').innerHTML = sv;
  // alarm
  const alarms = (P.notes || []).filter(n => noteLevel(n) === 'alarm').map(esc).concat(V.notices.filter(n => n.level === 'alarm' && !n.relink && Date.now() - n.rx < 15 * 60000).map(noticeHtml))
    .concat(relinkQuestions(st).map(q => esc(q.text) + relinkButtons(q, st.can_control)));
  $('alarm').innerHTML = alarms.map(a => `<div class="alarm">${a}</div>`).join('');
  renderNext(d);
  // probes
  const col = {}; d.meat.forEach((p, i) => { col[p.probe_id] = C(i ? '--p2' : '--p1'); });
  $('probes').innerHTML = (st.probes || []).map(p => {
    const ln = linkStatus(st, p, d.now, V.series[p.probe_id]), out = ln.state === 'out';
    const snr = p.signal && p.signal.scale === 'dbfs' && p.signal.snr_db != null ? ` · ${f0(p.signal.snr_db)} dB` : '';
    const sig = snr ? ` title="signal ${f0(p.signal.snr_db)} dB over noise"` : '';
    return `<div class="pr${ln.state === 'lost' || ln.state === 'none' || ln.state === 'radio' ? ' stale' : ''}${out ? ' dim' : ''}"><div class="n"><i style="background:${col[p.probe_id] || C('--oven')}"></i>${esc(p.label || p.probe_id)}</div><div class="t">${f1(d.lastOf(p.probe_id))}°</div><div class="x"${sig}><b class="lk ${ln.state}">${esc(ln.text.toUpperCase())}</b> ${ln.state === 'none' || ln.age == null ? '' : ageText(ln.age)}${ln.state === 'out' || ln.state === 'old' ? '' : snr}</div></div>`;
  }).join('');
  const notes = warnNotes(P.notes, 2);
  $('notes').innerHTML = notes.map(n => `<div class="note"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10" fill="none" style="stroke:var(--rc-status-warn)" stroke-width="2"/><path d="M12 7v6M12 16v.5" style="stroke:var(--rc-status-warn)" stroke-width="2.4" stroke-linecap="round"/></svg><span>${esc(n)}</span></div>`).join('');
  // steps
  const t = d.pt.t, order = ['setup', 'low_roast', 'rest', 'sear_preheat', 'sear', 'done'], cur = order.indexOf(d.phase);
  const steps = [['setup', t.setup, 'Setup', esc(st.profile?.name || 'Measured and planned')], ['low_roast', t.low_roast ?? d.now, roastName(plan), `Oven ${f0(st.phase === 'low_roast' ? st.oven_setpoint_f : plan.low_oven_f)}°F · until ${f0(plan.pull_temp_f)}°F core`], ['rest', t.rest, 'Pull and rest', `${f0(plan.rest_min)} min, ${restStyle(plan)}`], ['sear_preheat', t.sear_preheat, 'Sear preheat', `Oven to ${f0(plan.sear_oven_f)}°F`], ['sear', t.sear, 'Sear', `${f0(plan.sear_min)} min`], ['done', t.done, 'Serve', d.dinner != null ? 'Target ' + ampm(d.dinner) : 'Target not set']]
    .filter(([k]) => hasSear(plan) || !k.startsWith('sear'));
  $('steps').innerHTML = steps.map(([k, tt, n, ds]) => `<div class="step ${order.indexOf(k) < cur ? 'done' : k === d.phase ? 'now' : ''}"><time>${hm(tt)}</time><i></i><div>${n}<span>${ds}</span></div></div>`).join('');
  draw(d);
  tick();
}
let armed = '';
function renderNext(d) {
  const { st, P, plan } = d, t = d.pt.t, r = P.recommendation;
  let k = 'Next', a, why = '', gb = '', btns = '', info = true;
  const safe = st.profile?.safe_temp_f, spot = st.profile?.safe_spot || 'the thickest part', cap = s => s[0].toUpperCase() + s.slice(1);
  if (r && (d.phase === 'setup' || d.phase === 'low_roast')) { k = 'Recommendation'; a = r.action; why = r.reason; gb = r.gray_band_note; info = /^keep/i.test(r.action); }
  else if (d.phase === 'rest' && !hasSear(plan)) {
    a = `Rest until ${ampm(restEnd(st, d.pt))}, then carve`;
    if (safe) why = `Leave the probe in. ${cap(spot)} must read ${f0(safe)}°F before carving; if it stalls, put it back in the oven.`;
  } else if (d.phase === 'rest') { ({ head: a, why } = restOvenText(st, restEnd(st, d.pt))); why += (safe ? ` ${cap(spot)} must read ${f0(safe)}°F before carving.` : ''); }
  else if (d.phase === 'sear_preheat') {
    if (st.rest_oven) ({ head: a, why } = restOvenText(st, t.sear)); else { a = `Roast back in at ${ampm(t.sear)}`; why = 'When the oven reaches sear temperature.'; }
    if (safe) why += ` ${cap(spot)} must read ${f0(safe)}°F before carving.`;   // as in the rest
    info = false;
  }
  else if (d.phase === 'sear') { a = `Out at ${ampm(t.done)}`; why = `${f0(plan.sear_min)} min sear for the crust.`; }
  else if (d.phase === 'done') {
    a = notYetSafe(st) ? `Check for ${f0(safe)}°F before carving` : 'Carve and serve';
    why = (notYetSafe(st) ? `${cap(spot)} must read ${f0(safe)}°F; if it stalls, put it back in the oven. ` : '') + (st.peak_temp_f != null ? `Expected peak if left to rest: ${f1(st.peak_temp_f)}°F.` : '');
  }
  if (st.can_control) {
    if (r && d.phase === 'low_roast' && !info) btns += `<button data-act="sp" data-sp="${r.oven_setpoint_f}">Done, oven at ${f0(r.oven_setpoint_f)}°F</button>`;
    const nx = d.phase === 'rest' && !hasSear(plan) ? ['done', 'Rested · served'] : NEXT[d.phase];
    const early = d.phase === 'low_roast' && !(d.core != null && d.core >= plan.pull_temp_f - 3);
    if (nx) btns += `<button class="${btns || early ? 's' : ''}" data-act="phase" data-cmd="${nx[0]}">${armed === nx[0] ? 'Tap again to confirm' : nx[1]}</button>`;
  }
  const el = $('rec');
  el.hidden = !a; el.className = 'card rec' + (info ? ' info' : '');
  el.innerHTML = a ? `<div class="k">${k}</div><div class="a">${esc(a)}</div>${why ? `<p>${esc(why)}</p>` : ''}${gb ? `<p class="g">${esc(gb)}</p>` : ''}${btns ? `<div class="row">${btns}</div>` : ''}` : '';
}
$('rec').addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.dataset.act === 'sp') { const r = await command('setpoint', { setpoint_f: parseFloat(b.dataset.sp) }); b.textContent = r.ok ? 'Logged' : 'Failed'; return; }
  const cmd = b.dataset.cmd;
  if (armed !== cmd) { armed = cmd; render(); setTimeout(() => { if (armed === cmd) { armed = ''; render(); } }, 5000); return; }
  armed = ''; const r = await command(cmd, {}); b.textContent = r.ok ? 'Logged' : 'Failed: ' + (r.message || '');
});
function draw(d) {
  const svg = $('csvg'), W = svg.clientWidth, H = svg.clientHeight; if (!W || !d) return;
  const { P, plan, pull, lo, hi } = d;
  const s1 = d.coreP ? (V.series[d.coreP.probe_id] || []) : [];
  const fs = 13, L = 34, Rt = 46, top = 6, bot = 22;
  const ta = d.inAt ?? (s1[0] ? s1[0][0] : d.now - 3600000), tb = Math.max(d.now + 10 * MIN, (hi ?? 0) + 10 * MIN, d.pt.t.done ?? 0);
  const ymax = Math.max(125, (plan.pull_temp_f ?? 0) + 7, ...s1.map(p => p[1] + 5));
  const x = v => L + (v - ta) / (tb - ta) * (W - L - Rt), y = v => top + (ymax - v) / (ymax - 30) * (H - top - bot);
  let s = '';
  for (let v = 40; v <= ymax; v += 40) s += `<line x1="${L}" x2="${W - Rt}" y1="${y(v)}" y2="${y(v)}" stroke="${C('--grid')}"/><text x="${L - 5}" y="${y(v) + 4}" text-anchor="end" font-size="${fs}" fill="${C('--ink3')}">${v}°</text>`;
  for (let v = Math.ceil(ta / 7200000) * 7200000; v <= tb; v += 7200000) s += `<text x="${x(v)}" y="${H - 4}" text-anchor="middle" font-size="${fs}" fill="${C('--ink3')}">${hm(v)}</text>`;
  s += `<line x1="${L}" x2="${W - Rt}" y1="${y(plan.pull_temp_f)}" y2="${y(plan.pull_temp_f)}" stroke="var(--rc-status-crit-solid)" stroke-width="2"/>`;
  const fc = (P.core_forecast || []).map(([t, v]) => [T(t), v]);
  if (d.phase === 'low_roast' && fc.length > 1 && pull != null && lo != null && hi != null && pull > fc[0][0]) {
    const n0 = fc[0][0], sc = k => fc.map(([t, v]) => [n0 + (t - n0) * k, v]);
    s += `<path d="${line(sc((lo - n0) / (pull - n0)).concat(sc((hi - n0) / (pull - n0)).reverse()), x, y)}Z" fill="${C('--ink')}" opacity=".14"/>`;
    s += `<path d="${line(fc, x, y)}" fill="none" stroke="${C('--ink')}" stroke-width="2" stroke-dasharray="5 4"/>`;
    s += `<circle cx="${x(pull)}" cy="${y(plan.pull_temp_f)}" r="5" fill="${C('--ink')}" stroke="${C('--panel')}" stroke-width="2"/><text x="${W - Rt + 6}" y="${y(plan.pull_temp_f) + 4}" font-size="${fs}" font-weight="600" fill="${C('--ink')}">${hm(pull)}</text><text x="${W - Rt + 6}" y="${y(plan.pull_temp_f) + 19}" font-size="${fs - 1}" fill="${C('--ink3')}">pull</text>`;
  }
  if (s1.length) {
    s += `<path d="${line(s1, x, y)}" fill="none" stroke="${C('--p1')}" stroke-width="2.5"/>`;
    const e = s1[s1.length - 1];
    s += `<circle cx="${x(e[0])}" cy="${y(e[1])}" r="5" fill="${C('--p1')}" stroke="${C('--panel')}" stroke-width="2"/><text x="${x(e[0]) - 6}" y="${y(e[1]) - 9}" text-anchor="end" font-size="${fs}" font-weight="600" fill="${C('--ink')}">Now ${f1(e[1])}°</text>`;
  }
  svg.innerHTML = s;
}
function tick() {
  const st = V.state; if (!st || !st.cook_id) return;
  const d = derive(), n = d.now, tg = target(d)[1];
  $('count').textContent = d.phase === 'done' ? 'DONE' : d.phase === 'setup' ? (d.pull != null && d.P.computed_at ? hms((d.pull - T(d.P.computed_at)) / 1000) : '-:--:--') : hms(tg != null ? (tg - n) / 1000 : NaN);
  $('met').textContent = d.inAt != null ? 'In the oven ' + hms((n - d.inAt) / 1000) : '';
  const pl = planPieces(d.st); $('plan').textContent = pl.join(' · '); $('plan').hidden = !pl.length;
  const age = V.lastMsgAt ? Math.round((Date.now() - V.lastMsgAt) / 1000) : null;
  $('upd').textContent = V.conn === 'lost' ? 'offline' : age == null ? 'connecting…' : 'updated ' + age + 's ago';
}
let pend = false;
store.subscribe(() => { if (pend) return; pend = true; requestAnimationFrame(() => { pend = false; render(); }); });
setInterval(tick, 500);
new ResizeObserver(() => { if (V.state && V.state.cook_id) draw(derive()); }).observe($('chart'));
window.addEventListener('rc-theme', () => { if (V.state && V.state.cook_id) { draw(derive()); render(); } });   // the chart takes the new theme's colors at once
initWake(store, { mount: document.querySelectorAll('.ph .bar')[1] });
initAlerts(store, { askMount: document.querySelectorAll('.ph .bar')[1] });   // sound is switched in Settings (the menu's cog); the key shows only until the first tap, while sound is locked
mountNav('cook:' + COOK);
store.subscribe(v => { if (v.state?.cook_id) setHere('cook:' + v.state.cook_id); });
initBanners(store, { after: document.querySelectorAll('.ph .bar')[1] });
watchCooks();
bindRelinkButtons($('alarm'));
store.start();
