// Style guide (styleguide.html): reads the tokens the page was given and measures contrast in the browser.
import { ICONS, CUTS, icon, cut } from './icons.js';

const root = document.documentElement;
const cs = getComputedStyle(root);
const get = n => cs.getPropertyValue(n).trim();
const el = (t, a, ...k) => { const e = document.createElement(t); Object.assign(e, a || {}); e.append(...k); return e; };
const lum = hex => { const c = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255).map(x => x <= .03928 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4); return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]; };
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + .05) / (y + .05); };
const names = [...document.styleSheets].flatMap(s => { try { return [...s.cssRules]; } catch { return []; } }).flatMap(r => r.style ? [...r.style].filter(n => n.startsWith('--rc-')) : []);
const swatch = n => el('div', {}, el('i', { style: `background:var(${n})` }), el('b', {}, n.replace('--rc-', '')), el('span', {}, get(n)));
const isColor = v => /^#[0-9a-f]{6}$/i.test(v);
const semantic = names.filter(n => /^--rc-(bg|line|grid|text|accent|status|series)/.test(n) && isColor(get(n)));
const prims = names.filter(n => n.startsWith('--rc-color-') && isColor(get(n)));
document.getElementById('semantic').append(...semantic.map(swatch));
document.getElementById('prims').append(...prims.map(swatch));

// text pairs the app uses: measured live for the theme on screen (the same pairs tests/test_tokens.py checks for both themes)
const PAIRS = [
  ['Body text on a card', '--rc-text-primary', '--rc-bg-card'], ['Headline and big numerals', '--rc-text-hi', '--rc-bg-card'],
  ['Secondary text', '--rc-text-secondary', '--rc-bg-card'], ['Muted text on a raised card', '--rc-text-muted', '--rc-bg-raised'],
  ['Good', '--rc-status-good', '--rc-bg-card'], ['Warning', '--rc-status-warn', '--rc-bg-card'], ['Alarm text', '--rc-status-crit', '--rc-bg-card'], ['Info', '--rc-status-info', '--rc-bg-card'],
  ['Text on the accent fill (buttons)', '--rc-text-on-accent', '--rc-accent-solid'], ['White on the alarm fill', '--rc-text-on-crit', '--rc-status-crit-solid'], ['Text on a warning fill', '--rc-text-on-warn', '--rc-status-warn'],
  ['Warning note', '--rc-status-warn', '--rc-tint-warn'], ['Alarm note', '--rc-status-crit', '--rc-tint-crit'],
];
const cell = (fg, bg) => { const r = ratio(get(fg), get(bg)); return el('td', {}, el('span', { className: 'demo', style: `color:${get(fg)};background:${get(bg)}` }, 'Aa 129 °F'), ' ', el('b', { className: r >= 4.5 ? 'pass' : 'fail' }, r.toFixed(2) + ' ' + (r >= 4.5 ? 'passes' : 'fails'))); };
const t = document.getElementById('pairs');
const drawPairs = () => { t.replaceChildren(el('thead', {}, el('tr', {}, ...['Pair', 'Measured now (4.5 needed)'].map(h => el('th', { scope: 'col' }, h)))), el('tbody', {}, ...PAIRS.map(([name, fg, bg]) => el('tr', {}, el('th', { scope: 'row' }, name), cell(fg, bg))))); };
drawPairs();
// the theme switch on this page (the app's own switch is in Settings)
const theme = document.getElementById('theme');
theme.onchange = () => { if (theme.value === 'night') root.removeAttribute('data-theme'); else root.setAttribute('data-theme', theme.value); setTimeout(() => { document.getElementById('semantic').replaceChildren(...semantic.map(swatch)); drawPairs(); }, 0); };

document.getElementById('fs').textContent = get('--rc-font-sans');
const SAMPLES = { '2xs': 'MONO TAG · NAV GROUP', xs: 'Legend, tooltip, small label', sm: 'Notes and section headings', base: 'Body text for every page', md: 'Recommendation title, pull-at line', lg: 'Card title, status word', xl: 'Page heading', display: '128.6°' };
document.getElementById('scale').append(...Object.entries(SAMPLES).map(([k, s]) => el('div', { className: 'scalerow' }, el('span', {}, `type-${k} ${get('--rc-type-' + k)}`), el('div', { style: `font-size:var(--rc-type-${k});${k === 'display' ? 'font-weight:700;line-height:.95' : ''}` }, s))));
document.getElementById('spaces').append(...[1, 2, 3, 4, 5, 6, 7].map(n => el('div', {}, el('i', { style: `width:var(--rc-space-${n});height:var(--rc-space-${n})` }), `space-${n} ${get('--rc-space-' + n)}`)));
document.getElementById('radii').append(...['sm', 'md', 'lg', 'pill'].map(n => el('div', {}, el('i', { style: `width:64px;height:40px;border-radius:var(--rc-radius-${n})` }), `radius-${n} ${get('--rc-radius-' + n)}`)));
document.getElementById('shadows').append(...['overlay', 'sheet', 'ring'].map(n => el('div', {}, el('i', { style: `width:96px;height:56px;border-radius:var(--rc-radius-md);box-shadow:var(--rc-shadow-${n})` }), `shadow-${n}`)));
document.getElementById('layers').textContent = ['base', 'raised', 'rail', 'sheet', 'overlay', 'banner', 'modal', 'toast'].map(n => `${n} ${get('--rc-z-' + n)}`).join(', ');
document.getElementById('bps').textContent = ['phone', 'tablet', 'desktop'].map(n => `${n} ${get('--rc-breakpoint-' + n)}`).join(', ');

const tile = (svg, name) => { const li = el('li', { innerHTML: svg }); li.append(el('span', {}, name)); return li; };
document.getElementById('iconList').append(...Object.keys(ICONS).map(n => tile(icon(n), n)));
document.getElementById('cutList').append(...Object.keys(CUTS).map(n => tile(cut(n), n)));
