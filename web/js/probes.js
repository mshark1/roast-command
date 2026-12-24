// Probes (probes.html): every device the radio hears, ours first, with each one's health, signal and probes
// (GET /api/radio/heard, #114; fixture: fixtures/heard.json), and the supported models (GET /api/radio/models).
// Read-only. Names and ids come from the radio and are untrusted: they go in as text nodes, never as HTML.
import { FIXTURE, getOverview, getHeard, getModels } from './state.js';
import { $, f1, ageText, withKey, cookLabel } from './util.js';

const POLL_MS = 5000;
const h = (tag, attrs, ...kids) => { const el = document.createElement(tag); for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v); el.append(...kids.flat().filter(k => k != null && k !== false)); return el; };
// Health is a word and a shape, never color alone (the same words as the phone page: connected, weak, lost)
const SHAPE = { connected: '●', weak: '◐', lost: '○', not_heard: '✕' };
const WORD = { not_heard: 'not heard' };
const ROLE = { meat: 'meat', ambient: 'oven air' };
let heard = null, models = null, cooks = new Map(), fetchedAt = 0, lost = false;

const ago = d => ageText(Math.round(d.seconds_since + (Date.now() - fetchedAt) / 1000));
const db = (v, unit = 'dB') => v == null ? 'not known' : `${v.toFixed(1).replace('-', '\u2212')} ${unit}`;
const status = s => h('span', { class: 'st h-' + s }, h('i', { 'aria-hidden': 'true' }, SHAPE[s] || '?'), WORD[s] || s);

// signal-to-noise as a bar: 0 to 30 dB, the weak limit (10 dB) marked. The number is always beside it.
function bar(snr) {
  const w = snr == null ? 0 : Math.max(0, Math.min(100, snr / 30 * 100));
  return h('span', { class: 'bar' + (snr != null && snr < 10 ? ' lowsnr' : ''), 'aria-hidden': 'true' }, h('i', { style: `width:${w}%` }));
}

function fact(label, ...value) { return [h('dt', {}, label), h('dd', {}, ...value)]; }

function holders(p) {
  if (!p.cook_ids.length) return 'not held by a cook';
  return p.cook_ids.map(id => cooks.get(id) || cookLabel(id) || id).join(', ');
}

function tx(d) {
  const battery = d.battery_pct != null ? `${Math.round(d.battery_pct)}%` : d.battery_reported === false ? 'not reported by this model' : 'not known';
  const signal = d.rssi_db == null && d.snr_db == null ? 'no signal reading' : `signal-to-noise ${db(d.snr_db)}, strength ${db(d.rssi_db, 'dBFS')}`;
  return h('article', { class: 'tx h-' + d.status, 'aria-label': (d.name || d.model) + ' ' + d.device_id },
    h('div', { class: 'top' }, h('div', {}, h('h3', {}, d.name || d.model), h('p', { class: 'id' }, `${d.model} · id ${d.device_id}${d.band ? ' · ' + d.band : ''}`)), status(d.status)),
    d.status === 'not_heard'
      ? h('dl', { class: 'facts' }, fact('Last heard', 'not since the server started'), fact('Battery', battery), fact('Tried', d.tested || 'not in the models table'))
      : h('dl', { class: 'facts' },
        fact('Last heard', ago(d)),
        fact('Packets', `${d.packets_per_min} a minute`),
        fact('Signal', bar(d.snr_db), ' ', signal),
        fact('Battery', battery),
        fact('Tried', d.tested || 'not in the models table')),
    d.hint ? h('p', { class: 'hint', role: 'note' }, d.hint) : null,
    h('ul', { class: 'pl' }, ...d.probes.map(p => h('li', {},
      h('b', {}, p.label || p.probe_id), ' ', h('small', {}, `${p.probe_id} · probe ${p.probe} · ${ROLE[p.role] || p.role}`),
      h('span', { class: 'rd' }, p.temp_f == null ? 'no reading' : f1(p.temp_f) + '°'),
      h('span', { class: 'by' }, holders(p))))));
}

function other(d) {
  return h('li', {}, h('b', {}, d.name || d.model), ' ', h('small', {}, `${d.model} · id ${d.device_id}`),
    h('span', {}, status(d.status), ` heard ${ago(d)}`), h('span', {}, `${d.packets_per_min} a minute`), h('span', {}, d.snr_db == null ? 'no signal reading' : `signal-to-noise ${db(d.snr_db)}`));
}

function render() {
  $('lost').hidden = !lost;
  if (!heard) return;
  // not heard first: a transmitter in the probe map that nothing has been heard from since the server started
  const ours = [...(heard.unheard || []), ...heard.devices.filter(d => d.ours)], others = heard.devices.filter(d => !d.ours), sm = heard.summary;
  const silent = heard.radio && sm.radio_silent;
  $('oursSum').textContent = !heard.radio ? '' : silent ? 'the radio is silent' : ours.length ? `${sm.connected} connected, ${sm.weak} weak, ${sm.lost} lost${sm.not_heard ? `, ${sm.not_heard} not heard` : ''}` : '';
  const box = $('ours');
  if (!heard.radio) box.replaceChildren(h('p', { class: 'empty-note' }, 'No radio is running, so there is nothing to show here. Readings can still be typed in during a cook. Start the server with ', h('code', {}, '--radio'), ' to hear the probes.'));
  else if (!ours.length) box.replaceChildren(h('p', { class: 'empty-note' }, heard.running ? 'The radio is running but none of our transmitters has been heard yet. Check that the probes are on, and that their batteries are in.' : 'The radio is not running.'));
  else box.replaceChildren(...(silent ? [h('p', { class: 'empty-note', role: 'status' }, 'The radio itself has printed nothing for a while, so the transmitters below are not really lost. Check the dongle and the antenna.')] : []), ...ours.map(tx));
  // Neighbors' ids come only with the control key; without it the page says how many there are
  $('otherSec').hidden = !others.length && !(sm.others && !heard.full);
  $('others').replaceChildren(...(heard.full === false && sm.others ? [h('li', {}, `${sm.others} other transmitter${sm.others === 1 ? '' : 's'} heard nearby. Their ids are shown only with the control link.`)] : others.map(other)));
  $('modelsSec').hidden = !models || !models.length || !heard.radio;
  if (models) $('models').replaceChildren(
    h('thead', {}, h('tr', {}, ...['Model', 'Connects by', 'Probes', 'Battery', 'Tried'].map(t => h('th', { scope: 'col' }, t)))),
    h('tbody', {}, ...models.map(m => h('tr', {}, h('th', { scope: 'row' }, m.name, h('small', {}, ' ' + m.model)), h('td', {}, `${m.transport === 'rtl_433' ? 'radio' : m.transport}, ${m.band}`), h('td', {}, String(m.probes)),
      h('td', {}, m.battery_reported ? 'reported' : 'not reported'), h('td', {}, m.tested)))));
  $('upd').textContent = lost ? 'offline' : 'updated ' + Math.round((Date.now() - fetchedAt) / 1000) + 's ago';
}

async function load() {
  try {
    const [hd, ov] = await Promise.all([getHeard(), getOverview().catch(() => null)]);
    heard = hd; fetchedAt = Date.now(); lost = false;
    if (ov) cooks = new Map((ov.cooks || []).map(c => [c.cook_id, c.name || cookLabel(c.cook_id) || c.cook_id]));
    if (!models) models = await getModels().catch(() => null);
  } catch (e) { lost = true; }
  render();
}

load();
if (!FIXTURE) setInterval(load, POLL_MS);
setInterval(render, 1000);
