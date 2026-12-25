// Night / day look and the scanline effect (settings panel). js/theme-boot.js applies the saved choice before first paint;
// this module changes it and saves it. Saved in this browser only.
export const THEMES = [['auto', 'Match this device', 'Day when the device asks for a light screen'], ['night', 'Night', 'Phosphor on black'], ['day', 'Day', 'Ink on sage, for bright rooms']];
const read = (k, d) => { try { return localStorage.getItem(k) || d; } catch (e) { return d; } };
const write = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* storage blocked: applies until reload */ } };
export function applyTheme() {
  const t = read('rc-theme', 'auto'), d = document.documentElement;
  const day = t === 'day' || (t === 'auto' && matchMedia('(prefers-color-scheme: light)').matches);
  if (day) d.setAttribute('data-theme', 'day'); else d.removeAttribute('data-theme');
  d.setAttribute('data-fx', read('rc-fx', 'on') === 'off' ? 'off' : 'on');
  const m = document.querySelector('meta[name="theme-color"]');   // the phone's browser bar follows the theme
  if (m) m.content = getComputedStyle(d).getPropertyValue('--rc-bg-page').trim() || m.content;
  window.dispatchEvent(new Event('rc-theme'));
}
export const getTheme = () => read('rc-theme', 'auto');
export const setTheme = t => { write('rc-theme', t); applyTheme(); };
export const getFx = () => read('rc-fx', 'on') !== 'off';
export const setFx = on => { write('rc-fx', on ? 'on' : 'off'); applyTheme(); };
// another tab follows a change; the device switching between light and dark follows too, when set to auto
window.addEventListener('storage', e => { if (e.key === 'rc-theme' || e.key === 'rc-fx') applyTheme(); });
matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => { if (getTheme() === 'auto') applyTheme(); });
