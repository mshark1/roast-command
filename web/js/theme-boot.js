// Runs in the page head, before anything is painted: puts the saved theme and effects choice on <html>, so the page
// never flashes the wrong colors. js/settings.js changes the same two keys. Saved in this browser only.
//   rc-theme: night | day | auto (match the device; the default)    rc-fx: on | off (scanlines and glow)
(function () {
  var d = document.documentElement, theme = 'auto', fx = 'on';
  try { theme = localStorage.getItem('rc-theme') || 'auto'; fx = localStorage.getItem('rc-fx') || 'on'; } catch (e) { /* storage blocked: defaults */ }
  var day = theme === 'day' || (theme === 'auto' && matchMedia('(prefers-color-scheme: light)').matches);
  if (day) d.setAttribute('data-theme', 'day'); else d.removeAttribute('data-theme');
  d.setAttribute('data-fx', fx === 'off' ? 'off' : 'on');
})();
