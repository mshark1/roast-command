// Command center (mock-up A) wired to live data.
import { store, FIXTURE, PLAY, COOK, noticeHtml, noticeText, watchCooks } from './state.js';
import { command, bindControlVisibility, relinkButtons, bindRelinkButtons, relinkQuestions } from './commands.js';
import { MIN, T, $, p2, esc, nextClock, isoLocal, dayWord, planPieces, hm, ampm, hms, clock, hhmmss, f1, f0, PHASES, STOPS, heat, profileAt, line, cssVar, noteLevel, pullDue, pastPull, warnNotes, notYetSafe, linkStatus, phaseTimes, withKey, readyTime, dinnerLine, restEnd, probeOutExpected, cookLabel, postPullMin, restStyle, hasSear, roastName, phaseName, PHASE_NAME } from './util.js';
import { lookFor } from './looks.js';
import { restOvenText } from './rest-oven.js';
import { initAlerts, soundKey, placeKey } from './alerts.js';
import { mountNav, setHere } from './nav.js';
import { initBanners } from './banners.js';
import { steady, axisTemps, meatAxis, gridStep } from './axis.js';

const C = cssVar;
const V = store.view;
let viewer = null, look = null, loading = false, colorStops = STOPS, lastProfileKey = '', dismissedRec = sessionStorage.getItem('roastDismissed') || '';

// ------------------------------------------------------------------ derived values
function derive() {
  const st = V.state, P = st.prediction || {}, plan = st.plan || {}, roast = st.roast || {};
  const now = V.now();
  const pt = phaseTimes(st);
  const probes = (st.probes || []).slice();
  for (const id of Object.keys(V.series)) if (!probes.find(p => p.probe_id === id))
    probes.push({ probe_id: id, role: V.roles[id] || 'meat', label: id, source: 'manual', last_seen: null, last_temp_f: null, stale: false });
  const meat = probes.filter(p => p.role === 'meat'), amb = probes.filter(p => p.role === 'ambient');
  const COLS = ['--p1', '--p2', '--p3'];
  const col = {};
  meat.forEach((p, i) => { col[p.probe_id] = C(COLS[Math.min(i, 2)]); });
  amb.forEach(p => { col[p.probe_id] = C('--oven'); });
  const lastOf = id => { const s = V.series[id]; if (s && s.length) return s[s.length - 1][1]; const p = probes.find(q => q.probe_id === id); return p ? p.last_temp_f : null; };
  const live = meat.filter(p => !p.stale && lastOf(p.probe_id) != null);
  const coreP = (live.length ? live : meat.filter(p => lastOf(p.probe_id) != null)).reduce((b, p) => (b == null || lastOf(p.probe_id) < lastOf(b.probe_id) ? p : b), null);
  const core = coreP ? lastOf(coreP.probe_id) : null;
  const pull = T(P.pull_time), lo = T(P.pull_time_lo), hi = T(P.pull_time_hi), dinner = T(plan.dinner_time);
  const latest = dinner != null ? dinner - postPullMin(plan) * MIN : null;
  const inAt = pt.actual.low_roast ?? null;
  return { st, P, plan, roast, now, pt, probes, meat, amb, col, lastOf, core, coreP, pull, lo, hi, dinner, latest, inAt, phase: st.phase };
}

// ------------------------------------------------------------------ header / annunciators
function renderHeader(d) {
  const { st, roast, plan } = d;
  const label = cookLabel(st.cook_id);
  const cut = st.profile?.cut_name || 'prime rib';
  const pieces = planPieces(st);
  $('mission').textContent = [label || 'Cook', st.cook_name || null, st.cook_name ? (roast.ribs ? roast.ribs + ' ribs' : null) : roast.ribs ? roast.ribs + '-bone ' + cut : cut, roast.weight_lb ? roast.weight_lb + ' lb' : null].filter(Boolean).join(' · ');
  $('mission').title = [st.profile?.name, ...pieces].filter(Boolean).join('\n');
  $('planLine').textContent = pieces.join(' · '); $('planLine').hidden = !pieces.length;
  const sp = st.oven_setpoint_f;
  $('phaseChip').textContent = phaseName(st) + (sp != null ? ' · set ' + f0(sp) + '°' : st.phase === 'rest' ? ' · oven off' : '');
  // actual oven air from the ambient probe (it has no place in the 3D view); dimmed when stale
  const amb = d.amb[0], ov = amb ? d.lastOf(amb.probe_id) : null;
  $('ovenChip').innerHTML = ov != null ? ` · <span class="${amb.stale ? 'dim' : ''}" title="${esc(amb.label || amb.probe_id)}${amb.stale ? ' (stale)' : ''}">oven ${f0(ov)}°${amb.stale ? ' ?' : ''}</span>` : '';
  $('date').textContent = new Date(d.now).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' }) + (plan.dinner_time ? '' : '');
}
function renderAnn() {
  const st = V.state, out = [];
  const conn = V.conn;
  out.push(conn === 'live' ? ['ok', 'LINK'] : conn === 'fixture' ? ['i', PLAY ? 'REPLAY' : 'FIXTURE'] : conn === 'lost' ? ['a', 'LINK LOST'] : ['', 'LINK …']);
  if (st) {
    const r = st.radio || {};
    out.push(!r.enabled ? ['', 'RADIO OFF'] : r.running ? (r.silent_since ? ['a', 'RADIO SILENT'] : ['ok', 'RF 433']) : ['a', 'RADIO STOP']);
    // the same words as the phone (linkStatus): a weak, not heard or old typed-in probe shows here too
    const links = (st.probes || []).map(p => linkStatus(st, p, V.now(), V.series[p.probe_id]).state);
    const bad = [['radio', 'PROBE RADIO SILENT'], ['lost', 'PROBE LOST'], ['none', 'PROBE NOT HEARD'], ['weak', 'PROBE WEAK'], ['old', 'TYPED IN OLD']]
      .map(([k, w]) => [w, links.filter(x => x === k).length]).find(x => x[1]);
    out.push(bad ? ['w', bad[0] + ' ×' + bad[1]] : ['ok', 'PROBES']);
    const cooking = ['low_roast', 'rest', 'sear_preheat', 'sear'].includes(st.phase);
    const age = V.lastReadingAt ? (V.now() - V.lastReadingAt) / 1000 : Infinity;
    out.push(cooking && age > 60 && Date.now() - (V.lastReadingRx || 0) > 60000 ? ['w', 'DATA STALE'] : ['ok', 'DATA']);
    const P = st.prediction;
    out.push(!P ? ['', 'ENGINE …'] : P.status === 'insufficient_data' ? ['i', 'ENGINE LEARN'] : ['ok', 'ENGINE']);
    if (st.mode !== 'live' || (st.speed || 1) !== 1) out.push(['i', (st.mode || '').toUpperCase() + ' ×' + (st.speed || 1)]);
    out.push(st.can_control ? ['i', 'CONTROL'] : ['', 'VIEW ONLY']);
  }
  $('ann').innerHTML = out.map(([c, t]) => `<span class="${c}">${esc(t)}</span>`).join('');
  $('lost').hidden = conn !== 'lost';
}

// ------------------------------------------------------------------ hero
const ST = {
  behind: ['Behind', 'var(--warn)', 'var(--rc-tint-warn)', 'var(--rc-edge-warn)', '<path d="M12 3 2 21h20L12 3z" fill="none" stroke="var(--rc-status-warn)" stroke-width="2"/><path d="M12 10v5M12 17.5v.5" stroke="var(--rc-status-warn)" stroke-width="2.2" stroke-linecap="round"/>'],
  on_track: ['On track', 'var(--good)', 'var(--rc-tint-good)', 'var(--rc-edge-good)', '<circle cx="12" cy="12" r="10" fill="none" stroke="var(--rc-status-good)" stroke-width="2"/><path d="m7 12 3.5 3.5L17 9" fill="none" stroke="var(--rc-status-good)" stroke-width="2.2"/>'],
  ahead: ['Ahead', 'var(--good)', 'var(--rc-tint-good)', 'var(--rc-edge-good)', '<circle cx="12" cy="12" r="10" fill="none" stroke="var(--rc-status-good)" stroke-width="2"/><path d="M12 7v10M7 12l5-5 5 5" fill="none" stroke="var(--rc-status-good)" stroke-width="2.2"/>'],
  insufficient_data: ['Learning', 'var(--ink2)', 'var(--rc-bg-raised)', 'var(--line)', '<circle cx="12" cy="12" r="10" fill="none" stroke="var(--ink2)" stroke-width="2"/><path d="M12 7v6M12 16v.5" stroke="var(--ink2)" stroke-width="2.2"/>'],
};
// a prediction for the coolest meat probe if the roast keeps resting (VIEW_STATE peak_temp_f): "expected", never "peaked at"
// While the readings are under a safe minimum the safe temperature stays next to it (`said`: the text already has it).
const expectedPeak = (st, said = false) => st.peak_temp_f == null ? '' : ` · expected peak <span class="v">${f0(st.peak_temp_f)}°F</span>`
  + (notYetSafe(st) && !said ? ` · must reach ${f0(st.profile.safe_temp_f)}°F first` : '');
function countTarget(d) {
  const { phase, pt, pull, P, plan } = d;
  switch (phase) {
    case 'setup': return ['Not in the oven yet · est. ' + roastName(plan).toLowerCase(), null, `Pull ~${ampm(pull)} <span>if in now</span>`];
    case 'low_roast': if (pullDue(P)?.since) return ['Pull is due · check the meat', pull, `Due since about <span class="v">${ampm(T(pullDue(P).since))}</span> <span>at</span> ${f0(plan.pull_temp_f)}°F`];
      return ['Pull from oven in', pull, `Pull at <span class="v">${ampm(pull)}</span> <span>at</span> ${f0(plan.pull_temp_f)}°F`];
    case 'rest': if (hasSear(plan)) { const end = restEnd(d.st, pt), r = restOvenText(d.st, end); return [r.label, end, r.line + expectedPeak(d.st)]; }
      return ['Rest ends in', restEnd(d.st, pt), `Resting ${restStyle(plan)} · ` + (d.st.profile?.safe_temp_f ? `check for ${f0(d.st.profile.safe_temp_f)}°F before carving` : 'then carve and serve') + expectedPeak(d.st, true)];
    case 'sear_preheat': return ['Roast back in for the sear in', pt.t.sear, (d.st.rest_oven ? restOvenText(d.st, pt.t.sear).line : `Oven heating to ${f0(plan.sear_oven_f)}°F`) + expectedPeak(d.st)];
    case 'sear': return ['Out of the oven in', pt.t.done ?? T(P.dinner_ready_time), `Searing at ${f0(plan.sear_oven_f)}°F · ${f0(plan.sear_min)} min`];
    case 'done': return ['Served', null, (notYetSafe(d.st) ? `Check for ${f0(d.st.profile.safe_temp_f)}°F before carving` : 'Carve and enjoy')
      + (pt.actual.sear == null ? expectedPeak(d.st, true) : '')];
    default: return ['--', null, '--'];
  }
}
function renderHero(d) {
  const { P, lo, hi, pull, latest, dinner, phase } = d;
  const [lbl, , sub] = countTarget(d);
  $('countL').textContent = lbl;
  $('pullat').innerHTML = sub;
  const showBand = lo != null && hi != null && ['setup', 'low_roast'].includes(phase);
  $('band').classList.toggle('dim', !showBand);
  if (showBand) {
    const a = Math.min(lo, latest ?? lo) - 20 * MIN, b = Math.max(hi, latest ?? hi) + 20 * MIN, x = v => ((v - a) / (b - a) * 100).toFixed(2) + '%';
    $('bandW').textContent = hm(lo) + ' – ' + ampm(hi);
    $('bandbar').innerHTML = `<div class="rng" style="left:${x(lo)};width:calc(${x(hi)} - ${x(lo)})"></div><div class="med" style="left:${x(pull)}"></div>` + (latest != null ? `<div class="ddl" style="left:${x(latest)}" title="Latest pull for on-time dinner"></div>` : '');
    $('bandlab').innerHTML = `<span>${hm(a)}</span>` + (latest != null ? `<span><b style="color:var(--warn)">| ${hm(latest)}</b> latest pull for ${hm(dinner)} dinner</span>` : '<span>no dinner target</span>') + `<span>${hm(b)}</span>`;
  } else { $('bandW').textContent = phase === 'low_roast' || phase === 'setup' ? '--' : 'pulled ' + ampm(d.pt.actual.rest); $('bandbar').innerHTML = ''; $('bandlab').innerHTML = ''; }
  const s = ST[P.status] || ST.insufficient_data;
  const m = P.minutes_vs_target == null ? null : Math.round(Math.abs(P.minutes_vs_target));
  const word = pastPull(pullDue(P)) || s[0] + (m != null && P.status !== 'on_track' && P.status !== 'insufficient_data' ? ' ' + m + ' min' : '');
  const el = $('status'); el.style.background = s[2]; el.style.borderColor = s[3];
  el.classList.toggle('dim', !d.st.prediction);
  el.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${s[4]}</svg><div><b style="color:${s[1]}">${word}</b><span>${dinnerLine(d.st, dinner)}</span></div>`;
}

// ------------------------------------------------------------------ side: alarm, rec, probes, notes, fit
const ICON = {
  warn: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10" fill="none" stroke="var(--rc-status-warn)" stroke-width="2"/><path d="M12 7v6M12 16v.5" stroke="var(--rc-status-warn)" stroke-width="2.4" stroke-linecap="round"/></svg>',
  info: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10" fill="none" stroke="var(--ink3)" stroke-width="2"/><path d="M12 11v6M12 7.5v.5" stroke="var(--ink2)" stroke-width="2.4" stroke-linecap="round"/></svg>',
  alarm: '<svg viewBox="0 0 24 24"><path d="M12 3 2 21h20L12 3z" fill="var(--rc-status-crit)"/><path d="M12 10v5M12 17.5v.5" stroke="var(--rc-text-on-crit)" stroke-width="2.4" stroke-linecap="round"/></svg>',
};
function recentNotices() { return V.notices.filter(n => Date.now() - n.rx < 15 * 60000); }
// countdown card, below the band: alarms, the recommendation (or the status when there is none)
// and warn/alarm notes as one-line annunciators; info notes only go to the log ticker
function renderAdvice(d) {
  const { P, st } = d;
  const alarms = (P.notes || []).filter(n => noteLevel(n) === 'alarm').map(a => `<b>${esc(a)}</b>`)
    .concat(recentNotices().filter(n => n.level === 'alarm' && !n.relink).map(n => `<b>${noticeHtml(n)}</b>`))
    .concat(relinkQuestions(st).map(q => `<b class="ask">${esc(q.text)}${relinkButtons(q, st.can_control)}</b>`));
  $('alarm').innerHTML = alarms.length ? `<div class="alarmcard">${alarms.join('')}</div>` : '';
  const r = P.recommendation;
  const recKey = r ? r.action + '|' + r.oven_setpoint_f : '';
  const showRec = !!r && recKey !== dismissedRec;
  if (showRec) {
    const keep = /^keep\b/i.test(r.action) || (st.oven_setpoint_f != null && r.oven_setpoint_f === st.oven_setpoint_f && st.phase !== 'setup');
    let btn = '';
    if (st.can_control) {
      if (st.phase === 'setup') btn = `<button class="pri" data-act="in" data-sp="${r.oven_setpoint_f}">Roast is in · oven on ${f0(r.oven_setpoint_f)}°F</button>`;
      else if (!keep) btn = `<button class="pri" data-act="sp" data-sp="${r.oven_setpoint_f}">Done, oven at ${f0(r.oven_setpoint_f)}°F</button>`;
      btn += `<button data-act="dismiss">Dismiss</button>`;
    }
    const rec = $('rec'); rec.hidden = false; rec.className = 'rec' + (keep ? ' info' : '');
    rec.innerHTML = `<div class="a"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 2 21h20L12 3z" fill="${keep ? 'var(--rc-status-info)' : 'var(--rc-status-warn)'}"/><path d="M12 10v5M12 17.5v.5" stroke="var(--rc-text-on-warn)" stroke-width="2.4" stroke-linecap="round"/></svg>${esc(r.action)}</div><p title="${esc(r.reason)}">${esc(r.reason)}</p>${r.gray_band_note ? `<p class="gb" title="${esc(r.gray_band_note)}">Trade-off: ${esc(r.gray_band_note)}</p>` : ''}${btn ? `<div class="btns">${btn}</div>` : ''}`;
  } else { $('rec').hidden = true; $('rec').innerHTML = ''; }
  $('status').hidden = showRec;
  const warn = warnNotes(P.notes, 3);
  const lines = warn;   // server warnings show as banners (banners.js), not here as well
  $('notes').innerHTML = lines.map(n => `<div class="note warn" title="${esc(n)}">${ICON.warn}<span>${esc(n)}</span></div>`).join('');
}

// ------------------------------------------------------------------ roast: 3D viewer or 2D stand-in
const FACE = 'M118,300 C96,238 118,168 190,148 C252,130 334,140 362,190 C388,232 382,292 350,322 C300,348 168,348 118,300 Z';
function renderRoast2D(d, prof) {
  const cx = 248, cy = 258, N = 34, DX = 232, DY = -74;
  let s = `<defs><linearGradient id="ext" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#a5673d"/><stop offset=".55" stop-color="#7a4425"/><stop offset="1" stop-color="#4c2814"/></linearGradient>
  <radialGradient id="bone" cx=".4" cy=".35"><stop offset="0" stop-color="#f4ead6"/><stop offset="1" stop-color="#c9b48f"/></radialGradient></defs>
  <ellipse cx="370" cy="352" rx="270" ry="40" fill="#000" opacity=".35"/><path d="M90 352 L560 352 L640 300" stroke="var(--line)" stroke-width="3" fill="none" opacity=".6"/>`;
  const ribs = d.roast.ribs || 4, bonesAt = Array.from({ length: ribs }, (_, i) => Math.round(30 - i * 24 / Math.max(1, ribs - 1)));
  for (let i = N; i >= 0; i--) {
    const f = i / N;
    s += `<path d="${FACE}" fill="url(#ext)" transform="translate(${(DX * f).toFixed(1)},${(DY * f).toFixed(1)})"/>`;
    if (bonesAt.includes(i) && d.roast.bone_in !== false) { const x = 338 + DX * f, y = 318 + DY * f; s += `<path d="M${x},${y} q18,10 22,34 q2,10 -8,10 q-9,0 -10,-9 q-4,-18 -18,-26 z" fill="url(#bone)" stroke="#8a7656" stroke-width="1"/>`; }
  }
  s += `<path d="M190,148 C252,130 334,140 362,190" transform="translate(${DX},${DY})" stroke="#c98a5a" stroke-width="3" fill="none" opacity=".5"/>`;
  const RINGS = 48;
  for (let k = 0; k <= RINGS; k++) { const dd = k / RINGS, sc = Math.max(0.015, 1 - dd); s += `<path d="${FACE}" fill="${prof.length ? heat(profileAt(prof, dd), colorStops) : '#3a2a2e'}" transform="translate(${cx},${cy}) scale(${sc.toFixed(3)}) translate(${-cx},${-cy})"/>`; }
  s += `<path d="${FACE}" fill="none" stroke="#5a2f17" stroke-width="6"/><path d="M150,222 C190,182 262,170 322,184" fill="none" stroke="#f1dcc0" stroke-width="2.5" opacity=".45"/>`;
  if (d.roast.bone_in !== false) s += `<ellipse cx="332" cy="300" rx="24" ry="15" fill="url(#bone)" stroke="#8a7656"/><ellipse cx="332" cy="300" rx="8" ry="5" fill="#b98a7a" opacity=".6"/>`;
  const tips = [[cx, cy, cx - 70], [cx + 46, cy - 40, cx + 86], [cx - 50, cy + 20, cx - 150]];
  d.meat.slice(0, 3).forEach((p, i) => {
    const [x, y, lx] = tips[i];
    s += `<line x1="${lx}" y1="44" x2="${x}" y2="${y}" stroke="var(--ink2)" stroke-width="3" stroke-linecap="round"/><circle cx="${x}" cy="${y}" r="7" fill="${d.col[p.probe_id]}" stroke="var(--rc-bg-page)" stroke-width="2.5"/><text x="${lx}" y="34" text-anchor="middle" font-size="24" font-weight="600" fill="var(--rc-text-hi)">${esc(p.label || p.probe_id)} ${f1(d.lastOf(p.probe_id))}°</text>`;
  });
  $('roastSvg').innerHTML = s;
}
function renderLegend() {
  const st = colorStops, a = st[0][0], b = st[st.length - 1][0];
  const grad = 'linear-gradient(0deg,' + st.map(([f, c]) => `${c} ${((f - a) / (b - a) * 100).toFixed(0)}%`).join(',') + ')';
  const ticks = [b, Math.round((a + b) / 2), a];
  $('legend3d').innerHTML = `<i class="bar" style="background:${grad}"></i><span class="ticks">${ticks.map(t => `<span>${t}°F</span>`).join('')}</span>`;
}
function renderRoast(d, full) {
  const { P, roast, plan } = d;
  let prof = (P.profile || []).slice().sort((a, b) => a[0] - b[0]), held = false;
  // after the pull the engine stops publishing a profile: keep showing the last one (per cook,
  // survives a reload) instead of letting the cut face drop to the 38 °F default
  // Depth fractions are fractions of the model's effective radius, not of girth / 2π: a tape taken
  // over bones or around a flat cut makes girth / 2π too big and the "1 IN" figure too hot (#122).
  // The radius is kept with the held profile, since a prediction after the pull has no fitted radius.
  const pkey = 'roastProfile:' + (d.st.cook_id || ''), rkey = pkey + ':radius';
  let radius = +(P.fitted_params || {}).effective_radius_in || 0;
  if (prof.length) { if (renderRoast.saved !== P.computed_at) { renderRoast.saved = P.computed_at; try { localStorage.setItem(pkey, JSON.stringify(prof)); if (radius) localStorage.setItem(rkey, String(radius)); } catch (e) { /* full */ } } }
  else { try { prof = JSON.parse(localStorage.getItem(pkey) || '[]'); held = prof.length > 0; radius = +localStorage.getItem(rkey) || 0; } catch (e) { prof = []; } }
  if (!(radius > 0)) radius = (roast.girth_in || 20) / (2 * Math.PI);   // no fit yet: the tape is all there is
  const pt = plan.pull_temp_f;
  // compact depth figures (overlay, top-left of the 3D view): surface -> center strip + numbers
  if (prof.length) {
    const showGray = (pt == null || pt < 145) && !d.st.profile?.safe_temp_f;   // beef only: same rule as planner.shows_gray_band, from the cut
    const gray = prof.filter(([, t]) => t >= 140).pop();
    $('figs').innerHTML = `<i class="g" style="background:linear-gradient(90deg,${prof.map(([dd, t]) => heat(t, colorStops) + ' ' + (dd * 100).toFixed(0) + '%').join(',')})"></i>`
      + (held ? '<span>LAST MODEL</span>' : '') + `<span>SURF <b>${f0(prof[0][1])}°</b></span>${showGray ? `<span>GRAY&gt;140° <b>${gray ? (gray[0] * radius).toFixed(1) : '0'} in</b></span>` : ''}<span>1 IN <b>${f0(profileAt(prof, 1 / radius))}°</b></span><span>CTR <b>${f1(prof[prof.length - 1][1])}°</b></span>`;
  } else $('figs').innerHTML = '<span>NO TEMPERATURE PROFILE YET</span>';
  const key = (P.computed_at || '') + d.meat.map(p => d.lastOf(p.probe_id)).join(',') + (viewer ? 'v' : '');
  if (!viewer && key !== lastProfileKey) { lastProfileKey = key; renderRoast2D(d, prof); }
  if (viewer) {
    try {
      const probes = d.probes.map(p => ({ ...p, temp_f: d.lastOf(p.probe_id), color: d.col[p.probe_id] }));
      if (full) viewer.update({ roast: { length_in: roast.length_in, girth_in: roast.girth_in }, profile: prof, pullTempF: pt, phase: d.phase, probes,
        cookId: d.st.cook_id, phaseNames: { ...PHASE_NAME, low_roast: roastName(plan) }, ovenCook: Object.values(plan.cookers || {}).every(c => (d.st.cookers?.[c] ? d.st.cookers[c].kind === 'oven' : /oven/i.test(c))) });
      else viewer.update({ probes });
      // a sensor sweep when a fresh prediction lands (at most every 2 min of wall time)
      if (full && P.computed_at && P.computed_at !== renderRoast.lastScan && Date.now() - (renderRoast.scanAt || 0) > 120000) { renderRoast.lastScan = P.computed_at; renderRoast.scanAt = Date.now(); viewer.scan && viewer.scan(); }
    } catch (e) { console.error('roast3d update failed', e); }
  }
}
// keep the roast clear of the figures overlay (top-left) and the legend/tag (bottom)
const viewPad = () => ({ top: $('figs').offsetHeight + 4, bottom: Math.round($('tag3d').offsetHeight * .5) });
const fitView = () => { if (viewer) try { viewer.setPadding(viewPad()); viewer.resize(); } catch (e) { /* ignore */ } };
new ResizeObserver(fitView).observe($('view'));
$('view').addEventListener('click', () => viewer && viewer.inspect && viewer.inspect());
// Show a look (looks.js). One load runs at a time; if the look changes meanwhile, the latest one is loaded next.
async function setLook(next) {
  if (next === look) return;
  look = next;
  if (loading) return;
  loading = true;
  try { for (let cur = null; cur !== look;) { cur = look; await load3D(cur); } } finally { loading = false; }
}
// What the roast view shows: 'load' (a spinner), '2d' or '3d'. The 2D stand-in is only for a 3D view that fails or
// takes very long: showing it on every load made it flash before the model.
const SHOW_2D_AFTER_MS = 10000;
function showView(what, tag = '') {
  $('load3d').hidden = what !== 'load';
  $('roastSvg').style.display = what === '2d' ? '' : 'none';
  $('tag3d').hidden = !tag;
  $('tag3d').textContent = tag;
}
const TAG_3D = '3D THERMAL CUTAWAY · TAP TO INSPECT';
async function load3D(files) {
  if (viewer) {   // another cook's look: the spinner until the new one is ready
    viewer.dispose(); viewer = null; $('view').querySelector('.host3d').remove(); lastProfileKey = '';
  }
  showView('load');
  const slow = setTimeout(() => showView('2d', '2D STAND-IN · 3D LOADING'), SHOW_2D_AFTER_MS);
  const host = document.createElement('div'); host.className = 'host3d';
  try {
    const m = await import('/roast3d/roast3d.js');
    $('view').appendChild(host);
    viewer = await m.createRoastViewer(host, { ...files, twine: 'none', autoInspect: 3, padding: viewPad(),
      onTransition: on => showView('3d', on ? 'PHASE CHANGE · TAP OR ESC TO SKIP' : TAG_3D) });
    clearTimeout(slow);
    showView('3d', TAG_3D);
    const cs = viewer.colorScale;
    if (cs && cs.stops && cs.stops.length > 1) colorStops = cs.stops.map(s => [s.f, s.color]);
  } catch (e) {
    console.warn('3D viewer unavailable, using the 2D stand-in:', e && e.message);
    clearTimeout(slow);
    viewer = null; host.remove();
    showView('2d', '2D STAND-IN · 3D MODULE OFFLINE');
  }
  renderLegend();
  if (V.state && V.state.cook_id) { lastProfileKey = ''; renderRoast(derive(), true); }
  fitView();
}

// ------------------------------------------------------------------ temperature chart
// The normal chart fits the meat axis to the last hour and the pull temperature; the larger chart shows the whole cook (#127).
let bigChart = false, axisWas = null;   // axisWas: the axis on screen { key, range }, so that it only moves in steps
function drawT() {
  if (!V.state || !V.state.cook_id) return;
  const d = derive(), { P, plan, pull, lo, hi, dinner, pt, inAt, now, meat, amb, col } = d;
  const svg = $('tsvg'), W = svg.clientWidth, H = svg.clientHeight;
  if (!W || !H) return;
  const fs = Math.max(14, Math.min(W / 55, H / 16));
  // oven air gets a short strip on top (2 ticks); the meat plot gets the rest. Labels sit in the
  // plot (direct labeling), so the right margin only needs room for the end dots.
  const L = fs * 3.2, Rt = fs * 1.2, top = 4, ovenH = Math.max(fs * 2.4, H * 0.17), gap = fs * 2.6, bot = fs * 1.8;   // gap: two rows of marker labels
  const tw = (str, k = 1) => str.length * fs * k * .56;   // approx text width
  const allT = Object.values(V.series).flatMap(s => s.length ? [s[0][0]] : []);
  const start = inAt ?? (allT.length ? Math.min(...allT) : now);
  const t0 = start - 15 * MIN;
  const t1 = Math.max(now + 30 * MIN, dinner ?? 0, hi ?? 0, pt.t.done ?? 0, readyTime(d.st) ?? 0) + 25 * MIN;
  const x = v => L + (v - t0) / (t1 - t0) * (W - L - Rt);
  const meatS = meat.map(p => V.series[p.probe_id] || []), ovenS = amb.map(p => V.series[p.probe_id] || []);
  // an hour back from the newest meat reading, so the axis holds still when every probe goes quiet
  const newest = Math.max(...meatS.map(s => s.length ? s[s.length - 1][0] : -Infinity));
  const from = Math.max(t0, bigChart ? t0 : newest - 60 * MIN), axisKey = d.st.cook_id + '|' + bigChart;
  axisWas = { key: axisKey, range: meatAxis(meatS.flatMap(s => axisTemps(s, from)), plan.pull_temp_f, axisWas?.key === axisKey ? axisWas.range : null) };
  const [yBot, yTop] = axisWas.range;
  const oVals = ovenS.flatMap(s => s.map(p => p[1])).concat([d.st.oven_setpoint_f ?? 250]);
  // strip floor near the cooking range (the cold-oven ramp is clipped at the bottom edge)
  const oLo = Math.min(150, Math.floor(((d.st.oven_setpoint_f ?? 250) - 100) / 50) * 50), oHi = Math.max(300, Math.ceil((Math.max(...oVals) + 10) / 50) * 50);
  const yo = v => top + (oHi - Math.max(oLo, v)) / (oHi - oLo) * ovenH;
  const mTop = top + ovenH + gap, mH = H - mTop - bot;
  const y = v => mTop + (yTop - v) / (yTop - yBot) * mH;
  const cut = (s) => s.filter(p => p[0] >= t0 && p[0] <= t1);
  const onAxis = v => v >= yBot && v <= yTop;
  const edgeY = v => y(Math.max(yBot, Math.min(yTop, v)));   // a newest reading that jumped off the axis: its dot waits at the edge
  // lines that leave the axis stop at its edge
  let s = `<defs><clipPath id="meatClip"><rect x="${L}" y="${mTop}" width="${W - L}" height="${mH}"/></clipPath></defs>`;
  const vStep = gridStep(mH / (yTop - yBot), fs * 1.5);
  for (let v = Math.ceil(yBot / vStep) * vStep; v <= yTop; v += vStep) s += `<line x1="${L}" x2="${W - Rt}" y1="${y(v)}" y2="${y(v)}" stroke="${C('--grid')}"/><text x="${L - 6}" y="${y(v) + fs * .35}" text-anchor="end" fill="${C('--ink3')}" font-size="${fs}">${v}°</text>`;
  for (const v of [oLo, oHi]) s += `<line x1="${L}" x2="${W - Rt}" y1="${yo(v)}" y2="${yo(v)}" stroke="${C('--grid')}"/><text x="${L - 6}" y="${yo(v) + fs * .35}" text-anchor="end" fill="${C('--ink3')}" font-size="${fs * .85}">${Math.round(v)}°</text>`;
  const hh = new Date(t0); hh.setMinutes(0, 0, 0);
  const step = x(7200000) - x(0) < fs * 7 ? 7200000 : 3600000;
  for (let v = hh.getTime() + 3600000; v <= t1; v += step) s += `<line x1="${x(v)}" x2="${x(v)}" y1="${top}" y2="${H - bot}" stroke="${C('--grid')}"/><text x="${x(v)}" y="${H - bot + fs * 1.2}" text-anchor="middle" fill="${C('--ink3')}" font-size="${fs}">${hm(v)}</text>`;
  // post-pull phases (shaded): actual or planned
  const rEnd = restEnd(d.st, pt), pre0 = pt.t.sear_preheat != null && rEnd != null ? Math.max(pt.t.sear_preheat, rEnd) : pt.t.sear_preheat;
  const ph = [['Rest', pt.t.rest, rEnd], ['Preheat', pre0, pt.t.sear], ['Sear', pt.t.sear, pt.t.done]].filter(p => p[1] != null && p[2] != null && p[2] > p[1]);
  ph.forEach(([, a, b], i) => { s += `<rect x="${x(a)}" y="${mTop}" width="${Math.max(0, x(b) - x(a) - 1)}" height="${mH}" fill="var(--rc-text-hi)" opacity="${.025 + i * .02}"/>`; });
  const pT = plan.pull_temp_f;
  // pull-temp label under the line at the left edge (early times: the curves are still low there)
  // (over the line when the axis ends close below it, late in a rest)
  const pullY = y(pT) + (mTop + mH - y(pT) < fs * 2.8 ? -fs * .45 : fs * 1.25);
  if (pT != null) s += `<line x1="${L}" x2="${W - Rt}" y1="${y(pT)}" y2="${y(pT)}" stroke="var(--rc-status-crit-solid)" stroke-width="2"/><text x="${L + 6}" y="${pullY}" fill="${C('--ink')}" font-size="${fs}" font-weight="600" class="lb">Pull ${f0(pT)}°F</text>`;
  // forecast + pull-time range cone (median curve time-scaled to pull_time_lo / hi)
  const fc = (P.core_forecast || []).map(([t, v]) => [T(t), v]);
  if (d.phase === 'low_roast' && fc.length > 1 && pull != null && lo != null && hi != null && pull > fc[0][0]) {
    const n0 = fc[0][0], sc = k => fc.map(([t, v]) => [n0 + (t - n0) * k, v]);
    const cone = sc((lo - n0) / (pull - n0)).concat(sc((hi - n0) / (pull - n0)).reverse());
    s += `<path clip-path="url(#meatClip)" d="${line(cone, x, y)}Z" fill="${C('--ink')}" opacity=".14"/>`;
    s += `<path clip-path="url(#meatClip)" d="${line(fc, x, y)}" fill="none" stroke="${C('--ink')}" stroke-width="2" stroke-dasharray="6 5"/>`;
    s += `<rect x="${x(lo)}" y="${y(pT) - 5}" width="${Math.max(2, x(hi) - x(lo))}" height="10" rx="3" fill="var(--rc-status-crit-solid)" opacity=".45"/>`;
  }
  // oven: set-point steps + air trace
  const sps = (d.st.events || []).filter(e => e.oven_setpoint_f != null || ['rest', 'done'].includes(e.phase)).map(e => [T(e.t), e.oven_setpoint_f]);
  sps.forEach(([t, sp], i) => { if (sp == null) return; const e = i + 1 < sps.length ? sps[i + 1][0] : (d.phase === 'low_roast' ? Math.max(now, pull ?? now) : now); s += `<line x1="${x(t)}" x2="${x(Math.min(e, t1))}" y1="${yo(Math.min(oHi, sp))}" y2="${yo(Math.min(oHi, sp))}" stroke="${C('--ink3')}" stroke-dasharray="2 4"/>`; });
  ovenS.forEach(sr => { s += `<path d="${line(cut(sr), x, yo)}" fill="none" stroke="${C('--oven')}" stroke-width="2" stroke-linejoin="round"/>`; });
  meatS.map((sr, i) => [sr, i]).reverse().forEach(([sr, i]) => { s += `<path class="meatline" clip-path="url(#meatClip)" d="${line(cut(sr), x, y)}" fill="none" stroke="${col[meat[i].probe_id]}" stroke-width="${i ? 2 : 2.5}" stroke-linejoin="round"/>`; });
  // the lines start below the axis: say where the rest of them is, if there is room left of where they come in
  const early = meatS.flatMap(sr => steady(cut(sr))), seen = early.filter(p => onAxis(p[1])).map(p => p[0]), more = 'Earlier: expand';
  const crowded = pT != null && mTop + mH - y(pT) < fs * 1.5;   // the pull line and its label are down there
  if (!bigChart && !crowded && early.some(p => p[1] < yBot) && x(Math.min(...seen, now)) > L + 12 + tw(more, .85)) s += `<text class="lb" id="earlier" x="${L + 6}" y="${mTop + mH - fs * .5}" fill="${C('--ink3')}" font-size="${fs * .85}">${more}</text>`;
  // now + dinner markers
  // markers; their labels go in two rows above the meat plot, each placed left of its marker
  // (right if there is no room), taking the first row where it doesn't overlap another label
  s += `<line x1="${x(now)}" x2="${x(now)}" y1="${top}" y2="${H - bot}" stroke="${C('--ink')}" stroke-width="1.5"/>`;
  if (dinner != null) s += `<line x1="${x(dinner)}" x2="${x(dinner)}" y1="${top}" y2="${H - bot}" stroke="${C('--warn')}" stroke-width="2"/>`;
  const band = [[`Now ${hm(now)}`, x(now), C('--ink')]];
  if (d.phase === 'low_roast' && pull != null && pT != null) band.push([`Pull ${hm(pull)}` + (lo != null && hi != null ? ` (${hm(lo)}–${hm(hi)})` : ''), x(pull), C('--ink')]);
  if (dinner != null) band.push([`Dinner ${hm(dinner)}`, x(dinner), C('--warn')]);
  const rows = [[], []];
  for (const [txt, mx, c] of band) {
    const w = tw(txt);
    const opts = [[mx - 6 - w, 'end', mx - 6], [mx + 6, 'start', mx + 6]].filter(o => o[0] >= L + 2 && o[0] + w <= W - 2);
    let placed = false;
    for (let r = 0; r < 2 && !placed; r++) for (const [x0, anc, tx] of opts) {
      if (rows[r].some(([a, b]) => x0 < b + 10 && x0 + w > a - 10)) continue;
      rows[r].push([x0, x0 + w]); placed = true;
      s += `<text class="lb" x="${tx}" y="${mTop - gap + fs * (r ? 2.25 : 1.1)}" text-anchor="${anc}" fill="${c}" font-size="${fs}" font-weight="600">${esc(txt)}</text>`;
      break;
    }
  }
  ph.forEach(([n, a, b]) => { if (x(b) - x(a) > fs * 3) s += `<text x="${(x(a) + x(b)) / 2}" y="${mTop + mH - fs * .5}" text-anchor="middle" fill="${C('--ink3')}" font-size="${fs * .85}">${n}</text>`; });
  // end dots + direct labels
  meatS.forEach((sr, i) => { const e = sr[sr.length - 1]; if (e && (onAxis(e[1]) || e[0] >= from)) s += `<circle cx="${x(e[0])}" cy="${edgeY(e[1])}" r="5" fill="${col[meat[i].probe_id]}" stroke="${C('--panel')}" stroke-width="2"/>`; });
  // forecast pull: dot on the pull line (its label is in the band above)
  if (d.phase === 'low_roast' && pull != null && pT != null) {
    s += `<circle cx="${x(pull)}" cy="${y(pT)}" r="6" fill="${C('--ink')}" stroke="${C('--panel')}" stroke-width="2"/>`;
  }
  const ov = ovenS[0] && ovenS[0][ovenS[0].length - 1];
  if (ov && x(ov[0]) + 8 + tw('000°', .85) < W) s += `<text x="${x(ov[0]) + 8}" y="${yo(ov[1]) + fs * .35}" fill="${C('--oven')}" font-size="${fs * .85}" font-weight="600">${f0(ov[1])}°</text>`;
  // after the pull: the core's current value at the end of its line
  if (meatS[0] && meatS[0].length && !(d.phase === 'low_roast' && pull != null)) { const e = meatS[0][meatS[0].length - 1]; s += `<text class="lb" x="${x(e[0]) + 10}" y="${Math.max(mTop + fs * .9, edgeY(e[1]) - 8)}" fill="${C('--ink')}" font-size="${fs}" font-weight="600">Core ${f0(e[1])}°</text>`; }
  s += `<g id="xh" visibility="hidden"><line id="xhl" y1="${top}" y2="${H - bot}" stroke="${C('--ink2')}"/></g>`;
  svg.innerHTML = s;
  const cap = t => t.charAt(0).toUpperCase() + t.slice(1);
  $('tlegend').innerHTML = meat.map(p => `<span><i style="background:${col[p.probe_id]}"></i>${d.coreP && p.probe_id === d.coreP.probe_id ? 'Core' : esc(cap(p.label || p.probe_id))}</span>`).join('') + `<span><i style="background:repeating-linear-gradient(90deg,var(--ink) 0 5px,transparent 5px 8px)"></i>Forecast</span><span><i style="background:var(--oven)"></i>Oven</span>`;
  const tip = $('tip');
  const near = (ser, tv) => ser.length ? ser.reduce((b, p) => Math.abs(p[0] - tv) < Math.abs(b[0] - tv) ? p : b) : null;
  svg.onpointermove = e => {
    const r = svg.getBoundingClientRect(), px = e.clientX - r.left;
    const tv = t0 + (px - L) / (W - L - Rt) * (t1 - t0);
    if (px < L || px > W - Rt) { $('xh').setAttribute('visibility', 'hidden'); tip.style.display = 'none'; return; }
    $('xh').setAttribute('visibility', 'visible'); $('xhl').setAttribute('x1', px); $('xhl').setAttribute('x2', px);
    let html;
    if (tv <= now) html = `<b>${ampm(tv)}</b><br>` + meat.map((p, i) => { const n = near(meatS[i], tv); return `${esc(p.label || p.probe_id)} ${n ? f1(n[1]) : '--'}°`; }).join(' · ') + (ovenS[0] ? `<br>Oven ${f0((near(ovenS[0], tv) || [0, null])[1])}°` : '');
    else if (fc.length && pull != null && tv <= pull) { const f = near(fc, tv); html = `<b>${ampm(f[0])}</b> forecast<br>Core ${f1(f[1])}°F`; }
    else html = `<b>${ampm(tv)}</b><br>After pull: ${hasSear(plan) ? 'rest, preheat, sear' : 'rest'}`;
    tip.innerHTML = html; tip.style.display = 'block';
    tip.style.left = Math.min(px + 12, W - tip.offsetWidth) + 'px'; tip.style.top = (e.clientY - r.top + 12) + 'px';
  };
  svg.onpointerleave = () => { $('xh').setAttribute('visibility', 'hidden'); tip.style.display = 'none'; };
}
// The larger chart takes the place of the roast and the forecast history. The countdown card, with its alarms, stays as
// it is, and nothing opens on top of the page, so focus never leaves the button.
function setBigChart(on) {
  bigChart = on;
  document.querySelector('.app').classList.toggle('bigchart', on);
  const b = $('bigBtn');   // the chevron points down to expand and flips up to shrink (CSS, on aria-pressed)
  b.setAttribute('aria-pressed', on);
  b.title = on ? 'Back to the normal chart (Escape)' : 'Larger chart of the whole cook';
  $('tip').style.display = 'none';
  drawT(); drawE();
}
$('bigBtn').onclick = () => setBigChart(!bigChart);
// Escape closes what is on top first. On window, to look before the other Escape handlers close theirs.
// With nothing open it skips a phase-change clip, and focus stays where it is.
window.addEventListener('keydown', e => {
  if (e.key !== 'Escape' || document.querySelector('.drawer.open, .modal:not([hidden]), dialog[open], .set-wrap:not([hidden]), .banners:focus-within .banner-more[aria-expanded=true]')) return;
  if (bigChart) { setBigChart(false); $('bigBtn').focus(); } else if (viewer && viewer.transition) viewer.skipTransition();
}, true);

// ------------------------------------------------------------------ pull ETA convergence
function drawE() {
  if (!V.state || !V.state.cook_id) return;
  const d = derive(), { P, latest } = d;
  const svg = $('esvg'), W = svg.clientWidth, H = svg.clientHeight;
  if (!W || !H) return;
  const h = (d.st.prediction_history || []).filter(p => p.pull_time && p.pull_time_lo && p.pull_time_hi).map(p => [T(p.computed_at), T(p.pull_time), T(p.pull_time_lo), T(p.pull_time_hi)]);
  if (d.phase === 'low_roast' && P.pull_time && P.pull_time_lo && P.pull_time_hi && (!h.length || T(P.computed_at) > h[h.length - 1][0])) h.push([T(P.computed_at), d.pull, d.lo, d.hi]);
  const fs = Math.max(14, Math.min(W / 24, H / 14));
  if (h.length < 2) { svg.innerHTML = `<text x="${W / 2}" y="${H / 2}" text-anchor="middle" fill="${C('--ink3')}" font-size="${fs}">Collecting forecasts…</text>`; $('convS').textContent = '80% window'; return; }
  const L = fs * 3.4, Rt = fs * 4.6, top = fs * .6, bot = fs * 1.7;
  const ta = h[0][0], tb = h[h.length - 1][0];
  const ya = Math.min(...h.map(p => p[2])) - 5 * MIN, yb = Math.max(...h.map(p => p[3]), latest ?? 0) + 5 * MIN;
  const x = v => L + (v - ta) / (tb - ta || 1) * (W - L - Rt);
  const y = v => top + (yb - v) / (yb - ya) * (H - top - bot);
  let s = '';
  const span = yb - ya, stepY = span > 6 * 3600000 ? 120 * MIN : span > 3 * 3600000 ? 60 * MIN : 30 * MIN;
  const st = new Date(ya); st.setMinutes(Math.ceil(st.getMinutes() / 30) * 30, 0, 0);
  for (let v = st.getTime(); v <= yb; v += stepY) s += `<line x1="${L}" x2="${W - Rt}" y1="${y(v)}" y2="${y(v)}" stroke="${C('--grid')}"/><text x="${L - 6}" y="${y(v) + fs * .35}" text-anchor="end" fill="${C('--ink3')}" font-size="${fs}">${hm(v)}</text>`;
  const sx = tb - ta > 3 * 3600000 ? 120 * MIN : 60 * MIN;
  for (let v = ta; v <= tb; v += sx) s += `<text x="${x(v)}" y="${H - bot + fs * 1.2}" text-anchor="middle" fill="${C('--ink3')}" font-size="${fs}">${hm(v)}</text>`;
  s += `<path d="${line(h.map(p => [p[0], p[2]]), x, y)}${line(h.map(p => [p[0], p[3]]).reverse(), x, y).replace('M', 'L')}Z" fill="${C('--p1')}" opacity=".22"/>`;
  s += `<path d="${line(h.map(p => [p[0], p[1]]), x, y)}" fill="none" stroke="${C('--p1')}" stroke-width="2"/>`;
  const e = h[h.length - 1];
  // right-margin labels: the current pull time (one line) and the latest pull (two lines) are
  // stacked without overlapping, each kept as close as possible to its own line
  const labs = [{ c: y(e[1]), h: fs * 1.25, svg: c => `<text x="${W - Rt + 6}" y="${c + fs * .36}" fill="${C('--ink')}" font-size="${fs}" font-weight="600">${hm(e[1])}</text>` }];
  if (latest != null && latest >= ya && latest <= yb) {
    s += `<line x1="${L}" x2="${W - Rt}" y1="${y(latest)}" y2="${y(latest)}" stroke="${C('--warn')}" stroke-width="1.5"/>`;
    labs.push({ c: y(latest), h: fs * 2.1, svg: c => `<text x="${W - Rt + 6}" y="${c - fs * .2}" fill="${C('--warn')}" font-size="${fs * .9}">Latest</text><text x="${W - Rt + 6}" y="${c + fs * .8}" fill="${C('--ink2')}" font-size="${fs * .9}">${hm(latest)}</text>` });
  }
  labs.sort((a, b) => a.c - b.c);
  if (labs.length === 2) {
    const need = (labs[0].h + labs[1].h) / 2 + fs * .2, gap = labs[1].c - labs[0].c;
    if (gap < need) { const m = (labs[0].c + labs[1].c) / 2; labs[0].c = m - need / 2; labs[1].c = m + need / 2; }
    const lo = top + labs[0].h / 2; if (labs[0].c < lo) { labs[1].c += lo - labs[0].c; labs[0].c = lo; }
    const hi = H - bot - labs[1].h / 2; if (labs[1].c > hi) { labs[0].c -= labs[1].c - hi; labs[1].c = hi; }
  }
  s += `<circle cx="${x(e[0])}" cy="${y(e[1])}" r="5" fill="${C('--p1')}" stroke="${C('--panel')}" stroke-width="2"/>` + labs.map(l => l.svg(l.c)).join('');
  s += `<text x="${x(h[0][0]) + 4}" y="${y(h[0][3]) - 6}" fill="${C('--ink3')}" font-size="${fs * .85}">±${Math.round((h[0][3] - h[0][2]) / 2 / MIN)} min</text>`;
  svg.innerHTML = s;
  $('convS').textContent = '80% ±' + Math.round((e[3] - e[2]) / 2 / MIN) + ' min';
}

// ------------------------------------------------------------------ phase timeline
function renderTimeline(d) {
  const { pt, now, dinner, phase, plan } = d;
  const t = pt.t;
  const inAt = t.low_roast ?? Math.max(now, t.setup ?? now);
  const pull = t.rest ?? (d.pull != null && phase === 'setup' ? inAt + (d.pull - T(d.P.computed_at || d.st.now)) : d.pull);
  const seared = hasSear(plan);
  const rest = !seared ? t.done ?? null : pull != null ? Math.max(t.sear_preheat ?? 0, Math.min(pull + (plan.rest_min ?? 30) * MIN, t.sear ?? Infinity)) : null;
  const sear = !seared ? null : t.sear ?? (pull != null ? pull + Math.max(plan.rest_min ?? 30, plan.sear_preheat_min ?? 15) * MIN : null);
  const done = t.done ?? (sear != null ? sear + (plan.sear_min ?? 10) * MIN : null);
  const setupT = t.setup ?? inAt - 15 * MIN;
  const raw = [['setup', 'Setup', setupT, inAt], ['low_roast', roastName(plan), inAt, pull], ['rest', 'Rest', pull, rest], ['sear_preheat', 'Preheat', rest, sear], ['sear', 'Sear', sear, done], ['done', 'Served', done, done != null ? done + 12 * MIN : null]];
  const segs = raw.filter(g => g[2] != null && g[3] != null && g[3] > g[2]);
  const cur = PHASES.indexOf(phase);
  const mark = (v, cls, label) => { const i = segs.findIndex(g => v >= g[2] && v < g[3]); return i < 0 ? null : [i, `<div class="tlmark ${cls}" style="left:${((v - segs[i][2]) / (segs[i][3] - segs[i][2]) * 100).toFixed(1)}%"><b>${label}</b></div>`]; };
  const marks = [mark(now, '', 'Now ' + hm(now)), dinner != null ? mark(dinner, 'ddl', 'Target ' + hm(dinner)) : null].filter(Boolean);
  $('tl').innerHTML = segs.map(([k, n, s0, s1], i) => {
    const pi = PHASES.indexOf(k), c = pi < cur ? 'done' : pi === cur ? 'now' : '';
    const fill = c === 'now' ? `<i class="fill" style="width:${Math.max(0, Math.min(100, (now - s0) / (s1 - s0) * 100)).toFixed(1)}%"></i>` : '';
    return `<div class="seg ${c}" style="flex:${s1 - s0} 1 0" title="${n} ${hm(s0)}–${hm(s1)}">${fill}<span>${n}<em>${hm(s0)}</em></span>${marks.filter(m => m[0] === i).map(m => m[1]).join('')}</div>`;
  }).join('');
  $('tlS').textContent = (t.low_roast != null ? 'In the oven ' + ampm(t.low_roast) : 'Not in the oven yet') + ' · ready ' + ampm(done);
}

// ------------------------------------------------------------------ system log ticker
function renderLog(d) {
  const { st, P, now } = d, E = [];
  for (const e of st.events || []) {
    const t = T(e.t), n = (e.note || '').toLowerCase();
    if (n === 'door') E.push([t, 'OVEN', 'w:door opened · heat loss logged']);
    else if (n === 'setpoint') E.push([t, 'OVEN', `set point -> ${f0(e.oven_setpoint_f)} F`]);
    else E.push([t, 'PHASE', `${e.phase}${e.oven_setpoint_f != null ? ' · set point ' + f0(e.oven_setpoint_f) + ' F' : ''}${e.note ? ' · ' + e.note : ''}`]);
  }
  for (const n of V.notices) E.push([T(n.t) ?? now, n.level === 'alarm' ? 'ALARM' : 'NOTICE', (n.level === 'alarm' ? 'a:' : n.level === 'warn' ? 'w:' : 'i:') + noticeText(n)]);
  if (st.prediction) {
    const f = P.fitted_params || {};
    E.push([T(P.computed_at), 'ENGINE', `fit updated · status ${P.status}${f.chi2_red != null ? ' · chi2 ' + f.chi2_red : ''}${P.pull_time ? ' · pull p50 ' + hm(T(P.pull_time)) : ''}`]);
    if (P.pull_time_lo && P.pull_time_hi && d.phase === 'low_roast') E.push([T(P.computed_at) - 1000, 'ENGINE', `pull window ±${Math.round((T(P.pull_time_hi) - T(P.pull_time_lo)) / 2 / MIN)} min`]);
    if (P.recommendation) E.push([T(P.computed_at) - 2000, 'PLANNER', (/^keep/i.test(P.recommendation.action) ? '' : 'w:') + P.recommendation.action.toLowerCase()]);
    (P.notes || []).forEach((n, i) => E.push([T(P.computed_at) - 3000 - i, 'PROBES', (noteLevel(n) === 'info' ? '' : 'w:') + n.slice(0, 90)]));
  }
  for (const p of d.probes) {
    const s = V.series[p.probe_id], e = s && s[s.length - 1];
    if (e) { const ln = linkStatus(st, p, now, s); E.push([e[0], p.source === 'manual' ? 'MANUAL' : 'RF433', `${p.probe_id} ${f1(e[1])} F · ${['ok', 'typed', 'out'].includes(ln.state) ? '' : 'w:'}${ln.text}`]); }
  }
  const r = st.radio || {};
  E.push([now - 4000, 'RADIO', `rtl_433 ${r.running ? 'listening 433.92 MHz' : 'idle'} · gain ${r.gain ?? '--'} dB${r.last_packet ? ' · last pkt ' + hhmmss(T(r.last_packet)) : ''}`]);
  E.push([now - 9000, 'SYS', `link ${V.conn} · ${V.mode} · ${Object.values(V.series).reduce((a, s) => a + s.length, 0)} samples buffered`]);
  E.push([now - 15000, 'THERM', `2D conduction model · ${(P.profile || []).length} depth nodes · ${(P.core_forecast || []).length} forecast pts`]);
  E.sort((a, b) => b[0] - a[0]);
  const one = E.slice(0, 16).map(([t, k, m]) => {
    const pre = m.slice(0, 2), cls = { 'w:': 'w', 'a:': 'a', 'i:': 'i' }[pre];
    return `${hhmmss(t)} <b>${k}</b> ${cls ? `<span class="${cls}">${esc(m.slice(2))}</span>` : esc(m)}`;
  }).join('&nbsp;&nbsp;&nbsp;·&nbsp;&nbsp;&nbsp;');
  $('log').innerHTML = one + '&nbsp;&nbsp;&nbsp;·&nbsp;&nbsp;&nbsp;' + one;
}

// ------------------------------------------------------------------ render loop
let pending = false, pendingFull = false;
function schedule(full) {
  pendingFull = pendingFull || full;
  if (pending) return;
  pending = true;
  requestAnimationFrame(() => { pending = false; const f = pendingFull; pendingFull = false; render(f); });
}
// "COOKS" link to the overview, when this page follows one of several cooks
function renderCooksLink() { /* the menu lists the running cooks; the header link is gone */ }
function render(full) {
  renderAnn();
  renderCooksLink();
  const st = V.state;
  if (!st) return;
  $('nocook').hidden = !!st.cook_id;
  if (st.cook_id || !look) setLook(lookFor(st.profile?.visual));   // no cook: keep the current look
  if (!st.cook_id) return;
  const d = derive();
  renderHeader(d);
  renderHero(d);
  renderAdvice(d);
  renderRoast(d, full);
  renderTimeline(d);
  if (full || !render.logAt || Date.now() - render.logAt > 15000) { render.logAt = Date.now(); renderLog(d); }
  drawT(); drawE();
  syncDrawer(d);
  tick();
}
function tick() {
  const st = V.state;
  const n = V.now();
  $('wall').textContent = clock(n);
  if (!st || !st.cook_id) return;
  const d = { ...derive() };
  const [, target] = countTarget(d);
  const P = d.P;
  if (d.phase === 'done') $('count').textContent = 'DONE';
  else if (d.phase === 'setup') $('count').textContent = P.pull_time && P.computed_at ? hms((T(P.pull_time) - T(P.computed_at)) / 1000) : '-:--:--';
  else $('count').textContent = target != null ? hms((target - n) / 1000) : '-:--:--';
  $('count').classList.toggle('dim', target == null && d.phase !== 'done' && d.phase !== 'setup');
  $('met').textContent = d.inAt != null ? 'T+ ' + hms((n - d.inAt) / 1000) : 'T- --:--';
}
store.subscribe((v, why) => { schedule(why !== 'readings'); checkDinner(); });
setInterval(() => { if (V.state && (V.state.speed || 1) > 1) schedule(false); else tick(); }, 1000);
setInterval(() => { if (V.state && (V.state.speed || 1) > 1) tick(); }, 200);
setInterval(() => schedule(false), 10000); // ages, stale flags
new ResizeObserver(() => { drawT(); drawE(); }).observe($('tplot'));
window.addEventListener('rc-theme', () => { try { drawT(); drawE(); render(true); } catch (e) { /* nothing drawn yet */ } });   // charts and the roast take the new theme's colors at once
new ResizeObserver(() => drawE()).observe($('eplot'));

// ------------------------------------------------------------------ controls
// Escape answers `escaped` (Cancel's false unless a prompt says otherwise). It is a dialog: Tab stays inside it, and
// focus goes back to what had it (the button that asked) when it closes, if that is still on the page.
let modalEsc = null;
function confirmBox(q, ok = 'Yes', no = 'Cancel', escaped = false) {
  return new Promise(res => {
    const back = document.activeElement;
    $('modalQ').textContent = q; $('modalOk').textContent = ok; $('modalNo').textContent = no;
    $('modal').hidden = false; $('modalOk').focus();
    const trap = e => {
      // a held Enter must not press Yes and, with focus back on the opener, open the box again, over and over
      if (e.key === 'Enter' && e.repeat) { e.preventDefault(); return; }
      if (e.key !== 'Tab') return;
      const [first, last] = [$('modalOk'), $('modalNo')];
      if (!$('modal').contains(document.activeElement)) { e.preventDefault(); first.focus(); }
      else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', trap, true);
    const done = v => {
      document.removeEventListener('keydown', trap, true);
      $('modal').hidden = true; $('modalOk').onclick = $('modalNo').onclick = modalEsc = null; res(v);
      if (back && back !== document.body && document.contains(back) && !back.disabled) back.focus();
    };
    modalEsc = () => done(escaped);
    $('modalOk').onclick = () => done(true); $('modalNo').onclick = () => done(false);
  });
}
let toastT = 0;
function toast(msg) { const t = $('toast'); t.textContent = msg; t.hidden = false; clearTimeout(toastT); toastT = setTimeout(() => { t.hidden = true; }, 3500); }
async function run(cmd, args, label, ask) {
  if (ask && !(await confirmBox(ask))) return;
  const back = parseFloat($('when').value) || 0;
  const t = back ? V.now() - back * MIN : null;
  const r = await command(cmd, args, ['in', 'pull', 'preheat', 'sear', 'done', 'door', 'setpoint', 'reading'].includes(cmd) ? t : null);
  toast((r.ok ? '✓ ' : '✗ ') + (label || cmd) + (r.message ? ' · ' + r.message : ''));
  if (r.ok) $('when').value = '0';
}
function syncDrawer(d) {
  document.querySelectorAll('.phb').forEach(b => b.classList.toggle('cur', b.dataset.ph === d.phase));
  document.querySelectorAll('[data-cmd="preheat"], [data-cmd="sear"]').forEach(b => { b.hidden = !hasSear(d.plan); });
  if (document.activeElement !== $('spIn') && !$('spIn').value && d.st.oven_setpoint_f != null) $('spIn').placeholder = f0(d.st.oven_setpoint_f) + ' °F';
  if (document.activeElement !== $('ptIn') && !$('ptIn').value) $('ptIn').placeholder = f0(d.plan.pull_temp_f) + ' °F';
}
// Right after Start, say which dinner time the plan got, so a time the setup page missed is caught
// before the cook relies on it (#130). Asked once, for the cook the setup page just started.
function checkDinner() {
  const id = sessionStorage.getItem('roastCheckDinner'), st = V.state;
  if (!id || !st || st.cook_id !== id || !st.plan || !V.canControl || !$('modal').hidden) return;
  sessionStorage.removeItem('roastCheckDinner');
  const dinner = T(st.plan.dinner_time), day = dinner != null ? dayWord(dinner, V.now()) : '';
  const q = dinner != null ? `Dinner on the table ${day ? day + ' ' : ''}at ${ampm(dinner)}. Is that right?` : 'No dinner time is set, so there is no put-in or latest-pull time. Set one?';
  // Escape (null) leaves things as they are, like Keep or No target
  confirmBox(q, dinner != null ? 'Keep ' + ampm(dinner) : 'Set dinner time', dinner != null ? 'Change' : 'No target', null).then(ok => {
    if (ok == null || ok === (dinner != null)) return;
    const t = new Date(dinner ?? V.now());
    $('dinIn').value = dinner != null ? p2(t.getHours()) + ':' + p2(t.getMinutes()) : '';
    $('drawer').classList.add('open'); $('dinIn').focus();
  });
}
const PH_Q = { in: 'Roast is IN the oven and the oven is ON?', pull: 'PULL the roast now? Starts the rest.', preheat: 'Start the SEAR PRE-HEAT (oven to sear temp)?', sear: 'Roast back IN for the SEAR?', done: 'Mark the cook DONE (served)?' };
$('phaseBtns').addEventListener('click', e => {
  const b = e.target.closest('button'); if (!b) return;
  const cmd = b.dataset.cmd, sp = parseFloat($('phSp').value);
  const args = {};
  if (!isNaN(sp) && (cmd === 'in' || cmd === 'preheat')) args.setpoint_f = sp;
  const back = parseFloat($('when').value) || 0;
  run(cmd, args, b.textContent, PH_Q[cmd] + (back ? ` (backdated ${back} min)` : ''));
});
$('spBtn').onclick = () => { const v = parseFloat($('spIn').value); if (isNaN(v)) return toast('Enter a set point'); run('setpoint', { setpoint_f: v }, 'Set point ' + v + '°F', `Oven set point to ${v}°F?`).then(() => { $('spIn').value = ''; }); };
$('doorBtn').onclick = () => run('door', {}, 'Door logged');
$('rdBtn').onclick = () => { const v = parseFloat($('rdTemp').value); if (isNaN(v)) return toast('Enter a temperature'); run('reading', { probe: $('rdProbe').value, temp_f: v }, 'Reading ' + v + '°F').then(() => { $('rdTemp').value = ''; }); };
$('dinBtn').onclick = () => {
  const v = $('dinIn').value; if (!v) return toast('Pick a time');
  // send the browser's offset: a bare "HH:MM" is read in the server's timezone
  const t = nextClock(v, V.now()), day = dayWord(t, V.now()), when = (day ? day + ' ' : '') + ampm(t);
  run('dinner', { time: isoLocal(t) }, 'Dinner ' + when, `Change the dinner target to ${when}?`);
};
$('ptBtn').onclick = () => { const v = parseFloat($('ptIn').value); if (isNaN(v)) return toast('Enter a pull temp'); run('pulltemp', { temp_f: v }, 'Pull temp ' + v + '°F', `Change the pull temperature to ${v}°F?`).then(() => { $('ptIn').value = ''; }); };
$('undoBtn').onclick = () => run('undo', {}, 'Undo', 'Undo the most recent phase, oven, door or manual-reading entry?');
$('ctlBtn').onclick = () => { $('drawer').classList.add('open'); };
$('drawerX').onclick = () => { $('drawer').classList.remove('open'); };
// Escape closes the box if one is open, and only that, so focus goes back to a button that is still on screen
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  if (!$('modal').hidden && modalEsc) { modalEsc(); return; }
  $('drawer').classList.remove('open');
});
$('rec').addEventListener('click', e => {
  const b = e.target.closest('button'); if (!b) return;
  const P = V.state.prediction, r = P && P.recommendation;
  if (b.dataset.act === 'dismiss') { dismissedRec = r ? r.action + '|' + r.oven_setpoint_f : ''; sessionStorage.setItem('roastDismissed', dismissedRec); schedule(true); }
  else if (b.dataset.act === 'sp') run('setpoint', { setpoint_f: parseFloat(b.dataset.sp) }, 'Oven ' + b.dataset.sp + '°F', `Logged: you set the oven to ${b.dataset.sp}°F?`);
  else if (b.dataset.act === 'in') run('in', { setpoint_f: parseFloat(b.dataset.sp) }, 'Roast in', PH_Q.in);
});
$('fsBtn').onclick = () => { if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen?.().catch(() => {}); };
$('setupLink').href = withKey('setup.html'); $('setupLink2').href = withKey('setup.html'); $('pastLink').href = withKey('debrief.html');
bindControlVisibility();
// keep the TV awake
async function wake() { try { if (navigator.wakeLock && document.visibilityState === 'visible') await navigator.wakeLock.request('screen'); } catch (e) { /* not allowed */ } }
document.addEventListener('visibilitychange', wake); wake();

renderLegend();
mountNav('cook:' + COOK);
initAlerts(store, { keyClass: 'tbtn', askMount: document.querySelector('header.top') });   // sound is switched in the Settings popup; the key shows in full screen, and until the first tap while sound is locked
// the menu and its Settings are out of reach in full screen (the TV), so the sound key shows in the header there
document.addEventListener('fullscreenchange', () => {
  const k = soundKey();
  if (!k) return;
  if (document.fullscreenElement) document.querySelector('header.top').append(k); else { k.remove(); placeKey(); }
});
store.subscribe(v => { if (v.state?.cook_id) setHere('cook:' + v.state.cook_id); });   // the menu marks this cook
initBanners(store, { overlay: true });   // over the page top: banners must not push the alarm or the NOT SAFE notes out of the countdown panel
bindRelinkButtons($('alarm'));
watchCooks();
store.start();
