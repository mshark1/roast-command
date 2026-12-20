// Candidate alarms for the Sonar set, auditioned on sonar-lab.html. Once one is picked, move it into
// SETS.sonar.alarm in soundsets.js (with its trim) and delete this file and the page.
// Every phrase ends inside 4 s, so it fits the 6 s alarm repeat with a gap.
import { osc, noise } from './soundsets.js';

const ping = (ctx, out, f, at, dur = 0.4, gain = 0.26) => osc(ctx, out, { f, at, dur, gain, attack: 0.003 });

// A held horn: two slightly detuned saws. osc() always decays; this one sustains. The high-pass trims the
// fundamental and `lp` lets the upper harmonics through, because those are all a phone speaker reproduces.
function horn(ctx, out, { f, f2 = null, at = 0, dur = 0.8, gain = 0.12, lp = 2600, glide = 0.25 }) {
  const t = ctx.currentTime + at, g = ctx.createGain(), bq = ctx.createBiquadFilter(), hp = ctx.createBiquadFilter();
  bq.type = 'lowpass'; bq.frequency.value = lp; bq.Q.value = 0.7;
  hp.type = 'highpass'; hp.frequency.value = 420; hp.Q.value = 0.7;
  g.gain.setValueAtTime(0, t);
  g.gain.linearRampToValueAtTime(gain, t + 0.04);
  g.gain.setValueAtTime(gain, t + dur - 0.12);
  g.gain.linearRampToValueAtTime(0, t + dur);
  for (const cents of [-6, 6]) {
    const o = ctx.createOscillator();
    o.type = 'sawtooth'; o.detune.value = cents;
    o.frequency.setValueAtTime(f, t);
    if (f2) o.frequency.exponentialRampToValueAtTime(f2, t + glide);
    o.connect(bq); o.start(t); o.stop(t + dur + 0.05);
  }
  bq.connect(hp).connect(g).connect(out);
}

// A sonar pulse that rises from f to f2 and holds its level all the way up.
function rise(ctx, out, { f, f2, at, dur, gain }) {
  const t = ctx.currentTime + at, o = ctx.createOscillator(), g = ctx.createGain();
  o.frequency.setValueAtTime(f, t);
  o.frequency.exponentialRampToValueAtTime(f2, t + dur);
  g.gain.setValueAtTime(0, t);
  g.gain.linearRampToValueAtTime(gain, t + 0.02);
  g.gain.setValueAtTime(gain, t + dur - 0.06);
  g.gain.linearRampToValueAtTime(0, t + dur);
  o.connect(g).connect(out);
  o.start(t); o.stop(t + dur + 0.05);
}

// struck ship's bell: inharmonic partials, the high ones dying first
function bell(ctx, out, at, f = 620, gain = 0.16) {
  [[1, 1, 0.9], [2.0, 0.5, 0.6], [2.76, 0.4, 0.4], [5.4, 0.12, 0.15]]
    .forEach(([ratio, level, dur]) => osc(ctx, out, { f: f * ratio, at, dur, gain: gain * level, attack: 0.002 }));
}

export const ALARMS = [
  {
    id: 'contact', name: 'Closing contact', trim: 0.8,
    note: 'nearest to the current alarm: quickening pings that also climb in pitch, then two firm horn blasts',
    play: (ctx, out) => {
      let t = 0, gap = 0.5, f = 1050;
      while (t < 1.75) { ping(ctx, out, f, t, 0.24); t += gap; gap = Math.max(0.12, gap * 0.78); f = Math.min(1600, f * 1.05); }
      horn(ctx, out, { f: 196, at: t + 0.08, dur: 0.45 });
      horn(ctx, out, { f: 196, at: t + 0.65, dur: 0.75 });
    },
  },
  {
    id: 'klaxon', name: 'Dive klaxon', trim: -1.8,
    note: 'one ping, then the "dive, dive" horn: two rising whoops that fall away',
    play: (ctx, out) => {
      ping(ctx, out, 1320, 0, 0.5);
      [0.5, 1.75].forEach(at => {
        horn(ctx, out, { f: 190, f2: 430, at, dur: 0.6, lp: 3000, glide: 0.3 });
        horn(ctx, out, { f: 430, f2: 210, at: at + 0.6, dur: 0.45, lp: 2400, glide: 0.4 });
      });
    },
  },
  {
    id: 'bell', name: "Ship's bell", trim: -2.5,
    note: 'rapid strikes on a brass bell, with a sonar ping answering each group',
    play: (ctx, out) => [0, 1.5].forEach(at => {
      [0, 0.2, 0.4, 0.6].forEach(d => bell(ctx, out, at + d));
      ping(ctx, out, 1480, at + 0.95, 0.5, 0.2);
    }),
  },
  {
    id: 'sweep', name: 'Active sweep', trim: -8.0,
    note: 'three upward-swept sonar pulses, each with a faint return, then a fast triple',
    play: (ctx, out) => {
      const chirp = (at, gain, dur = 0.3) => rise(ctx, out, { f: 800, f2: 1700, at, dur, gain });
      [0, 0.7, 1.4].forEach(at => { chirp(at, 0.28); chirp(at + 0.36, 0.07); });
      [2.1, 2.32, 2.54].forEach(at => chirp(at, 0.28, 0.17));
    },
  },
  {
    id: 'callhorn', name: 'Ping and answer', trim: 0.7,
    note: 'call and response: two quick pings, one low horn, then again a step higher',
    play: (ctx, out) => [[0, 1175, 165], [1.45, 1320, 185]].forEach(([at, f, h]) => {
      ping(ctx, out, f, at, 0.3); ping(ctx, out, f, at + 0.22, 0.3);
      horn(ctx, out, { f: h, at: at + 0.55, dur: 0.65 });
    }),
  },
  {
    id: 'stations', name: 'Battle stations', trim: 0.3,
    note: 'the hull alarm: a two-note horn rocking up and down with a ping on every beat',
    play: (ctx, out) => [0, 1, 2, 3, 4, 5].forEach(i => {
      horn(ctx, out, { f: i % 2 ? 294 : 220, at: i * 0.45, dur: 0.4, gain: 0.1 });
      ping(ctx, out, i % 2 ? 1175 : 1320, i * 0.45, 0.25, 0.16);
    }),
  },
  {
    id: 'torpedo', name: 'Torpedo run', trim: -0.7,
    note: 'propeller beat speeding toward you under steady pings, ending in a tight burst',
    play: (ctx, out) => {
      let t = 0, gap = 0.2;
      while (t < 2) { noise(ctx, out, { f: 420, at: t, dur: 0.12, gain: 0.9 + t * 0.5, q: 1.2 }); t += gap; gap = Math.max(0.08, gap * 0.94); }
      [0, 0.6, 1.1, 1.5, 1.8].forEach(at => ping(ctx, out, 1250, at, 0.28, 0.24));
      [2.05, 2.17, 2.29, 2.41, 2.53].forEach(at => ping(ctx, out, 1568, at, 0.16, 0.28));
    },
  },
  {
    id: 'depth', name: 'Crush depth', trim: -1.4,
    note: 'three-ping figures stepping downward, each landing on a deep hull thud',
    play: (ctx, out) => [0, 0.95, 1.9].forEach(at => {
      [1760, 1397, 1109].forEach((f, i) => ping(ctx, out, f, at + i * 0.15, 0.24));
      osc(ctx, out, { f: 120, f2: 62, at: at + 0.45, dur: 0.4, gain: 0.34, attack: 0.004 });
      osc(ctx, out, { type: 'sawtooth', f: 240, f2: 124, at: at + 0.45, dur: 0.35, gain: 0.14, attack: 0.004, lp: 900 });
    }),
  },
  // Second round: cut-down versions of sounds above.
  {
    id: 'currentnohorn', name: 'Current alarm, no horn', trim: 1.2,
    note: 'the current Sonar alarm with the harsh final note removed: just the quickening pings',
    play: (ctx, out) => {
      let t = 0, gap = 0.55;
      while (t < 1.9) { ping(ctx, out, 1400, t, 0.22); t += gap; gap = Math.max(0.14, gap * 0.78); }
    },
  },
  {
    id: 'sweepthree', name: 'Active sweep, three pulses', trim: -7.8,
    note: 'number 4 without the fast triple at the end',
    play: (ctx, out) => [0, 0.7, 1.4].forEach(at => {
      rise(ctx, out, { f: 800, f2: 1700, at, dur: 0.3, gain: 0.28 });
      rise(ctx, out, { f: 800, f2: 1700, at: at + 0.36, dur: 0.3, gain: 0.07 });
    }),
  },
  {
    id: 'bellonly', name: "Ship's bell, no ping", trim: -2.8,
    note: 'number 3 without the high note after each group of strikes',
    play: (ctx, out) => [0, 1.5].forEach(at => [0, 0.2, 0.4, 0.6].forEach(d => bell(ctx, out, at + d))),
  },
];
