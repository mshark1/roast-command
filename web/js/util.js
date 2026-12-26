// Shared helpers: time formatting, doneness ramp, SVG path, escaping.
export const MIN = 60000;
export const T = s => (s == null ? null : new Date(s).getTime());
export const $ = id => document.getElementById(id);
// The header keys of several features share one container so they wrap together as a group on a narrow phone.
export function keyGroup(mount) {
  let g = mount.querySelector(':scope > .keys');
  if (!g) { g = document.createElement('span'); g.className = 'keys'; mount.append(g); }
  return g;
}
export const p2 = n => String(n).padStart(2, '0');
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
export const hm = ms => { if (ms == null || isNaN(ms)) return '--'; const d = new Date(ms); return (d.getHours() % 12 || 12) + ':' + p2(d.getMinutes()); };
export const ampm = ms => ms == null || isNaN(ms) ? '--' : hm(ms) + (new Date(ms).getHours() < 12 ? ' AM' : ' PM');
export const hms = s => { if (s == null || isNaN(s)) return '-:--:--'; s = Math.max(0, Math.round(s)); return Math.floor(s / 3600) + ':' + p2(Math.floor(s / 60) % 60) + ':' + p2(s % 60); };
export const clock = ms => { const d = new Date(ms); return (d.getHours() % 12 || 12) + ':' + p2(d.getMinutes()) + ':' + p2(d.getSeconds()) + (d.getHours() < 12 ? ' AM' : ' PM'); };
// "HH:MM" from a time field -> ms at its next occurrence after now (today, or tomorrow if already past)
export const nextClock = (hhmm, now) => { const [h, m] = hhmm.split(':').map(Number); const d = new Date(now); d.setHours(h, m || 0, 0, 0); if (d.getTime() < now) d.setDate(d.getDate() + 1); return d.getTime(); };
// ms -> ISO time with the browser's offset, so the server never reads a clock time in its own timezone
export const isoLocal = ms => { const d = new Date(ms), o = -d.getTimezoneOffset(), s = o >= 0 ? '+' : '-'; return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}T${p2(d.getHours())}:${p2(d.getMinutes())}:00${s}${p2(Math.floor(Math.abs(o) / 60))}:${p2(Math.abs(o) % 60)}`; };
// '' for today, 'tomorrow' or a weekday otherwise (local dates)
export const dayWord = (ms, now) => { const a = new Date(ms), b = new Date(now); a.setHours(0, 0, 0, 0); b.setHours(0, 0, 0, 0); const n = Math.round((a - b) / 86400000); return n === 0 ? '' : n === 1 ? 'tomorrow' : a.toLocaleDateString(undefined, { weekday: 'long' }); };
export const hhmmss = ms => { const d = new Date(ms); return p2(d.getHours()) + ':' + p2(d.getMinutes()) + ':' + p2(d.getSeconds()); };
export const f1 = v => (v == null || isNaN(v) ? '--' : Number(v).toFixed(1));
export const f0 = v => (v == null || isNaN(v) ? '--' : Math.round(v).toString());
export const durHM = m => { if (m == null || isNaN(m)) return '--'; m = Math.round(m); return Math.floor(m / 60) + 'h ' + p2(m % 60) + 'm'; };

export const PHASES = ['setup', 'low_roast', 'rest', 'sear_preheat', 'sear', 'done'];
export const PHASE_NAME = { setup: 'Setup', low_roast: 'Low roast', rest: 'Rest', sear_preheat: 'Sear preheat', sear: 'Sear', done: 'Served' };
// A plan with sear_min 0 has no sear: roast, rest, serve (planner.has_sear).
export const hasSear = plan => (plan?.sear_min ?? 10) > 0;
export const roastName = plan => (hasSear(plan) ? 'Low roast' : 'Roast');
export const phaseName = st => (st.phase === 'low_roast' ? roastName(st.plan) : PHASE_NAME[st.phase] || '--');

// Doneness color ramp (semantic heat): raw -> rare -> pink -> gray -> brown (mockups/README.md)
export const STOPS = [[85, '#5c1428'], [100, '#8c1c30'], [115, '#bf2637'], [125, '#d6505a'], [133, '#e3807f'], [141, '#c9a198'], [150, '#a99189'], [160, '#937e74'], [175, '#7d6255']];
const hex = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
export function heat(t, stops = STOPS) {
  if (t == null) return '#333';
  if (t <= stops[0][0]) return stops[0][1];
  for (let i = 1; i < stops.length; i++) if (t <= stops[i][0]) {
    const [a, ca] = stops[i - 1], [b, cb] = stops[i], f = (t - a) / (b - a);
    const x = hex(ca), y = hex(cb);
    return 'rgb(' + x.map((v, k) => Math.round(v + (y[k] - v) * f)).join(',') + ')';
  }
  return stops[stops.length - 1][1];
}
// profile lookup: [[depth_fraction, temp_f], ...] sorted by depth
export function profileAt(prof, d) {
  if (!prof || !prof.length) return null;
  if (d <= prof[0][0]) return prof[0][1];
  for (let i = 1; i < prof.length; i++) if (d <= prof[i][0]) { const [a, ta] = prof[i - 1], [b, tb] = prof[i]; return ta + (tb - ta) * (d - a) / (b - a || 1); }
  return prof[prof.length - 1][1];
}
export const line = (pts, x, y) => pts.map((p, i) => (i ? 'L' : 'M') + x(p[0]).toFixed(1) + ',' + y(p[1]).toFixed(1)).join('');
export const cssVar = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();

// Note severity per docs/VIEW_STATE.md: "PULL NOW..." / "CHECK NOW..." = alarm; "NOT SAFE..." / off-center / hot / cold = warn.
// ("cold oven" / "cold start" are method words, not a temperature warning.)
export function noteLevel(n) {
  const s = String(n);
  if (/^(PULL|CHECK) NOW/i.test(s)) return 'alarm';
  if (/^NOT SAFE|off-center|\bhot(ter)?\b|\bcold(er)?\b(?!\s*(oven|start))/i.test(s)) return 'warn';
  return 'info';
}

// The pull is due and the roast is still in (VIEW_STATE pull_due), or null.
export const pullDue = P => (P && P.fitted_params && P.fitted_params.pull_due) || null;
// The status in words when the roast is well past its pull: how far, not how many minutes behind dinner. A probe that may
// have moved is no proof of that, so then it goes by the model, or says to check the probe. Else ''.
export function pastPull(d) {
  if (!d) return '';
  if (d.well_past) return `Past the pull by ${d.estimated || d.doubt ? 'about ' : ''}${Math.round(d.past_f)}°F`;
  return d.doubt ? 'Check the probe' : '';
}

// Warn notes to show, at most `max`. "NOT SAFE" notes come first and are never dropped by the cap.
export function warnNotes(notes, max) {
  const warn = (notes || []).filter(n => noteLevel(n) === 'warn'), unsafe = warn.filter(n => /^NOT SAFE/i.test(n));
  return unsafe.concat(warn.filter(n => !unsafe.includes(n)).slice(0, Math.max(0, max - unsafe.length)));
}

// A cut with a safe minimum whose readings have not reached it (the server's "NOT SAFE" note, which goes by
// readings only). An expected peak never replaces the safe temperature while this is true.
export const notYetSafe = st => !!st.profile?.safe_temp_f && ((st.prediction || {}).notes || []).some(n => /^NOT SAFE/i.test(n));

// How the roast rests, for use after "rest" or "resting" (plans without the field rest uncovered).
export const restStyle = plan => plan.rest_uncovered === false ? 'tented with foil' : 'uncovered';
// Is every cooker the cook names an oven? By its saved kind, or by its id when this server has no record of it.
export const allOvens = st => Object.values(st.plan?.cookers || {}).every(id => (st.cookers?.[id] ? st.cookers[id].kind === 'oven' : /oven/i.test(id)));
// One-line description of what kind of cook this is, from the plan alone (#61): the oven start, the low roast
// and its pull temperature, the rest, and the sear with where it happens. Pieces are short so a phone can wrap them.
export function planPieces(st) {
  const plan = st?.plan || {};
  if (plan.pull_temp_f == null) return [];
  // the saved cooker's name; its id when this server has no record of it (a cook from another computer)
  const cooker = ph => { const id = plan.cookers?.[ph]; return id ? st.cookers?.[id]?.name || String(id).replace(/[-_]+/g, ' ') : null; };
  const out = [plan.cold_start ? 'Cold start' : 'Preheated oven'];
  const lowIn = cooker('low_roast');
  out.push(`${roastName(plan).toLowerCase()} ${Math.round(plan.low_oven_f)}°F to ${Math.round(plan.pull_temp_f)}°F${lowIn ? ' in ' + lowIn : ''}`);
  out.push(`rest ${Math.round(plan.rest_min ?? 30)} min, ${restStyle(plan)}`);
  const searIn = cooker('sear');
  out.push(hasSear(plan) ? `sear ${Math.round(plan.sear_oven_f)}°F for ${Math.round(plan.sear_min)} min${searIn ? ' in ' + searIn : ''}` : 'no sear');
  return out;
}


// Minutes from pull to dinner: the oven preheats for the sear during the rest (planner.post_pull_minutes).
export const postPullMin = plan => (hasSear(plan) ? Math.max(plan.rest_min ?? 30, plan.sear_preheat_min ?? 15) + (plan.sear_min ?? 10) : plan.rest_min ?? 30);

// Current phase's start + next targets, from events (actual) then schedule (planned) then plan math.
export function phaseTimes(st) {
  const ev = st.events || [], plan = st.plan || {}, P = st.prediction || {};
  const actual = {};
  for (const e of ev) {
    if (/^(door|setpoint)$/i.test(e.note || '')) continue;
    if (actual[e.phase] == null) actual[e.phase] = T(e.t);
  }
  const sched = {};
  for (const s of st.schedule || []) sched[s.phase] = T(s.start);
  const t = Object.assign({}, sched, actual);
  const pull = t.rest ?? T(P.pull_time);
  if (t.rest == null && pull != null) t.rest = pull;
  if (!hasSear(plan)) {
    if (t.done == null && t.rest != null) t.done = t.rest + (plan.rest_min ?? 30) * MIN;
    return { t, actual };
  }
  if (t.sear_preheat == null && t.rest != null) t.sear_preheat = t.rest;
  if (t.sear == null && t.rest != null) t.sear = Math.max(t.rest + (plan.rest_min ?? 30) * MIN, t.sear_preheat + (plan.sear_preheat_min ?? 15) * MIN);
  if (t.done == null && t.sear != null) t.done = t.sear + (plan.sear_min ?? 10) * MIN;
  return { t, actual };
}
// When dinner is ready: the schedule's done entry (the actual time once served), else
// prediction.dinner_ready_time. The server computes both the same way.
export function readyTime(st) {
  const d = (st.schedule || []).find(s => s.phase === 'done');
  return d ? T(d.start) : T((st.prediction || {}).dinner_ready_time);
}
// The line under the status word: the dinner time the cook set, or when it was served. The forecast time is left
// out because the two times together were misread; it is in the cook plan row and the phone's steps.
export function dinnerLine(st, dinner) {
  if (st.phase === 'done') return `Served ${ampm(readyTime(st))}`;
  return dinner != null ? `Dinner at ${ampm(dinner)}` : 'No dinner time set';
}
// Rest end = pull + rest_min (the sear preheat may overlap the rest).
export function restEnd(st, pt) {
  const r = pt.t.rest; if (r == null) return null;
  const e = r + ((st.plan || {}).rest_min ?? 30) * MIN;
  return pt.t.sear != null ? Math.min(e, pt.t.sear) : e;
}
// Meat probes are pulled before the sear: silence then is expected, not a fault.
export const probeOutExpected = (st, p) => p.role === 'meat' && ['sear', 'done'].includes(st.phase);
// Link status of one probe: 'ok', 'weak', 'lost', 'none' (never heard), 'typed' (manual), 'old' (manual, past
// manualOldS) or 'out' (silence expected).
// Measured on the 2026-12-19 cook (rtl_433, about 1,370 readings per probe): the normal gap is 12 s, the longest gap
// was 36 s on each TP-08S and 48 s on the TP-07S, and no gap reached 90 s. So weakGapS (90 s) is about seven missed
// packets in a row. The log has no signal levels (recorded before #57), so weakSnrDb is still a guess (#48).
// lostGapS repeats the server's STALE_AFTER and manualOldS repeats MANUAL_STALE_AFTER (roastcmd/engine.py): change them together.
export const LINK = { weakGapS: 90, lostGapS: 180, weakSnrDb: 10, manualOldS: 600 };
// `series` is this probe's readings, [[ms, temp_f], ...] (V.series[p.probe_id]). last_seen only changes when a state
// message arrives and new readings do not trigger one, so the age uses the newer of last_seen and the last reading.
export function linkStatus(st, p, nowMs, series) {
  const seen = Math.max(p.last_seen ? T(p.last_seen) : -Infinity, series && series.length ? series[series.length - 1][0] : -Infinity);
  const age = Number.isFinite(seen) ? Math.round((nowMs - seen) / 1000) : null;
  if (p.source === 'manual') return age != null && age >= LINK.manualOldS ? { state: 'old', text: 'typed in · old', age } : { state: 'typed', text: 'typed in', age };
  // Pulled for the sear: silence is the plan, so decide this before the age checks.
  if (probeOutExpected(st, p) && (p.stale || age == null || age >= LINK.weakGapS)) return { state: 'out', text: 'out', age };
  if (age == null) return { state: 'none', text: 'not heard', age };
  // The radio itself went quiet (radio.silent_since is its last packet): a probe that was still being heard then is
  // silent because of it, not lost on its own.
  const rs = st.radio && st.radio.silent_since ? T(st.radio.silent_since) : null;
  if (rs != null && (p.stale || age >= LINK.weakGapS) && seen >= rs - LINK.lostGapS * 1000) return { state: 'radio', text: 'radio silent', age };
  // lost is the server's call (p.stale, silent > STALE_AFTER); the page's own count only grades weak.
  if (p.stale) return { state: 'lost', text: 'lost', age };
  // Levels compare only within one scale (CONTRACT.md); the limit is for rtl_433 (dbfs).
  const snr = p.signal && p.signal.scale === 'dbfs' ? p.signal.snr_db : null;
  if (age >= LINK.weakGapS || (snr != null && snr < LINK.weakSnrDb)) return { state: 'weak', text: 'weak', age };
  return { state: 'ok', text: 'connected', age };
}
export const ageText = a => { if (a == null) return 'no data'; a = Math.max(0, a); return a < 120 ? a + 's ago' : Math.round(a / 60) + ' min ago'; };
// Short cook label from the cook id ("2026-12-24_1340_xmas" / "20261213-1230-demo").
export function cookLabel(id) {
  const parts = String(id || '').split(/[_-]/).filter(x => x && !/^\d+$/.test(x));
  return parts.length ? parts.join(' ').replace(/^\w/, c => c.toUpperCase()) : '';
}

// Links between pages keep fixture/play params (the control key rides in sessionStorage, same tab).
export function withKey(href) {
  const u = new URL(href, location.href);
  const q = new URLSearchParams(location.search);
  for (const p of ['fixture', 'play', 'speed']) if (q.has(p)) u.searchParams.set(p, q.get(p));
  return u.pathname + u.search;
}
