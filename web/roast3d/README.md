# roast3d: retro 3D roast viewer

This is an ES module with no build step. It uses three.js r187, vendored in `../vendor/three/` (see `../vendor/README.md`).
It needs no import map, because every import is relative.

```js
import { createRoastViewer } from '/roast3d/roast3d.js';
const v = await createRoastViewer(containerEl, {
  glbUrl: '/assets/roast_retro.glb',
  crossSectionUrl: '/assets/roast_retro_cross_section.json',
  twine: 'none',        // 'none' (default) | 'line' | 'tube'
  autoRotate: true,
  quality: 'auto',      // 'auto' (steps down when fps < 40) | 'high' (always bloom + MSAA) | 'low' (no bloom)
  autoScan: true,       // play the scan sweep on the first profile and on phase changes
  autoInspect: 0,       // minutes between automatic inspect moves (0 = off); also once per phase change
  stops: undefined,     // false-color scale [{ f, color }], coolest first (default: the beef scale below)
  transitions: true,    // play a six-second clip when the cook moves on to the next phase (see Phase changes)
  onTransition: null,   // called with true when a clip starts and false when it ends
  padding: null,        // {top,right,bottom,left} px the fit keeps clear for page overlays
});
v.update({ roast: { length_in, girth_in }, profile: [[depthFrac, tempF], ...], pullTempF, phase,
           cookId, ovenCook, phaseNames: { low_roast: 'Roast' },
           probes: [{ probe_id, role, label, temp_f, stale, color? }] });  // any field optional; cheap, call often
v.scan(); v.setTwine('tube'); v.setAutoRotate(false); v.resize(); v.dispose();
await v.inspect();     // orbit + dolly to the cut face, hold ~5 s, return (~13 s); resolves false under reduced motion
v.playTransition('pull'); v.skipTransition(); v.transition   // a clip by name; end it; the one playing, or null
v.setAutoInspect(3); v.setPadding({ top: 40 });
v.colorScale   // { minF: 35, maxF: 160, bandF: 10, stops: [{ f, color: '#rrggbb' }], colorAt(f) -> '#rrggbb' }
v.twineColor   // '#ff3cf0'
v.stats        // { fps, tier, bloom }
```

`dispose()` stops the animation loop, removes the observers, listeners and canvas, and frees the WebGL
context. The viewer can't be used afterwards; create a new one. To show another model, dispose and recreate.
The dashboard does this when a new cook has a different look: `../js/looks.js` maps a profile's `visual`
name to its `glbUrl` and `crossSectionUrl`, and unknown names get `rib_roast`.

The container must have a size, because the canvas fills it at 100% x 100%. A ResizeObserver tracks
the container, so `resize()` is only needed in unusual cases. The viewer renders a black background.

## Data mapping

* `profile` uses the `prediction.profile` convention (0 = surface, 1 = thermal center). It is resampled to 64
  points and tweened over about 0.5 s. The cut face colors each fragment from its depth below the
  outer polygon at x = 0, using a 160x104 signed-distance texture built from the cross-section JSON
  at load. Bands are 10 °F wide and have contour lines. The pull temperature is drawn as a white
  isotherm. Fat, which lies outside the `meat` polygon, is shown desaturated. The exterior is tinted by
  the surface temperature, at depth 0.
* `probes`: the first two entries with `role: 'meat'` (or no role) get needles. Probe 1 goes to the
  thermal center, probe 2 to an off-center spot. Labels show only the temperature (`95°F`); the swatch
  is `color` when given (the dashboard passes its chart colors), else the temperature on the color
  scale. A stale probe is dimmed and marked `STALE`; one with no temperature shows `--°F`.
* `roast`: the root node is scaled by the measured length and girth over the model's `reference` size in the
  cross-section JSON, clamped to 0.5-2.5 and 0.7-1.4. The camera refits to the new size. The JSON's optional
  `view` sets the probe positions. Format and limits: "What the viewer needs" in `assets/ROAST_MODEL.md`.
* `phase`: `sear` and `sear_preheat` heat the exterior and the wireframe, `rest` slows the turntable,
  `done` stops the turntable and turns the wire green, and `setup` dims the cut face. Each phase
  change replays the scan, after its clip if it has one.
* `cookId`, `ovenCook`, `phaseNames`: used by the clips only. A new `cookId` means the phase is another cook's, so
  nothing plays. `ovenCook: false` turns the clips off for a cook on a smoker or grill, because they show an oven.
  `phaseNames` sets the words on the oven's display.

## Look and motion

The look follows `assets/preview_retro.png`. The meat is faceted Lambert with a cyan edge overlay. The
stencil-capped cut face shows the false-color thermal ramp. The removed half is drawn as a wire-only
ghost, pulled back 0.13 m x the length scale. The scene also has a green grid with fog, white corner
brackets and UnrealBloom.

**Twine** is off by default (the loops read as stripes at a distance; the meat keeps its pinch). With `line` it is drawn as magenta (`#ff3cf0`) line-art loops. The loop centerlines are extracted from
`Roast_Twine`, and the meat's own pinch is kept. Magenta was chosen because it is not on the
blue-to-red thermal ramp, it doesn't read as "hottest" the way warm white would, and it stands apart
from the cyan wire, green grid and white needle and brackets.

**Framing**: the camera zooms to fit the solid half and the probe labels to the container at every
turntable angle (refit on resize, roast size and padding changes); the ghost and brackets may crop.
Probe labels keep a fixed on-screen size (8.5% of the view height, 32-54 px) and slide sideways to
stay on screen. The wire overlays clip a hair past the cut so the mesh's own x = 0 edge ring draws
as a clean section line (exact clipping left loose stubs at the ghost's cut end).

**Inspect** (`v.inspect()`, or `autoInspect`): an eased orbit and dolly from the normal framing to a
near face-on view of the cut (about 22° off its normal, from slightly above), a 5 s hold with a slow
drift, then back. The ghost and brackets fade out on the way in. A drag cancels it; a tap does not
count as interaction, so pages can bind click to `inspect()`. Skipped under reduced motion.

The **turntable** is a slow ±17° sway around a 3/4 view, so the cut face never turns edge-on. Dragging
pauses it, and it resumes 8 s after the drag ends. The **scan** sweep moves a glowing plane from the
far end to the cut, and the ghost then slides back. The idle effects are a grid shimmer and a rare
label flicker. Under `prefers-reduced-motion` there is no turntable, sweep, shimmer, flicker or
tweening.

## Phase changes

`transitions.js` draws a six-second clip for each step of the cook, live in the same canvas, then returns to the cutaway
with the usual scan sweep. It is built the first time one plays. The geometry, key frames, colors and camera moves are ported
from Blender clips (`assets/poc` on the branch `worktree-oven-entry-visual`).

| Clip | Step |
|---|---|
| `oven_entry` | `setup` to `low_roast` |
| `pull` | `low_roast` to `rest` |
| `preheat` | `rest` to `sear_preheat` |
| `sear` | `sear_preheat` to `sear` |
| `served` | `sear` to `done` |
| `served_no_sear` | `rest` to `done` |

Rules for the look: no probes, foil, slicing or temperatures, since those differ per cook and could be read as advice.
Embers mean the meat is hot. Coils pulse about once a second at searing heat and are steady at roasting heat. The surface
colors are not a forecast; every cut gets the same colors on its own scale. A roast too big for the pan is drawn smaller.

A tap (`inspect()`) skips the clip, and on the dashboard so does Escape (`skipTransition()`). Nothing plays on page load, on
a step back (undo) or a skipped phase, under reduced motion (the device's or the Reduce motion setting), or while the tab is
hidden or the view is off screen. A clip that is playing when one of those starts ends at once.

## Performance

The largest model, the rib roast, has about 10k triangles. Tier 0 uses bloom, a HalfFloat target with 4x MSAA and a
stencil buffer, and a device pixel ratio of up to 2. With `quality: 'auto'`, the viewer measures fps
every 2 s. Below 40 fps it drops one tier: tier 1 turns off MSAA and lowers the pixel ratio to about
1.25, tier 2 turns off bloom, and tier 3 renders at 0.75x resolution. Rendering pauses while the
container is off-screen or the tab is hidden. The demo ran at 60 fps on the dev machine at tier 0.

## Local testing (without the Python server)

Serve the **repo root**, so that `../../assets/` resolves:

```sh
cd roast-command && python -m http.server 8765
# open http://127.0.0.1:8765/web/roast3d/demo.html
```

The demo URLs (`../../assets/...`) also work when the real server serves the page at `/roast3d/demo.html`.
The demo accepts these query parameters: `look=` (a name in `../js/looks.js`), `t=0..1` (cook time), `phase=`, `twine=`, `quality=`,
`still` (no turntable), `noscan`, `inspect[=delayMs]` (start an inspect move), `bare` (hides the panel),
`stale2`, `clip=<name>` (play a clip; with `frame=1..180` it stays on that frame) and `hide=cap,...` (debug).

Screenshots are produced by `node tools/shoot.mjs <demo-url> <outDir> name=query ...`. The script drives
headless Edge or Chrome over CDP and needs Node 22+ for the built-in WebSocket. Env options: `SHOOT_BROWSER`
(path of the browser to use), `W`/`H`
(viewport), `WAIT` (ms), `CLIP=x,y,w,h` + `SCALE`, `JPEG=quality`, `EVAL=<js to print>`. It also works
for the dashboard (`node tools/shoot.mjs http://127.0.0.1:8433/ out index=v=1` with `W=1920 H=1080`). Example:

```sh
node tools/shoot.mjs http://127.0.0.1:8765/web/roast3d/demo.html screens "mid=still=1&noscan=1&t=0.4&quality=high"
```

Don't use `msedge --screenshot --virtual-time-budget`: with bloom, its frames often come out blank.
`screens/` holds early cook (t=0.08), mid cook (0.4), at pull (0.718) and sear (0.9), plus an inspect
move mid-zoom (`inspect-zoom`) and its hold frame (`inspect-hold`), all at 1600x900 and of the rib roast. The
pork loin and pork rack have a mid cook and an inspect shot each, at 960x540.
