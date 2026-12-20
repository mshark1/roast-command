// Commands: POST /api/command etc. with X-Roast-Key (docs/VIEW_STATE.md "Commands").
// A page opened with ?cook=<id> sends its commands to that cook (/api/cooks/<id>/command).
import { KEY, FIXTURE, COOK, store, localNotice, toOverview } from './state.js';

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
