// Keep a phone screen awake while a cook is running (#55).
//   - holds a screen wake lock from the first snapshot until the cook is DONE
//   - asks again when the page comes back into view (browsers drop the lock when the tab is hidden)
//   - a key turns it off and on; the choice is remembered per browser
//   - where the browser has no wake lock (or refuses it, as some do over plain HTTP), the key says so
//
//   import { initWake } from './wake.js';
//   initWake(store, { mount: element });
const PREF = 'rc-wake';

let want = true;
try { want = localStorage.getItem(PREF) !== 'off'; } catch (e) { /* storage blocked */ }
let lock = null, phase = null, refused = false, keyEl = null;
const supported = () => typeof navigator !== 'undefined' && !!navigator.wakeLock;
const cooking = () => phase != null && phase !== 'done';

async function hold() {
  if (!supported() || lock || !want || !cooking() || document.visibilityState !== 'visible') return;
  try {
    lock = await navigator.wakeLock.request('screen');
    refused = false;
    lock.addEventListener('release', () => { lock = null; render(); });
  } catch (e) { refused = true; }   // not allowed here (often a non-secure page), or low battery
  render();
}

async function drop() {
  const l = lock; lock = null;
  try { if (l) await l.release(); } catch (e) { /* already released */ }
  render();
}

function render() {
  if (!keyEl) return;
  keyEl.hidden = !supported();
  const on = !!lock;
  keyEl.textContent = on ? 'SCREEN ON' : refused && want ? 'AWAKE BLOCKED' : 'SCREEN AUTO-OFF';
  keyEl.classList.toggle('wake-on', on);
  keyEl.setAttribute('aria-pressed', String(on));
  keyEl.title = on ? 'The screen stays awake during the cook. Tap to let it sleep.'
    : !want ? 'The screen will sleep normally. Tap to keep it awake during the cook.'
    : refused ? 'This browser would not keep the screen awake (some only allow it on a secure page). Tap to try again.'
    : 'The screen stays awake while a cook is running.';
}

export function initWake(store, { mount } = {}) {
  keyEl = document.createElement('button');
  keyEl.type = 'button';
  keyEl.className = 'wake';
  keyEl.onclick = () => {
    if (want && refused && !lock) { refused = false; hold(); return; }   // blocked: tap tries again
    want = !want;
    try { localStorage.setItem(PREF, want ? 'on' : 'off'); } catch (e) { /* storage blocked */ }
    if (want) hold(); else drop();
    render();
  };
  if (mount) mount.append(keyEl);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') hold(); });
  store.subscribe((view) => {
    phase = view.state ? view.state.phase : null;
    if (cooking()) hold(); else drop();
  });
  render();
}
