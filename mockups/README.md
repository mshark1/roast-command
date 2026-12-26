# Roast Command UI mock-ups

**Historical.** These are design studies from before the app was built, kept for reference. The real pages are in
`web/`; direction A became the command center. Their data format is in `docs/VIEW_STATE.md`, and the notes and
proposals below may since have been built, changed or dropped.

Static, self-contained HTML mock-ups (inline CSS/JS/SVG, no network) for the live prime-rib
dashboard. Open `index.html` in a browser for a gallery. Every mock-up except `nav-rail.html`
reads the same sample cook from an embedded `<script id="mock-data" type="application/json">` block, and the
countdowns tick in real time from the sample "now".

Sample scenario: Christmas 2026, 4-bone 9.6 lb roast, 14 in long, 23 in girth, 38 °F start.
Put in at 1:40 PM at 200 °F, pull at 118 °F, dinner target 7:00 PM. The screens show 4:12 PM:
core 92.7 °F, pull predicted 6:19 PM (6:07-6:33 at 80%), dinner ready 7:12 PM, so **12 min behind**.
The planner recommends raising the oven to 225 °F, and meat probe 2 reads 6 °F hot (off-center).

## Files

| File | What it is |
|---|---|
| `index.html` | Gallery linking every mock-up except `nav-rail.html` |
| `command-center.html` | **Main live screen, direction A: Mission control.** Modern flight-director console for a TV or laptop at 16:9 |
| `command-center-crt.html` | Main screen, direction B: **Phosphor console.** Cold War green-CRT war room |
| `command-center-reactor.html` | Main screen, direction C: **Reactor panel.** 1970s plant control board, light painted-steel panel |
| `setup.html` | Pre-cook planner: measurements (with a string-girth diagram), pull temp, dinner time, and the answer "put it in at 1:40 PM at 200 °F", plus the back-planned schedule. Inputs are live, using a stand-in formula |
| `mobile.html` | Phone status view for checking from the couch |
| `nav-rail.html` | Side menu (#56), added later. The menu as built is in `docs/NAVIGATION.md` |
| `tools/make_mock_data.py` | Builds the mock bundle from real `roastcmd.models` objects (so `prediction` is exactly `Prediction.to_dict()`) and writes it into every page that has a mock-data block. Run `python mockups/tools/make_mock_data.py` from the project root |

All three main-screen directions show the same things: a giant pull countdown, the pull ETA
with its 80% window and the "latest pull for an on-time dinner" marker, ahead/behind status,
the core temperature, a temperature chart (actual meat probes, a forecast line with a cone,
the pull line, an oven trace, now/dinner markers), the roast cutaway colored by
`Prediction.profile`, probe status and notes, the recommendation with an acknowledge
button, the phase timeline (setup, low roast, rest, sear preheat, sear, served), how the
pull-ETA window has narrowed over time, and a system log.

## Visual directions

**A. Mission control (`command-center.html`).** Graphite panels, one condensed sans
(Bahnschrift/DIN), color only where it means something: blue/teal/orange for the three
probes, amber for "behind" and for the recommendation, green for on-track. It is the
calmest and most legible of the three, and the base style for `setup.html` and `mobile.html`.

**B. Phosphor console (`command-center-crt.html`).** Monochrome green on black, monospace, slight
glow, panel titles in `[ brackets ]`. Amber is kept as the one alert color (inverse-video
blocks). The roast becomes a vector wireframe with labeled isotherm contours, phases become a
"THERMCON 5 → 1 → STAND DOWN" ladder, and the log is a teletype. Scanlines appear only on the
graphics panels, never over the countdown or temperatures.

**C. Reactor panel (`command-center-reactor.html`).** A light board: painted steel-gray panel with
black engraved nameplates, a red seven-segment countdown, analog dial gauges with pull and
set-point marks, a lit annunciator grid, a paper strip-chart recorder, a P&ID-style mimic of the
oven with the cutaway inside, illuminated mode lamps and an alarm-typer tape. It is the most
"wow" for guests. Because it is light, it's best in a bright kitchen.

## Design system

### Readability rules (all directions)
- Sizes scale with `--u: min(1vw, 1.78vh)`, so the layout fills any 16:9 screen. On a 1080p TV
  the countdown is about 180 px tall, the core temperature about 100 px, and the status line
  and recommendation about 40 px. All are readable from 10+ ft.
- Nothing decorative sits on top of the numbers: no scanlines, no low-contrast text. Body text is
  13 px or larger. Main chart labels are 13-14 px or larger. Only small captions (probe IDs, axis
  notes, the 3D placeholder tag) go down to 11-12 px.
- Live-ticking numbers (countdown, clocks) use `tabular-nums` so they don't jitter.
- Status is never shown by color alone: there's always an icon plus a word ("Behind 12 min").
- Below 900 px wide the grid collapses to one scrolling column, ordered by priority:
  countdown → status → recommendation → roast → charts → timeline.
- Motion: only the ticker/cursor animates, and it stops under `prefers-reduced-motion`.

### Palette

| Role | A: Mission control | B: Phosphor | C: Reactor |
|---|---|---|---|
| Background / panel | `#0b0e12` / `#12161b` | `#020a04` / `#03120a` | panel `#c9cfc6`, bezel `#262a27`, paper `#f6f3e6` |
| Text | `#eef2f6`, `#a3afbd`, `#6f7c8b` | `#46ff86`, `#2bc463`, `#17703a` | `#151816`, `#3c423d`; plates `#f2f2ea` on `#1d201e` |
| Meat 1 (core) | `#338ced` | bright green, 3 px, glow | `#2266cc` |
| Meat 2 | `#00a888` | dim green, 1.5 px, amber ◆ markers | `#008f7a` |
| Oven air | `#e76624` | dim green, long dash | `#c9521a` |
| Forecast | text color, dashed, 14% cone | dotted green, hatched cone | `#444` dashed, gray cone |
| Pull line | `#c42a3a` | amber | alarm red `#e8251a` |
| Warning / behind | `#ffb020` | `#ffb000` (inverse video) | `#ffb000` lit windows |
| Good / on track | `#35d07f` | green | `#58d26a` lit windows |

The probe palettes for A and C were checked with the dataviz palette validator against their
chart surfaces: lightness band, chroma, CVD separation and contrast all pass. B is monochrome on
purpose, so each series also differs by line weight, dash and markers, and every line is labeled
directly.

**Doneness ramp** (shared, for the cutaway and the 3D shader; °F → color):
85 `#5c1428` · 100 `#8c1c30` · 115 `#bf2637` · 125 `#d6505a` · 133 `#e3807f` ·
141 `#c9a198` · 150 `#a99189` · 160 `#937e74` · 175 `#7d6255`. Crust stroke `#5a2f17`.
The gray band is "≥ 140 °F". It's a semantic heat scale: raw → rare → pink → gray → browned.

### Type
- A and C: `Bahnschrift` (ships with Windows) → `DIN Alternate` → `Barlow` → `Segoe UI` → system sans.
- B: `Cascadia Mono` → `Consolas` → `Lucida Console` → system monospace.
- Hero figures are set in the same family, bold. No webfonts are loaded, to stay offline.
  If the real app can bundle a font, self-host Barlow / Barlow Condensed and JetBrains Mono.

### Components
- **Countdown hero**: label, H:MM:SS, then "Pull at 6:19 PM at 118 °F".
- **Pull-window bar**: the 10th-90th percentile band, a median tick, and an amber
  "latest pull" marker (dinner minus rest, sear preheat and sear).
- **Status block**: icon, then "Behind/On track/Ahead N min", then "Dinner ready X · target Y".
- **Recommendation card**: `action` as the headline, then `reason`, the `gray_band_note` trade-off,
  and an acknowledge button. Acknowledging should post a `PhaseEvent` with the new
  `oven_setpoint_f`. A dismiss/silence button is optional.
- **Probe row**: color swatch, label, `probe_id` and placement, temperature, seconds since the
  last reading, RSSI, and offset vs. Meat 1.
- **Notes**: `Prediction.notes`. The first note is styled as a warning.
- **Temperature chart**: meat panel (30-130 °F) plus a separate oven strip (150-250 °F) on the
  same time axis. They are two scales, so they get two panels, never a dual axis. Direct labels at
  the line ends, a legend, and a crosshair tooltip.
- **Forecast cone**: `core_forecast` is median-only, so the mock derives the cone by stretching
  the median curve in time so it reaches the pull temp at `pull_time_lo` and `pull_time_hi`.
- **Roast cutaway**: nested scaled copies of the cross-section outline, colored by
  `Prediction.profile` (depth fraction → temp). The strip under it reads out surface temp,
  gray-band depth (fraction × girth/2π), the temp 1 in deep, and the center temp.
- **ETA convergence**: past predictions' lo/median/hi against `computed_at`, so guests can see the
  window narrowing.
- **Phase timeline**: segments sized by time (actual and predicted), with now and dinner-target markers.

## Notes for the engineer building the real thing

**Suggested stack.** A local Python server (e.g. FastAPI or `aiohttp`) wraps `CookEngine`, accepts
`Reading`s from `rtl_433` or manual entry, calls `.predict(now)` every 10-30 s and on each new
reading, and pushes JSON over a WebSocket. The page is one static HTML/JS bundle (no framework
needed: the mocks are plain DOM + SVG), with three.js for the roast. Serve it on the LAN so the TV,
laptop and phones all connect, and show the URL/QR code on the setup screen.

**Message shape.** `Prediction.to_dict()` alone is not enough to draw these screens. The mocks use
this envelope (see `tools/make_mock_data.py`), which I suggest the server pushes:

```jsonc
{
  "now": "...",                        // server clock, so countdowns don't drift
  "prediction": { /* Prediction.to_dict() */ },
  "roast": { /* Roast */ }, "plan": { /* CookPlan */ },
  "events": [ /* PhaseEvent */ ],
  "readings": [ /* Reading, full history on connect, then deltas */ ],
  "prediction_history": [ { "computed_at", "pull_time", "pull_time_lo", "pull_time_hi" } ],
  "probes": [ { "probe_id", "role", "label", "where", "last_seen", "rssi_db", "battery_ok" } ],
  "planner": { /* setup screen; see below */ }
}
```

Send the full snapshot on connect, then small `{"type": "reading", ...}` and
`{"type": "prediction", ...}` deltas. Clients should tick the countdown locally between pushes.

**Fields the UI wanted that the contract lacks** (proposals, not changes. `models.py` is the lead's):
1. **Current phase and set point.** `Prediction` has no `phase` or `oven_setpoint_f`. They can be
   derived from the latest `PhaseEvent`, but an explicit `phase` on the push avoids every client
   re-deriving it. This includes set-point changes made by acknowledging a recommendation.
2. **Planned phase times.** Rest start, sear-preheat start, sear start and served are computed in the
   UI as `pull_time + plan durations`. A `schedule: list[(Phase, datetime)]` from the engine
   would keep the UI consistent if the engine ever overlaps the preheat with the rest (in real
   kitchens the oven usually heats for the sear *during* the rest).
3. **Forecast uncertainty per point.** `core_forecast` has no lo/hi. The cone is faked by time-scaling.
   `core_forecast_lo` / `core_forecast_hi` (or `(t, p10, p50, p90)` tuples) would make it honest.
4. **Planner output for setup.** There's no type for "put it in at 1:40 PM at 200 °F". Proposed
   `PlanResult`: `put_in_time`, `low_oven_f`, `low_roast_min_p10/p50/p90`, `planned_pull_time`
   (with buffer), `latest_pull_time`, `schedule`.
5. **Prediction history.** It's in `predictions.jsonl` but not pushed. It's needed for the "window
   narrowing" chart.
6. **Probe health.** `last_seen`, `rssi_db`, `battery_ok` and a human label/placement per probe
   (rtl_433 provides RSSI/battery for many sensors). A stale or lost probe should light an alarm.
7. **Which probe the engine trusts as core.** Notes say "using probe 1 as the core" as free text.
   A `core_probe_id` field (and per-probe offset) would let the UI mark it.
8. **Structured notes and recommendations.** `notes` are plain strings. Severity
   (`info|warn|alarm`), an optional `probe_id`, and a stable `id` would allow colored annunciators
   and acknowledge/dismiss that survive reconnects. The same goes for `Recommendation`: an `id`, an
   `urgency`, and maybe the predicted new pull time ("at 225 °F pull moves to 6:05") as data, not
   just text.
9. **Gray band as a number.** `gray_band_note` is text. A `gray_band_delta_in` (and a current
   predicted final gray-band depth) would feed the cutaway legend and the setup screen.
10. **Carryover / final temp.** A predicted peak temperature after the rest (e.g. "rests up to ~126 °F")
    is what guests ask about. It's optional.

**3D roast (three.js).** Load `assets/roast.glb`. For the cutaway, use a clipping plane
(`material.clippingPlanes`) through the middle plus a cap mesh on the cut face. Color the cap with a
small shader: compute each fragment's normalized depth (distance to the outer surface ÷ distance from
the surface to the thermal center), look up `Prediction.profile` packed into a 1×N `DataTexture`, then
map temperature through the doneness ramp above (a second 1×N texture). Update the texture on each
push, without rebuilding geometry. A precomputed distance field is easiest: bake "depth fraction" into
a vertex attribute or 3D texture in Blender. Put probe markers at the tip positions on the cut face,
and auto-rotate slowly. The CRT direction can reuse the same mesh with `EdgesGeometry` and contour
lines in the fragment shader (`fract(temp/10)`).

**Kiosk details.** Request a Screen Wake Lock on the TV page. Show "data stale" (last reading > 60 s)
prominently, because a frozen countdown is worse than none. Keep the page usable at 1366×768 laptops.
Add a full-screen toggle. Times display in the browser's local zone, and the server should send
timezone-aware ISO strings (the contract already requires aware datetimes).

**Charts.** No charting library is needed. The mocks draw SVG at the element's `clientWidth` on a
`ResizeObserver`. Keep the oven trace in its own strip (different scale). Keep labels in text
colors, not series colors. Every chart has a hover crosshair. For a "data table" accessibility
view, the readings list is already in the push.
