// FAQ (faq.html): static text. This only opens the question a #link points at, keeps the address in step with the
// question you open (so the address bar is a link you can share), and carries the page's fixture parameters on links.
import { withKey } from './util.js';

const qs = () => [...document.querySelectorAll('details.q')];
const mark = d => { for (const q of qs()) q.classList.toggle('hit', q === d); };   // :target does not follow replaceState
const openTarget = () => {
  let id = '';
  try { id = decodeURIComponent(location.hash.slice(1)); } catch { /* a malformed address opens nothing */ }
  const d = id && qs().find(q => q.id === id);
  if (d) { d.open = true; mark(d); d.scrollIntoView({ block: 'start' }); }
};
for (const a of document.querySelectorAll('a[data-page]')) a.setAttribute('href', withKey(a.dataset.page));
for (const q of qs()) q.addEventListener('toggle', () => { if (q.open && location.hash !== '#' + q.id) { history.replaceState(null, '', '#' + q.id); mark(q); } });
addEventListener('hashchange', openTarget);
openTarget();
