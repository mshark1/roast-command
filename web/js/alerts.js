// Sound for cook alerts (#51). The server raises notices; this plays them.
//   warn  -> the chosen sound set's warning phrase
//   alarm -> its alarm phrase, repeated, and a banner, until silenced here (or 3 min pass)
// The server raises a missed pull alarm again every few minutes, with the same `pull_alarm` id (#196). SILENCE stops
// that: this browser remembers the id, and a page with the control key also tells the server, for every screen.
// The sets are in soundsets.js; pick one on sounds.html.
// Browsers only allow sound after a tap on the page, so the SOUND key has to be pressed once
// per page load; turning it on plays a test chime. The choice is remembered per browser.
//
//   import { initAlerts } from './alerts.js';
//   initAlerts(store, { mount: element, keyClass: 'tbtn' });   // group: true puts the key in the shared .keys container
import { keyGroup } from './util.js';
import { prefs } from './prefs.js';
import { showBanner, removeBanner } from './banners.js';
import { play, stopAll } from './soundsets.js';
import { noticeText, pullAlarmKey, alertKey, store as live, FIXTURE } from './state.js';
import { silenceAlarm } from './commands.js';

const PREF = 'rc-sound';
const ALARM_EVERY_MS = 6000;
const ALARM_FOR_MS = 3 * 60000;
const FRESH_MS = 10000;   // older notices (e.g. replayed after a reconnect) stay silent

let ctx = null;
let want = true;
try { want = localStorage.getItem(PREF) !== 'off'; } catch (e) { /* storage blocked */ }
let alarmTimer = null, alarmUntil = 0;
const alarmIds = new Map();   // alarm banners up -> their alertKey() (or null): one per cook, so two roasts due together both show
const heard = new Set();
const hushed = new Set();   // alarms silenced on this page, as nid()
const nid = n => n.id + '|' + n.t;   // ids restart with each server session, so id alone can repeat
let keyEl = null;
let canControl = () => false;

// Pull alarms silenced in this browser, so its other pages and a reload keep quiet too.
const SILENCED = 'rc-silenced';
let silenced = [];
const readSilenced = () => { try { silenced = JSON.parse(localStorage.getItem(SILENCED)) || silenced; } catch (e) { /* storage blocked: this page's own list */ } return silenced; };
function silencePull(n) {
  silenced = [...readSilenced().filter(k => k !== pullAlarmKey(n)), pullAlarmKey(n)].slice(-20);
  try { localStorage.setItem(SILENCED, JSON.stringify(silenced)); } catch (e) { /* storage blocked */ }
  if (n.cook_id && canControl() && !FIXTURE) silenceAlarm(n.cook_id, n.pull_alarm);
}
let askAt = null;   // where the key shows while sound is wanted but still locked (nowhere else: Settings has the switch)

function audio() {
  if (!ctx) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    ctx = new AC();
    ctx.onstatechange = () => {   // it starts a moment after the tap, and iOS can interrupt it
      render();
      window.dispatchEvent(new Event('rc-audio'));   // the Settings switch follows
    };
  }
  if (ctx.state !== 'running' && ctx.state !== 'closed') ctx.resume();   // Safari says 'interrupted' after a call
  return ctx;
}
const ready = () => !!ctx && ctx.state === 'running';

export const isSounding = () => alarmTimer !== null;   // an alarm is repeating its phrase
export function chime() { const a = audio(); if (a) play(a, 'warn'); }
function alarmBurst() { const a = audio(); if (a) play(a, 'alarm'); }

// Compact icon key: a speaker whose mark says the state (waves = on, cross = off, "!" = tap to enable), so the
// state isn't carried by color alone and the key stays small in a crowded header.
const ICON = {
  on: '<path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M16 9a4 4 0 010 6M18.5 6.5a8 8 0 010 11"/>',
  off: '<path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M16.5 9.5l5 5M21.5 9.5l-5 5"/>',
  ask: '<path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M18 8v5M18 16.5v.5"/>',
};

// The key is on the page only while sound is wanted but locked: browsers block sound until the page is tapped,
// and without it nothing says so. After the first tap it goes away again; full screen keeps it (see index.js).
export function placeKey() {
  if (!keyEl || !askAt) return;
  const ask = want && !ready();
  if (ask && keyEl.parentNode !== askAt) askAt.append(keyEl);
  else if (!ask && keyEl.parentNode === askAt && !document.fullscreenElement) keyEl.remove();
}

function render() {
  if (!keyEl) return;
  placeKey();
  const on = want && ready();
  const state = !want ? 'off' : on ? 'on' : 'ask';
  // volume 0 or the Warning switch off leaves pull warnings silent; the alarm still sounds (never below ALARM_FLOOR)
  const alarmOnly = on && (prefs.volume <= 0 || !prefs.levels.warn);
  const label = !want ? 'Sound off. Alerts are silent. Tap to turn sound on.'
    : alarmOnly ? 'Sound on, but only the alarm sounds: ' + (prefs.volume <= 0 ? 'volume is 0' : 'warnings are switched off in settings') + '. Tap to turn sound off.'
    : on ? 'Sound on. Alerts play a sound. Tap to turn sound off.' : 'Sound not enabled yet. Tap once so this screen can play alert sounds.';
  keyEl.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${ICON[state]}</svg>`;
  keyEl.classList.toggle('snd-on', on);
  keyEl.classList.toggle('snd-ask', want && !on);
  keyEl.classList.toggle('snd-alarm', alarmOnly);
  keyEl.setAttribute('aria-pressed', String(on));
  keyEl.setAttribute('aria-label', label);
  keyEl.title = label;
}

function setWant(v) {
  want = v;
  try { localStorage.setItem(PREF, v ? 'on' : 'off'); } catch (e) { /* storage blocked */ }
  if (!v) stopAll(ctx);   // the key mutes sound only; the alarm banner stays until SILENCE or its 3 minutes (#131)
}

function startAlarm(n) {
  if (n.pull_alarm && readSilenced().includes(pullAlarmKey(n))) return;
  const id = 'alarm' + (n.cook_id ? '-' + n.cook_id : '');
  alarmIds.set(id, alertKey(n));
  showBanner({ id, level: 'alarm', text: noticeText(n), actions: [{ label: 'SILENCE', run: () => { silence(id); hushed.add(nid(n)); if (n.pull_alarm) silencePull(n); } }] });   // another cook's alarm starts with its name
  alarmUntil = Date.now() + ALARM_FOR_MS;
  if (prefs.vibrate && navigator.vibrate) navigator.vibrate([300, 150, 300, 150, 300]);
  if (want && ready()) alarmBurst();
  clearInterval(alarmTimer);
  alarmTimer = setInterval(() => {
    if (Date.now() > alarmUntil) { clearInterval(alarmTimer); alarmTimer = null; return; }
    if (want && ready()) alarmBurst();
    if (prefs.vibrate && navigator.vibrate) navigator.vibrate([300, 150, 300]);
  }, ALARM_EVERY_MS);
}

// What the settings panel needs from here: the on/off state, and a way to hear a level.
export const soundApi = {
  isOn: () => want && ready(),   // what the key shows: before the first tap it asks to be enabled, so the switch is off too
  set: v => { if (!v) { setWant(false); render(); return; } setWant(true); audio(); setTimeout(() => { if (ready()) chime(); render(); }, 60); },
  preview: (level, set) => { const a = audio(); if (a && ready()) play(a, level, set); else if (a) setTimeout(() => { if (ready()) play(a, level, set); }, 80); },
};

// With an id: that alarm only, and the sound goes on while another cook's alarm is still up. Without: all of them.
export function silence(id) {
  if (!id) for (const n of live.view.notices) if (n.level === 'alarm') hushed.add(nid(n));   // bringBack() must not ring them again
  for (const x of id ? [id] : ['alarm', ...alarmIds.keys()]) { removeBanner(x); alarmIds.delete(x); }
  if (alarmIds.size) return;
  stopAll(ctx);
  clearInterval(alarmTimer);
  alarmTimer = null;
}

// The alarm on a cook's banner is over. One it had replaced may still hold (a mark undone, then put back with another
// time): show that again. A moment later, because one mark can end several alarms, each with its own message.
function bringBack(view, id) {
  setTimeout(() => {
    if (alarmIds.has(id)) return;
    const n = view.notices.filter(x => x.level === 'alarm' && x.step_alert && 'alarm-' + x.cook_id === id && !hushed.has(nid(x))).pop();
    if (n) startAlarm(n);
  }, 500);
}

function onNotice(view) {
  for (const n of view.notices) {
    if (heard.has(nid(n))) continue;
    heard.add(nid(n));
    if (String(n.id).startsWith('local-') || Date.now() - n.rx > FRESH_MS) continue;
    if (n.level === 'alarm') startAlarm(n);
    else if (n.level === 'warn' && want && ready() && prefs.levels.warn) chime();
    else if (n.level === 'info' && want && ready() && prefs.levels.info) { const a = audio(); if (a) play(a, 'info'); }
  }
}

// the key itself: kept off the page except where nothing else can reach the setting (full screen hides the menu)
export const soundKey = () => keyEl;

// Any first tap on the page unlocks audio if sound is wanted. Pages with no alerts of their own (Home, setup) arm
// this too, so Settings there shows the real state of the sound instead of "off" until something is tapped.
// The key handles its own press: if this ran first for a press on the key, the audio would already be
// running by the time the key's click handler looked, and the click would turn sound off.
// `click`, not `pointerdown`: unlocking takes the key off the page, and a header that moves between press and
// release loses the click. A touch only counts as a tap for the browser once it ends, too.
// It keeps listening until sound really runs: some keys (Escape) do not count as a tap.
let armed = false;
export function armUnlock() {
  if (armed) return;
  armed = true;
  const unlock = (e) => {
    if (keyEl && keyEl.contains(e.target)) return;
    if (ready()) {
      document.removeEventListener('click', unlock, true);
      document.removeEventListener('keydown', unlock, true);
    } else if (want) { audio(); setTimeout(render, 60); }
  };
  document.addEventListener('click', unlock, true);
  document.addEventListener('keydown', unlock, true);
}

export function initAlerts(store, { mount, askMount = null, keyClass = '', group = false } = {}) {
  askAt = askMount;
  canControl = () => store.view.canControl;
  window.addEventListener('rc-prefs', render);   // volume or Warning changed in the settings: the key's label follows
  keyEl = document.createElement('button');
  keyEl.type = 'button';
  keyEl.className = (keyClass + ' snd').trim();
  keyEl.onclick = () => soundApi.set(!(want && ready()));   // turning on plays a test chime once the context runs
  if (mount) (group ? keyGroup(mount) : mount).append(keyEl);
  armUnlock();
  // notices already on screen when the page loads are not new
  store.subscribe((view, why) => {
    if (why === 'notice') onNotice(view);
    else if (why === 'over') { for (const [id, key] of [...alarmIds]) if (key && view.over.has(key)) { silence(id); bringBack(view, id); } }
    else if (why === 'snapshot') view.notices.forEach(n => heard.add(nid(n)));
  });
  render();
}
