// Notifications (notifications.html): the kept alerts of every cook and of the app, newest first
// (GET /api/notices; fixture: fixtures/notices.json). Texts are untrusted: they go in as text nodes, never as HTML.
import { KEY, FIXTURE, getOverview } from './state.js';
import { $, withKey } from './util.js';

const NS = 'http://www.w3.org/2000/svg';
const WORD = { alarm: 'Alarm', warn: 'Warning', info: 'Info' };
// a solid triangle for an alarm, an outlined triangle for a warning, an outlined circle for info: shape and word, not colour
const SHAPE = { alarm: 'M8 2 L15 14 H1 Z', warn: 'M8 2 L15 14 H1 Z', info: 'M8 2 A6 6 0 1 1 7.99 2 Z' };
const h = (tag, attrs, ...kids) => { const el = document.createElement(tag); for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v); el.append(...kids.flat().filter(k => k != null)); return el; };
const icon = level => { const s = document.createElementNS(NS, 'svg'); s.setAttribute('viewBox', '0 0 16 16'); s.setAttribute('aria-hidden', 'true'); const p = document.createElementNS(NS, 'path'); p.setAttribute('d', SHAPE[level] || SHAPE.info); s.append(p); return s; };

const dayOf = iso => new Date(iso).toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' });
const clock = iso => new Date(iso).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });

let data = null;
let running = new Map();                                  // cook id -> name, for the cooks that are running now
const only = new URLSearchParams(location.search).get('cook');   // ?cook=<id>: just that cook's alerts
let showInfo = false;
try { showInfo = localStorage.getItem('roastNoticeInfo') === '1'; } catch { /* private window: the default stands */ }

function row(n) {
  const when = n.t ? clock(n.t) : '';
  let meta = null;
  if (n.cook_id) {
    const live = running.has(n.cook_id);
    // a cook that is running opens its live screen, a finished one its debrief
    const href = live ? './?cook=' + encodeURIComponent(n.cook_id) : 'debrief.html?cook=' + encodeURIComponent(n.cook_id);
    meta = h('span', { class: 'meta' }, 'Cook: ', h('a', { href: withKey(href) }, running.get(n.cook_id) || n.cook_name || n.cook_id),
      live ? [' ', h('i', { class: 'live' }, 'Live')] : null,
      only ? null : [h('span', { class: 'sep', 'aria-hidden': 'true' }, '|'), h('a', { href: withKey('notifications.html?cook=' + encodeURIComponent(n.cook_id)) }, 'Only this cook')],
      h('span', { class: 'sep', 'aria-hidden': 'true' }, '|'), h('span', { class: 'id' }, n.cook_id));
  }
  return h('li', {}, h('span', { class: 'lv ' + n.level }, icon(n.level), WORD[n.level] || n.level), h('span', { class: 'what' }, n.text), h('span', { class: 'when' }, when), meta);
}

function list(box, items, none) {
  box.replaceChildren();
  const shown = items.filter(n => showInfo || n.level !== 'info');
  if (!shown.length) { box.append(h('p', { class: 'empty-note' }, items.length ? `Only info messages (${items.length}). Turn on "Show info messages" to see them.` : none)); return; }
  let last = '', ul = null;
  for (const n of shown) {
    const d = n.t ? dayOf(n.t) : 'Time unknown';
    if (d !== last) { last = d; box.append(h('div', { class: 'day' }, d)); ul = h('ul', { class: 'alerts' }); box.append(ul); }
    ul.append(row(n));
  }
}

function render() {
  $('msg').textContent = '';
  $('infoWrap').hidden = false;
  $('cookSec').hidden = $('appSec').hidden = false;
  $('showInfo').checked = showInfo;
  const mine = only ? data.cooks.filter(n => n.cook_id === only) : data.cooks;
  $('scope').hidden = !only;
  if (only) {
    const name = running.get(only) || mine.find(n => n.cook_name)?.cook_name || only;
    $('scope').replaceChildren('Alerts for ', h('b', {}, name), ' · ', h('a', { href: withKey('notifications.html') }, 'Show all'), ' · ',
      h('a', { href: withKey((running.has(only) ? './?cook=' : 'debrief.html?cook=') + encodeURIComponent(only)) }, running.has(only) ? 'Open the live cook' : 'Open the debrief'));
  }
  $('appSec').hidden = !!only;                              // the app's own alerts are not about any one cook
  list($('cookList'), mine, only ? 'No alerts were kept for this cook.' : 'No alerts yet. When a cook raises a warning or an alarm it is listed here.');
  list($('appList'), data.app, 'Nothing from the app or the radio.');
  if (data.truncated) $('msg').textContent = 'Only the newest are shown.';
}

async function load() {
  const headers = KEY ? { 'X-Roast-Key': KEY } : {};
  if (FIXTURE) { const r = await fetch('fixtures/notices.json'); if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }
  // one cook: ask for that cook's own file, so an older cook is never lost behind newer alerts of other cooks
  if (only) {
    const r = await fetch('/api/cooks/' + encodeURIComponent(only) + '/notices', { headers });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    return { cooks: (d.notices || []).slice().reverse(), app: [], truncated: false };   // newest first, like the full list
  }
  // info messages are hidden by default: leave them out on the server so they cannot use up the limit
  const r = await fetch('/api/notices' + (showInfo ? '' : '?info=0'), { headers });
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
}
const refresh = () => Promise.all([load(), getOverview().catch(() => null)]).then(([d, ov]) => {
  data = d;
  if (ov) running = new Map((ov.cooks || []).map(c => [c.cook_id, c.name || c.cook_id]));   // a failed overview keeps what was known
  render();
}, e => { if (!data) $('msg').textContent = 'The notifications could not be read (' + e.message + ').'; });

$('showInfo').addEventListener('change', e => {
  showInfo = e.target.checked;
  try { localStorage.setItem('roastNoticeInfo', showInfo ? '1' : '0'); } catch { /* not saved: fine */ }
  if (data) render();
  if (!only && !FIXTURE) refresh();                         // the list was cut without (or with) info messages: ask again
});
refresh();
if (!FIXTURE) setInterval(() => { if (!document.hidden) refresh(); }, 15000);
