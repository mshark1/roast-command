// The probe-health card on Home (cooks.html): one line from GET /api/radio/heard (#114), linking to the Probes page.
// Hidden when no radio runs. Texts come from the radio: text nodes only.
import { FIXTURE, getHeard } from './state.js';
import { $, withKey } from './util.js';

const SHAPE = { connected: '●', weak: '◐', lost: '○', not_heard: '✕' };
const WORD = { not_heard: 'not heard' };
const part = (n, word) => { const s = document.createElement('span'); s.className = 'st' + (n ? ' h-' + word : ' zero'); const i = document.createElement('i'); i.setAttribute('aria-hidden', 'true'); i.textContent = SHAPE[word]; s.append(i, `${n} ${WORD[word] || word}`); return s; };

async function load() {
  let d;
  try { d = await getHeard(); } catch (e) { return; }      // a server hiccup keeps the last card; the page's own banner speaks for the connection
  const card = $('probeCard');
  card.hidden = !d.radio;
  if (!d.radio) return;
  const sm = d.summary, row = $('pcRow');
  $('pcLink').href = withKey('probes.html');
  // the radio's own state first: a stopped radio hears nothing, so a transmitter "not heard" is not the probe's fault
  row.replaceChildren(...(!d.running ? [document.createTextNode('The radio is not running')] : sm.radio_silent ? [document.createTextNode('The radio is silent')] : sm.ours ? [part(sm.connected, 'connected'), part(sm.weak, 'weak'), part(sm.lost, 'lost'), ...(sm.not_heard ? [part(sm.not_heard, 'not_heard')] : [])] : [document.createTextNode('No transmitter of ours heard yet')]));
  $('pcMore').textContent = !d.running ? 'Check that rtl_433 is installed and the dongle is plugged in, then start the server again.' : sm.radio_silent ? 'rtl_433 has printed nothing for a while. Check the dongle and the antenna.' + (sm.receiver_error ? '' : ' If they are fine, switch each transmitter off and on, one at a time.') : sm.worst && sm.worst.status !== 'connected' ? `${sm.worst.name || sm.worst.model} (id ${sm.worst.device_id}) is ${WORD[sm.worst.status] || sm.worst.status}. Open the Probes page for the detail.` : sm.others ? `${sm.others} other transmitter${sm.others === 1 ? '' : 's'} heard nearby. Details on the Probes page.` : 'Details on the Probes page.';
}
load();
if (!FIXTURE) setInterval(load, 5000);
