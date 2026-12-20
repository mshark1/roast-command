// Sound for cook alerts (#51). The server raises notices; this plays them.
//   warn  -> one short chime
//   alarm -> a repeating three-tone alarm and a banner, until silenced here (or 3 min pass)
// Browsers only allow sound after a tap on the page, so the SOUND key has to be pressed once
// per page load; turning it on plays a test chime. The choice is remembered per browser.
//
//   import { initAlerts } from './alerts.js';
//   initAlerts(store, { mount: element, keyClass: 'tbtn' });   // group: true puts the key in the shared .keys container
import { esc } from './util.js';

const PREF = 'rc-sound';
const ALARM_EVERY_MS = 6000;
const ALARM_FOR_MS = 3 * 60000;
const FRESH_MS = 10000;   // older notices (e.g. replayed after a reconnect) stay silent

let ctx = null;
let want = true;
try { want = localStorage.getItem(PREF) !== 'off'; } catch (e) { /* storage blocked */ }
let alarmTimer = null, alarmUntil = 0;
const heard = new Set();
const nid = n => n.id + '|' + n.t;   // ids restart with each server session, so id alone can repeat
let keyEl = null, bannerEl = null;

function audio() {
  if (!ctx) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    ctx = new AC();
    ctx.onstatechange = () => render();   // e.g. iOS interrupting the audio context
  }
  if (ctx.state === 'suspended') ctx.resume();
  return ctx;
}
const ready = () => !!ctx && ctx.state === 'running';

function tone(freq, at, dur, gain = 0.25) {
  const a = audio();
  if (!a) return;
  const o = a.createOscillator(), g = a.createGain();
  o.type = 'triangle';
  o.frequency.value = freq;
  const t = a.currentTime + at;
  g.gain.setValueAtTime(0, t);
  g.gain.linearRampToValueAtTime(gain, t + 0.02);
  g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
  o.connect(g).connect(a.destination);
  o.start(t);
  o.stop(t + dur + 0.05);
}
export function chime() { tone(880, 0, 0.35); tone(1175, 0.18, 0.5); }
function alarmBurst() { [0, 0.28, 0.56].forEach((at, i) => tone(i === 2 ? 1320 : 990, at, 0.22, 0.35)); }

// Compact icon key: a speaker whose mark says the state (waves = on, cross = off, "!" = tap to enable), so the
// state isn't carried by colour alone and the key stays small in a crowded header.
const ICON = {
  on: '<path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M16 9a4 4 0 010 6M18.5 6.5a8 8 0 010 11"/>',
  off: '<path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M16.5 9.5l5 5M21.5 9.5l-5 5"/>',
  ask: '<path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M18 8v5M18 16.5v.5"/>',
};

function render() {
  if (!keyEl) return;
  const on = want && ready();
  const state = !want ? 'off' : on ? 'on' : 'ask';
  const label = !want ? 'Sound off. Alerts are silent. Tap to turn sound on.'
    : on ? 'Sound on. Alerts play a sound. Tap to turn sound off.' : 'Sound not enabled yet. Tap once so this screen can play alert sounds.';
  keyEl.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${ICON[state]}</svg>`;
  keyEl.classList.toggle('snd-on', on);
  keyEl.classList.toggle('snd-ask', want && !on);
  keyEl.setAttribute('aria-pressed', String(on));
  keyEl.setAttribute('aria-label', label);
  keyEl.title = label;
}

function setWant(v) {
  want = v;
  try { localStorage.setItem(PREF, v ? 'on' : 'off'); } catch (e) { /* storage blocked */ }
  if (!v) silence();
}

function startAlarm(text) {
  bannerEl.innerHTML = `<b>ALARM</b><span>${esc(text)}</span><button type="button">SILENCE</button>`;
  bannerEl.hidden = false;
  bannerEl.querySelector('button').onclick = silence;
  alarmUntil = Date.now() + ALARM_FOR_MS;
  if (navigator.vibrate) navigator.vibrate([300, 150, 300, 150, 300]);
  if (want && ready()) alarmBurst();
  clearInterval(alarmTimer);
  alarmTimer = setInterval(() => {
    if (Date.now() > alarmUntil) { clearInterval(alarmTimer); alarmTimer = null; return; }
    if (want && ready()) alarmBurst();
    if (navigator.vibrate) navigator.vibrate([300, 150, 300]);
  }, ALARM_EVERY_MS);
}

export function silence() {
  clearInterval(alarmTimer);
  alarmTimer = null;
  if (bannerEl) bannerEl.hidden = true;
}

function onNotice(view) {
  for (const n of view.notices) {
    if (heard.has(nid(n))) continue;
    heard.add(nid(n));
    if (String(n.id).startsWith('local-') || Date.now() - n.rx > FRESH_MS) continue;
    if (n.level === 'alarm') startAlarm(n.text);
    else if (n.level === 'warn' && want && ready()) chime();
  }
}

// On the phone the keys of several features share one container, so they wrap together as a pair.
function keyGroup(mount) {
  let g = mount.querySelector(':scope > .keys');
  if (!g) { g = document.createElement('span'); g.className = 'keys'; mount.append(g); }
  return g;
}

export function initAlerts(store, { mount, keyClass = '', group = false } = {}) {
  keyEl = document.createElement('button');
  keyEl.type = 'button';
  keyEl.className = (keyClass + ' snd').trim();
  keyEl.onclick = () => {
    if (want && ready()) { setWant(false); render(); return; }
    setWant(true);
    audio();
    // resume() is async; play the test chime once the context is running
    setTimeout(() => { if (ready()) chime(); render(); }, 60);
  };
  if (mount) (group ? keyGroup(mount) : mount).append(keyEl);
  bannerEl = document.createElement('div');
  bannerEl.className = 'snd-banner';
  bannerEl.setAttribute('role', 'alert');
  bannerEl.hidden = true;
  document.body.append(bannerEl);
  // any first tap on the page unlocks audio if sound is wanted
  // The key handles its own press: if this ran first for a press on the key, the audio would already be
  // running by the time the key's click handler looked, and the click would turn sound off.
  const unlock = (e) => {
    if (keyEl && keyEl.contains(e.target)) return;
    document.removeEventListener('pointerdown', unlock, true);
    document.removeEventListener('keydown', unlock, true);
    if (want) { audio(); setTimeout(render, 60); }
  };
  document.addEventListener('pointerdown', unlock, true);
  document.addEventListener('keydown', unlock, true);
  // notices already on screen when the page loads are not new
  store.subscribe((view, why) => {
    if (why === 'notice') onNotice(view);
    else if (why === 'snapshot') view.notices.forEach(n => heard.add(nid(n)));
  });
  render();
}
