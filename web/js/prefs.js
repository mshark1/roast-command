// What the settings panel (#60) saves in this browser, and what the rest of the app reads. Kept apart from
// settings.js (the panel) so that soundsets.js and alerts.js can read it without loading the panel.
const PREF = 'rc-settings';
export const DEFAULTS = { volume: 80, levels: { info: false, warn: true, alarm: true }, vibrate: true };

function load() {
  try {
    const s = JSON.parse(localStorage.getItem(PREF) || '{}');
    const vol = Number(s.volume);
    return {
      volume: Number.isFinite(vol) ? Math.min(100, Math.max(0, Math.round(vol))) : DEFAULTS.volume,
      levels: { ...DEFAULTS.levels, ...(s.levels && typeof s.levels === 'object' ? s.levels : {}) },
      vibrate: typeof s.vibrate === 'boolean' ? s.vibrate : DEFAULTS.vibrate,
    };
  } catch (e) { return structuredClone(DEFAULTS); }   // storage blocked or hand-edited
}
export const prefs = load();
export function save() { try { localStorage.setItem(PREF, JSON.stringify(prefs)); } catch (e) { /* storage blocked */ } }
// 0-100 on the slider; the gain follows a curve so the middle of the slider is a middle volume
export const gain = () => (prefs.volume / 100) ** 2;
