// Settings panel (#60): one place for the options of this browser, on the dashboard and on the phone.
//   - sound on or off (the key in the header does the same), volume, which alert levels make a sound
//   - which sound set, with a preview button for each level
//   - look (night, day, high contrast, scanlines) and comfort (reduce motion)
//   - the unit for typing a weight on the setup page
//   - phone vibration
// Everything is saved in this browser only (prefs.js); sound on/off and the sound set keep their own keys
// (alerts.js, soundsets.js).
//
//   import { initSettings } from './settings.js';
//   initSettings({ mount: element, keyClass: 'tbtn', group: false });
import { SETS, currentSet, chooseSet } from './soundsets.js';
import { keyGroup, withKey } from './util.js';
import { prefs, save, ALARM_FLOOR } from './prefs.js';
import { THEMES, UNLOCKABLE, getTheme, setTheme, getFx, setFx, getMotion, setMotion } from './theme.js';

const LEVELS = [['info', 'Info', 'Something happened, nothing to do'], ['warn', 'Warning', 'Attention soon, such as about 15 min to the pull']];
let uid = 0;

function el(tag, props = {}, ...kids) {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids);
  return e;
}

// the whole row is a label for its main control, so tapping the name checks the box or picks the set
function row(label, hint, control, target) {
  const l = el('label', { className: 'set-row' }, el('span', { className: 'set-l' }, el('b', { textContent: label }), hint ? el('small', { textContent: hint }) : ''), control);
  if (target) { target.id = target.id || 'set-c' + (++uid); l.htmlFor = target.id; }
  return l;
}
function check(checked, onchange, label) {
  const i = el('input', { type: 'checkbox', checked });
  i.setAttribute('aria-label', label);
  i.onchange = () => onchange(i.checked);
  return i;
}


let soundOn = null;   // the Sound on box now showing, so a tap that unlocks the audio can tick it

// A theme's colors in a small sample (`data-preview` is defined in css/tokens.css): Match this device shows Night and Day side by side.
function swatch(k) {
  const one = () => el('span', { className: 'set-sw-one' }, el('b', { textContent: 'Aa 129\u00b0' }), el('i', { className: 'g' }), el('i', { className: 'w' }), el('i', { className: 'c' }));
  const mk = t => { const x = one(); x.setAttribute('data-preview', t); return x; };
  const w = el('span', { className: 'set-sw' }, ...(k === 'auto' ? [mk('night'), mk('day')] : [mk(k)]));
  w.setAttribute('aria-hidden', 'true');
  return w;
}

// Which looks the Record has unlocked, from the same awards the Record page reads (null when it cannot be read).
async function unlockedLooks() {
  try {
    const fixture = new URLSearchParams(location.search).get('fixture') === '1';
    const r = await fetch(fixture ? 'fixtures/awards.json' : '/api/awards');
    return r.ok ? (await r.json()).themes || [] : null;
  } catch (e) { return null; }
}

// The sections of Settings, into `box`. The dialog (sound and the quick ones) and the page (settings.html) both use this.
// `page`: sections are h2 and each theme shows a sample of its colors.
export function fillSettings(box, { sound, close = () => {}, page = false } = {}) {
  const H = page ? 'h2' : 'h3';
  soundOn = null;
  box.append(el(H, { textContent: 'Look' }));
  const nowT = getTheme();
  for (const [k, name, hint] of THEMES) {
    const r = el('input', { type: 'radio', name: 'set-theme', checked: k === nowT });
    r.setAttribute('aria-label', name);
    r.onchange = () => setTheme(k);
    box.append(row(name, hint, el('div', { className: 'set-ctl' }, ...(page ? [swatch(k)] : []), r), r));
  }
  // Looks the Record unlocks: shown from the start, with how to earn them. The server says which are open; until it answers they cannot be
  // picked. A look already saved is never changed here, whatever the server says: the choice belongs to the user.
  const locks = new Map();
  for (const [k, name, hint] of UNLOCKABLE) {
    const r = el('input', { type: 'radio', name: 'set-theme', checked: k === nowT, disabled: true });
    r.setAttribute('aria-label', name);
    r.onchange = () => setTheme(k);
    const rw = row(name, hint, el('div', { className: 'set-ctl' }, ...(page ? [swatch(k)] : []), r), r);
    const how = el('small', { className: 'set-how', textContent: 'Checking the Record…' });
    rw.querySelector('.set-l').append(how);
    locks.set(k, { r, how, hint });
    box.append(rw);
  }
  unlockedLooks().then(list => {
    for (const [k, { r, how }] of locks) {
      const t = list && list.find(x => x.id === k);
      r.disabled = !(t && t.unlocked);
      how.textContent = !t ? 'Could not check the Record. Locked for now.'
        : t.unlocked ? 'Unlocked.' : `Locked. ${t.how}${t.left ? ` ${t.left} to go.` : ''}`;
    }
  });
  const fxc = check(getFx(), setFx, 'Scanlines and glow');
  box.append(row('Scanlines and glow', 'Turns off the scanline overlay (the dot pattern in Day) and the glow on text and panels, for a flatter, sharper screen. High contrast has neither, so this changes nothing there.', fxc, fxc));

  box.append(el(H, { textContent: 'Comfort' }));
  const mo = check(getMotion() === 'reduce', v => setMotion(v ? 'reduce' : 'auto'), 'Reduce motion');
  box.append(row('Reduce motion', 'No animation or fades. Off follows your device setting. An alarm still shows its banner, its words and its sound.', mo, mo));
  box.append(el('p', { className: 'set-note', textContent: 'Text size: use your browser zoom (Ctrl or Cmd and +). Every page reflows. High contrast is in Look.' }));

  box.append(el(H, { textContent: 'Sound' }));
  if (sound) {
    const on = check(sound.isOn(), v => { sound.set(v); setTimeout(() => { on.checked = sound.isOn(); }, 150); }, 'Sound on');   // in place: a re-render would drop keyboard focus
    soundOn = on;
    box.append(row('Sound on', 'Turning it on plays a test chime. Browsers need one tap before they allow sound.', on, on));
  }
  const vol = el('input', { type: 'range', min: 0, max: 100, step: 5, value: prefs.volume });
  vol.setAttribute('aria-label', 'Volume');
  const out = el('output', { textContent: prefs.volume + '%' });
  vol.oninput = () => { prefs.volume = Number(vol.value); out.textContent = prefs.volume + '%'; save(); };
  vol.onchange = () => sound && sound.preview('warn');   // hear the level you picked
  box.append(row('Volume', 'Alerts and previews. An alarm never plays below ' + ALARM_FLOOR + '%.', el('div', { className: 'set-vol' }, vol, out), vol));

  box.append(el(H, { textContent: 'Which alerts make a sound' }));
  for (const [k, name, hint] of LEVELS) {
    const test = el('button', { type: 'button', className: 'set-test', textContent: 'Play' });
    test.setAttribute('aria-label', 'Play the ' + name.toLowerCase() + ' sound');
    test.onclick = () => sound && sound.preview(k);
    const c = check(prefs.levels[k], v => { prefs.levels[k] = v; save(); }, name + ' makes a sound');
    box.append(row(name, hint, el('div', { className: 'set-ctl' }, test, c), c));
  }
  box.append(el('p', { className: 'set-note', textContent: 'An alarm always shows its banner. It sounds unless Sound is off.' }));

  box.append(el(H, { textContent: 'Sound set' }));
  const now = currentSet();
  for (const [k, s] of Object.entries(SETS)) {
    const r = el('input', { type: 'radio', name: 'set-sound', checked: k === now });
    r.setAttribute('aria-label', s.name);
    r.onchange = () => { chooseSet(k); sound && sound.preview('warn', k); };
    box.append(row(s.name, k === 'plain' ? 'The original tones' : '', el('div', { className: 'set-ctl' }, r), r));
  }

  box.append(el(H, { textContent: 'Units' }));
  for (const [k, name, hint] of [['lb', 'Weight in decimal pounds', 'Such as 4.75 lb.'], ['lb_oz', 'Weight in pounds and ounces', 'Such as 4 lb 12 oz.']]) {
    const r = el('input', { type: 'radio', name: 'set-weight', checked: k === prefs.weightUnit });
    r.setAttribute('aria-label', name);
    r.onchange = () => { prefs.weightUnit = k; save(); };
    box.append(row(name, hint, el('div', { className: 'set-ctl' }, r), r));
  }
  box.append(el('p', { className: 'set-note', textContent: 'For typing the weight on the setup page. The buttons beside the weight there change this too.' }));

  box.append(el(H, { textContent: 'Record' }));
  // Hidden trophies stay hidden until earned. Showing them is a spoiler, so turning it on asks once, in place (not a dialog on a dialog).
  const ask = el('div', { className: 'set-ask', hidden: true, role: 'group' });
  ask.setAttribute('aria-label', 'Reveal hidden trophies?');
  ask.setAttribute('aria-describedby', 'revealWhy');
  const yes = el('button', { type: 'button', textContent: 'Show them' }), no = el('button', { type: 'button', textContent: 'Keep them hidden' });
  const rv = check(prefs.revealHidden, v => {
    if (!v) { prefs.revealHidden = false; save(); ask.hidden = true; return; }
    rv.checked = false;        // not on until it is confirmed
    ask.hidden = false; yes.focus();
  }, 'Reveal hidden trophies');
  yes.onclick = () => { prefs.revealHidden = true; save(); rv.checked = true; ask.hidden = true; rv.focus(); };
  no.onclick = () => { ask.hidden = true; rv.focus(); };
  ask.append(el('p', { id: 'revealWhy', textContent: 'This shows the name and the rule of every hidden trophy you have not found yet. It is a spoiler. You can hide them again here at any time.' }), el('div', { className: 'set-ctl' }, yes, no));
  box.append(row('Reveal hidden trophies', 'Off by default. The Record page then shows what each hidden trophy asks for.', rv, rv), ask);

  if (document.documentElement.requestFullscreen && matchMedia('(min-width: 601px)').matches) {
    box.append(el(H, { textContent: 'Display' }));
    // read the state when it is clicked: on the page the button stays on screen, so a value read at draw time goes stale
    const go = Object.assign(el('button', { type: 'button', textContent: document.fullscreenElement ? 'Leave full screen' : 'Full screen' }), {
      onclick: () => { close(); (document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen()).catch(() => {}); } });
    if (page) document.addEventListener('fullscreenchange', () => { go.textContent = document.fullscreenElement ? 'Leave full screen' : 'Full screen'; });   // Esc leaves it too; the page is drawn once, so this is added once
    box.append(row('Full screen', 'For a TV. The menu hides while it is on; Esc leaves. Not remembered between visits.', go, go));
  }

  if (navigator.vibrate) {
    box.append(el(H, { textContent: 'Phone' }));
    const vb = check(prefs.vibrate, v => { prefs.vibrate = v; save(); }, 'Vibrate on an alarm');
    box.append(row('Vibrate on an alarm', '', vb, vb));
  }
}

// `sound` ({ isOn(), set(on), preview(level, set) }) comes from alerts.js, which owns the audio context
export function initSettings({ mount, keyClass = '', group = false, sound } = {}) {
  const key = el('button', { type: 'button', className: (keyClass + ' cog').trim(), title: 'Settings' });
  key.setAttribute('aria-label', 'Settings');
  key.setAttribute('aria-haspopup', 'dialog');
  key.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9.5 4.4 L10.0 1.7 L14.0 1.7 L14.5 4.4 L15.6 4.9 L17.9 3.3 L20.7 6.1 L19.1 8.4 L19.6 9.5 L22.3 10.0 L22.3 14.0 L19.6 14.5 L19.1 15.6 L20.7 17.9 L17.9 20.7 L15.6 19.1 L14.5 19.6 L14.0 22.3 L10.0 22.3 L9.5 19.6 L8.4 19.1 L6.1 20.7 L3.3 17.9 L4.9 15.6 L4.4 14.5 L1.7 14.0 L1.7 10.0 L4.4 9.5 L4.9 8.4 L3.3 6.1 L6.1 3.3 L8.4 4.9Z"/><circle cx="12" cy="12" r="3.2"/></svg>';
  if (mount) (group ? keyGroup(mount) : mount).append(key);

  const wrap = el('div', { className: 'set-wrap', hidden: true });
  const box = el('div', { className: 'set-panel' });
  box.setAttribute('role', 'dialog');
  box.setAttribute('aria-modal', 'true');
  box.setAttribute('aria-label', 'Settings');
  wrap.append(box);
  document.body.append(wrap);

  if (sound) window.addEventListener('rc-audio', () => { if (soundOn) soundOn.checked = sound.isOn(); });

  function render() {
    box.replaceChildren();
    box.append(el('div', { className: 'set-head' }, el('h2', { textContent: 'Settings' }),
      Object.assign(el('button', { type: 'button', className: 'set-x', textContent: 'Done' }), { onclick: close })));
    box.append(el('p', { className: 'set-note', textContent: 'Saved in this browser only.' }));

    fillSettings(box, { sound, close });
    box.append(el('p', { className: 'set-note' }, 'All settings are on the ', el('a', { href: withKey('settings.html'), textContent: 'Settings page' }), '.'));
  }

  let opener = null;
  function open() { opener = document.activeElement; render(); wrap.hidden = false; box.querySelector('.set-x').focus(); }
  function close() { wrap.hidden = true; if (opener && opener.focus) opener.focus(); }
  key.onclick = () => (wrap.hidden ? open() : close());
  wrap.addEventListener('pointerdown', e => { if (e.target === wrap) close(); });
  document.addEventListener('keydown', e => {
    if (wrap.hidden) return;
    if (e.key === 'Escape') { close(); return; }
    if (e.key !== 'Tab') return;
    // keep Tab inside the dialog
    const f = [...box.querySelectorAll('button, input, a')].filter(x => !x.disabled);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (!box.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
    else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });
  return { open, close };
}
