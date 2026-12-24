// The probe-health card on Home (cooks.html): one line from GET /api/radio/heard (#114), linking to the Probes page.
// Hidden when no radio runs. Texts come from the radio: text nodes only.
import { FIXTURE, getHeard } from './state.js';
import { $, withKey } from './util.js';

const SHAPE = { connected: '●', weak: '◐', lost: '○' };
const part = (n, word) => { const s = document.createElement('span'); s.className = 'st h-' + word; const i = document.createElement('i'); i.setAttribute('aria-hidden', 'true'); i.textContent = SHAPE[word]; s.append(i, `${n} ${word}`); return s; };

async function load() {
  let d;
  try { d = await getHeard(); } catch (e) { return; }      // a server hiccup keeps the last card; the page's own banner speaks for the connection
  const card = $('probeCard');
  card.hidden = !d.radio;
  if (!d.radio) return;
  const sm = d.summary, row = $('pcRow');
  $('pcLink').href = withKey('probes.html');
  row.replaceChildren(...(sm.ours ? [part(sm.connected, 'connected'), part(sm.weak, 'weak'), part(sm.lost, 'lost')] : [document.createTextNode(d.running ? 'No transmitter of ours heard yet' : 'The radio is not running')]));
  $('pcMore').textContent = sm.worst && sm.worst.status !== 'connected' ? `${sm.worst.name || sm.worst.model} (id ${sm.worst.device_id}) is ${sm.worst.status}. Open the Probes page for the detail.` : sm.others ? `${sm.others} other transmitter${sm.others === 1 ? '' : 's'} heard nearby. Details on the Probes page.` : 'Details on the Probes page.';
}
load();
if (!FIXTURE) setInterval(load, 5000);
