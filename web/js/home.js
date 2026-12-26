// Home (cooks.html): beside the running cooks, how the kitchen is doing, from the saved cooks (GET /api/cooks,
// fixture: fixtures/debrief.json). Only real figures: a cook counts once it is finished and has a forecast
// error (js/debrief.js, roastcmd/debrief.py `error_min`: the forecast minus the actual, + = the forecast was late).
// Ranks and commendations (#35) are not built, so nothing here pretends to be one.
import { KEY, FIXTURE } from './state.js';
import { $, esc, withKey } from './util.js';

const WITHIN_MIN = 10;     // the goal line: the pull forecast within 10 min
const LATEST = 5;

export function figures(cooks) {
  const done = cooks.filter(c => c.finished);
  const scored = done.filter(c => c.error_min != null);
  const within = scored.filter(c => Math.abs(c.error_min) <= WITHIN_MIN).length;
  const mean = scored.length ? scored.reduce((s, c) => s + Math.abs(c.error_min), 0) / scored.length : null;
  return { finished: done.length, scored: scored.length, within, mean, latest: done.slice(0, LATEST) };
}

const miss = m => (m == null ? 'no forecast score' : Math.abs(m) < 1 ? 'forecast on the minute'
  : `forecast ${Math.round(Math.abs(m))} min ${m > 0 ? 'late' : 'early'}`);

export function render(cooks) {
  const f = figures(cooks);
  if (!f.finished) { $('kitchen').innerHTML = '<p class="empty-note">No finished cooks yet. Once a cook is done, how well the forecast did shows here.</p>'; return; }
  const stat = (label, big, small) => `<div class="stat"><span>${label}</span><b>${big}</b><small>${small || ''}</small></div>`;
  $('kitchen').innerHTML =
    `<div class="stats three">${stat('Cooks finished', f.finished)}` +
    stat('Forecast off by, on average', f.mean == null ? '--' : Math.round(f.mean) + ' min', f.scored ? `over ${f.scored} scored cook${f.scored === 1 ? '' : 's'}` : 'no scored cooks') +
    stat(`Within ${WITHIN_MIN} min`, f.scored ? `${f.within} of ${f.scored}` : '--', 'the goal for the forecast') + '</div>' +
    '<h3>Latest results</h3><ul class="latest">' + f.latest.map(c =>
      `<li><a href="${esc(withKey('debrief.html?cook=' + encodeURIComponent(c.id)))}"><b>${esc(c.cut_name || c.label || c.id)}</b>` +
      `<span>${esc(c.label || '')}${c.weight_lb ? ' · ' + c.weight_lb + ' lb' : ''}</span><em>${esc(miss(c.error_min))}</em></a></li>`).join('') +
    `</ul><p><a href="${esc(withKey('debrief.html'))}">All past cooks →</a></p>`;
}

async function cooks() {
  if (FIXTURE) return (await (await fetch('fixtures/debrief.json')).json()).cooks;
  const r = await fetch('/api/cooks', { headers: KEY ? { 'X-Roast-Key': KEY } : {} });
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return (await r.json()).cooks || [];
}

cooks().then(render, () => { $('kitchen').innerHTML = ''; $('kitchenSec').hidden = true; });

$('faqLink').href = withKey('faq.html');   // keeps the fixture parameters, like the menu
