// Runs in the page head, before anything is painted: puts the menu's width on the page from the first frame, so the
// page never slides over when the menu arrives. js/nav.js keeps the same two classes after that.
(function () {
  var d = document.documentElement;
  d.classList.add('has-rail');
  try {
    var v = localStorage.getItem('roastRail');
    d.classList.toggle('rail-icons', v ? v === 'icons' : matchMedia('(max-width: 900px)').matches);
  } catch (e) { /* storage blocked: the menu opens at its default */ }
})();
