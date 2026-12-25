// Past cooks: the list (GET /api/cooks) and one cook's debrief (?cook=<id>, GET /api/cooks/<id>/debrief).
// Labels, notes and file contents are untrusted: everything goes in as text nodes, never as HTML.
import { KEY, FIXTURE } from './state.js';   // also moves ?key= into sessionStorage
import { MIN, T, $, hm, ampm, f0, durHM, PHASE_NAME, roastName, hasSear, withKey } from './util.js';

const NS = 'http://www.w3.org/2000/svg';
function add(el, attrs, kids) {
  for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v);
  el.append(...kids.flat().filter(k => k != null));   // strings become text nodes
  return el;
}
const h = (tag, attrs, ...kids) => add(document.createElement(tag), attrs, kids);
const s = (tag, attrs, ...kids) => add(document.createElementNS(NS, tag), attrs, kids);

const cookHref = id => withKey('debrief.html?cook=' + encodeURIComponent(id));
const day = (iso, utc) => iso ? new Date(iso).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric', ...(utc ? { timeZone: 'UTC' } : {}) }) : 'Date unknown';
// A cook never put in the oven only has `created`: the clock time in its id, sent as UTC (roastcmd/debrief.py),
// so it is shown in UTC to read as it was on the clock that set it up.
const cookDay = c => c.start ? day(c.start) : day(c.created, true);
const cookTime = c => c.start ? ampm(T(c.start)) : c.created
  ? new Date(c.created).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'UTC' }) : null;
const mins = m => { const a = Math.round(Math.abs(m)); return a < 90 ? a + ' min' : durHM(a); };
const deg = v => v == null ? '--' : f0(v) + '°F';
const title = t => t ? t.replace(/^\w/, x => x.toUpperCase()) : '';
const probeName = id => /^manual-/.test(id) ? `Typed in, ${id.replace(/^manual-/, '').replace('ambient', 'oven').replace(/-/g, ' ')}` : id;
// error = forecast - actual; late = actual - target. Both are in minutes.
const errText = e => e == null ? '--' : Math.abs(e) < .5 ? 'exact' : `${mins(e)} ${e > 0 ? 'late' : 'early'}`;

async function get(path, fixture) {
  if (FIXTURE) return fixture(await (await fetch('fixtures/debrief.json')).json());
  const r = await fetch(path, { headers: KEY ? { 'X-Roast-Key': KEY } : {} });
  const j = await r.json().catch(() => null);
  if (!r.ok || !j) throw new Error((j && j.message) || `the server answered ${r.status}`);
  return j;
}
function status(text, err) { $('status').textContent = text; $('status').className = 'status' + (err ? ' err' : ''); }

// ---------------------------------------------------------------- list
function renderList(cooks) {
  $('cooks').append(...cooks.map(c => {
    const what = [title(c.cut_name), c.weight_lb != null ? c.weight_lb + ' lb' : null].filter(Boolean).join(', ');
    const at = cookTime(c), when = cookDay(c) + (at ? ', ' + at : '');
    const state = c.finished ? null : c.phase === 'setup' ? 'Never put in the oven' : `Not finished: ${(PHASE_NAME[c.phase] || '--').toLowerCase()}`;
    const kids = [
      h('div', {}, h('b', {}, title(c.label) || when), c.label ? h('span', {}, when) : null),
      h('div', {}, h('span', {}, c.problem || what), state && !c.problem ? h('div', {}, h('span', {}, state)) : null),
      h('div', { class: 'e' }, h('b', {}, errText(c.error_min)), h('span', {}, 'forecast')),
    ];
    return h('li', {}, c.problem ? h('div', { class: 'bad' }, ...kids) : h('a', { href: cookHref(c.id) }, ...kids));
  }));
  status(cooks.length ? '' : 'No cooks are saved yet.');
  $('list').hidden = false;
}

// ---------------------------------------------------------------- debrief
// One figure: name, value, and an optional line under it that explains it or says why it is missing.
const row = (name, value, note) => h('div', {}, h('dt', {}, name), h('dd', {}, value ?? '--'), note ? h('dd', { class: 'x' }, note) : null);

// Hand checks before the pull that did not count, because a probe that read the same then went on to the safe temperature.
function skippedChecks(fs) {
  if (!fs || !fs.length) return '';
  const one = fs.length === 1;
  return `. The ${fs.map(deg).join(' and ')} hand ${one ? 'check' : 'checks'} before the pull ${one ? 'was' : 'were'} not counted.`;
}

let redrawOnTheme = null;
function renderDebrief(d) {
  const a = d.accuracy, name = title(d.label) || cookDay(d);
  document.title = `${name}: Roast Command debrief`;
  $('hdr').textContent = 'Debrief';
  $('title').textContent = name;
  $('subtitle').textContent = [cookDay(d), `${d.weight_lb} lb ${d.cut_name}`, d.profile.name,
    d.finished ? null : d.phase === 'setup' ? 'never put in the oven' : `not finished: ${PHASE_NAME[d.phase].toLowerCase()}`].filter(Boolean).join(' · ');
  $('problems').append(...d.problems.map(p => h('li', {}, p)));

  if (a.error_min == null) $('accP').textContent = a.why;
  else {
    const e = a.error_min, f = a.forecast;
    $('acc').replaceChildren(Math.abs(e) < .5 ? 'Exact' : mins(e), h('small', {}, Math.abs(e) < .5 ? 'to the minute' : `too ${e > 0 ? 'late' : 'early'}`));
    $('accP').textContent = `Halfway through, at ${ampm(T(a.halfway))}, the forecast pull was ${ampm(T(f.pull_time))}. The roast came out at ${ampm(T(d.pull.t))}`
      + (a.in_window == null ? '.' : `, ${a.in_window ? 'inside' : 'outside'} the 80% window of ${hm(T(f.pull_time_lo))}–${ampm(T(f.pull_time_hi))}.`)
      + (T(a.halfway) - T(f.computed_at) > 10 * MIN ? ` The last forecast before halfway was made at ${ampm(T(f.computed_at))}.` : '');
  }

  const pts = d.forecast.points;
  $('chartWhy').textContent = d.forecast.why || (d.pull.t ? '' : 'No pull was logged, so only the forecast is shown.');
  $('chart').hidden = $('legend').hidden = !pts.length;
  $('legAct').hidden = !d.pull.t;
  if (pts.length) chart($('chart'), d);
  const cps = d.forecast.checkpoints;
  $('points').hidden = !cps.length;
  $('points').tBodies[0].append(...cps.map(c => h('tr', c.fraction === .5 ? { class: 'half' } : {},
    h('td', {}, { 0: 'At the start', .5: 'Halfway', 1: 'Just before pull' }[c.fraction] || `${c.fraction * 100}% through`, ' ', h('small', {}, ampm(T(c.computed_at)))),
    h('td', {}, hm(T(c.pull_time))), h('td', {}, c.pull_time_lo && c.pull_time_hi ? `${hm(T(c.pull_time_lo))}–${hm(T(c.pull_time_hi))}` : '--'), h('td', {}, errText(c.error_min)))));

  const p = d.pull, din = d.dinner, plan = d.plan;
  const after = p.reached && Math.round((T(p.t) - T(p.reached)) / MIN);
  $('times').append(
    row('Pull', p.t ? ampm(T(p.t)) : null, p.why || (p.target ? `Planned for ${ampm(T(p.target))}, ${plan.buffer_min ? `${f0(plan.buffer_min)} min ahead of the latest pull` : 'the latest pull for dinner on time'}` : 'No dinner time was set, so there was no planned pull.')),
    ...(p.late_min != null ? [row('Pull against the plan', errText(p.late_min))] : []),
    row(`Meat reached ${f0(p.temp_target_f)}°F`, p.reached ? ampm(T(p.reached)) : null, p.reached_why || (p.t ? after > 0 ? `Pull logged ${after} min later` : 'Pull logged right then' : null)),
    row(hasSear(plan) ? 'Done' : 'Done resting', din.t ? ampm(T(din.t)) : null, din.target ? `Dinner target ${ampm(T(din.target))}` : null),
    row('Done against dinner', din.late_min == null ? null : errText(din.late_min), din.why));

  $('phases').append(...d.phases.map(x => row(x.phase === 'low_roast' ? roastName(plan) : PHASE_NAME[x.phase] || x.phase, x.minutes == null ? null : mins(x.minutes),
    `${ampm(T(x.start))} – ${x.end ? ampm(T(x.end)) : 'no end logged'}` + (x.phase === 'sear' ? ` · plan ${f0(plan.sear_min)} min` : ''))));
  if (d.rest.minutes != null) $('phases').append(row(hasSear(plan) ? 'Out of the oven, pull to sear' : 'Pull to done', mins(d.rest.minutes), `Plan ${f0(d.rest.planned_min)} min of rest`));
  if (!d.phases.length) $('phaseNote').textContent = 'No phases were logged.';

  const t = d.temps;
  $('temps').append(...t.probes.map(x => row(probeName(x.probe_id), deg(x.peak_f),
    x.why || `Highest in the rest, at ${ampm(T(x.peak_t))}${x.still_rising ? ' and still rising when it ended' : ''}. Read ${deg(x.at_pull_f)} at the pull: ${x.carryover_f >= 0 ? '+' : '−'}${f0(Math.abs(x.carryover_f))}°F.`)));
  if (t.forecast_peak_f != null) $('temps').append(row('Forecast peak', deg(t.forecast_peak_f), 'The last forecast before the pull, for the coolest probe'));
  if (t.safe_temp_f != null) $('temps').append(row(`Reached ${f0(t.safe_temp_f)}°F`, t.reached_safe == null ? null : t.reached_safe ? 'Yes' : 'No',
    t.safe_why || (t.reached_safe == null ? 'No meat readings around the pull or in the rest' : t.reached_safe ? 'At every meat probe, at the pull or in the rest' + skippedChecks(t.safe_skipped_f) : 'At least one meat probe never read that high at the pull or in the rest')));
  $('tempNote').textContent = t.why || (hasSear(plan) ? 'Readings during the sear are left out: a hot oven is not carryover.' : '');

  const o = d.oven;
  if (o.offset_f != null) $('oven').append(row('Against the dial', Math.round(o.offset_f) ? `${f0(Math.abs(o.offset_f))}°F ${o.offset_f > 0 ? 'hotter' : 'cooler'}` : 'Same', 'Middle reading once the oven had settled'));
  $('oven').append(...o.periods.map(x => row(`Set to ${f0(x.setpoint_f)}°F`, x.read_f == null ? null : `read ${deg(x.read_f)}`, `${ampm(T(x.start))} – ${ampm(T(x.end))}` + (x.why ? `. ${x.why}` : ''))));
  if (o.heatup_min != null || o.heatup_why) $('oven').append(row('Cold oven to temperature', o.heatup_min == null ? null : mins(o.heatup_min), o.heatup_why || `To within 10°F of the ${f0(o.heatup_setpoint_f)}°F set point`));
  if (o.sear_setpoint_f != null) $('oven').append(row('Hottest for the sear', deg(o.sear_highest_f), `Set to ${f0(o.sear_setpoint_f)}°F`));
  $('ovenNote').textContent = o.why || '';

  $('probes').append(
    row(`Silent for more than ${f0(d.stale_after_min)} min`, d.radio_probes ? String(d.gaps.length) : null, d.radio_probes ? null : 'No radio probes were logged'),
    ...d.gaps.map(g => row(probeName(g.probe_id), mins(g.minutes), `${ampm(T(g.start))} – ${ampm(T(g.end))}`)),
    row('Typed-in readings', String(d.manual_readings)), row('Door openings logged', String(d.door_openings)));
  $('probeNote').textContent = '';
  const WORD = { alarm: 'Alarm', warn: 'Warning', info: 'Info' };
  const alerts = d.alerts || [];
  $('alerts').append(...alerts.map(a => row(`${WORD[a.level] || a.level}: ${a.text}`, ampm(T(a.t)))));
  $('alertLink').href = withKey('notifications.html?cook=' + encodeURIComponent(d.id));
  $('alertLink').hidden = !alerts.length;
  $('alertNote').textContent = alerts.length ? 'Only that each alert was raised is kept, not whether it was silenced.'
    : 'No alerts were kept for this cook. A cook from before alerts were saved has none.';

  notes(d);
  status('');
  $('debrief').hidden = false;
}

function notes(d) {
  const box = $('notes'), msg = $('saveMsg');
  let saved = d.notes;
  if (!d.can_control) {
    $('notesText').textContent = saved || 'No notes. Open the control link to add some.';
    $('notesText').classList.toggle('none', !saved);
    $('notesText').hidden = false;
    return;
  }
  box.value = saved;
  $('notesForm').hidden = false;
  const dirty = () => box.value.trim() !== saved;
  const say = (text, err) => { msg.textContent = text; msg.className = err ? 'err' : ''; };
  box.addEventListener('input', () => say(dirty() ? 'Not saved' : ''));
  window.addEventListener('beforeunload', e => { if (dirty()) e.preventDefault(); });
  $('notesForm').addEventListener('submit', async e => {
    e.preventDefault();
    if (FIXTURE) { say('Fixture mode: not saved'); return; }
    $('saveBtn').disabled = true; say('Saving…');
    try {
      const r = await fetch(`/api/cooks/${encodeURIComponent(d.id)}/notes`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Roast-Key': KEY }, body: JSON.stringify({ text: box.value }) });
      const j = await r.json().catch(() => ({}));
      if (r.ok && j.ok) { saved = j.notes; say(dirty() ? 'Not saved' : 'Saved'); } else say(`Not saved: ${j.message || `the server answered ${r.status}`}`, true);
    } catch (err) { say('Not saved: server unreachable', true); }
    $('saveBtn').disabled = false;
  });
}

// ---------------------------------------------------------------- chart
// Forecast pull time (y) against when the forecast was made (x), with its 80% window and the actual pull.
const STEPS = [5, 10, 15, 30, 60, 120, 240, 480];
function ticks(lo, hi, n) {
  const step = (STEPS.find(m => (hi - lo) / (m * MIN) <= n) || 720) * MIN, off = new Date(lo).getTimezoneOffset() * MIN, out = [];
  for (let t = Math.ceil((lo - off) / step) * step + off; t <= hi; t += step) out.push(t);
  return out;
}
function chart(box, d) {
  const pull = T(d.pull.t), half = T(d.accuracy.forecast && d.accuracy.forecast.computed_at);
  const pts = d.forecast.points.map(p => ({ t: T(p.computed_at), y: T(p.pull_time), lo: T(p.pull_time_lo) ?? T(p.pull_time), hi: T(p.pull_time_hi) ?? T(p.pull_time), err: p.error_min }));
  const x0 = T(d.start), x1 = Math.max(pull ?? 0, pts[pts.length - 1].t, x0 + 10 * MIN);
  const ys = pts.flatMap(p => [p.lo, p.hi]).concat(pull ?? []), pad = Math.max(5 * MIN, (Math.max(...ys) - Math.min(...ys)) * .06);
  const y0 = Math.min(...ys) - pad, y1 = Math.max(...ys) + pad;
  // a hole in the record (server off) is left open, not drawn across
  const runs = [];
  pts.forEach((p, i) => { if (!i || p.t - pts[i - 1].t > 15 * MIN) runs.push([]); runs[runs.length - 1].push(p); });
  box.setAttribute('aria-label', `Forecast pull time through the cook, from ${ampm(pts[0].y)} at the start to ${ampm(pts[pts.length - 1].y)} at the end`
    + (pull ? `. The actual pull was ${ampm(pull)}.` : '.') + ' Use the left and right arrow keys to read each point.');
  const tip = h('div', { class: 'tip', hidden: '' });
  let X, Y, cross, sel = -1;

  function draw() {
    const W = box.clientWidth, H = box.clientHeight, L = 46, R = 12, TOP = 10, B = 24;
    if (!W) return;
    X = t => L + (t - x0) / (x1 - x0) * (W - L - R); Y = v => TOP + (y1 - v) / (y1 - y0) * (H - TOP - B);
    const at = (p, k) => `${X(p.t).toFixed(1)},${Y(p[k]).toFixed(1)}`;
    const svg = s('svg', { 'aria-hidden': 'true' });
    for (const v of ticks(y0, y1, 5)) svg.append(s('line', { x1: L, x2: W - R, y1: Y(v), y2: Y(v), stroke: 'var(--grid)' }), s('text', { x: L - 8, y: Y(v) + 4, 'text-anchor': 'end' }, hm(v)));
    for (const v of ticks(x0, x1, W < 480 ? 4 : 8)) if (X(v) > L + 10 && X(v) < W - R - 14) svg.append(s('text', { x: X(v), y: H - 5, 'text-anchor': 'middle' }, hm(v)));
    for (const r of runs) svg.append(s('path', { d: 'M' + r.map(p => at(p, 'hi')).join('L') + 'L' + r.slice().reverse().map(p => at(p, 'lo')).join('L') + 'Z', fill: 'var(--rc-status-info)', 'fill-opacity': .22 }));
    if (pull) svg.append(s('line', { x1: L, x2: W - R, y1: Y(pull), y2: Y(pull), stroke: 'var(--ink2)', 'stroke-width': 1.5, 'stroke-dasharray': '6 4' }));
    for (const r of runs) svg.append(s('path', { d: 'M' + r.map(p => at(p, 'y')).join('L'), fill: 'none', stroke: 'var(--p1)', 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }));
    if (pts.length === 1) svg.append(dot(pts[0]));
    const hp = half && pts.find(p => p.t === half);
    if (hp) {
      // the label goes on the side of the line away from the actual pull, so neither covers the other
      const up = hp.y >= (pull ?? hp.y), edge = up ? hp.hi : hp.lo;
      svg.append(dot(hp), s('text', { x: X(hp.t), y: Y(edge) + (up ? -8 : 18), 'text-anchor': 'middle', style: 'fill:var(--ink)' }, 'Halfway'));
    }
    cross = s('line', { y1: TOP, y2: H - B, stroke: 'var(--ink3)', visibility: 'hidden' });
    svg.append(cross);
    box.replaceChildren(svg, tip);
    if (sel >= 0) show(sel);
  }
  const dot = p => s('circle', { cx: X(p.t), cy: Y(p.y), r: 5, fill: 'var(--p1)', stroke: 'var(--panel)', 'stroke-width': 2 });
  function show(i) {
    sel = i;
    tip.hidden = i < 0;
    cross.setAttribute('visibility', i < 0 ? 'hidden' : 'visible');
    if (i < 0) return;
    const p = pts[i], x = X(p.t);
    cross.setAttribute('x1', x); cross.setAttribute('x2', x);
    tip.replaceChildren(h('b', {}, `Pull ${ampm(p.y)}`), `Window ${hm(p.lo)}–${ampm(p.hi)}`, h('br'), ...(p.err == null ? [] : [`Error: ${errText(p.err)}`, h('br')]), `Made at ${ampm(p.t)}`);
    const w = tip.offsetWidth, W = box.clientWidth;
    tip.style.left = Math.max(0, x + 12 + w > W ? x - 12 - w : x + 12) + 'px';
    tip.style.top = Y(p.y) > box.clientHeight / 2 ? '8px' : box.clientHeight - tip.offsetHeight - 30 + 'px';
  }
  const near = e => { const x = e.clientX - box.getBoundingClientRect().left; let b = 0; pts.forEach((p, i) => { if (Math.abs(X(p.t) - x) < Math.abs(X(pts[b].t) - x)) b = i; }); show(b); };
  box.addEventListener('pointermove', near); box.addEventListener('pointerdown', near);
  box.addEventListener('pointerleave', () => show(-1)); box.addEventListener('blur', () => show(-1));
  box.addEventListener('keydown', e => {
    const to = { ArrowLeft: Math.max(0, sel - 1), ArrowRight: Math.min(pts.length - 1, sel + 1), Home: 0, End: pts.length - 1, Escape: -1 }[e.key];
    if (to != null) { e.preventDefault(); show(to); }
  });
  new ResizeObserver(draw).observe(box);
  if (redrawOnTheme) window.removeEventListener('rc-theme', redrawOnTheme);   // one listener, for the chart now on screen
  redrawOnTheme = draw; window.addEventListener('rc-theme', draw);   // the chart takes the new theme's colors at once
}

// ---------------------------------------------------------------- start
$('allLink').href = withKey('debrief.html');
const id = new URLSearchParams(location.search).get('cook');
(async () => {
  try {
    if (!id) { renderList(await get('/api/cooks', f => f.cooks).then(r => r.cooks || r)); return; }
    $('allLink').hidden = false;
    const d = await get(`/api/cooks/${encodeURIComponent(id)}/debrief`, f => f.debriefs[id]);
    if (!d) throw new Error('this cook is not in the fixture');
    renderDebrief(d);
  } catch (e) {
    console.warn(e);
    status(`Could not load ${id ? 'this cook' : 'the past cooks'}: ${e.message}`, true);
  }
})();
