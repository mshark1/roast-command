// Record (record.html): rank, latest, trophies and the monthly ribbons, from GET /api/awards (fixture: fixtures/awards.json).
// Shape, text and bar counts carry the meaning, color is only decoration. docs/VIEW_STATE.md "Awards".
import { KEY, FIXTURE } from './state.js';
import { $, esc, withKey } from './util.js';
import { prefs } from './prefs.js';

const GROUPS = ['service', 'accuracy', 'completion', 'craft', 'discipline'];
const ROMAN = ['', 'I', 'II', 'III', 'IV', 'V'];

// plain shapes, one per group: service circle, accuracy hexagon, completion square with a cut corner, craft octagon, discipline rounded rectangle
const SHAPE = {
  service: '<circle class="badge-shape" cx="32" cy="29" r="22"/>',
  accuracy: '<polygon class="badge-shape" points="32,6 52,17 52,41 32,52 12,41 12,17"/>',
  completion: '<polygon class="badge-shape" points="10,8 42,8 54,20 54,50 10,50"/>',
  craft: '<polygon class="badge-shape" points="22,6 42,6 56,20 56,40 42,54 22,54 8,40 8,20" transform="translate(0 -3) scale(1 .96)"/>',
  discipline: '<rect class="badge-shape" x="9" y="8" width="46" height="42" rx="10"/>',
  // a holiday edition: a scalloped seal; a limited edition: a shield
  season: `<polygon class="badge-shape" points="${Array.from({ length: 24 }, (_, i) => { const a = i * Math.PI / 12, r = i % 2 ? 20 : 24; return `${(32 + r * Math.sin(a)).toFixed(1)},${(29 - r * Math.cos(a)).toFixed(1)}`; }).join(' ')}"/>`,
  limited: '<polygon class="badge-shape" points="12,8 52,8 52,34 32,54 12,34"/>',
};

export function badge(group, levels, got, recurring = false, text = '') {
  // inside the shape: the level reached as a numeral (a check mark for a one-level trophy), so the level is never only a bar count
  const n = levels, x0 = 32 - (n * 9 - 3) / 2;
  const bars = Array.from({ length: n }, (_, i) => `<rect class="bar${i < got ? '' : ' off'}" x="${x0 + i * 9}" y="57" width="6" height="4" rx="1"/>`).join('');
  const mark = text ? `<text class="mark small" x="32" y="34" text-anchor="middle">${esc(text)}</text>`
    : got ? `<text class="mark" x="32" y="36" text-anchor="middle">${levels > 1 ? ROMAN[got] : '✓'}</text>` : '';
  return `<svg viewBox="0 0 64 64" aria-hidden="true">${SHAPE[group] || SHAPE.service}${mark}${recurring ? '<circle class="ring" cx="32" cy="6" r="4"/>' : ''}${bars}</svg>`;
}

export function insignia(kind, count) {
  const marks = kind === 'bars'
    ? Array.from({ length: count }, (_, i) => `<rect class="rank-mark" x="16" y="${58 - i * 13 - 8}" width="52" height="8" rx="2"/>`).join('')
    : Array.from({ length: count }, (_, i) => `<polygon class="rank-mark" points="42,${60 - i * 22 - 18} 54,${60 - i * 22 - 8} 42,${60 - i * 22 + 2} 30,${60 - i * 22 - 8}"/>`).join('');
  return `<svg viewBox="0 0 84 84" aria-hidden="true"><circle cx="42" cy="42" r="40" fill="none" stroke="var(--line)" stroke-width="2"/>${kind === 'bars' ? marks : `<g transform="translate(0 ${count === 1 ? -4 : count === 2 ? 4 : 10})">${marks}</g>`}</svg>`;
}

const day = s => (s ? new Date(s + 'T12:00:00').toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' }) : '');
const lvlText = (t, n) => (t.levels.length > 1 ? `Level ${n} of ${t.levels.length}` : 'Earned');

function trophyCard(t) {
  const got = t.earned.length, top = t.levels.length;
  if (t.veiled) {
    return `<li class="trophy locked hiddenone"><svg viewBox="0 0 64 64" aria-hidden="true">${SHAPE[t.group] || SHAPE.service}<text class="mark" x="32" y="36" text-anchor="middle">?</text></svg>` +
      `<b>Hidden trophy</b><span class="lvl">Not yet earned</span><span class="rule">${esc(t.rule_text)}</span></li>`;
  }
  const last = t.earned[got - 1];
  const state = got ? (got === top ? (top > 1 ? `Complete: level ${top} of ${top}` : 'Earned') : `${lvlText(t, got)} earned`) : 'Not yet earned';
  const extra = t.progress ? `Next: ${esc(t.progress.detail)}` : '';
  return `<li class="trophy${got ? '' : ' locked'}">${badge(t.group, top, got)}<b>${esc(t.name)}${t.provisional ? ' <i class="tag">Provisional</i>' : ''}${t.hidden && !got ? ' <i class="tag">Hidden</i>' : ''}</b>` +
    `<span class="lvl">${esc(state)}${last ? ' · ' + esc(day(last.earned_on)) : ''}${extra && got < top ? '<br>' + extra : ''}</span>` +
    `<span class="rule">${esc(t.rule_text)}${t.provisional ? ' Its cut is still experimental.' : ''}${!got && t.progress ? ' ' + esc(t.progress.detail) + '.' : ''}</span></li>`;
}

const when = iso => new Date(iso + 'T12:00:00').toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });
function seasonCard(c) {
  const lim = c.kind === 'limited', cur = c.current, got = c.editions.length;
  const latest = got ? c.editions[got - 1] : null;
  const span = cur.from === cur.to ? when(cur.from) : `${when(cur.from)} to ${when(cur.to)}`;
  const state = cur.state === 'earned' ? `Earned for ${esc(cur.label)}`
    : cur.state === 'open' ? `Open now: ${esc(span)}`
    : cur.state === 'closed' ? `Closed on ${esc(day(cur.to))}. It does not come back.`
    : `${lim ? 'Opens' : 'Next'}: ${esc(span)}`;
  const years = got ? `Earned ${c.editions.map(e => esc(e.label)).join(', ')}.` : (cur.state === 'closed' ? '' : 'Not yet earned.');
  const short = latest ? "’" + String(latest.year).slice(-2) : '';
  return `<div class="card rec"><div class="trophy${got ? '' : ' locked'}" style="border:0;padding:0;background:none">` +
    `${badge(lim ? 'limited' : 'season', 1, got ? 1 : 0, false, short)}<b>${esc(c.name)} ${lim ? '<i class="tag">Limited edition</i>' : ''}</b>` +
    `<span class="period">${state}</span><span class="rule">${esc(c.rule_text)}</span></div><span class="hist">${years}</span></div>`;
}

const num = n => Number(n).toLocaleString(undefined, { maximumFractionDigits: 1 });
const plural = (n, one, many = one + 's') => `${num(n)} ${n === 1 ? one : many}`;

// Totals, cooks by cut and by month, and personal records. Only bests: nothing here says a cook fell short.
function renderStats(s) {
  const st = s || { totals: { cooks: 0, hours: 0, pounds: 0 }, by_cut: [], by_month: [], records: [] };
  const t = st.totals;
  $('tiles').innerHTML = [[num(t.cooks), 'counted cooks'], [num(t.hours), 'hours from roast in to pull'], [num(t.pounds), 'pounds roasted']]
    .map(([v, l]) => `<div><dt>${esc(l)}</dt><dd>${esc(v)}</dd></div>`).join('');
  // quiet: the run that is going, and the best one. Nothing says a run ended; with no current run only the best shows.
  const sk = st.streak || { best: 0, current: 0 };
  $('streakLine').hidden = !sk.best;
  $('streakLine').textContent = sk.best ? (sk.current ? `Weekly streak: ${plural(sk.current, 'week')} now. Best: ${plural(sk.best, 'week')}.` : `Weekly streak, best: ${plural(sk.best, 'week')}.`) : '';
  $('byCut').innerHTML = st.by_cut.length ? st.by_cut.map(c => `<li><b>${esc(c.name)}</b><span class="cut-n">${plural(c.cooks, 'cook')} · ${num(c.pounds)} lb</span>` +
    (c.avg_error_min == null ? '' : `<span class="cut-d">forecast: average miss ${num(c.avg_error_min)} min (${plural(c.forecast_cooks, 'cook')})</span>`) + '</li>').join('')
    : '<li class="empty-note">No counted cooks yet.</li>';
  $('byMonth').innerHTML = st.by_month.length ? [...st.by_month].reverse().map(m => `<li><b>${esc(m.label)}</b><span>${plural(m.cooks, 'cook')}</span></li>`).join('')
    : '<li class="empty-note">No counted cooks yet.</li>';
  $('bests').innerHTML = st.records.length ? st.records.map(r => {
    const link = r.cook_id ? ` <a href="${esc(withKey('debrief.html?cook=' + encodeURIComponent(r.cook_id)))}">${esc(r.label || 'See the cook')}</a>` : '';
    return `<li><b>${esc(r.name)}</b><em>${esc(r.text)}${link}</em><span>${esc(r.id === 'busiest-month' ? '' : day(r.earned_on))}</span></li>`;
  }).join('') : '<li class="empty-note">Records appear after your first counted cook.</li>';
}

export function render(a) {
  $('msg').textContent = '';
  for (const id of ['rankSec', 'numSec', 'bestSec', 'latestSec', 'progSec', 'permSec', 'recSec', 'seaSec', 'whySec']) $(id).hidden = false;
  const r = a.rank;
  const nxt = r.next;
  const pct = nxt ? Math.min(100, Math.round(100 * (a.counted_cooks - (previous(r, a))) / Math.max(1, nxt.need - previous(r, a)))) : 100;
  $('rank').innerHTML = `<div class="rankcard">${insignia(r.insignia.kind, r.insignia.count)}<div><h3>${esc(r.name)}</h3>` +
    `<p>${a.counted_cooks} counted cook${a.counted_cooks === 1 ? '' : 's'}. ${r.insignia.count} ${r.insignia.kind === 'bars' ? 'bar' : 'diamond'}${r.insignia.count === 1 ? '' : 's'}.</p>` +
    (nxt ? `<p>${nxt.left} more counted cook${nxt.left === 1 ? '' : 's'} to ${esc(nxt.name)}.</p><div class="meter" role="img" aria-label="${pct}% of the way to ${esc(nxt.name)}"><i style="width:${pct}%"></i></div>` : '<p>Highest rank.</p>') +
    '</div></div>' + (a.counted_cooks ? '' : '<p class="empty-note">No counted cooks yet. A cook counts when it is finished, real (not a simulation or an import), at least 30 minutes from roast in to pull, and, for chicken and pork, every meat probe read the safe temperature in the rest. See "How a cook counts" below.</p>');
  renderStats(a.stats);
  $('latest').innerHTML = a.latest.length ? a.latest.map(e =>
    `<li><b>${esc(e.name)}</b><em>${e.levels > 1 ? 'Level ' + e.level + ' of ' + e.levels : 'Earned'}${e.period ? ' · ' + esc(e.period) : ''}</em><span>${esc(day(e.earned_on))}</span></li>`).join('')
    : '<li class="empty-note">Nothing earned yet.</li>';
  $('prog').innerHTML = a.in_progress.length ? a.in_progress.map(t =>
    `<li><b>${esc(t.name)}</b><em>${esc(t.progress.detail)}</em><span>${lvlText(t, t.progress.level)}</span></li>`).join('')
    : '<li class="empty-note">Nothing in progress yet.</li>';
  $('perm').innerHTML = GROUPS.map(g => {
    const mine = a.trophies.filter(t => t.group === g);
    return mine.length ? `<div class="group"><h3>${g}</h3><ul class="trophies">${mine.map(trophyCard).join('')}</ul></div>` : '';
  }).join('');
  $('rec').innerHTML = a.recurring.map(c => {
    const done = c.this_period.earned;
    return `<div class="card rec"><div class="trophy${c.periods_earned ? '' : ' locked'}" style="border:0;padding:0;background:none">${badge(c.group || 'service', c.top, c.this_period.level, true)}` +
      `<b>${esc(c.name)}</b><span class="period">${esc(c.period.label)}: ${done ? 'earned' : esc(c.this_period.detail)}</span>` +
      `<span class="rule">${esc(c.rule_text)}</span></div><span class="hist">Earned in ${c.periods_earned} ${c.period.kind}${c.periods_earned === 1 ? '' : 's'} so far.</span></div>`;
  }).join('');
  $('sea').innerHTML = (a.seasonal || []).map(seasonCard).join('');
  const sk = a.skipped;
  $('skipped').hidden = !sk.length;
  $('skippedSum').textContent = `${sk.length} cook${sk.length === 1 ? '' : 's'} did not count`;
  $('skippedList').innerHTML = sk.map(s => `<li>${esc(s.label || s.cook_id)}: ${esc(s.why)}</li>`).join('');
}

// the cooks needed for the rank we are on, to draw the bar from this rank to the next
const RANK_NEED = { cadet: 0, cook: 3, 'senior-cook': 8, 'roast-officer': 15, lieutenant: 25, commander: 40, 'fleet-commander': 60 };
const previous = r => RANK_NEED[r.id] ?? 0;

async function load() {
  const r = FIXTURE ? await fetch('fixtures/awards.json') : await fetch('/api/awards' + (prefs.revealHidden ? '?reveal=hidden' : ''), { headers: KEY ? { 'X-Roast-Key': KEY } : {} });
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
}

let shown = null, asked = 0;        // the reveal setting the page on screen was fetched with, and which fetch is the latest
function refresh() {
  const seq = ++asked;
  load().then(a => { if (seq === asked) render(a); }, e => { if (seq === asked) $('msg').textContent = "The record could not be read (" + e.message + ")."; });
}
if (document.getElementById('rank')) {
  shown = prefs.revealHidden;
  refresh();
  // Settings opened on this page, or another tab, turns reveal on or off: fetch the awards again so the names follow without a reload
  window.addEventListener('rc-prefs', () => { if (prefs.revealHidden !== shown) { shown = prefs.revealHidden; refresh(); } });
}
