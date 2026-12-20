// Settings panel (#60): one place for the options of this browser, on the dashboard and on the phone.
//   - sound on or off (the key in the header does the same), volume, which alert levels make a sound
//   - which sound set, with a preview button for each level
//   - phone vibration
// Everything is saved in this browser only (prefs.js); sound on/off and the sound set keep their own keys
// (alerts.js, soundsets.js).
//
//   import { initSettings } from './settings.js';
//   initSettings({ mount: element, keyClass: 'tbtn', group: false });
import { SETS, currentSet, chooseSet } from './soundsets.js';
import { keyGroup } from './util.js';
import { prefs, save, ALARM_FLOOR } from './prefs.js';

const LEVELS = [['info', 'Info', 'Something happened, nothing to do'], ['warn', 'Warning', 'Attention soon, such as about 15 min to the pull']];
let uid = 0;

function el(tag, props = {}, ...kids) {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids);
  return e;
}

// `sound` ({ isOn(), set(on), preview(level, set) }) comes from alerts.js, which owns the audio context
export function initSettings({ mount, keyClass = '', group = false, sound } = {}) {
  const key = el('button', { type: 'button', className: (keyClass + ' cog').trim(), title: 'Settings' });
  key.setAttribute('aria-label', 'Settings');
  key.setAttribute('aria-haspopup', 'dialog');
  key.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1"/></svg>';
  if (mount) (group ? keyGroup(mount) : mount).append(key);

  const wrap = el('div', { className: 'set-wrap', hidden: true });
  const box = el('div', { className: 'set-panel' });
  box.setAttribute('role', 'dialog');
  box.setAttribute('aria-modal', 'true');
  box.setAttribute('aria-label', 'Settings');
  wrap.append(box);
  document.body.append(wrap);

  // the whole row is a label for its main control, so tapping the name ticks the box or picks the set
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

  function render() {
    box.replaceChildren();
    box.append(el('div', { className: 'set-head' }, el('h2', { textContent: 'Settings' }),
      Object.assign(el('button', { type: 'button', className: 'set-x', textContent: 'Done' }), { onclick: close })));
    box.append(el('p', { className: 'set-note', textContent: 'Saved in this browser only.' }));

    box.append(el('h3', { textContent: 'Sound' }));
    if (sound) {
      const on = check(sound.isOn(), v => { sound.set(v); setTimeout(() => { on.checked = sound.isOn(); }, 150); }, 'Sound on');   // in place: a re-render would drop keyboard focus
      box.append(row('Sound on', 'Turning it on plays a test chime. Browsers need one tap before they allow sound.', on, on));
    }
    const vol = el('input', { type: 'range', min: 0, max: 100, step: 5, value: prefs.volume });
    vol.setAttribute('aria-label', 'Volume');
    const out = el('output', { textContent: prefs.volume + '%' });
    vol.oninput = () => { prefs.volume = Number(vol.value); out.textContent = prefs.volume + '%'; save(); };
    vol.onchange = () => sound && sound.preview('warn');   // hear the level you picked
    box.append(row('Volume', 'Alerts and previews. An alarm never plays below ' + ALARM_FLOOR + '%.', el('div', { className: 'set-vol' }, vol, out), vol));

    box.append(el('h3', { textContent: 'Which alerts make a sound' }));
    for (const [k, name, hint] of LEVELS) {
      const test = el('button', { type: 'button', className: 'set-test', textContent: 'Play' });
      test.setAttribute('aria-label', 'Play the ' + name.toLowerCase() + ' sound');
      test.onclick = () => sound && sound.preview(k);
      const c = check(prefs.levels[k], v => { prefs.levels[k] = v; save(); }, name + ' makes a sound');
      box.append(row(name, hint, el('div', { className: 'set-ctl' }, test, c), c));
    }
    box.append(el('p', { className: 'set-note', textContent: 'An alarm always shows its banner and always sounds; it has no switch.' }));

    box.append(el('h3', { textContent: 'Sound set' }));
    const now = currentSet();
    for (const [k, s] of Object.entries(SETS)) {
      const r = el('input', { type: 'radio', name: 'set-sound', checked: k === now });
      r.setAttribute('aria-label', s.name);
      r.onchange = () => { chooseSet(k); sound && sound.preview('warn', k); };
      box.append(row(s.name, k === 'plain' ? 'The original tones' : '', el('div', { className: 'set-ctl' }, r), r));
    }

    if (navigator.vibrate) {
      box.append(el('h3', { textContent: 'Phone' }));
      const vb = check(prefs.vibrate, v => { prefs.vibrate = v; save(); }, 'Vibrate on an alarm');
      box.append(row('Vibrate on an alarm', '', vb, vb));
    }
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
    const f = [...box.querySelectorAll('button, input')].filter(x => !x.disabled);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (!box.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
    else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });
  return { open, close };
}
