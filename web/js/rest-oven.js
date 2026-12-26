// What the phone and the main page say about the sear oven during the rest and the sear preheat (#229, #298). The answer is the engine's (State
// `rest_oven`, docs/VIEW_STATE.md); only the words are here, so the pages agree with the oven note and the alarms.
import { ampm, f0, restStyle } from './util.js';

// For a resting or preheating cook with a sear, whose rest ends at `end` (ms): {head, why} for the phone, `line` for the main page,
// and the countdown's `label` for both.
export function restOvenText(st, end) {
  const plan = st.plan || {}, how = restStyle(plan);
  // an older server does not send the field: the plan's advice, as before
  const { step, rest_over: over, marked, target_f } = st.rest_oven || { step: 'heat', target_f: plan.sear_oven_f };
  const sear = f0(target_f) + '°F', takes = `about ${f0(plan.sear_preheat_min ?? 15)} min`, probe = 'Pull the probe before the sear.';
  const say = (head, why, line) => ({ head, why, label: over ? 'Rest is over' : 'Rest ends in',
    line: over ? line[0].toUpperCase() + line.slice(1) : `Resting ${how} · ${line}` });
  if (step === 'in') {
    return over ? say('Roast in for the sear now', `The rest is over and the oven is at sear temperature. ${probe}`, 'roast in for the sear now')
      : say(`Roast in at ${ampm(end)}`, `The oven is at sear temperature. Let the roast rest ${how} until then, probe in. ${probe}`, 'oven at sear temperature, roast in when the rest ends');
  }
  if (step === 'check') {
    return say(`Check the oven: roast in now if it is at ${sear}`, `The rest is over, and there is no recent oven reading. If the oven is not there yet, ${marked ? 'wait until it is' : `heat it first (${takes})`}. ${probe}`,
      `check the oven, roast in now if it is at ${sear}`);
  }
  if (step === 'heating') {
    const stalls = over && st.rest_oven?.oven_f != null;   // with no oven reading there is nothing to see climbing
    return say(`Keep the oven heating to ${sear}`, `${over ? `The rest is over. The roast goes in when the oven is there${stalls ? ', or now if it has stopped climbing' : ''}.` : `The roast rests ${how} meanwhile, probe in.`} ${probe}`, `keep the oven heating to ${sear}${stalls ? ', or sear now if it has stopped climbing' : ''}`);
  }
  return say(`Heat the oven to ${sear} now`, over ? `The rest is over. The oven takes ${takes}, then the roast goes in. ${probe}` : `It preheats while the roast rests ${how}, probe in. ${probe}`,
    `heat the oven to ${sear}${over ? ' now' : ''}`);
}
