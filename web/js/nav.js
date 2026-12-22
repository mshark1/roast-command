// The section strip (#56, docs/NAVIGATION.md): the one place that knows which pages the app has.
//
//   import { mountNav } from './nav.js';
//   mountNav('cook' | 'cooks' | 'start' | 'past');   // draws <nav class="sections"> after the logo
//
// Cook goes to the dashboard (the phone page at 600 px or less). It carries ?cook= only for an active cook in
// /api/overview (this page's, else the last this tab followed): on debrief.html ?cook= names a finished cook, and
// the id of a finished cook sends the dashboard to the overview. Start is drawn only once the overview says
// this page may control, so a view-only link is never offered a page that would refuse it.
import { COOK, LAST_COOK, getOverview } from './state.js';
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
  // Drawn once the overview has answered (or failed), so nothing moves under a finger after it appears.
  const draw = ov => {
    const active = (ov?.cooks || []).map(c => c.cook_id);
    // this page's cook, else the one this tab followed last, if it is still running: with two cooks a bare
    // dashboard link can only go to the overview
    let last = ''; try { last = sessionStorage.getItem(LAST_COOK) || ''; } catch (e) { /* storage blocked */ }
    const mine = [COOK, last].find(id => id && active.includes(id));
    const carry = mine ? '?cook=' + encodeURIComponent(mine) : '';
    nav.append(link('cook', 'Cook', cookPage() + carry, here), link('cooks', 'Cooks', 'cooks.html', here));
    if (ov?.can_control) nav.append(link('start', 'Start', 'setup.html', here));
    nav.append(link('past', 'Past cooks', 'debrief.html', here));
    mount.after(nav);
  };
  getOverview().then(draw, () => draw(null));   // the server busy or gone: the strip without Start
  return nav;
}
