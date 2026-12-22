// The section strip (#56, docs/NAVIGATION.md): the one place that knows which pages the app has.
//
//   import { mountNav } from './nav.js';
//   mountNav('cook' | 'cooks' | 'start' | 'past');   // draws <nav class="sections"> after the logo
//
// Cook goes to the dashboard (the phone page at 600 px or less). It carries ?cook= only when this page's
// cook is one of the active cooks in /api/overview: on debrief.html ?cook= names a finished cook, and
// the id of a finished cook sends the dashboard to the overview. Start is drawn only once the overview says
// this page may control, so a view-only link is never offered a page that would refuse it.
import { COOK, getOverview } from './state.js';
import { withKey } from './util.js';

const PHONE = '(max-width: 600px)';

function link(id, text, href, here) {
  const a = document.createElement('a');
  a.dataset.section = id; a.textContent = text; a.href = withKey(href);
  if (id === here) a.setAttribute('aria-current', 'page');
  return a;
}

export function mountNav(here, mount = document.querySelector('header .logo')) {
  const nav = document.createElement('nav');
  nav.className = 'sections'; nav.setAttribute('aria-label', 'Sections');
  const cookPage = () => (matchMedia(PHONE).matches ? 'phone.html' : './');
  const cook = link('cook', 'Cook', cookPage(), here);
  const cooks = link('cooks', 'Cooks', 'cooks.html', here);
  const past = link('past', 'Past cooks', 'debrief.html', here);
  nav.append(cook, cooks, past);
  mount.after(nav);
  getOverview().then(ov => {
    const active = (ov.cooks || []).map(c => c.cook_id);
    if (COOK && active.includes(COOK)) cook.href = withKey(cookPage() + '?cook=' + encodeURIComponent(COOK));
    if (ov.can_control) cooks.after(link('start', 'Start', 'setup.html', here));
  }).catch(() => { /* server busy or gone: the strip stays as drawn */ });
  return nav;
}
