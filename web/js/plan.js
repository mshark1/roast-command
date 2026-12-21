// Read-only plan (#61): tapping the one-line plan summary opens what was set for this cook.
// Loaded by index.html and phone.html next to their own script; it needs only the summary button (.planline),
// which the page fills in and shows, and the shared store. It sends no commands.
//
// The panel is a non-modal <dialog>, so the page behind it keeps working. On the dashboard it covers part of the
// right column and the countdown card stays in view. On a narrow screen it does cover the page, so it repeats
// the alarms, "NOT SAFE" notes and countdown at its top, outside the part that scrolls.
import { store } from './state.js';
import { getProfiles } from './commands.js';
import { T, $, ampm, f0, f1, hasSear, restStyle, noteLevel, warnNotes, linkStatus } from './util.js';

const V = store.view, trigger = document.querySelector('.planline');
const el = (tag, cls, text = '') => { const e = document.createElement(tag); if (cls) e.className = cls; e.textContent = text; return e; };
const deg = v => (v == null ? '--' : f0(v) + '°F');
const num = (v, unit) => (v == null ? '--' : Math.round(v * 100) / 100 + ' ' + unit);   // as entered: 9.6, 23
const cap = s => s.charAt(0).toUpperCase() + s.slice(1);

// ------------------------------------------------------------------ what was set
let catalog = null;   // the profiles, for the words that go with each pull temperature
async function loadCatalog() {
  if (catalog) return;
  try { catalog = (await getProfiles()).profiles; render(); } catch (e) { /* no doneness row; tried again on the next opening */ }
}
// What the pull temperature gives, in the profile's own words, as on the setup page. Only for temperatures the profile lists.
function doneness(st, plan) {
  const p = (catalog || []).find(x => x.id === st.profile?.id), o = p && p.pull_options.find(x => x[0] === plan.pull_temp_f);
  return o ? o[1].replace(/ \(recommended\)$/, '') : null;
}
// The set point is the last one logged, so it belongs to the roast or the sear only while the cook is in that phase.
function ovenTemp(st, planned, phases) {
  const now = st.oven_setpoint_f;
  return phases.includes(st.phase) && now != null && now !== planned ? `${deg(planned)} planned, set to ${deg(now)} now` : deg(planned);
}
// [label, value] pairs; a null value leaves the row out
function rows(st) {
  const plan = st.plan || {}, roast = st.roast || {}, seared = hasSear(plan), safe = st.profile?.safe_temp_f;
  const ribs = roast.ribs ? roast.ribs + ' ribs' : null;
  const bone = ribs || roast.cut === 'prime_rib' ? (roast.bone_in === false ? 'boneless' : 'bone-in') : null;   // only rib roasts are asked
  return [
    ['Profile', st.profile?.name || '--'],
    ['Cut', cap([st.profile?.cut_name || '--', ribs, bone].filter(Boolean).join(', '))],
    ['Weight', num(roast.weight_lb, 'lb')],
    ['Size', `${num(roast.length_in, 'in')} long, ${num(roast.girth_in, 'in')} around`],
    ['Start temperature', roast.start_temp_f == null ? null : deg(roast.start_temp_f)],
    ['Oven start', plan.cold_start == null ? '--' : plan.cold_start ? 'Cold oven' : 'Preheated'],
    ['Oven type', plan.convection ? 'Convection' : null],
    ['Method', seared ? 'Low roast, rest, then sear' : 'Roast, then rest'],
    ['Oven temperature', ovenTemp(st, plan.low_oven_f, ['low_roast'])],
    ['Pull at', deg(plan.pull_temp_f)],
    ['Doneness', doneness(st, plan)],
    ['Rest', `${f0(plan.rest_min)} min, ${restStyle(plan)}`],
    ['Sear', seared ? `${ovenTemp(st, plan.sear_oven_f, ['sear_preheat', 'sear'])}, for ${f0(plan.sear_min)} min` : 'No sear'],
    ['Sear preheat', seared ? `${f0(plan.sear_preheat_min)} min, during the rest` : null],
    ['Dinner', plan.dinner_time ? ampm(T(plan.dinner_time)) : 'Not set'],
    ['Safe temperature', safe == null ? null : `${deg(safe)} before serving`],
  ].filter(r => r[1] != null);
}

// ------------------------------------------------------------------ panel
const dlg = el('dialog', 'plan'), head = el('div', 'planhead'), title = el('h2', '', 'What we set'), close = el('button', 'planx', 'Close');
const alarms = el('div', 'planalarms'), now = el('div', 'plannow'), cd = el('div', 'plancd'), cdL = el('span'), cdV = el('b'), temps = el('div', 'plantemps'), list = el('dl', 'planrows');
dlg.id = 'planPanel'; title.id = 'planTitle'; close.type = 'button'; list.tabIndex = 0;   // focusable, so the keyboard can scroll it
dlg.setAttribute('aria-labelledby', 'planTitle'); close.setAttribute('aria-label', 'Close the plan'); list.setAttribute('aria-label', 'Plan');
alarms.setAttribute('role', 'alert');
head.append(title, close); cd.append(cdL, cdV); now.append(cd, temps); dlg.append(head, alarms, now, list);
(document.querySelector('.app') || document.body).append(dlg);
trigger.setAttribute('aria-controls', dlg.id);

// Replace an element's children only when they change, so a screen reader or a text selection isn't disturbed every second.
function fill(box, data, make) {
  const key = JSON.stringify(data);
  if (box.dataset.key === key) return;
  box.dataset.key = key; box.replaceChildren(...data.flatMap(make));
}
function tick() {
  if (!dlg.open) return;
  cdL.textContent = $('countL').textContent; cdV.textContent = $('count').textContent;
}
function render() {
  const st = V.state;
  if (!st || !st.cook_id) { if (st) trigger.hidden = true; shut(); return; }
  if (!dlg.open) return;
  const notes = (st.prediction || {}).notes || [];
  const alarmTexts = notes.filter(n => noteLevel(n) === 'alarm').concat(V.notices.filter(n => n.level === 'alarm' && Date.now() - n.rx < 15 * 60000).map(n => n.text));
  const warn = [...(V.conn === 'lost' ? ['CONNECTION LOST · RECONNECTING'] : []), ...alarmTexts, ...warnNotes(notes, 0)];   // 0: only the NOT SAFE notes
  fill(alarms, [...new Set(warn)], t => el('div', '', t));
  const last = p => { const s = V.series[p.probe_id]; return s && s.length ? s[s.length - 1][1] : p.last_temp_f; };
  fill(temps, (st.probes || []).map(p => [cap(String(p.label || p.probe_id)), f1(last(p)) + '°', (l => l.state === 'ok' || l.state === 'typed' ? '' : ' ' + l.text)(linkStatus(st, p, V.now(), V.series[p.probe_id])) ]),
    ([n, t, s]) => { const e = el('span', '', n + ' '); e.append(el('b', '', t), s); return e; });
  fill(list, rows(st), ([k, v]) => [el('dt', '', k), el('dd', '', v)]);
  tick();
}
function open() {
  dlg.show(); trigger.setAttribute('aria-expanded', 'true');
  render(); list.scrollTop = 0; close.focus();
  loadCatalog();
}
function shut() {
  if (!dlg.open) return;
  const back = dlg.contains(document.activeElement) || document.activeElement === document.body;   // else the cook has moved on
  dlg.close(); trigger.setAttribute('aria-expanded', 'false');
  if (back) trigger.focus();
}
trigger.setAttribute('aria-expanded', 'false');
trigger.addEventListener('click', () => (dlg.open ? shut() : open()));
close.addEventListener('click', shut);
// Capture, to look before the dashboard's own Escape handler closes the drawer or the question on top of this panel.
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && !document.querySelector('.drawer.open, .modal:not([hidden])')) shut();
}, true);
store.subscribe(render);
setInterval(tick, 500);
setInterval(render, 10000);   // alarms that have run out
