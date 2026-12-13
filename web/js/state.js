// Data layer: WebSocket /ws (or fixtures), reading history, local clock, subscribe API.
//
//   import { store } from './state.js';
//   store.subscribe((view, why) => ...);   // why: 'snapshot'|'state'|'readings'|'notice'|'conn'
//   store.start();
//
// view = { state, series: {probe_id: [[ms, temp_f], ...]}, notices: [...], conn, mode,
//          canControl, key, now() }
import { T } from './util.js';

const q = new URLSearchParams(location.search);
if (q.get('key')) {
  sessionStorage.setItem('roastKey', q.get('key'));
  // keep the key out of the address bar (and out of screenshots of the TV)
  q.delete('key');
  history.replaceState(null, '', location.pathname + (q.toString() ? '?' + q : '') + location.hash);
}
export const KEY = sessionStorage.getItem('roastKey') || '';
export const FIXTURE = q.get('fixture') === '1';
export const PLAY = FIXTURE && q.get('play') === '1';
const PLAY_SPEED = Math.max(1, parseFloat(q.get('speed')) || 600);

const subs = new Set();
const view = {
  state: null, series: {}, roles: {}, notices: [], conn: 'connecting', mode: FIXTURE ? (PLAY ? 'play' : 'fixture') : 'live',
  key: KEY, get canControl() { return !!(this.state && this.state.can_control); },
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

function handle(msg) {
  view.lastMsgAt = Date.now();
  switch (msg.type) {
    case 'snapshot': setState(msg.state, true); emit('snapshot'); break;
    case 'state': setState(msg.state, false); emit('state'); break;
    case 'readings': addReadings(msg.readings || []); emit('readings'); break;
    case 'notice':
      view.notices = view.notices.filter(n => n.id !== msg.id);
      view.notices.push({ ...msg, rx: Date.now() });
      if (view.notices.length > 40) view.notices.shift();
      emit('notice'); break;
    default: break;
  }
}

// Local notices (command results, connection) share the notices list.
export function localNotice(level, text) {
  handle({ type: 'notice', id: 'local-' + Math.random().toString(36).slice(2), level, text, t: new Date(view.now()).toISOString() });
}

function setConn(c) { if (view.conn !== c) { view.conn = c; emit('conn'); } }

// ---------------------------------------------------------------- live
let ws = null, backoff = 1000;
function connect() {
  const url = (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws' + (KEY ? '?key=' + encodeURIComponent(KEY) : '');
  try { ws = new WebSocket(url); } catch (e) { retry(); return; }
  ws.onopen = () => { backoff = 1000; setConn('live'); };
  ws.onmessage = ev => { try { handle(JSON.parse(ev.data)); } catch (e) { console.error('bad message', e); } };
  ws.onclose = () => { ws = null; retry(); };
  ws.onerror = () => { try { ws && ws.close(); } catch (e) { /* ignore */ } };
}
function retry() {
  setConn('lost');
  setTimeout(connect, backoff);
  backoff = Math.min(15000, backoff * 2);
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
  start() {
    if (started) return; started = true;
    if (FIXTURE) fixture().catch(e => { console.error(e); setConn('lost'); });
    else connect();
  },
};
