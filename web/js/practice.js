// Practice cooks on the setup page (proof of concept): the planned roast simulated many times, once following the app and
// once with the oven left alone. Each cook can borrow the trouble of one of the cooking stories (scenarios/stories/),
// which can be read here. The cooks come from GET /api/practice_cooks and are drawn as they arrive.
import { practiceCooks, getStories } from './commands.js';
import { MIN, T, ampm, durHM, esc } from './util.js';

const EVERYDAY = 30, EACH = 3;           // cooks in an everyday run; cooks for each story
const L = 46, R = 14, HOUR = 60 * MIN;   // side margins of the charts (px)
const LATE = 10;                         // ready up to this many minutes after dinner still counts as on time, as in planner.status_tolerance_min
const TEMP_OFF = 5;                      // out this far from the pull temperature = not what was planned

export function mountPractice(el, { params, off }) {
  if (off) return { reset() {} };
  el.hidden = false;
  el.innerHTML = `<h2>Practice cooks</h2>
    <div class="seg" data-mode role="group" aria-label="Kind of practice cooks"><button type="button" data-v="stories">With a story</button><button type="button" data-v="everyday">Everyday</button></div>
    <p class="sub" data-lead></p>
    <div class="go"><button type="button" class="s" data-run></button><small data-msg role="status"></small></div>
    <div data-out hidden>
      <div class="stats" data-stats></div>
      <figure><figcaption data-cap="ready"></figcaption><svg data-svg="ready" role="img"></svg></figure>
      <figure><figcaption data-cap="meat"></figcaption><svg data-svg="meat" role="img"></svg></figure>
      <figure data-ovenfig><figcaption>Oven set point</figcaption><svg data-svg="oven" role="img"></svg></figure>
      <div class="pcpick"><button type="button" data-step="-1" aria-label="Previous practice cook">‹</button>
        <div data-one aria-live="polite"></div><button type="button" data-step="1" aria-label="Next practice cook">›</button></div>
    </div>
    <div data-stories hidden></div>
    <details data-all hidden><summary>All practice cooks</summary><div class="pcscroll"><table class="tbl"><thead data-head></thead><tbody data-rows></tbody></table></div></details>
    <p class="hint" data-foot hidden></p>
    <dialog class="story" aria-labelledby="storyTitle"></dialog>`;
  const q = s => el.querySelector(s), dlg = q('dialog');
  let mode = 'stories', stories = [], head = null, cooks = [], sel = null, abort = null, W = 640;
  let place = null;   // center temperature chart: (cook minute, temp) -> [x, y]

  const run = c => c.steered || c.fixed;
  const at = (c, min) => T(head.t_in) + (c.start_min + min) * MIN;
  const ready = (c, r) => at(c, r.pull_min + head.post_pull_min);
  const out = r => r.pull_min != null;
  const tempOff = r => (r.pull_f < head.pull_temp_f - TEMP_OFF ? 'under' : r.pull_f > head.pull_temp_f + TEMP_OFF ? 'over' : '');
  const good = r => out(r) && !tempOff(r) && !(r.early_min < -LATE);
  const story = id => stories.find(s => s.id === id);
  const cooked = () => stories.filter(s => !s.not_cooked);
  const count = () => (mode === 'stories' ? cooked().length * EACH : EVERYDAY);

  function idle() {
    q('[data-mode]').querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', b.dataset.v === mode));
    q('[data-lead]').textContent = mode === 'stories'
      ? 'Put your roast through other people\'s bad days. Each practice cook borrows what goes wrong in one of the stories below, and runs with and without the app.'
      : 'Cook this roast many times before you cook it once. Nothing special happens: each time it only behaves a little differently.';
    q('[data-run]').textContent = `Run ${count()} practice cooks`;
    list();
  }
  function reset() {   // the plan changed: these cooks were for another one
    if (abort) abort.abort();
    abort = null; head = null; cooks = []; sel = null;
    for (const k of ['out', 'all', 'foot']) q(`[data-${k}]`).hidden = true;
    q('[data-msg]').textContent = ''; q('[data-run]').disabled = q('[data-run]').hidden = false;
    idle();
  }

  async function start() {
    const p = params(), say = t => { q('[data-msg]').textContent = t; };
    if (!p) { say('Finish the form first.'); return; }
    if (mode === 'stories' && !p.dinner_time) { say('Set a dinner time first: the stories are about getting to it.'); return; }
    reset();
    const mine = abort = new AbortController();
    q('[data-run]').disabled = true; say('Starting…');
    try {
      await practiceCooks({ ...p, n: count(), stories: mode === 'stories' ? 1 : 0 }, x => {
        if (mine !== abort) return;
        if (!head) { head = x; return; }
        cooks.push(x);
        cooks.sort((a, b) => a.seed - b.seed);
        say(`${cooks.length} of ${head.n} done`);
        draw();
      }, mine.signal);
      if (mine !== abort) return;
      // the same plan gives the same cooks, so there is nothing to run again until it changes
      say('Change the plan to run them again.'); q('[data-run]').hidden = true;
    } catch (e) {
      if (mine !== abort) return;   // replaced by a newer run, or the plan changed
      console.error(e); say(`The practice cooks stopped: ${e.message}`);
    }
    q('[data-run]').disabled = false;
  }

  // ---------------------------------------------------------------- drawing
  function draw() {
    const all = cooks.filter(c => out(run(c))), steered = head.dinner != null, n = cooks.length;
    for (const k of ['out', 'all', 'foot']) q(`[data-${k}]`).hidden = !all.length;
    if (!all.length) return;
    W = q('[data-out]').clientWidth || W;
    const wins = k => cooks.filter(c => good(c[k])).length;
    q('[data-lead]').textContent = !steered ? 'Set a dinner time to see the oven advice at work. These cooks leave the oven alone.'
      : `Dinner planned for ${ampm(T(head.dinner))}, roast in at ${ampm(T(head.t_in))}${head.starts_now ? ' (now: the planned time has passed)' : ''}. On time and at the right temperature: ${wins('steered')} of ${n} following the app, ${wins('fixed')} of ${n} without it.`;
    q('[data-foot]').textContent = (mode === 'stories' ? 'The stories are picked for trouble, so these are not your odds of a good dinner. ' : '')
      + 'Simulated, and simpler than a real roast: the app reads these more easily than it will yours. Not a promise or a food-safety check.';

    const mins = all.map(c => run(c).pull_min).sort((a, b) => a - b);
    const bad = (k, f) => cooks.filter(c => out(c[k]) && f(c[k])).length;
    q('[data-stats]').innerHTML = steered
      ? [['Late', r => r.early_min < -LATE], ['Undercooked', r => tempOff(r) === 'under'], ['Overcooked', r => tempOff(r) === 'over']]
        .map(([name, f]) => `<div>${name}<b>${bad('steered', f)}</b>${bad('fixed', f)} without the app</div>`).join('')
      : `<div>Typical roast<b>${durHM(mins[mins.length >> 1])}</b></div><div>Shortest<b>${durHM(mins[0])}</b></div><div>Longest<b>${durHM(mins[mins.length - 1])}</b></div>`;
    q('[data-svg=ready]').closest('figure').hidden = !steered;
    if (steered) drawReady(all);
    drawCurves(all, steered);
    list(); one(); table(steered);
  }

  const svg = (k, h, body, label) => { const s = q(`[data-svg=${k}]`); s.setAttribute('viewBox', `0 0 ${W} ${h}`); s.setAttribute('aria-label', label); s.innerHTML = body; };
  function ticks(a, b, x, y0, y1) {   // hour (or half-hour) ticks between two times
    let s = '';
    const step = (b - a > 3.5 * HOUR ? (b - a > 7 * HOUR || W < 420 ? 2 : 1) * HOUR : HOUR / 2), d = new Date(a); d.setMinutes(0, 0, 0);
    for (let t = d.getTime(); t <= b; t += step) if (t >= a) s += `<line class="g" x1="${x(t)}" x2="${x(t)}" y1="${y0}" y2="${y1}"/><text class="t" x="${x(t)}" y="${y1 + 15}" text-anchor="middle">${ampm(t).replace(':00', '')}</text>`;
    return s;
  }

  // when each cook is ready, against its own dinner time (stories move it): one mark a cook, in 10 min columns
  function drawReady(all) {
    const rows = [['steered', 'Following the app'], ['fixed', 'Without the app']], BIN = 10;
    const v = rows.flatMap(([k]) => all.filter(c => out(c[k])).map(c => -c[k].early_min));
    const a = Math.min(...v, 0) - 2 * BIN, b = Math.max(...v, 0) + 3 * BIN, x = m => L + (m - a) / (b - a) * (W - L - R);
    const cols = rows.map(([k]) => {
      const m = new Map();
      for (const c of all) if (out(c[k])) { const i = Math.ceil(-c[k].early_min / BIN) - 1; m.set(i, [...(m.get(i) || []), c]); }
      return m;
    });
    const gap = Math.min(12, (W - L - R) * BIN / (b - a));
    let y = 14, s = '';
    rows.forEach(([k, name], i) => {
      const h = 24 + Math.max(...[...cols[i].values()].map(m => m.length)) * gap, d = gap - 2;
      s += `<text class="n" x="${L}" y="${y + 8}">${name}</text><line class="g" x1="${L}" x2="${W - R}" y1="${y + h}" y2="${y + h}"/>`;
      for (const [bin, cs] of cols[i]) cs.forEach((c, j) => {
        const cx = x((bin + .5) * BIN), cy = y + h - gap * (j + .5), t = `<title>${esc(summary(c, c[k]))}</title>`;
        s += tempOff(c[k]) ? `<rect class="d temp" data-c="${c.seed}" x="${cx - d / 2}" y="${cy - d / 2}" width="${d}" height="${d}">${t}</rect>`
          : `<circle class="d ${k}${c[k].early_min < -LATE ? ' late' : ''}" data-c="${c.seed}" cx="${cx}" cy="${cy}" r="${d / 2}">${t}</circle>`;
      });
      y += h + 12;
    });
    y -= 12;
    let g = '';
    const step = b - a > 200 || W < 420 ? 60 : 30;
    for (let m = Math.ceil(a / step) * step; m <= b; m += step) g += `<line class="${m ? 'g' : 'din'}" x1="${x(m)}" x2="${x(m)}" y1="${m ? 14 : 4}" y2="${y}"/><text class="t" x="${x(m)}" y="${y + 15}" text-anchor="middle">${m ? (m > 0 ? '+' : '−') + (Math.abs(m) % 60 ? Math.abs(m) + 'm' : Math.abs(m) / 60 + 'h') : 'dinner'}</text>`;
    svg('ready', y + 22, g + s, 'When each practice cook is ready, compared with its dinner time');
    q('[data-cap=ready]').innerHTML = `Ready to serve, against dinner <span>· one mark a cook; <i class="k late"></i> over ${LATE} min late, <i class="k temp"></i> taken out ${TEMP_OFF}°F or more from the plan</span>`;
  }

  // center temperature and oven set point, on the same clock
  function drawCurves(all, steered) {
    const rs = all.map(c => [c, run(c)]), a = T(head.t_in), b = Math.max(...rs.map(([c, r]) => at(c, r.pull_min))) + 10 * MIN;
    const x = t => L + (t - a) / (b - a) * (W - L - R), H = 190, top = 10, pull = head.pull_temp_f;
    const lo = Math.floor(Math.min(...rs.map(([, r]) => r.curve[0][1])) / 10) * 10, hi = Math.max(pull, ...rs.map(([, r]) => r.pull_f)) + 4;
    const y = f => H - (f - lo) / (hi - lo) * (H - top), pt = p => p.map(v => v.toFixed(1)).join(',');
    place = (c, m, f) => [x(at(c, m)), y(f)];
    let s = ticks(a, b, x, top, H);
    for (let f = lo + 20; f < pull - 9; f += 20) s += `<line class="g" x1="${L}" x2="${W - R}" y1="${y(f)}" y2="${y(f)}"/><text class="t" x="${L - 6}" y="${y(f) + 4}" text-anchor="end">${f}°</text>`;
    s += `<line class="pull" x1="${L}" x2="${W - R}" y1="${y(pull)}" y2="${y(pull)}"/><text class="t" x="${L - 6}" y="${y(pull) + 4}" text-anchor="end">${pull}°</text>`;
    for (const [c, r] of rs) s += `<polyline class="m" data-c="${c.seed}" points="${r.curve.map(([m, f]) => pt(place(c, m, f))).join(' ')}"/>`;
    svg('meat', H + 22, s, 'Center temperature in each practice cook');
    q('[data-cap=meat]').innerHTML = `Real center temperature, until it comes out <span>· one line a cook${steered ? ', following the app' : ''}</span>`;

    q('[data-ovenfig]').hidden = !steered;
    if (!steered) return;
    const sps = rs.flatMap(([, r]) => r.sets.map(p => p[1])), h = 120, min = Math.min(...sps), max = Math.max(...sps), pad = Math.max(10, (max - min) * .1);
    const anyOff = rs.some(([, r]) => r.out), floor = anyOff ? h - 24 : h, yo = f => (f == null ? h - 6 : floor - (f - min + pad) / (max - min + 2 * pad) * (floor - 8));
    let o = ticks(a, b, x, 8, h), prev = Infinity;
    for (const f of [...new Set([min, rs[0][1].sets[0][1], max])].sort((p, r) => p - r)) {
      o += `<line class="g" x1="${L}" x2="${W - R}" y1="${yo(f)}" y2="${yo(f)}"/>`;
      if (prev - yo(f) > 13) { o += `<text class="t" x="${L - 6}" y="${yo(f) + 4}" text-anchor="end">${f}°</text>`; prev = yo(f); }
    }
    if (anyOff) o += `<text class="t" x="${L - 6}" y="${h - 2}" text-anchor="end">off</text>`;
    for (const [c, r] of rs) {
      const dial = m => r.sets.filter(p => p[0] <= m).pop()[1];
      let st = r.sets.filter(([m]) => m < r.pull_min);
      if (r.out && r.out[0] < r.pull_min) st = [...st.filter(([m]) => m < r.out[0] || m > r.out[2]), [r.out[0], null], ...(r.out[2] < r.pull_min ? [[r.out[2], dial(r.out[2])]] : [])].sort((p, v) => p[0] - v[0]);
      const pts = st.flatMap(([m, sp], i) => [[m, sp], [i + 1 < st.length ? st[i + 1][0] : r.pull_min, sp]]);
      o += `<polyline class="o" data-c="${c.seed}" points="${pts.map(([m, f]) => pt([x(at(c, m)), yo(f)])).join(' ')}"/>`;
    }
    svg('oven', h + 22, o, 'Oven set point in each practice cook');
  }

  // ---------------------------------------------------------------- one cook, in words
  const mins = m => (m < 59.5 ? `${Math.round(m)} min` : durHM(m));
  const moved = by => (by ? `${mins(Math.abs(by))} ${by > 0 ? 'later' : 'earlier'} than first planned` : 'back to the first plan');
  function ending(r) {
    if (!out(r)) return `never reaches ${head.pull_temp_f}°F`;
    const o = tempOff(r), when = r.early_min == null ? '' : r.early_min < 0 ? `, ready ${mins(-r.early_min)} late` : `, ready ${mins(r.early_min)} before dinner`;
    return `out at ${Math.round(r.pull_f)}°F${o ? ` (${o}cooked)` : ''}${when}`;
  }
  const summary = (c, r) => `Cook ${c.seed + 1}${c.story ? ` · ${story(c.story)?.title}` : ''}: ${ending(r)}`;
  function events(c) {
    const r = run(c), e = [[0, `Roast goes in${c.start_min ? `, ${c.start_min} min late` : ''}`]];
    let sp = r.sets[0][1];
    if (c.door_min) e.push([c.door_min, 'Somebody opens the oven door']);
    if (r.out) {
      e.push([r.out[0], 'The oven loses its heat']);
      if (!r.did.some(d => d[1] === 'oven_found_off')) e.push([r.out[2], 'Somebody notices, and the oven is back on']);
    }
    for (const [m, kind, v] of r.did) {
      if (kind === 'dinner') e.push([m, `Dinner moves: ${moved(v)}`]);
      if (kind === 'slip') e.push([m, `The probe slips and reads ${v}°F too high`]);
      if (kind === 'check') e.push([m, `The app says to check with another thermometer: ${v}°F`]);
      if (kind === 'oven') e.push([m, `The app says to ${v > sp ? 'raise' : 'lower'} the oven to ${v}°F`]);
      if (kind === 'oven_found_off') e.push([m, `The app says to set the oven to ${v}°F, so the cook finds it off and turns it on`]);
      if (kind.startsWith('oven')) sp = v;
    }
    e.sort((p, v) => p[0] - v[0]);
    const seen = e.filter(([m]) => !out(r) || m <= r.pull_min);
    seen.push([r.pull_min, ending(r).replace(/^./, s => s.toUpperCase())]);
    return seen;
  }
  const timeline = c => `<ol class="tl">${events(c).map(([m, t]) => `<li><time>${m == null ? '--' : ampm(at(c, m))}</time><span>${esc(t)}</span></li>`).join('')}</ol>`
    + (c.steered ? `<p class="alt"><b>Without the app:</b> ${esc(ending(c.fixed))}.</p>` : '');
  function one() {
    const c = cooks.find(x => x.seed === sel), s = c && story(c.story), off = c ? Math.round(c.oven_off_f) : 0;
    q('[data-one]').innerHTML = !c ? '<p>Select a mark or a line to follow one cook.</p>'
      : `<p><b>Cook ${c.seed + 1}</b>${s ? ` · <button type="button" class="lnk" data-story="${esc(s.id)}">${esc(s.title)}</button>` : ''} · ${Math.abs(off) < 3 ? 'oven true to its dial' : `oven runs ${Math.abs(off)}°F ${off > 0 ? 'hot' : 'cool'}`}</p>${timeline(c)}`;
    el.querySelectorAll('svg .ev').forEach(m => m.remove());
    el.querySelectorAll('svg [data-c]').forEach(m => m.classList.toggle('on', Number(m.dataset.c) === sel));
    el.querySelectorAll('svg polyline.on').forEach(m => m.parentNode.append(m));   // on top of the others
    if (!c) return;
    const r = run(c), temp = m => { const i = r.curve.findIndex(p => p[0] >= m), [p, v] = [r.curve[Math.max(0, i - 1)], r.curve[i]]; return i < 1 ? r.curve[0][1] : p[1] + (v[1] - p[1]) * (m - p[0]) / (v[0] - p[0] || 1); };
    q('[data-svg=meat]').insertAdjacentHTML('beforeend', events(c).slice(1).filter(([m]) => m != null).map(([m, t]) => { const [cx, cy] = place(c, m, temp(m)); return `<circle class="ev" cx="${cx}" cy="${cy}" r="5"><title>${esc(t)}</title></circle>`; }).join(''));
  }
  function table(steered) {
    q('[data-head]').innerHTML = `<tr><th>Cook</th>${steered ? '<th>Following the app</th><th>Without it</th>' : '<th>Result</th>'}</tr>`;
    q('[data-rows]').innerHTML = cooks.map(c => `<tr data-c="${c.seed}"><td>${c.seed + 1}${c.story ? ` ${esc(story(c.story)?.title)}` : ''}</td><td>${ending(run(c))}</td>${steered ? `<td>${ending(c.fixed)}</td>` : ''}</tr>`).join('');
  }

  // ---------------------------------------------------------------- the stories
  const score = (id, k) => { const cs = cooks.filter(c => c.story === id); return cs.length ? `${cs.filter(c => good(c[k])).length} of ${cs.length}` : '–'; };
  function list() {
    const box = q('[data-stories]'), has = head && cooks.length;
    box.hidden = mode !== 'stories' || !stories.length;
    if (box.hidden) return;
    const focus = document.activeElement?.closest?.('[data-stories]') ? document.activeElement.dataset.story : null;
    const row = s => `<button type="button" class="st" data-story="${esc(s.id)}"><b>${esc(s.title)}</b><span>${esc(s.yours || s.not_cooked)}</span>${has && !s.not_cooked ? `<small>Went well: app ${score(s.id, 'steered')} · without ${score(s.id, 'fixed')}</small>` : ''}</button>`;
    box.innerHTML = `<h3>The stories <span>· select one to read it</span></h3><div class="sts">${cooked().map(row).join('')}</div>
      <h3>To read only <span>· these can't be simulated yet</span></h3><div class="sts">${stories.filter(s => s.not_cooked).map(row).join('')}</div>`;
    if (focus) box.querySelector(`[data-story="${CSS.escape(focus)}"]`)?.focus();
  }
  function open(id) {
    const s = story(id), ps = a => a.map(p => `<p>${esc(p)}</p>`).join(''), mine = cooks.filter(c => c.story === id && out(run(c)));
    dlg.innerHTML = `<header><h2 id="storyTitle">${esc(s.title)}</h2><button type="button" data-close aria-label="Close">×</button></header>
      <p class="meta">${esc([s.fields.Food, s.fields.Cooker, `${s.fields.Skill} cook`].join(' · '))}</p>
      <div class="txt">${ps(s.story)}</div>
      <h3>A good outcome</h3>${ps(s.good_outcome)}
      ${s.behind.length ? `<details><summary>Behind the scenes</summary>${ps(s.behind)}</details>` : ''}
      <h3>On your roast</h3><p>${esc(s.yours || `Not simulated yet. ${s.not_cooked}`)}</p>
      ${mine.map(c => `<section><h4>Cook ${c.seed + 1} <button type="button" class="lnk" data-show="${c.seed}">Show in the charts</button></h4>${timeline(c)}</section>`).join('')}
      ${s.yours && !mine.length ? '<p class="meta">Run the practice cooks to see how yours turns out.</p>' : ''}`;
    if (!dlg.open) dlg.showModal();
    dlg.scrollTop = 0;
  }

  const pick = seed => { sel = seed; one(); };
  el.addEventListener('click', e => {
    const on = a => e.target.closest(`[data-${a}]`), step = on('step'), m = on('c'), v = e.target.closest('[data-mode] button');
    if (e.target === dlg || on('close')) dlg.close();
    else if (on('show')) { dlg.close(); pick(Number(on('show').dataset.show)); q('[data-svg=meat]').scrollIntoView({ block: 'center' }); }
    else if (on('story')) open(on('story').dataset.story);
    else if (v) { mode = v.dataset.v; reset(); }
    else if (on('run')) start();
    else if (m) pick(Number(m.dataset.c));
    else if (step) {
      const ok = cooks.filter(c => out(run(c))).map(c => c.seed), d = Number(step.dataset.step), i = ok.indexOf(sel);
      if (ok.length) pick(ok[i < 0 ? (d > 0 ? 0 : ok.length - 1) : (i + d + ok.length) % ok.length]);
    }
  });
  new ResizeObserver(() => { if (head && cooks.length && q('[data-out]').clientWidth !== W) draw(); }).observe(el);
  idle();
  getStories().then(s => { stories = s; }).catch(e => console.error(e)).then(() => {
    if (!cooked().length) { mode = 'everyday'; q('[data-mode]').hidden = true; }   // no scenarios folder
    if (!head) idle();
  });
  return { reset };
}
