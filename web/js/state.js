// Data layer: WebSocket /ws (or fixtures), reading history, local clock, subscribe API.
//
//   import { store } from './state.js';
//   store.subscribe((view, why) => ...);   // why: 'snapshot'|'state'|'readings'|'notice'|'conn'
//   store.start();
//
// view = { state, series: {probe_id: [[ms, temp_f], ...]}, notices: [...], conn, mode,
//          canControl, key, now() }
//
// Several cooks (docs/VIEW_STATE.md "Several cooks"): a page opened with ?cook=<id> follows that cook.
// Without it, it follows the only active cook, as before; once two are active the server sends the
// list of cooks and closes the socket, and the page goes to the overview (cooks.html).
import { T, esc, withKey } from './util.js';

const q = new URLSearchParams(location.search);
if (q.get('key')) {
  sessionStorage.setItem('roastKey', q.get('key'));
  // keep the key out of the address bar (and out of screenshots of the TV)
  q.delete('key');
  history.replaceState(null, '', location.pathname + (q.toString() ? '?' + q : '') + location.hash);
}
// fetch() throws before sending when a header has a character outside Latin-1 (an emoji, or a curly
// quote from a phone keyboard), and the key travels in the X-Roast-Key header. Such a key cannot
// match anyway, so treat it as no key: the pages load and are view-only, like with any wrong key.
// A space or tab at either end of a copied link is dropped by the browser in a header, but not in the WebSocket's URL, so
// trim it here and every request sends the same key (#309).
const stored = (sessionStorage.getItem('roastKey') || '').replace(/^[ \t]+|[ \t]+$/g, '');
export const KEY = /^[\t\x20-\x7e\x80-\xff]*$/.test(stored) ? stored : '';
export const FIXTURE = q.get('fixture') === '1';
export const PLAY = FIXTURE && q.get('play') === '1';
// the cook this page follows; '' = the only active cook
export const COOK = q.get('cook') || '';
const PLAY_SPEED = Math.max(1, parseFloat(q.get('speed')) || 600);

const subs = new Set();
const view = {
  state: null, series: {}, roles: {}, notices: [], conn: 'connecting', mode: FIXTURE ? (PLAY ? 'play' : 'fixture') : 'live',
  key: KEY, cookId: COOK, overview: null, get canControl() { return !!(this.state && this.state.can_control); },
  over: new Set(),   // alerts that are over, as alertKey(): their notices are gone; alerts.js and banners.js take down the rest
  lastMsgAt: 0, lastReadingAt: 0,
  // server clock now, ticking locally at state.speed
  now() {
    if (!this.state) return Date.now();
    return this._now0 + (performance.now() - this._recv) * (this.state.speed || 1);
  },
  _now0: Date.now(), _recv: performance.now(),
};

function emit(why) { for (const f of subs) { try { f(view, why); } catch (e) { console.error(e); } } }

function setState(st, withReadings) {
  if (PLAY) st.speed = PLAY_SPEED;
  view.state = st;
  view._now0 = T(st.now); view._recv = performance.now();
  if (withReadings) {
    view.series = {}; view.roles = {};
    addReadings(st.readings || []);
  }
  delete st.readings;
}

function addReadings(rs) {
  for (const r of rs) {
    const s = view.series[r.probe_id] || (view.series[r.probe_id] = []);
    const t = T(r.t);
    view.roles[r.probe_id] = r.role;
    if (s.length && s[s.length - 1][0] > t) { s.push([t, r.temp_f]); s.sort((a, b) => a[0] - b[0]); }
    else s.push([t, r.temp_f]);
    view.lastReadingAt = Math.max(view.lastReadingAt, t); view.lastReadingRx = Date.now();
  }
}

export const pullAlarmKey = n => (n.cook_id || '') + '|' + n.pull_alarm;
// What the server ends an alert by: a pull alarm's id, or the kind of a step alert ("sear-out"). null: it is never ended.
export const alertKey = n => n.pull_alarm ? pullAlarmKey(n) : n.step_alert ? (n.cook_id || '') + '|step|' + n.step_alert : null;
// Take down the alerts for which done(notice) is true: answered with a reading, the next step marked, or replaced by another.
function endAlerts(done) {
  const gone = view.notices.filter(n => alertKey(n) && done(n));
  if (!gone.length) return;
  gone.forEach(n => view.over.add(alertKey(n)));
  view.notices = view.notices.filter(n => !gone.includes(n));
  emit('over');
}
// This cook's own State says which ones still hold, for a page that missed the message. A State made before the notice cannot.
const holds = (n, st) => n.pull_alarm ? n.pull_alarm === st.pull_alarm : !st.step_alerts || st.step_alerts.includes(n.step_alert);
const overByState = st => endAlerts(n => n.cook_id === st.cook_id && !holds(n, st) && T(st.now) >= T(n.t));

function handle(msg) {
  view.lastMsgAt = Date.now();
  switch (msg.type) {
    case 'snapshot': setState(msg.state, true); overByState(msg.state); emit('snapshot'); break;
    case 'state': setState(msg.state, false); overByState(msg.state); emit('state'); break;
    case 'readings': addReadings(msg.readings || []); emit('readings'); break;
    case 'cooks': sentAway = true; break;   // the socket closes next; see ws.onclose
    case 'alarm_over': endAlerts(n => alertKey(n) === alertKey(msg)); break;
    case 'notice':
      view.over.delete(alertKey(msg));   // the same alert again
      // a pull alarm that repeats replaces the one before it: its reading is out of date
      view.notices = view.notices.filter(n => n.id !== msg.id && !(msg.pull_alarm && n.pull_alarm && n.cook_id === msg.cook_id));
      view.notices.push({ ...msg, rx: Date.now(), other: isOther(msg) });
      if (view.notices.length > 40) view.notices.shift();
      emit('notice'); break;
    default: break;
  }
}

// A notice about another cook than the one on this page (notices from every cook reach every page).
function isOther(n) {
  const mine = view.state ? view.state.cook_id : COOK;
  return !!n.cook_id && !!mine && n.cook_id !== mine;
}
// Link to a cook's page of the same kind as this one (dashboard or phone).
export function cookHref(cookId) {
  const page = /phone\.html$/.test(location.pathname) ? 'phone.html' : './';
  return withKey(page + '?cook=' + encodeURIComponent(cookId));
}
// Notice text as HTML; a notice about another cook starts with that cook's name, linked to its page.
export function noticeHtml(n) {
  if (!n.other) return esc(n.text);
  return `<a class="othercook" href="${esc(cookHref(n.cook_id))}">${esc(n.cook_name || n.cook_id)}</a>: ${esc(n.text)}`;
}
// The same as plain text, for places that cannot hold a link.
export const noticeText = n => (n.other ? (n.cook_name || n.cook_id) + ': ' : '') + n.text;

// The overview page lists every cook. Pages go there when the server says they must pick one.
export function toOverview() { location.href = withKey('cooks.html'); }

// Local notices (command results, connection) share the notices list.
export function localNotice(level, text) {
  handle({ type: 'notice', id: 'local-' + Math.random().toString(36).slice(2), level, text, t: new Date(view.now()).toISOString() });
}

function setConn(c) { if (view.conn !== c) { view.conn = c; emit('conn'); } }

// ---------------------------------------------------------------- live
let ws = null, backoff = 1000, sentAway = false, onCooks = toOverview;
function connect() {
  const p = new URLSearchParams();
  if (KEY) p.set('key', KEY);
  if (COOK) p.set('cook', COOK);
  const url = (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws' + (p.toString() ? '?' + p : '');
  try { ws = new WebSocket(url); } catch (e) { retry(); return; }
  ws.onopen = () => { backoff = 1000; setConn('live'); };
  ws.onmessage = ev => { try { handle(JSON.parse(ev.data)); } catch (e) { console.error('bad message', e); } };
  ws.onclose = ev => {
    ws = null;
    // 4409: several cooks and this page named none; 4404: this cook is not active (closed, or a wrong id)
    if (sentAway || ev.code === 4409 || ev.code === 4404) { sentAway = false; onCooks(ev.code); return; }
    retry();
  };
  ws.onerror = () => { try { ws && ws.close(); } catch (e) { /* ignore */ } };
}
function retry() {
  setConn('lost');
  setTimeout(connect, backoff);
  backoff = Math.min(15000, backoff * 2);
}

// ---------------------------------------------------------------- overview
// GET /api/overview (fixture: fixtures/overview.json): every active cook, resumable cooks and probes.
export async function getOverview() {
  const r = await fetch(FIXTURE ? 'fixtures/overview.json' : '/api/overview', { headers: KEY ? { 'X-Roast-Key': KEY } : {} });
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
}
// GET /api/radio/heard (fixture: fixtures/heard.json): every device the radio hears, ours first (#114), and
// GET /api/radio/models (fixture: fixtures/models.json): the probe models the app supports.
const getJson = async (live, fixture) => {
  const r = await fetch(FIXTURE ? fixture : live, { headers: KEY ? { 'X-Roast-Key': KEY } : {} });
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
};
export const getHeard = () => getJson('/api/radio/heard', 'fixtures/heard.json');
export const getModels = () => getJson('/api/radio/models', 'fixtures/models.json');
// Keep view.overview fresh (for the "all cooks" link and cook names); emits 'cooks'.
let watching = false;
export function watchCooks(everyMs = 30000) {
  if (watching) return; watching = true;
  const once = async () => {
    try { view.overview = await getOverview(); emit('cooks'); } catch (e) { /* server busy or gone: try later */ }
  };
  once();
  if (!FIXTURE) setInterval(once, everyMs);
}

// ---------------------------------------------------------------- fixtures
async function fixture() {
  if (!PLAY) {
    const st = await (await fetch('fixtures/state.json')).json();
    setConn('fixture');
    handle({ type: 'snapshot', state: st });
    return;
  }
  const tl = await (await fetch('fixtures/cook_timeline.json')).json();
  const msgs = tl.messages || [];
  setConn('fixture');
  const loop = async () => {
    for (let i = 0; i < msgs.length; i++) {
      handle(JSON.parse(JSON.stringify(msgs[i].msg)));
      const next = msgs[i + 1];
      const dt = next ? (T(next.at) - T(msgs[i].at)) / PLAY_SPEED : 8000;
      await new Promise(r => setTimeout(r, Math.min(Math.max(dt, 50), 8000)));
    }
    view.notices = [];
    loop();
  };
  loop();
}

let started = false;
export const store = {
  view,
  subscribe(fn) { subs.add(fn); if (view.state) fn(view, 'snapshot'); return () => subs.delete(fn); },
  // opts.onCooks(code): what to do when the server says to pick a cook (default: go to the overview)
  start(opts = {}) {
    if (started) return; started = true;
    if (opts.onCooks) onCooks = opts.onCooks;
    if (FIXTURE) fixture().catch(e => { console.error(e); setConn('lost'); });
    else connect();
  },
};
