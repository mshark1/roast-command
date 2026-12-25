// Commands: POST /api/command etc. with X-Roast-Key (docs/VIEW_STATE.md "Commands").
// A page opened with ?cook=<id> sends its commands to that cook (/api/cooks/<id>/command).
import { KEY, FIXTURE, COOK, store, localNotice, toOverview } from './state.js';
import { esc } from './util.js';
import { silence } from './alerts.js';

async function post(path, body) {
  if (FIXTURE) {
    localNotice('info', `Fixture mode: ${path} ${body && body.cmd ? body.cmd : ''} not sent`);
    return { ok: true, message: 'fixture mode: not sent' };
  }
  try {
    const r = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Roast-Key': KEY },
      body: JSON.stringify(body ?? {}),
    });
    let j = null;
    try { j = await r.json(); } catch (e) { /* non-JSON */ }
    if (!j) j = { ok: r.ok, message: r.ok ? 'ok' : `HTTP ${r.status}` };
    if (!r.ok && j.ok == null) j.ok = false;
    j.status = r.status;
    // the server pushes its own warn notice for failed commands; only report transport errors here
    return j;
  } catch (e) {
    localNotice('alarm', 'Command not sent: server unreachable');
    return { ok: false, message: String(e) };
  }
}

// t: optional Date/ms/iso to backdate the command
export function command(cmd, args = {}, t = null) {
  let iso = null;
  if (t != null) {  // local time with offset, matching the server's aware datetimes
    const d = new Date(t), o = -d.getTimezoneOffset(), p = n => String(Math.floor(Math.abs(n))).padStart(2, '0');
    iso = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}${o >= 0 ? '+' : '-'}${p(o / 60)}:${p(o % 60)}`;
  }
  const path = COOK ? `/api/cooks/${encodeURIComponent(COOK)}/command` : '/api/command';
  return post(path, { cmd, args, t: iso }).then(r => {
    // 409: several cooks are active and this page named none; 404: this cook is no longer active
    if (r.status === 409 || (COOK && r.status === 404)) toOverview();
    return r;
  });
}
export const startCook = body => post('/api/cook', body);

// After a battery change the radio asks before following a new transmitter id: an alarm notice
// with `relink` {model, old_id, new_id}, and the open question in State `radio.relink`
// (docs/VIEW_STATE.md). Pages show the questions from State, so a reloaded page still has them
// and two cooks' pages show one question once; these add its two answer buttons.
export function relinkQuestions(st) { return (st && st.radio && st.radio.relink) || []; }
export function relinkButtons(q, canControl) {
  if (!canControl) return '';
  const b = (ok, label) => `<button type="button" class="relink-btn" data-model="${esc(q.model)}" data-old="${esc(q.old_id)}" data-new="${esc(q.new_id)}" data-ok="${ok}">${label}</button>`;
  return `<span class="relink">${b(1, 'Accept')}${b(0, 'Not mine')}</span>`;
}
export function bindRelinkButtons(el) {
  el.addEventListener('click', async e => {
    const btn = e.target.closest('.relink-btn');
    if (!btn) return;
    const { model, old: old_id, new: new_id } = btn.dataset;
    el.querySelectorAll('.relink-btn').forEach(x => { if (x.dataset.new === new_id && x.dataset.model === model) x.disabled = true; });
    const j = await post('/api/radio/relink', { model, old_id, new_id, accept: btn.dataset.ok === '1' });
    if (j.ok) silence();
    localNotice(j.ok ? 'info' : 'warn', j.message || (j.ok ? 'answered' : 'not answered'));
  });
}
// SILENCE on a pull alarm: the server stops repeating it, on every screen. It may be another cook's than this page's.
export const silenceAlarm = (cookId, pullAlarm) =>
  post(`/api/cooks/${encodeURIComponent(cookId)}/command`, { cmd: 'silence', args: { pull_alarm: pullAlarm }, t: null });
export const resumeCook = cookId => post('/api/cook/resume', cookId ? { cook_id: cookId } : {});
export const closeCook = cookId => post(`/api/cooks/${encodeURIComponent(cookId)}/close`, {});
// action: 'move' | 'share' | 'remove' (cook_id null with remove: from every cook)
export const assignProbe = (probeId, cookId, action) => post('/api/probes/assign', { probe_id: probeId, cook_id: cookId, action });

// Cook profiles and their defaults: {default, profiles: [...]} (roastcmd/profiles.py catalog()).
export async function getProfiles() {
  const r = await fetch(FIXTURE ? 'fixtures/profiles.json' : '/api/profiles');
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
}

export async function planPreview(params) {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v != null && v !== '') u.set(k, v);
  const r = await fetch('/api/plan_preview?' + u, { headers: KEY ? { 'X-Roast-Key': KEY } : {} });
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
}

// The cooking stories the practice cooks can borrow from (roastcmd/presim_stories.py).
export async function getStories() {
  const r = await fetch('/api/stories');
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
}

// Practice cooks (GET /api/practice_cooks): calls onLine for the shared plan, then for each cook as it finishes.
export async function practiceCooks(params, onLine, signal) {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v != null && v !== '') u.set(k, v);
  const r = await fetch('/api/practice_cooks?' + u, { signal, headers: KEY ? { 'X-Roast-Key': KEY } : {} });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).message || 'HTTP ' + r.status);
  const rd = r.body.pipeThrough(new TextDecoderStream()).getReader();
  for (let buf = ''; ;) {
    const { done, value } = await rd.read();
    if (done) return;
    const parts = (buf + value).split('\n');
    buf = parts.pop();
    for (const p of parts) {
      const x = JSON.parse(p);
      if (x.error) throw new Error(x.error);
      onLine(x);
    }
  }
}

// Show/enable elements marked [data-control] only when the server grants control.
export function bindControlVisibility(root = document) {
  const apply = v => {
    const on = v.canControl && v.conn !== 'lost';
    root.querySelectorAll('[data-control]').forEach(el => {
      el.hidden = !v.canControl;
      el.querySelectorAll('button,input,select').forEach(b => { b.disabled = !on; });
      if (el.matches('button,input,select')) el.disabled = !on;
    });
  };
  store.subscribe(apply);
}
