// The side menu (#56, docs/NAVIGATION.md, mockups/nav-rail.html): the one place that knows which pages the app has.
//
//   import { mountNav } from './nav.js';
//   mountNav('home' | 'start' | 'past');   // draws <nav class="rail"> at the left edge (a bottom bar on a phone)
//
// Home is the overview of every cook. The running cooks are listed under it, each with a dot for how it is
// going, and each links straight to that cook (the phone page at 600 px or less), so there is no question which
// cook a link means. Start is drawn only once the overview says this page may control, so a view-only link is
// never offered a page that would refuse it. The menu folds to icons (the panel key, or "[") and remembers it.
import { getOverview } from './state.js';
import { initSettings } from './settings.js';
import { soundApi, armUnlock } from './alerts.js';
import { withKey, esc, cookLabel } from './util.js';

const POLL_MS = 10000;      // the menu follows cooks starting and closing, like the cooks page does
const WAIT_MS = 2500;       // how long a slow server holds the first drawing
const FOLD = 'roastRail';
const SEEN = 'roastRailSeen';   // the last overview, so a new page draws the menu at once instead of after a fetch
// can_control is never trusted from the saved copy: a view-only link must not flash "Start a cook" because this browser once had control
const seen = () => { try { const v = JSON.parse(localStorage.getItem(SEEN)); if (v) delete v.can_control; return v; } catch (e) { return null; } };
const remember = ov => { try { localStorage.setItem(SEEN, JSON.stringify({ cooks: (ov.cooks || []).map(c => ({ cook_id: c.cook_id, name: c.name, status: c.status, attention: c.attention || null })) })); } catch (e) { /* storage blocked */ } };
const ICON = {
  home: '<path d="M4 11.5 12 4l8 7.5"/><path d="M6 10.5V20h12v-9.5"/><path d="M10 20v-5h4v5"/>',
  cook: '<path d="M12 3c1 3 4 4.5 4 8a4 4 0 0 1-8 0c0-1.4.6-2.3 1.4-3.2C10 9 11 8 11.2 6.5 11.5 5 12 4 12 3z"/><path d="M6 20h12"/>',
  start: '<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>',
  past: '<path d="M5 4.5h10a3 3 0 0 1 3 3V20H8a3 3 0 0 1-3-3z"/><path d="M5 17a3 3 0 0 1 3-3h10M9 8h5"/>',
  record: '<circle cx="12" cy="9" r="5"/><path d="M9 13.5 7.5 21 12 18.5l4.5 2.5L15 13.5"/>',
  bell: '<path d="M6 17V11a6 6 0 0 1 12 0v6l1.5 2h-15z"/><path d="M10 21h4"/>',
  probes: '<path d="M5 19V15M10 19V11M15 19V7M20 19V3"/>',
  gear: '<path d="M9.5 4.4 L10.0 1.7 L14.0 1.7 L14.5 4.4 L15.6 4.9 L17.9 3.3 L20.7 6.1 L19.1 8.4 L19.6 9.5 L22.3 10.0 L22.3 14.0 L19.6 14.5 L19.1 15.6 L20.7 17.9 L17.9 20.7 L15.6 19.1 L14.5 19.6 L14.0 22.3 L10.0 22.3 L9.5 19.6 L8.4 19.1 L6.1 20.7 L3.3 17.9 L4.9 15.6 L4.4 14.5 L1.7 14.0 L1.7 10.0 L4.4 9.5 L4.9 8.4 L3.3 6.1 L6.1 3.3 L8.4 4.9Z"/><circle cx="12" cy="12" r="3.2"/>',
  panel: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M9.5 4.5v15"/>',
};
const svg = k => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICON[k]}</svg>`;
const DOT = { behind: 'late', on_track: 'ok', ahead: 'ok' };
// An alarm or warning the server flagged on a cook shows in the menu until this browser has seen it: opening the
// cook counts as seeing it. What was seen is kept here, per browser.
const ACKED = 'roastRailAcked';
const acked = () => { try { return JSON.parse(localStorage.getItem(ACKED)) || {}; } catch (e) { return {}; } };
const ack = (cid, id) => { if (!cid || !id) return; try { const a = acked(); if (a[cid] !== id) { a[cid] = id; localStorage.setItem(ACKED, JSON.stringify(a)); } } catch (e) { /* storage blocked */ } };
const WORD = { alarm: 'alarm', warn: 'warning' };
const needs = (c, here) => c.attention && here !== 'cook:' + c.cook_id && acked()[c.cook_id] !== c.attention.id;
const SAID = { behind: 'behind', on_track: 'on track', ahead: 'ahead' };   // the dot's meaning, for anyone who cannot see its color

function folded() {
  try { const v = localStorage.getItem(FOLD); if (v) return v === 'icons'; } catch (e) { /* storage blocked */ }
  return matchMedia('(max-width: 900px)').matches;
}
function setFolded(on, save = true) {
  const root = document.documentElement;
  if (save) root.classList.add('rail-anim');   // the width eases only when a person folds it, never while a page loads
  root.classList.toggle('rail-icons', on);
  const b = document.querySelector('nav.rail .fold');
  if (b) { b.setAttribute('aria-expanded', String(!on)); b.setAttribute('aria-label', on ? 'Expand menu' : 'Collapse menu'); }
  if (save) { try { localStorage.setItem(FOLD, on ? 'icons' : 'open'); } catch (e) { /* storage blocked */ } }
}

// the page this menu is on: a section id, or 'cook:<id>' for a cook's own pages (set once the page knows its cook)
let HERE = '';
export function setHere(id) {
  HERE = id;
  const cid = id.startsWith('cook:') ? id.slice(5) : '';
  const seen0 = seen();
  const flagged = cid && (seen0?.cooks || []).find(c => c.cook_id === cid)?.attention;
  if (flagged) ack(cid, flagged.id);
  document.querySelectorAll('nav.rail a[data-section="cook:' + CSS.escape(cid) + '"] .attn, nav.rail a[data-section="cook:' + CSS.escape(cid) + '"] .attn-said').forEach(e => e.remove());
  document.querySelectorAll('nav.rail a[data-section]').forEach(a => {
    if (a.dataset.section === id) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
}

function item(id, text, icon, href, here, extra = '') {
  here = HERE;
  const cur = id === here ? ' aria-current="page"' : '';
  return `<a data-section="${esc(id)}" href="${esc(withKey(href))}" title="${esc(text)}"${cur}>${svg(icon)}<span class="t">${esc(text)}</span>${extra}</a>`;
}
const soon = (text, icon) => `<span class="item off" title="${text} (not built yet)">${svg(icon)}<span class="t">${text}</span><small class="soon" aria-hidden="true">SOON</small><span class="vh">, not built yet</span></span>`;

// Settings are global (saved per browser), so they sit at the foot of the menu
const tools = document.createElement('div');
tools.className = 'tools';

export function mountNav(here, mount = document.body) {
  if (document.querySelector('nav.rail')) return null;     // one menu, one "[" key
  HERE = here;
  armUnlock();                                             // a page with no alerts of its own still unlocks sound on the first tap
  const settings = initSettings({ sound: soundApi });      // Settings are saved in this browser, so they belong to the menu, not to a cook
  tools.innerHTML = `<button type="button" class="item cog" title="Settings" aria-label="Settings" aria-haspopup="dialog">${svg('gear')}<span class="t cog-t">Settings</span></button>`;
  const cog = tools.querySelector('.cog');
  if (here === 'settings') { cog.removeAttribute('aria-haspopup'); cog.setAttribute('aria-current', 'page'); cog.onclick = () => scrollTo({ top: 0 }); }   // already on the page
  else cog.onclick = () => settings.open();
  const nav = document.createElement('nav');
  nav.className = 'rail'; nav.setAttribute('aria-label', 'Sections');
  const draw = ov => {
    const cooks = ov?.cooks || [];
    for (const c of cooks) if (c.attention && HERE === 'cook:' + c.cook_id) ack(c.cook_id, c.attention.id);   // you are looking at it
    const running = cooks.map(c => item('cook:' + c.cook_id, c.name || cookLabel(c.cook_id) || c.cook_id, 'cook',
      './?cook=' + encodeURIComponent(c.cook_id), here,
      `<i class="dot ${DOT[c.status] || ''}" aria-hidden="true"></i>${SAID[c.status] ? `<span class="vh">, ${SAID[c.status]}</span>` : ''}` +
      (needs(c, HERE) ? `<b class="attn ${c.attention.level}" aria-hidden="true">!</b><span class="vh attn-said">, ${WORD[c.attention.level] || 'needs a look'}</span>` : ''))).join('');
    const anyNeeds = cooks.some(c => needs(c, HERE));
    const focus = nav.contains(document.activeElement) ? (document.activeElement.dataset.section || 'fold') : null;
    nav.innerHTML =
      `<button type="button" class="fold" aria-expanded="${!folded()}" aria-label="Collapse menu" title="Collapse or expand the menu ([)" aria-keyshortcuts="[">${svg('panel')}</button><hr>` +
      item('home', 'Home', 'home', 'cooks.html', here, cooks.length ? `<b class="badge${anyNeeds ? ' alert' : ''}" aria-hidden="true">${anyNeeds ? '!' : cooks.length}</b><span class="vh">, ${cooks.length} running${anyNeeds ? ', one needs a look' : ''}</span>` : '') +
      (cooks.length ? `<div class="grp">RUNNING NOW</div>${running}<div class="grp end"></div>` : '') +
      (ov?.can_control ? item('start', 'Start a cook', 'start', 'setup.html', here) : '') +
      item('past', 'Past cooks', 'past', 'debrief.html', here) +
      item('record', 'Record', 'record', 'record.html', here) +
      item('notifications', 'Notifications', 'bell', 'notifications.html', here) +
      `<hr class="soonrule">${soon('Probes', 'probes')}<span class="gap"></span>` +
      '';
    nav.append(tools);                                      // the tools row outlives every redraw: the sound key lives in it
    nav.querySelector('.fold').onclick = () => setFolded(!document.documentElement.classList.contains('rail-icons'));
    setFolded(document.documentElement.classList.contains('rail-icons'), false);   // sync the button
    if (focus) (nav.querySelector(focus === 'fold' ? '.fold' : `[data-section="${CSS.escape(focus)}"]`) || nav.querySelector('.fold')).focus();
  };
  // the width is settled before anything is fetched, so the page does not slide when the menu arrives
  document.documentElement.classList.add('has-rail');
  document.documentElement.classList.toggle('rail-icons', folded());
  mount.prepend(nav);
  nav.addEventListener('click', e => {
    const a = e.target.closest('a[data-section]');
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    const to = new URL(a.href, location.href);
    const here = (u, k) => u.searchParams.get(k) || '';
    const same = to.pathname.replace(/index\.html$/, '') === location.pathname.replace(/index\.html$/, '') && here(to, 'cook') === here(new URL(location.href), 'cook');
    if (same) { e.preventDefault(); scrollTo({ top: 0 }); }   // already here: nothing to reload
  });
  let drawn = false;
  const show = ov => { drawn = true; draw(ov); };
  const poll = () => getOverview().then(ov => { remember(ov); show(ov); }, () => { if (!drawn) show(null); });   // a failed poll keeps what was drawn
  const last = seen();
  if (last) show(last);   // the menu is there on the first frame; the fetch then corrects it
  poll();
  setTimeout(() => { if (!drawn) show(null); }, WAIT_MS);   // a hung server: the menu without Start or running cooks
  setInterval(poll, POLL_MS);
  document.addEventListener('keydown', e => {
    if (e.key !== '[' || e.repeat || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable) return;
    setFolded(!document.documentElement.classList.contains('rail-icons'));
  });
  return nav;
}
