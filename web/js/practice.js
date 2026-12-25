// Practice cooks on the setup page (proof of concept): the planned roast simulated many times, with the oven left alone
// and with the app's oven advice followed. The cooks come from GET /api/practice_cooks and are drawn as they arrive.
import { practiceCooks } from './commands.js';
import { MIN, T, ampm, durHM, esc } from './util.js';

const N = 30, L = 46, R = 14;   // cooks per run; side margins of the charts (px)
const HOUR = 60 * MIN;

export function mountPractice(el, { params, off }) {
  if (off) return { reset() {} };
  el.hidden = false;
  el.innerHTML = `<h2>Practice cooks</h2>
    <p class="sub" data-lead></p>
    <div class="go"><button type="button" class="s" data-run></button><small data-msg role="status"></small></div>
    <div data-out hidden>
      <div class="stats" data-stats></div>
      <figure><figcaption data-cap="ready"></figcaption><svg data-svg="ready" role="img"></svg></figure>
      <figure><figcaption data-cap="meat"></figcaption><svg data-svg="meat" role="img"></svg></figure>
      <figure data-ovenfig><figcaption>Oven set point</figcaption><svg data-svg="oven" role="img"></svg></figure>
      <div class="pcpick"><button type="button" data-step="-1" aria-label="Previous practice cook">‹</button>
        <p data-one aria-live="polite"></p><button type="button" data-step="1" aria-label="Next practice cook">›</button></div>
      <details><summary>All practice cooks</summary><div class="pcscroll"><table class="tbl"><thead data-head></thead><tbody data-rows></tbody></table></div></details>
      <p class="hint">Simulated, and simpler than a real roast: the app reads these more easily than it will yours. Use them to see what may happen, not as a promise or a food-safety check.</p>
    </div>`;
  const q = s => el.querySelector(s);
  let head = null, cooks = [], sel = null, abort = null, W = 640;   // W: chart width, the panel's own, so text keeps its size

  const run = c => c.steered || c.fixed;
  const at = min => T(head.t_in) + min * MIN;
  const ready = r => at(r.pull_min + head.post_pull_min);

  function idle() {
    q('[data-lead]').textContent = `Cook this roast ${N} times before you cook it once. Each time it behaves a little differently, and the oven follows the app's advice.`;
    q('[data-run]').textContent = `Run ${N} practice cooks`;
  }
  function reset() {   // the plan changed: these cooks were for another one
    if (abort) abort.abort();
    abort = null; head = null; cooks = []; sel = null;
    q('[data-out]').hidden = true; q('[data-msg]').textContent = ''; q('[data-run]').disabled = q('[data-run]').hidden = false;
    idle();
  }

  async function start() {
    const p = params();
    if (!p) { q('[data-msg]').textContent = 'Finish the form first.'; return; }
    reset();
    const mine = abort = new AbortController();
    q('[data-run]').disabled = true; q('[data-msg]').textContent = 'Starting…';
    try {
      await practiceCooks({ ...p, n: N }, x => {
        if (mine !== abort) return;
        if (!head) { head = x; return; }
        cooks.push(x);
        cooks.sort((a, b) => a.seed - b.seed);
        q('[data-msg]').textContent = `${cooks.length} of ${head.n} done`;
        draw();
      }, mine.signal);
      if (mine !== abort) return;
      // the same plan gives the same cooks, so there is nothing to run again until it changes
      q('[data-msg]').textContent = 'Change the plan to run them again.'; q('[data-run]').hidden = true;
    } catch (e) {
      if (mine !== abort) return;   // replaced by a newer run, or the plan changed
      console.error(e); q('[data-msg]').textContent = `The practice cooks stopped: ${e.message}`;
    }
    q('[data-run]').disabled = false;
  }

  // ---------------------------------------------------------------- drawing
  function draw() {
    const all = cooks.filter(c => run(c).pull_min != null);
    q('[data-out]').hidden = !all.length;
    if (!all.length) return;
    W = q('[data-out]').clientWidth || W;
    const din = head.dinner ? T(head.dinner) : null, steered = din != null;
    const late = k => all.filter(c => c[k] && (c[k].pull_min == null || c[k].early_min < 0)).length;
    q('[data-lead]').textContent = !steered ? 'Set a dinner time to see the oven advice at work. These cooks leave the oven alone.'
      : `Dinner at ${ampm(din)}, roast in at ${ampm(at(0))}${head.starts_now ? ' (now: the planned time has passed)' : ''}. ${all.length - late('steered')} of ${all.length} were ready on time with the app's oven advice, ${all.length - late('fixed')} of ${all.length} with the oven left alone.`;

    const mins = all.map(c => run(c).pull_min).sort((a, b) => a - b), span = `${ampm(at(mins[0]))} – ${ampm(at(mins[mins.length - 1]))}`;
    const moved = all.map(c => c.steered ? c.steered.sets : []).filter(s => s.length > 1);
    const up = moved.filter(s => s[s.length - 1][1] > s[0][1]).length;
    q('[data-stats]').innerHTML = `<div>Pulled between<b>${span}</b></div>` + (steered
      ? `<div>Oven changed in<b>${moved.length} of ${all.length}</b></div><div>Raised / lowered<b>${up} / ${moved.length - up}</b></div>`
      : `<div>Typical roast<b>${durHM(mins[mins.length >> 1])}</b></div>`);

    drawReady(all, din, steered);
    drawCurves(all, din);
    one(); table(steered);
  }

  const svg = (k, h, body, label) => { const s = q(`[data-svg=${k}]`); s.setAttribute('viewBox', `0 0 ${W} ${h}`); s.setAttribute('aria-label', label); s.innerHTML = body; };
  // hour (or half-hour) ticks between two times
  function ticks(a, b, x, y0, y1) {
    let s = '';
    const step = b - a > 3.5 * HOUR ? HOUR : HOUR / 2, d = new Date(a); d.setMinutes(0, 0, 0);
    for (let t = d.getTime(); t <= b; t += step) if (t >= a) s += `<line class="g" x1="${x(t)}" x2="${x(t)}" y1="${y0}" y2="${y1}"/><text class="t" x="${x(t)}" y="${y1 + 15}" text-anchor="middle">${ampm(t).replace(':00', '')}</text>`;
    return s;
  }

  // when dinner is ready: one dot a cook, stacked in 10 min columns, one row for each way to run the oven
  function drawReady(all, din, steered) {
    const rows = steered ? [['steered', 'Following the advice'], ['fixed', 'Oven left alone']] : [['fixed', 'Oven left alone']];
    const times = rows.flatMap(([k]) => all.filter(c => c[k].pull_min != null).map(c => ready(c[k])));
    const BIN = 10 * MIN, a = Math.min(...times, din ?? Infinity) - 2 * BIN, b = Math.max(...times, din ?? 0) + 3 * BIN;
    const x = t => L + (t - a) / (b - a) * (W - L - R);
    const cols = rows.map(([k]) => {
      const m = new Map();
      for (const c of all) if (c[k].pull_min != null) { const i = Math.floor((ready(c[k]) - (din ?? 0)) / BIN); m.set(i, [...(m.get(i) || []), c]); }
      return m;
    });
    const gap = Math.min(12, (W - L - R) * BIN / (b - a));
    let y = 14, s = '';
    rows.forEach(([k, name], i) => {
      const h = 24 + Math.max(...[...cols[i].values()].map(v => v.length)) * gap;
      s += `<text class="n" x="${L}" y="${y + 8}">${name}</text><line class="g" x1="${L}" x2="${W - R}" y1="${y + h}" y2="${y + h}"/>`;
      for (const [bin, cs] of cols[i]) cs.forEach((c, j) => {
        s += `<circle class="d ${k}${c[k].early_min < 0 ? ' late' : ''}" data-c="${c.seed}" cx="${x((bin + .5) * BIN + (din ?? 0)).toFixed(1)}" cy="${(y + h - gap * (j + .5)).toFixed(1)}" r="${(gap / 2 - 1).toFixed(1)}"><title>${esc(sentence(c))}</title></circle>`;
      });
      y += h + 12;
    });
    y -= 12;
    const mark = din != null ? `<line class="din" x1="${x(din)}" x2="${x(din)}" y1="4" y2="${y}"/>` : '';
    svg('ready', y + 22, ticks(a, b, x, 14, y) + mark + s, 'When dinner is ready in each practice cook');
    q('[data-cap=ready]').innerHTML = 'When it is ready to serve' + (din != null ? ` <span>· one dot a cook; right of the ${ampm(din)} line is late</span>` : ' <span>· one dot a cook</span>');
  }

  // center temperature and oven set point, on the same clock
  function drawCurves(all, din) {
    const rs = all.map(c => [c, run(c)]), last = Math.max(...rs.map(([, r]) => r.pull_min));
    const a = at(0), b = at(last + 10), x = t => L + (t - a) / (b - a) * (W - L - R), H = 190, top = 10;
    const lo = Math.floor(Math.min(...rs.map(([, r]) => r.curve[0][1])) / 10) * 10, hi = head.pull_temp_f + 4;
    const y = f => H - (f - lo) / (hi - lo) * (H - top);
    let s = ticks(a, b, x, top, H);
    for (let f = lo + 20; f < head.pull_temp_f - 6; f += 20) s += `<line class="g" x1="${L}" x2="${W - R}" y1="${y(f)}" y2="${y(f)}"/><text class="t" x="${L - 6}" y="${y(f) + 4}" text-anchor="end">${f}°</text>`;
    s += `<line class="pull" x1="${L}" x2="${W - R}" y1="${y(head.pull_temp_f)}" y2="${y(head.pull_temp_f)}"/><text class="t" x="${L - 6}" y="${y(head.pull_temp_f) + 4}" text-anchor="end">${head.pull_temp_f}°</text>`;
    for (const [c, r] of rs) s += `<polyline class="m" data-c="${c.seed}" points="${r.curve.map(([m, f]) => `${x(at(m)).toFixed(1)},${y(f).toFixed(1)}`).join(' ')}"/>`;
    svg('meat', H + 22, s, 'Center temperature in each practice cook');
    q('[data-cap=meat]').innerHTML = `Center temperature, up to the ${head.pull_temp_f}°F pull <span>· one line a cook</span>`;

    q('[data-ovenfig]').hidden = din == null;
    if (din == null) return;
    const sps = rs.flatMap(([, r]) => r.sets.map(p => p[1])), h = 110, min = Math.min(...sps), max = Math.max(...sps), pad = Math.max(10, (max - min) * .1);
    const yo = f => h - (f - min + pad) / (max - min + 2 * pad) * (h - 8);
    let o = ticks(a, b, x, 8, h), prev = Infinity;
    for (const f of [...new Set([min, rs[0][1].sets[0][1], max])].sort((p, r) => p - r)) {
      o += `<line class="g" x1="${L}" x2="${W - R}" y1="${yo(f)}" y2="${yo(f)}"/>`;
      if (prev - yo(f) > 13) { o += `<text class="t" x="${L - 6}" y="${yo(f) + 4}" text-anchor="end">${f}°</text>`; prev = yo(f); }
    }
    for (const [c, r] of rs) {
      const pts = r.sets.flatMap(([m, sp], i) => [[m, sp], [i + 1 < r.sets.length ? r.sets[i + 1][0] : r.pull_min, sp]]);
      o += `<polyline class="o" data-c="${c.seed}" points="${pts.map(([m, f]) => `${x(at(m)).toFixed(1)},${yo(f).toFixed(1)}`).join(' ')}"/>`;
    }
    svg('oven', h + 22, o, 'Oven set point in each practice cook');
  }

  // ---------------------------------------------------------------- one cook
  const mins = m => (m < 60 ? `${Math.round(m)} min` : durHM(m));
  const how = e => e < 0 ? `${mins(-e)} late` : `${mins(e)} before dinner`;
  function sentence(c) {
    const r = run(c), off = Math.round(c.oven_off_f), bits = [`Cook ${c.seed + 1}:`];
    bits.push(Math.abs(off) < 3 ? 'the oven is true to its dial.' : `the oven runs ${Math.abs(off)}°F ${off > 0 ? 'hot' : 'cool'}.`);
    if (c.door_min && c.door_min < r.pull_min) bits.push(`Someone opens the door at ${ampm(at(c.door_min))}.`);
    r.sets.slice(1).forEach(([m, sp], i) => bits.push(`At ${ampm(at(m))} the app says ${sp > r.sets[i][1] ? 'raise' : 'lower'} the oven to ${sp}°F.`));
    if (c.steered && r.sets.length === 1) bits.push('No oven change needed.');
    bits.push(`Pulled at ${ampm(at(r.pull_min))}` + (r.early_min != null ? `, ready ${how(r.early_min)}.` : '.'));
    if (c.steered && r.sets.length > 1 && c.fixed.early_min != null) bits.push(`With the oven left alone: ready ${how(c.fixed.early_min)}.`);
    return bits.join(' ');
  }
  function one() {
    const c = cooks.find(x => x.seed === sel);
    q('[data-one]').textContent = c ? sentence(c) : 'Select a dot or a line to follow one cook.';
    el.querySelectorAll('svg [data-c]').forEach(m => m.classList.toggle('on', Number(m.dataset.c) === sel));
    // the selected line on top of the others
    el.querySelectorAll('svg polyline.on').forEach(m => m.parentNode.append(m));
  }
  function table(steered) {
    q('[data-head]').innerHTML = `<tr><th>Cook</th>${steered ? '<th>Oven changes</th>' : ''}<th>Pull</th>${steered ? '<th>Ready</th><th>Left alone</th>' : ''}</tr>`;
    q('[data-rows]').innerHTML = cooks.map(c => {
      const r = run(c), t = v => v.pull_min == null ? 'never' : ampm(ready(v));
      return `<tr data-c="${c.seed}"><td>${c.seed + 1}</td>${steered ? `<td>${r.sets.slice(1).map(([m, sp]) => `${sp}°F at ${ampm(at(m))}`).join(', ') || 'none'}</td>` : ''}<td>${r.pull_min == null ? 'never' : ampm(at(r.pull_min))}</td>${steered ? `<td>${t(r)}</td><td>${t(c.fixed)}</td>` : ''}</tr>`;
    }).join('');
  }
  const pick = seed => { sel = seed; one(); };

  el.addEventListener('click', e => {
    const step = e.target.closest('[data-step]'), m = e.target.closest('[data-c]');
    if (e.target.closest('[data-run]')) start();
    else if (m) pick(Number(m.dataset.c));
    else if (step) {
      const ok = cooks.filter(c => run(c).pull_min != null).map(c => c.seed), d = Number(step.dataset.step), i = ok.indexOf(sel);
      if (ok.length) pick(ok[i < 0 ? (d > 0 ? 0 : ok.length - 1) : (i + d + ok.length) % ok.length]);
    }
  });
  new ResizeObserver(() => { if (head && q('[data-out]').clientWidth !== W) draw(); }).observe(el);
  idle();
  return { reset };
}
