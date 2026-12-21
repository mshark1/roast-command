// One banner system for everything the app tells the cook (#70).
//   info      fades after about 15 seconds
//   warn      stays until dismissed (or 5 minutes)
//   alarm     stays until acknowledged here (alerts.js raises it, with its sound)
//   complete  the cook is finished; stays until dismissed
// Colour is never the only signal: each level has an icon and a word. At most two show at once, alarms
// first and then the newest; the rest are counted. Acknowledging only affects this screen.
//
//   import { initBanners, showBanner, removeBanner } from './banners.js';
//   initBanners(store, { mount: element });   // the banners go at the top of `mount` (or `after: element`)
//   initBanners(store, { overlay: true });    // or float over the top of the page, so they never move the page's content
import { esc, hm, ampm, T } from './util.js';
import { noticeText } from './state.js';

const MAX_SHOWN = 2;
const EXPIRE_MS = { info: 15000, warn: 5 * 60000 };
const LEVEL = {
  info: { word: 'INFO', icon: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 7.5v.5"/>' },
  warn: { word: 'WARNING', icon: '<path d="M12 3l10 18H2L12 3z"/><path d="M12 10v5M12 18v.5"/>' },
  alarm: { word: 'ALARM', icon: '<circle cx="12" cy="12" r="9"/><path d="M12 7v6M12 16.5v.5"/>' },
  complete: { word: 'COMPLETE', icon: '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l3 3 5-6"/>' },
};
const ORDER = { alarm: 0, complete: 1, warn: 2, info: 3 };

const items = new Map();   // id -> { id, level, title, text, facts, actions, born }
const nodes = new Map();   // id -> its element, kept while the banner stays so a role=alert node is not replaced
let host = null, seq = 0;

function ensureHost() {
  if (!host) {
    host = document.createElement('div');
    host.className = 'banners';
    document.body.prepend(host);
  }
  return host;
}

// { id, level, text, title?, facts?: [string], actions?: [{ label, run }], sticky? (never expires) }. Showing an id again replaces it.
export function showBanner(b) {
  const id = b.id ?? 'b' + ++seq;
  items.set(id, { ...b, id, born: Date.now(), n: seq++ });
  const ttl = b.sticky ? 0 : EXPIRE_MS[b.level];
  if (ttl) setTimeout(() => { const x = items.get(id); if (x && x.born && Date.now() - x.born >= ttl - 50) removeBanner(id); }, ttl);
  render();
  return id;
}
export function removeBanner(id) { if (items.delete(id)) { nodes.delete(id); render(); } }

function render() {
  const h = ensureHost();
  const all = [...items.values()].sort((a, b) => ORDER[a.level] - ORDER[b.level] || b.n - a.n);
  const shown = all.slice(0, MAX_SHOWN);
  for (const b of shown) if (!nodes.has(b.id) || nodes.get(b.id).__n !== b.n) nodes.set(b.id, Object.assign(node(b), { __n: b.n }));
  for (const id of [...nodes.keys()]) if (!shown.find(b => b.id === id)) nodes.delete(id);
  const want = shown.map(b => nodes.get(b.id));
  const more = h.querySelector('.banner-more') || document.createElement('div');
  more.className = 'banner-more';
  more.textContent = `+${all.length - MAX_SHOWN} more`;
  if (all.length > MAX_SHOWN) want.push(more);
  // only touch what changed: untouched nodes stay in place, so screen readers do not read them again
  for (const c of [...h.children]) if (!want.includes(c)) c.remove();
  want.forEach((n, i) => { if (h.children[i] !== n) h.insertBefore(n, h.children[i] || null); });
}

function node(b) {
  const L = LEVEL[b.level] || LEVEL.info;
  const e = document.createElement('div');
  e.className = 'banner banner-' + b.level;
  e.setAttribute('role', b.level === 'alarm' ? 'alert' : 'status');
  const tag = document.createElement('div');
  tag.className = 'banner-tag';
  tag.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${L.icon}</svg><b>${L.word}</b>`;
  const body = document.createElement('div');
  body.className = 'banner-body';
  if (b.title) { const t = document.createElement('div'); t.className = 'banner-title'; t.textContent = b.title; body.append(t); }
  const p = document.createElement('div'); p.textContent = b.text || ''; body.append(p);
  if (b.facts && b.facts.length) {
    const ul = document.createElement('ul');
    for (const f of b.facts) { const li = document.createElement('li'); li.textContent = f; ul.append(li); }
    body.append(ul);
  }
  e.append(tag, body);
  const acts = b.actions || [{ label: 'Dismiss', run: () => {} }];
  for (const a of acts) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.textContent = a.label;
    btn.onclick = () => { removeBanner(b.id); a.run && a.run(); };
    e.append(btn);
  }
  return e;
}

// The facts of a finished cook, from its own events only. Nothing is guessed: a line is left out when its
// event is missing.
export function completeFacts(st) {
  const ev = st.events || [];
  const first = f => ev.find(e => f(e) && !/^(door|setpoint)\b/.test((e.note || '').trim().toLowerCase()));
  const inE = first(e => e.phase === 'low_roast'), pull = first(e => e.phase === 'rest' || e.phase === 'sear_preheat'), done = first(e => e.phase === 'done');
  const out = [];
  if (inE) out.push('In the oven at ' + ampm(T(inE.t)));
  if (pull) out.push('Pulled at ' + ampm(T(pull.t)) + (st.plan && st.plan.pull_temp_f ? ` (target ${Math.round(st.plan.pull_temp_f)}°F)` : ''));
  if (done) {
    const dinner = T(st.plan && st.plan.dinner_time), at = T(done.t);
    let s = 'Served at ' + ampm(at);
    if (dinner != null && at != null) {
      const m = Math.round((at - dinner) / 60000);
      s += m === 0 ? ', on the dinner target' : m < 0 ? `, ${-m} min before the ${ampm(dinner)} dinner target` : `, ${m} min after the ${ampm(dinner)} dinner target`;
    }
    out.push(s);
  }
  return out;
}

const SEEN = 'rc-complete-seen';
const RECENT_MS = 6 * 3600000;   // an old finished cook opened later is not news

export function initBanners(store, { mount, after, overlay } = {}) {
  const h = ensureHost();
  if (overlay) h.classList.add('over');
  else if (after) after.after(h); else if (mount) mount.prepend(h);
  const seen = () => { try { return sessionStorage.getItem(SEEN) || ''; } catch (e) { return ''; } };
  const markSeen = id => { try { sessionStorage.setItem(SEEN, id); } catch (e) { /* storage blocked */ } };
  store.subscribe((view, why) => {
    if (why === 'notice') {
      const n = view.notices[view.notices.length - 1];
      // alarms are raised by alerts.js with their sound; command results already show a toast
      if (n && (n.level === 'info' || n.level === 'warn') && !n.relink && !String(n.id).startsWith('local-') && Date.now() - n.rx < 5000) {
        showBanner({ id: 'notice-' + n.id + '|' + n.t, level: n.level, text: noticeText(n) });
      }
    }
    const st = view.state;
    if (!st || (why !== 'state' && why !== 'snapshot')) return;
    if (st.phase === 'done' && st.cook_id) {
      const done = (st.events || []).find(e => e.phase === 'done');
      const recent = done && (T(st.now) ?? Date.now()) - T(done.t) < RECENT_MS;
      if (recent && seen() !== st.cook_id) {
        // a cook marked done before its food is safe must not read as good news
        const unsafe = ((st.prediction && st.prediction.notes) || []).find(n => /^NOT SAFE/i.test(n)) || '';
        const cur = items.get('complete');
        if (!cur || cur.key !== unsafe) {
          const actions = [{ label: 'Dismiss', run: () => markSeen(st.cook_id) }];
          showBanner(unsafe
            ? { id: 'complete', key: unsafe, sticky: true, level: 'warn', title: 'Cook marked done, but not safe yet', text: unsafe, actions }
            : { id: 'complete', key: unsafe, level: 'complete', title: 'Mission complete', text: 'The cook is marked done.', facts: completeFacts(st), actions });
        }
      }
    } else if (items.has('complete')) removeBanner('complete');   // undone, or another cook
  });
}
