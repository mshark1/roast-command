// Alert sound sets, synthesized in Web Audio (no audio files) (#60).
//   sonar   - the default: a ping, its echo, and a ship's bell alarm
//   command - a harder hybrid: computer chirps and a whoosh over a low thump and firm pulses
//   plain   - the original triangle tones from #58
// Each set has info(ctx, out), warn(ctx, out) and alarm(ctx, out); `out` is the node to feed. Sets are
// level-matched (see TRIM_DB) so switching sets doesn't change how loud an alarm is. The choice is kept
// in localStorage and made on sounds.html until the settings panel exists.
import { gain } from './prefs.js';


function env(ctx, g, t, peak, attack, dur) {
  g.gain.setValueAtTime(0, t);
  g.gain.linearRampToValueAtTime(peak, t + attack);
  g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
}

function osc(ctx, out, { type = 'sine', f, f2 = null, at = 0, dur = 0.3, gain = 0.25, attack = 0.01, vib = 0, lp = 0 }) {
  const t = ctx.currentTime + at;
  const o = ctx.createOscillator(), g = ctx.createGain();
  o.type = type;
  o.frequency.setValueAtTime(f, t);
  if (f2) o.frequency.exponentialRampToValueAtTime(f2, t + dur * 0.6);
  if (vib) {   // gentle vibrato, the theremin-ish wobble
    const l = ctx.createOscillator(), lg = ctx.createGain();
    l.frequency.value = 6; lg.gain.value = f * vib;
    l.connect(lg).connect(o.frequency); l.start(t); l.stop(t + dur + 0.1);
  }
  env(ctx, g, t, gain, attack, dur);
  if (lp) { const f = ctx.createBiquadFilter(); f.type = 'lowpass'; f.frequency.value = lp; f.Q.value = 0.7; o.connect(f).connect(g).connect(out); }
  else o.connect(g).connect(out);
  o.start(t); o.stop(t + dur + 0.1);
}

// short feedback delay so the sounds ring like a PA in a big hall
function echoBus(ctx) {
  const input = ctx.createGain(), d = ctx.createDelay(1), fb = ctx.createGain(), wet = ctx.createGain(), lp = ctx.createBiquadFilter();
  d.delayTime.value = 0.19; fb.gain.value = 0.32; wet.gain.value = 0.45; lp.type = 'lowpass'; lp.frequency.value = 2600;
  input.connect(ctx.destination);
  input.connect(d); d.connect(lp).connect(fb).connect(d); lp.connect(wet).connect(ctx.destination);
  return input;
}


// filtered noise burst: whoosh (bandpass sweep) or radio squelch (short, bright)
function noise(ctx, out, { at = 0, dur = 0.4, gain = 0.15, f = 1200, f2 = null, q = 1.2, attack = 0.01 }) {
  const t = ctx.currentTime + at, n = Math.ceil(ctx.sampleRate * (dur + 0.1));
  const buf = ctx.createBuffer(1, n, ctx.sampleRate), d = buf.getChannelData(0);
  for (let i = 0; i < n; i++) d[i] = Math.random() * 2 - 1;
  const src = ctx.createBufferSource(), bp = ctx.createBiquadFilter(), g = ctx.createGain();
  src.buffer = buf; bp.type = 'bandpass'; bp.Q.value = q;
  bp.frequency.setValueAtTime(f, t);
  if (f2) bp.frequency.exponentialRampToValueAtTime(f2, t + dur);
  env(ctx, g, t, gain, attack, dur);
  src.connect(bp).connect(g).connect(out);
  src.start(t); src.stop(t + dur + 0.1);
}

// a run of short square-ish computer chirps on a fixed pitch pattern (same every time)
function chirps(ctx, out, notes, at = 0, step = 0.07, gain = 0.09) {
  notes.forEach((f, i) => osc(ctx, out, { type: 'square', f, f2: f * 1.06, at: at + i * step, dur: step * 0.8, gain, attack: 0.003 }));
}

// struck bell: inharmonic partials as [ratio, level, seconds]
function bell(ctx, out, at, f = 620, gain = 0.16) {
  [[1, 1, 0.9], [2.0, 0.5, 0.6], [2.76, 0.4, 0.4], [5.4, 0.12, 0.15]]
    .forEach(([ratio, level, dur]) => osc(ctx, out, { f: f * ratio, at, dur, gain: gain * level, attack: 0.002 }));
}

export const SETS = {
  plain: {
    name: 'Plain',
    info: (ctx, out) => osc(ctx, out, { type: 'triangle', f: 1175, dur: 0.25, gain: 0.18, attack: 0.02 }),
    warn: (ctx, out) => { osc(ctx, out, { type: 'triangle', f: 880, dur: 0.35, attack: 0.02 }); osc(ctx, out, { type: 'triangle', f: 1175, at: 0.18, dur: 0.5, attack: 0.02 }); },
    alarm: (ctx, out) => [0, 0.28, 0.56].forEach((at, i) => osc(ctx, out, { type: 'triangle', f: i === 2 ? 1320 : 990, at, dur: 0.22, gain: 0.35, attack: 0.02 })),
  },
  sonar: {
    name: 'Sonar',
    // one short ping
    info: (ctx, out) => osc(ctx, out, { f: 1320, dur: 0.5, gain: 0.2, attack: 0.003 }),
    // a ping, then its fainter return echoing back from distance
    warn: (ctx, out) => {
      osc(ctx, out, { f: 1100, dur: 1.2, gain: 0.26, attack: 0.003 });
      osc(ctx, out, { f: 1100, at: 0.9, dur: 1.0, gain: 0.1, attack: 0.01 });
      osc(ctx, out, { f: 1100, at: 1.6, dur: 0.8, gain: 0.04, attack: 0.02 });
    },
    // a ship's bell: two groups of four quick strikes on inharmonic partials, the high ones dying first
    alarm: (ctx, out) => [0, 1.5].forEach(at => [0, 0.2, 0.4, 0.6].forEach(d => bell(ctx, out, at + d))),
  },
  command: {
    name: 'Command',
    // hybrid of Deep Space and Tactical: Deep Space's computer chirps, whoosh and sonar-style ping
    // kept soft; Tactical's low thump and firm pulses underneath; nothing bright or shrill
    info: (ctx, out) => { osc(ctx, out, { f: 90, f2: 60, dur: 0.12, gain: 0.25, attack: 0.003 }); chirps(ctx, out, [1320, 1760], 0.03, 0.08, 0.08); },
    warn: (ctx, out) => {
      noise(ctx, out, { f: 250, f2: 2200, dur: 0.55, gain: 0.1, q: 2, attack: 0.35 });
      osc(ctx, out, { f: 90, f2: 55, at: 0.5, dur: 0.25, gain: 0.32, attack: 0.004 });
      chirps(ctx, out, [1175, 1568, 1319], 0.5, 0.08, 0.07);
      osc(ctx, out, { type: 'square', f: 880, at: 0.82, dur: 0.17, gain: 0.09, attack: 0.004, lp: 2400 });
      osc(ctx, out, { type: 'square', f: 659, at: 1.02, dur: 0.22, gain: 0.09, attack: 0.004, lp: 2400 });
      osc(ctx, out, { f: 1480, at: 1.35, dur: 1.4, gain: 0.14, attack: 0.003 });
    },
    // the red-alert swell, but low and filtered, twice; then three firm pulses and a ping
    alarm: (ctx, out) => {
      [0, 0.75].forEach(at => {
        osc(ctx, out, { type: 'sawtooth', f: 262, f2: 392, at, dur: 0.6, gain: 0.15, attack: 0.15, lp: 1500 });
        osc(ctx, out, { f: 98, f2: 65, at, dur: 0.35, gain: 0.3, attack: 0.004 });
      });
      [1.6, 1.75, 1.9].forEach(at => osc(ctx, out, { type: 'square', f: 1000, at, dur: 0.09, gain: 0.1, attack: 0.002, lp: 2600 }));
      chirps(ctx, out, [1760, 1320, 1760], 2.1, 0.09, 0.06);
      osc(ctx, out, { f: 1480, at: 2.45, dur: 1.2, gain: 0.12, attack: 0.003 });
    },
  },
};

const PREF = 'rc-soundset';
const DEFAULT_SET = 'sonar';
export function currentSet() {
  try { const v = localStorage.getItem(PREF); return Object.hasOwn(SETS, v) ? v : DEFAULT_SET; } catch (e) { return DEFAULT_SET; }
}
export function chooseSet(k) { try { localStorage.setItem(PREF, k); } catch (e) { /* storage blocked */ } }

const buses = new WeakMap();
// Per-set trim in dB for [info, warn, alarm], measured with audio-mcp so every set lands near
// -32 / -26 / -25 LUFS (the Plain set's levels) and switching sets doesn't change how loud an alarm is.
const TRIM_DB = { sonar: [-1.2, -1.5, -2.8], command: [3.6, 2.2, 4.5] };   // plain is the reference
const bursts = new WeakMap();   // ctx -> the gain nodes of bursts that may still be sounding
// Plays one phrase and returns its gain node. Every sound of the phrase goes through that node, so stopAll can fade it out.
export function play(ctx, level, set = currentSet()) {
  const s = SETS[set] || SETS.plain;
  let out = ctx.destination;
  if (set !== 'plain') { if (!buses.has(ctx)) buses.set(ctx, echoBus(ctx)); out = buses.get(ctx); }
  const trim = (TRIM_DB[set] || [0, 0, 0])[['info', 'warn', 'alarm'].indexOf(level)] || 0;
  const g = ctx.createGain(); g.gain.value = 10 ** (trim / 20) * gain(level); g.connect(out);
  if (!bursts.has(ctx)) bursts.set(ctx, new Set());
  const live = bursts.get(ctx); live.add(g);
  setTimeout(() => live.delete(g), 5000);   // longest phrase plus its echo
  s[level](ctx, g);
  return g;
}

// Stop what is playing now (SILENCE, or sound turned off): fade the bursts in 40 ms and cut the echo tail,
// so notes scheduled for later in a phrase and the echo don't carry on.
export function stopAll(ctx) {
  if (!ctx) return;
  const t = ctx.currentTime;
  for (const g of bursts.get(ctx) || []) { g.gain.cancelScheduledValues(t); g.gain.setValueAtTime(g.gain.value, t); g.gain.linearRampToValueAtTime(0, t + 0.04); }
  bursts.delete(ctx);
  const bus = buses.get(ctx);
  if (bus) { buses.delete(ctx); setTimeout(() => { try { bus.disconnect(); } catch (e) { /* already gone */ } }, 80); }
}
