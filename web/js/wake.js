// Keep a phone screen awake while a cook is running (#55).
//   - holds a screen wake lock while a cook is running (after setup) until it is DONE
//   - asks again when the page comes back into view (browsers drop the lock when the tab is hidden)
//   - a key turns it off and on; the choice is remembered per browser
//   - where the browser has no wake lock (plain http on a LAN address has none) the key is grayed out and says why;
//     where it refuses the request, the key says so and a tap tries again
//
//   import { initWake } from './wake.js';
//   initWake(store, { mount: element });
const PREF = 'rc-wake';

let want = true;
try { want = localStorage.getItem(PREF) !== 'off'; } catch (e) { /* storage blocked */ }
let lock = null, pending = false, phase = null, refused = false, keyEl = null, noteEl = null;
const supported = () => typeof navigator !== 'undefined' && !!navigator.wakeLock;
const cooking = () => phase != null && phase !== 'done' && phase !== 'setup';   // 'setup' with no cook_id means nothing is running

async function hold() {
  if (!supported() || lock || pending || !want || !cooking() || document.visibilityState !== 'visible') return;
  pending = true;   // state messages arrive every few seconds; don't stack requests while one is in flight
  try {
    const l = await navigator.wakeLock.request('screen');
    if (!want || !cooking()) { try { await l.release(); } catch (e) { /* already released */ } }   // changed while waiting
    else {
      lock = l; refused = false;
      l.addEventListener('release', () => { if (lock === l) lock = null; render(); });
    }
  } catch (e) { refused = true; }   // not allowed here (often a non-secure page), or low battery
  finally { pending = false; }
  render();
}

async function drop() {
  const l = lock; lock = null;
  try { if (l) await l.release(); } catch (e) { /* already released */ }
  render();
}

function render() {
  if (!keyEl) return;
  const on = !!lock;
  keyEl.disabled = !supported();
  if (!supported()) {
    keyEl.textContent = 'AWAKE UNAVAILABLE';
    keyEl.title = window.isSecureContext ? "This browser can't keep the screen awake."
      : 'Browsers only allow this on a secure (https) page. This page is plain http, so the screen will sleep as usual.';
    keyEl.setAttribute('aria-pressed', 'false');
    if (noteEl) { noteEl.hidden = false; noteEl.textContent = window.isSecureContext ? "This browser can't keep the screen awake, so it will sleep as usual."
      : 'Keeping the screen awake needs a secure (https) page. This page is plain http, so the screen will sleep as usual.'; }
    return;
  }
  if (noteEl) noteEl.hidden = true;
  // three kinds of "not holding": switched off, wanted but waiting for a cook, wanted and running but not held
  keyEl.textContent = on ? 'SCREEN ON' : !want ? 'SCREEN AUTO-OFF' : refused ? 'AWAKE BLOCKED' : cooking() ? 'TAP TO KEEP AWAKE' : 'AWAKE DURING COOK';
  keyEl.classList.toggle('wake-on', on);
  keyEl.setAttribute('aria-pressed', String(want));
  keyEl.title = on ? 'The screen stays awake during the cook. Tap to let it sleep.'
    : !want ? 'The screen will sleep normally. Tap to keep it awake during the cook.'
    : refused ? 'This browser would not keep the screen awake (some only allow it on a secure page). Tap to try again.'
    : cooking() ? 'The screen lock was lost. Tap to keep it awake again.'
    : 'The screen will stay awake while a cook is running. Tap to turn this off.';
}

// The keys of several features share one container, so they wrap together as a pair (same helper as alerts.js).
function keyGroup(mount) {
  let g = mount.querySelector(':scope > .keys');
  if (!g) { g = document.createElement('span'); g.className = 'keys'; mount.append(g); }
  return g;
}

export function initWake(store, { mount } = {}) {
  keyEl = document.createElement('button');
  keyEl.type = 'button';
  keyEl.className = 'wake';
  keyEl.onclick = () => {
    if (want && !lock && cooking()) { refused = false; hold(); return; }   // blocked or lost during a cook: tap tries again, never turns it off
    want = !want;
    try { localStorage.setItem(PREF, want ? 'on' : 'off'); } catch (e) { /* storage blocked */ }
    if (want) hold(); else drop();
    render();
  };
  if (mount) {
    keyGroup(mount).append(keyEl);
    noteEl = document.createElement('div'); noteEl.className = 'wake-note'; noteEl.hidden = true;
    mount.after(noteEl);
  }
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') hold(); });
  store.subscribe((view) => {
    phase = view.state && view.state.cook_id ? view.state.phase : null;   // no cook_id: nothing is running
    if (cooking()) hold(); else { refused = false; drop(); }   // a refusal belongs to one cook; don't carry it past DONE
  });
  render();
}
