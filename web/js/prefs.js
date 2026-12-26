// What the settings panel (#60) saves in this browser, and what the rest of the app reads. Kept apart from
// settings.js (the panel) so that soundsets.js and alerts.js can read it without loading the panel.
const PREF = 'rc-settings';
// The alarm has no switch and no volume below this: a setting must never leave a pull alarm silent.
export const ALARM_FLOOR = 30;
export const DEFAULTS = { volume: 80, levels: { info: false, warn: true }, vibrate: true, revealHidden: false, weightUnit: 'lb' };

function load() {
  try {
    const s = JSON.parse(localStorage.getItem(PREF) || '{}') || {};
    const lv = s.levels && typeof s.levels === 'object' ? s.levels : {};
    const levels = {};
    for (const k of Object.keys(DEFAULTS.levels)) levels[k] = typeof lv[k] === 'boolean' ? lv[k] : DEFAULTS.levels[k];
    return {
      volume: typeof s.volume === 'number' && Number.isFinite(s.volume) ? Math.min(100, Math.max(0, Math.round(s.volume))) : DEFAULTS.volume,
      levels,
      vibrate: typeof s.vibrate === 'boolean' ? s.vibrate : DEFAULTS.vibrate,
      revealHidden: s.revealHidden === true,   // only an explicit yes, after the spoiler question in Settings
      weightUnit: s.weightUnit === 'lb_oz' ? 'lb_oz' : DEFAULTS.weightUnit,
    };
  } catch (e) { return structuredClone(DEFAULTS); }   // storage blocked or hand-edited
}
export const prefs = load();
// another tab of this browser (the TV and the phone view) follows a change without a reload
window.addEventListener('storage', e => { if (e.key === PREF) Object.assign(prefs, load()); window.dispatchEvent(new Event('rc-prefs')); });
export function save() {
  try { localStorage.setItem(PREF, JSON.stringify(prefs)); } catch (e) { /* storage blocked */ }
  window.dispatchEvent(new Event('rc-prefs'));
}
// 0-100 on the slider; the gain follows a curve so the middle of the slider is a middle volume
export const gain = level => (Math.max(prefs.volume, level === 'alarm' ? ALARM_FLOOR : 0) / 100) ** 2;
