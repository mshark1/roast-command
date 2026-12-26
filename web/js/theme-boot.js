// Runs in the page head, before anything is painted: puts the saved theme, effects and motion choices on <html>, so the
// page never flashes the wrong colors. js/settings.js changes the same keys. Saved in this browser only.
//   rc-theme: auto (match the device; the default) | night | day | contrast | mission (unlocked by the Record)    rc-fx: on | off (scanlines and glow)
//   rc-motion: auto (follow the device) | reduce (no animation)
(function () {
  var d = document.documentElement, theme = 'auto', fx = 'on', motion = 'auto';
  try { theme = localStorage.getItem('rc-theme') || 'auto'; fx = localStorage.getItem('rc-fx') || 'on'; motion = localStorage.getItem('rc-motion') || 'auto'; } catch (e) { /* storage blocked: defaults */ }
  var look = theme === 'day' || theme === 'contrast' || theme === 'mission' ? theme : null;
  if (theme === 'auto') look = matchMedia('(prefers-contrast: more)').matches ? 'contrast' : matchMedia('(prefers-color-scheme: light)').matches ? 'day' : null;
  if (look) d.setAttribute('data-theme', look); else d.removeAttribute('data-theme');
  d.setAttribute('data-fx', fx === 'off' ? 'off' : 'on');
  if (motion === 'reduce') d.setAttribute('data-motion', 'reduce'); else d.removeAttribute('data-motion');
})();
