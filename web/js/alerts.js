// Sound for cook alerts (#51). The server raises notices; this plays them.
//   warn  -> one short chime
//   alarm -> a repeating three-tone alarm and a banner, until silenced here (or 3 min pass)
// Browsers only allow sound after a tap on the page, so the SOUND key has to be pressed once
// per page load; turning it on plays a test chime. The choice is remembered per browser.
//
//   import { initAlerts } from './alerts.js';
//   initAlerts(store, { mount: element, keyClass: 'tbtn' });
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

function render() {
  if (!keyEl) return;
  const on = want && ready();
  keyEl.textContent = !want ? 'SOUND OFF' : on ? 'SOUND ON' : 'ENABLE SOUND';
  keyEl.classList.toggle('snd-on', on);
  keyEl.classList.toggle('snd-ask', want && !on);
  keyEl.setAttribute('aria-pressed', String(on));
  keyEl.title = !want ? 'Alerts are silent. Tap to turn sound on.'
    : on ? 'Alerts play a sound. Tap to turn sound off.' : 'Tap once so this screen can play alert sounds.';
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

export function initAlerts(store, { mount, keyClass = '' } = {}) {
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
  if (mount) mount.append(keyEl);
  bannerEl = document.createElement('div');
  bannerEl.className = 'snd-banner';
  bannerEl.setAttribute('role', 'alert');
  bannerEl.hidden = true;
  document.body.append(bannerEl);
  // any first tap on the page unlocks audio if sound is wanted
  const unlock = () => { if (want) { audio(); setTimeout(render, 60); } };
  document.addEventListener('pointerdown', unlock, { once: true, capture: true });
  document.addEventListener('keydown', unlock, { once: true, capture: true });
  // notices already on screen when the page loads are not new
  store.subscribe((view, why) => {
    if (why === 'notice') onNotice(view);
    else if (why === 'snapshot') view.notices.forEach(n => heard.add(nid(n)));
  });
  render();
}
