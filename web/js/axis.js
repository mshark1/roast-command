// The meat axis of the dashboard's temperature chart (#127): fitted to the readings, in rounded steps, and slow to move.
const MIN = 60000;

// The readings that count for the axis, from one probe's [[ms, temp_f], ...] at or after `from`. A single radio
// reading far from both of its neighbors is left out, so that one bad packet does not squash the chart. It is still drawn.
export function steady(series, from = -Infinity) {
  const s = series.filter(p => p[0] >= from);
  const far = (a, b) => Math.abs(a[1] - b[1]) > 15 && Math.abs(a[0] - b[0]) < 3 * MIN;
  const kept = s.filter((p, i) => !((!i || far(p, s[i - 1])) && (i + 1 === s.length || far(p, s[i + 1]))));
  return s.length > 2 && kept.length ? kept : s;
}
export const axisTemps = (series, from) => steady(series, from).map(p => p[1]);

// [lowest, highest] °F. The pull temperature (may be null) is always inside. `prev` is the axis shown now: an end moves
// out when a reading comes near it, and back in only when there is room for a whole step and a few degrees more.
export function meatAxis(temps, pull, prev = null, minSpan = 30) {
  const all = pull == null ? temps : temps.concat(pull);
  if (!temps.length) return [30, Math.ceil(((pull ?? 130) + 2) / 10) * 10];   // nothing read yet: room for a cold start
  const a = Math.min(...all), b = Math.max(...all);
  let lo = Math.floor((a - 4) / 10) * 10, hi = Math.ceil((b + 2) / 5) * 5;
  if (prev) {
    if (a >= prev[0] + 2) lo = Math.max(prev[0], Math.floor((a - 7) / 10) * 10);
    if (b <= prev[1] - 1) hi = Math.min(prev[1], Math.ceil((b + 4) / 5) * 5);
  }
  return [Math.min(lo, Math.floor((hi - minSpan) / 10) * 10), hi];
}

// Grid step in °F: the smallest that leaves `room` px between labels
export const gridStep = (pxPerDeg, room) => [1, 2, 5, 10, 20, 50].find(s => s * pxPerDeg >= room) || 100;
