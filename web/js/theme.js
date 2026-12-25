// Look and comfort settings: night, day or high contrast, the scanline effect, and reduced motion (settings panel).
// js/theme-boot.js applies the saved choice before first paint; this module changes it and saves it. Saved in this browser only.
// Night, Day and High contrast are never locked: readability is not a reward (#258).
export const THEMES = [
  ['auto', 'Match this device', 'Day when the device asks for a light screen, High contrast when it asks for more contrast'],
  ['night', 'Night', 'Phosphor on black'],
  ['day', 'Day', 'Ink on sage, for bright rooms'],
  ['contrast', 'High contrast', 'White on black with bright colors, for low vision and glare'],
];
// Looks the Record unlocks (#258). They are always listed, locked or not, and the server says which are open (GET /api/awards, `themes`).
// A look changes the palette only: alarm words, shapes and sounds are the same in every look.
export const UNLOCKABLE = [['mission', 'Mission Ops', 'Cool cyan on a deep blue-black']];
const LOOKS = ['day', 'contrast', ...UNLOCKABLE.map(t => t[0])];
const read = (k, d) => { try { return localStorage.getItem(k) || d; } catch (e) { return d; } };
const write = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* storage blocked: applies until reload */ } };
// which look the saved choice means right now: 'day', 'contrast', or null for night
export function lookOf(t) {
  if (LOOKS.includes(t)) return t;
  if (t !== 'auto') return null;
  return matchMedia('(prefers-contrast: more)').matches ? 'contrast' : matchMedia('(prefers-color-scheme: light)').matches ? 'day' : null;
}
export function applyTheme() {
  const d = document.documentElement, look = lookOf(read('rc-theme', 'auto'));
  if (look) d.setAttribute('data-theme', look); else d.removeAttribute('data-theme');
  d.setAttribute('data-fx', read('rc-fx', 'on') === 'off' ? 'off' : 'on');
  if (read('rc-motion', 'auto') === 'reduce') d.setAttribute('data-motion', 'reduce'); else d.removeAttribute('data-motion');
  const m = document.querySelector('meta[name="theme-color"]');   // the phone's browser bar follows the theme
  if (m) m.content = getComputedStyle(d).getPropertyValue('--rc-bg-page').trim() || m.content;
  window.dispatchEvent(new Event('rc-theme'));
}
export const getTheme = () => read('rc-theme', 'auto');
export const setTheme = t => { write('rc-theme', t); applyTheme(); };
export const getFx = () => read('rc-fx', 'on') !== 'off';
export const setFx = on => { write('rc-fx', on ? 'on' : 'off'); applyTheme(); };
export const getMotion = () => read('rc-motion', 'auto');   // 'auto' follows the device, 'reduce' turns animation off
export const setMotion = v => { write('rc-motion', v === 'reduce' ? 'reduce' : 'auto'); applyTheme(); };
// another tab follows a change; the device switching between light and dark or contrast follows too, when set to auto
window.addEventListener('storage', e => { if (e.key === 'rc-theme' || e.key === 'rc-fx' || e.key === 'rc-motion') applyTheme(); });
for (const q of ['(prefers-color-scheme: light)', '(prefers-contrast: more)']) matchMedia(q).addEventListener('change', () => { if (getTheme() === 'auto') applyTheme(); });
