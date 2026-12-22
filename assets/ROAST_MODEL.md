# 3D models

| Look (`visual`) | Model | Cross-section | Script |
|---|---|---|---|
| `rib_roast` (default) | `roast_retro.glb` | `roast_retro_cross_section.json` | `build_roast_retro.py` |
| `chicken` | `chicken.glb` | `chicken_cross_section.json` | `build_chicken.py` |
| `top_loin` | `top_loin.glb` | `top_loin_cross_section.json` | `build_top_loin.py` |
| `tri_tip` | `tri_tip.glb` | `tri_tip_cross_section.json` | `build_tri_tip.py` |
| `pork_rack` | `pork_rack.glb` | `pork_rack_cross_section.json` | `build_pork_rack.py` |
| `pork_loin` | `pork_loin.glb` | `pork_loin_cross_section.json` | `build_pork_loin.py` |

`web/js/looks.js` maps a look to its files. `roast.glb`, `roast_rib.glb` and `build_roast.py` are an
earlier realistic model that the app does not load.

To add a cut, start from [docs/NEW_PROFILE.md](../docs/NEW_PROFILE.md). The next two sections are the
spec for every look; the sections after them describe each model.

## What the viewer needs

The viewer is `web/roast3d/roast3d.js`. `python assets/check_model.py <name>` tests everything marked
**(checked)** on `assets/<name>.glb` and `assets/<name>_cross_section.json`.

### The glb

- **Nodes (checked):** a root empty `Roast` with the mesh `Roast_Meat` as its child. `Roast_FatCap` and
  `Roast_Twine` are optional, and twine is hidden by default. The viewer ignores any other mesh, and
  keeps only one mesh of each kind, so join the parts of the meat into one.
- **Axes and units:** meters, real size. In Blender, X is the length, Y is across and Z is up; the export
  makes that x, -z and y in three.js. Apply all transforms **(checked)**.
- **Origin:** the cut is the plane x = 0, so put x = 0 through the section you want to show. Center the
  `outer` outline on it in height. The -X half is drawn solid with its cut face toward the camera, so the
  more recognizable end goes at -X. The +X half is a wire ghost. Three.js +z is on the left of the screen.
- **Closed (checked):** each mesh is a closed 2-manifold with normals facing out. The cut face is filled by
  counting front and back faces, so a hole or a flipped face fills the wrong area. A cavity wall faces
  into the cavity.
- **An edge ring at x = 0**, so that the cut has a clean outline.
- **Triangles (checked):** 12,000 at most. The chicken has 3,058 and the roast 10,448. Every edge where the
  surface bends more than 1 degree is drawn as a glowing line, so use even faces with edges of about
  8-11 mm. Dense meshes turn into a solid glow.
- **Style:** low-poly, flat shaded, recognizable from its outline. The viewer makes its own materials and
  colors the surface by temperature, so vertex colors, UVs, textures and base color are not used. One
  plain material is enough. Put detail into the shape.

### The cross-section JSON

`<name>_cross_section.json` describes the outline at x = 0. Points are `[u, v]` with u = Blender +Y =
three.js -z and v = Blender +Z = three.js +y, in meters.

| Key | Needed | What |
|---|---|---|
| `reference.length_m`, `girth_m` | yes | The measured size this model stands for. The viewer scales the model by measured / reference. `girth_m` is the perimeter of `outer` **(checked)**. `length_m` may differ from the drawn length (see the chicken). |
| `reference.pan_level_v` | yes | The lowest point of the model, where the floor grid goes **(checked)** |
| `reference.twine_x` | yes | x of each twine loop, or `[]` |
| `thermal_center.u`, `v` | yes | Tip of probe 1, on the cut face: the center of the thickest part |
| `thermal_center.max_depth_m` | yes | Distance from that tip to the nearest point of `outer` **(checked)**. Deeper points get the core temperature. |
| `polygons.outer` | yes | The outline, counter-clockwise, last point not repeated. It must match the mesh at x = 0 **(checked)**. |
| `polygons.meat` | yes | The same, without fat or skin. The strip between the two is drawn duller. Use `outer` moved in by about 2 mm if there is no fat cap. |
| `view` | if the defaults don't fit | Camera and probe positions, below |
| `units`, `point_format`, `to_threejs`, `notes`, other polygons | no | For people. The viewer does not read them. |

`view` keys, with the rib roast defaults. Probe points are three.js `[y, z]` or `[y, z, x]` in
reference-size meters:

| Key | Default | What |
|---|---|---|
| `body_length_m` | 0.196 | Twice the length of the solid (-X) half, for framing **(checked)** |
| `probe1_entry` | `[0.098, -u + 0.035]` | Top of the needle of probe 1, 35-45 mm above the outline |
| `probe2_tip`, `probe2_entry` | `[0.016, -0.022]`, `[0.092, -0.05]` | Probe 2. The tip is in the meat at x <= 0 **(checked)**. |
| `probe1_anchor`, `probe2_anchor` | 1, 0 | Side the label goes on: 0 right, 1 left |

The viewer also has fixed sizes that no key changes:

- `outer` must stay inside |u| < 0.105 m and |v| < 0.068 m **(checked)**: about 8.2 x 5.3 in. A larger section
  needs a change in `roast3d.js` (`bounds`, `capGeo`, the brackets and the inspect framing).
- The scale is limited to 0.5-2.5x in length and 0.7-1.4x in girth, so choose a reference size in the
  middle of what people cook.

## Building a model

Run the script in Blender 4.x without a window. Do not run it in a Blender session that someone is
using. Both commands start at the repo root. Windows PowerShell:

```powershell
# the Microsoft Store version; a normal install is "C:\Program Files\Blender Foundation\Blender 4.5\blender.exe"
$blender = "$env:LOCALAPPDATA\Microsoft\WindowsApps\blender-launcher.exe"
$log = "import sys; sys.stdout = sys.stderr = open(r'$env:TEMP\blender.log', 'w', buffering=1)"
$p = Start-Process $blender -Wait -PassThru -ArgumentList '--background', '--factory-startup', '--python-exit-code', '1', '--python-expr', "`"$log`"", '--python', 'assets\build_chicken.py'
"exit code $($p.ExitCode)"; Get-Content "$env:TEMP\blender.log"
```

macOS:

```sh
/Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup \
  --python-exit-code 1 --python assets/build_chicken.py
```

- `--python-exit-code` must come before `--python`. Without it a failed script still returns 0.
- The Store version prints nothing to the terminal, and its `blender.exe` can't be run directly ("Access is
  denied"), so the command writes a log file and shows it.
- `--factory-startup` keeps add-ons and personal settings out. It also starts with a cube in the scene, so
  a script must export only its own scene, as `build_chicken.py` does.
- A rebuild of the rib roast is identical. The chicken's JSON is too, but its glb can differ in a few of its
  1,533 vertices, because of the booleans. Don't commit a rebuild without an intended change.

Tested on Windows 11 with Blender 4.5.18 from the Store. The macOS command and a
normal (non-Store) Windows install are untested.

## Realistic rib roast (first version, not loaded by the app)

Kept as a reference. Its axes, origin and scaling carried over to the current looks; its crust, bones,
triangle count and materials did not. Don't copy it for a new look.

Procedural, stylized bone-in standing rib roast (prime rib), 3 ribs, built in Blender 4.5 by
`build_roast.py`. Everything is in meters at real-world scale.

![preview](preview.png)

`preview.png` shows a mid-length cutaway. The temperature-style gradient on the cut face was
made with a material used only for the preview. It is **not** in the glb.

### Files

| File | What |
|---|---|
| `roast.glb` | glTF binary (Y-up, transforms applied). Root node `Roast` with 4 mesh children. About 0.7 MB, 38.4k triangles. |
| `roast_rib.glb` | One rib bone (`Roast_Rib`) centered at x = 0, for building 2-7 rib roasts. 1.3k triangles. |
| `roast_cross_section.json` | 2D outlines (meat, fat cap, outer, rib profile) at the mid-length slice. |
| `roast.blend` | Blender source. Scene `RoastCommand`, collection `RoastCommand`, plus a preview camera and light. |
| `build_roast.py` | Generator script. Run it inside Blender to rebuild. Parameters are at the top. |
| `preview.png` | Render with a cutaway. |

### Objects (glTF node and mesh names)

| Node | Material (`baseColorFactor`, linear) | Tris | Notes |
|---|---|---|---|
| `Roast` | - | - | Root node with identity transform at the origin. **Scale this node.** |
| `Roast_Meat` | `Roast_Meat_Raw` red (0.45, 0.022, 0.025), roughness 0.55 | 10,400 | Lean rib-eye block. A closed, watertight 2-manifold with outward normals and even quad density (about 5-6 mm edges). The ends are flat cut faces with a 10 mm rounded edge. |
| `Roast_FatCap` | `Roast_Fat` cream (0.89, 0.77, 0.51), roughness 0.45 | 8,424 | Closed crescent shell over the top and the +Y (outer) side. It is up to about 16 mm thick and tapers to about 1.5 mm at its edges. Its inner surface sits 0.8 mm inside the meat to avoid gaps. |
| `Roast_Crust` | `Roast_Crust_Browned` brown (0.15, 0.036, 0.010), roughness 0.7 | 15,680 | Thin closed tube (about 3.3 mm thick: 0.8 mm outside the meat/fat surface and 2.5 mm inside it) that wraps the outer surface. It is open at the flat ends, so the ends show meat and fat. Each end is closed by an annulus, so the mesh is still watertight. **Show it for the seared or browned look. Hide it, or fade it in, for the raw look.** |
| `Roast_Bones` | `Roast_Bone` (0.81, 0.71, 0.54), roughness 0.5 | 3,936 | 3 rib bones, each closed. They sit under the meat (the roast stands on them) and stick out about 35 mm past the fat cap on the +Y side (frenched tips). |

All materials are plain Principled BSDF values: base color and roughness, metallic 0, no textures.
They export as standard `MeshStandardMaterial`. No vertex colors or UVs are needed.

### Axes and dimensions

Origin: the geometric center of the meat + fat bounding box. Length runs along X, and the
roast is symmetric in X.

| | Blender (Z-up) | three.js after glTF import (Y-up) |
|---|---|---|
| Length (spine) axis | +X | +X |
| Up | +Z | +Y |
| Across. +side = fat-cap outer side and frenched rib tips | +Y | **-Z** |
| Mapping | (x, y, z) | (x, z, -y) |

The table below gives reference dimensions in three.js coordinates.

| | min | max | size |
|---|---|---|---|
| Meat + fat body x | -0.140 | 0.140 | 0.280 m (11.0 in) length |
| Meat + fat body y (up) | -0.0644 | 0.0645 | 0.129 m tall (meat alone 0.115) |
| Meat + fat body z | -0.1023 | 0.1023 | 0.205 m wide (meat alone 0.190) |
| Bones y (up) | -0.0831 | -0.0401 | the bottoms of the bones are the lowest point. Put the roast on a pan at y = -0.0831 |
| Bones z | -0.1446 | 0.0727 | tips protrude toward -z |
| Crust | | | adds 0.8 mm outside the body |

- Reference girth: **0.5588 m (22.0 in)**. This is the perimeter of the meat + fat outline at
  x = 0, like a tape around the body between bones. The tape does not go around the bones.
- Reference length: **0.28 m (11 in)**. Reference rib count: **3**.
- Volumes: meat 5.22 L, fat 1.10 L, bones 0.29 L. That is about 7 kg (15 lb). The brief's
  numbers do not agree with each other: an 11 in x 22 in roast weighs about 15 lb, while a
  7 lb 3-rib roast is about 7-8 in long. The model follows the length and girth, because
  those are what the front end scales by. Do not take weight from the model's volume.

### Scaling to a measured roast

Set the scale on the root `Roast` node, not on the children:

```js
const sx = measuredLength_m / 0.28;
const sg = measuredGirth_m / 0.5588;
roast.scale.set(sx, sg, sg);   // three.js: x = length; y,z = cross-section
```

The body is close to a prism along X. Its gentle wobble, rounded ends and fat taper still look
right under non-uniform scaling from about 0.5x to 2.5x in X and 0.7x to 1.4x in girth.
three.js corrects normals for non-uniform scale through `normalMatrix`.

#### Rib count (2-7)

`Roast_Bones` is the 3-rib set. For any other count N, hide `Roast_Bones` and place N copies
of the `Roast_Rib` mesh from `roast_rib.glb` as **children of `Roast`**. Use positions in the
unscaled reference frame:

```js
for (let i = 0; i < N; i++) {
  const rib = ribTemplate.clone();
  rib.position.x = -0.14 + (i + 0.5) * 0.28 / N;  // spans the whole length after the parent's scale
  rib.scale.x = sg / sx;   // keeps the bone width (28 mm at reference girth) from stretching with length
  roast.add(rib);
}
```

The 3-rib `Roast_Bones` uses the same formula. Its ribs are at x = -0.0933, 0, and +0.0933. If
you keep `Roast_Bones` for N = 3, you can also set `scale.x = sg/sx` on it, but only if you also
scale its rib positions. Using the template for every N is simpler.

### Cutaway / clipping notes

- Every mesh is closed and 2-manifold: 0 boundary edges and 0 non-manifold edges, as checked
  in Blender. So the three.js stencil-capping technique (`webgl_clipping_stencil`) works per
  mesh. Use a plane perpendicular to X, for example x = 0, to match the JSON.
- The cap color for the meat comes from your temperature shader. Cap the fat with the fat color
  and the crust with the crust color: it shows as a thin brown rim. If a bone lies in the cut
  plane, cap it with the bone color. For N = 3 the middle rib lies exactly on x = 0. To keep it
  out of the cut, offset the plane slightly or leave the bones unclipped.
- The fat's inner surface is 0.8 mm inside the meat, and the crust's inner surface is 2.5 mm
  inside the body, so there are thin overlaps in the cut. Draw caps in this order: meat, fat,
  crust. Alternatively, give the later ones a small `polygonOffset`.

### `roast_cross_section.json`

```jsonc
{
  "units": "meters",
  "point_format": "[u, v]: u = Blender +Y = three.js -Z; v = Blender +Z = three.js +Y",
  "to_threejs": "(0, v, -u)",
  "reference": { "length_m": 0.28, "girth_m": 0.5588, "girth_in": 22.0, "ribs": 3, ... },
  "polygons": {
    "meat":    { "points": [[u,v], ...80], "area_m2", "perimeter_m" },
    "fat_cap": { "points": [[u,v], ...86] },          // crescent: outer edge, then the meat surface reversed
    "outer":   { "points": [[u,v], ...80], "area_m2", "perimeter_m" },  // meat ∪ fat = heat boundary
    "rib_bone_side_profile": { "points": [[u,v], ...74] }  // only in a slice through a rib
  },
  "crust": { "outer_offset_m": 0.0008, "inner_offset_m": -0.0025 },
  "rib_x_positions": "x = -L/2 + (i + 0.5) * L / N"
}
```

- The polygons are closed (the last point is not repeated) and wound CCW in (u, v). The meat
  and outer polygons are the exact vertex ring of `Roast_Meat` at x = 0. Index k of `meat`
  and index k of `outer` are the same angular position. `outer[k]` = `meat[k]` + the fat
  thickness along the outward normal, and it equals `meat[k]` where there is no fat.
- **Depth field:** compute the depth below the surface as the distance to the `outer`
  polygon. Heat enters through the fat. Either treat fat as a separate layer, or show the
  temperature only inside `meat`. The deepest point (the thermal center) is about 0.06 m below
  the surface at reference girth.
- **Scaling the 2D data:** multiply u and v by `sg` (the girth ratio). The section is uniform
  along X, apart from the 10 mm rounded ends and a wobble of about ±1%.

### Rebuilding

Open `roast.blend`, or any Blender 4.x session. Then run:
`OUT = r".../assets/"; exec(open(OUT + "build_roast.py").read())`. It rebuilds the objects in the
`RoastCommand` collection of scene `RoastCommand`. It does not export anything; the export
settings were the defaults for GLB with selection only, `export_yup=True`, and
`export_apply=True`. The parameters at the top are length, profile semi-axes and exponents,
fat thickness and range, rib count, bone size, and target girth. The YZ scale is recalibrated
automatically so the outer perimeter equals `TARGET_GIRTH`.

## Retro variant ("90s CG" look)

![retro preview](preview_retro.png)

Generated by `build_roast_retro.py` (Blender 4.5). It is a separate, lower-poly model for a
Jurassic Park / Hackers style screen: flat-shaded facets, glowing wireframe, false-color
thermal fill. It is a **boneless, tied** roast (after the reference photo): teardrop end view,
fat cap over the top and the tapering side, 6 loops of butcher's twine. `roast.glb` and
`build_roast.py` are unchanged.

| File | What |
|---|---|
| `roast_retro.glb` | Root `Roast` + `Roast_Meat`, `Roast_FatCap`, `Roast_Twine`. **10,448 triangles**, flat normals, vertex colors (`COLOR_0`), one material `Retro_Thermal` (white base color x vertex color). |
| `roast_retro_cross_section.json` | `outer` (meat + fat) and `meat` polygons at x = 0 (48 points each, same `(u, v)` convention as `roast_cross_section.json`; they include the teardrop and the concave bottom), thermal center, max depth, pan level, twine x positions, and the color ramp. |
| `roast_retro.blend` | Copy of the Blender file. Scene `RoastCommand`: export objects in collection `RoastCommand` (hidden), style-test rig in `RoastCommand_Preview`. |
| `preview_retro.png` | 1600x900 EEVEE style test: half roast cut at x = 0, removed half pulled back as wire-only ghost, probe entering the kept half to the core crosshair. |
| `build_roast_retro.py` | Generator. In an open Blender, run it and then `render_preview()`, `export_all()`, `save_blend_copy()` (or set `RUN_OUTPUT = True` before `exec`). Without a window, see below. |

This script does not export by itself, and it exports whatever else is selected, including the startup
cube. To rebuild it without a window, replace the `--python-expr` and `--python` arguments under
"Building a model" with one `--python-expr`. The preview image can't be made this way (it renders the
startup scene instead); use an open Blender for that.

```powershell
$job = "import bpy; [bpy.data.objects.remove(o) for o in list(bpy.data.objects)]; OUT = 'assets/'; exec(open(OUT + 'build_roast_retro.py').read()); export_all()"
$p = Start-Process $blender -Wait -PassThru -ArgumentList '--background', '--factory-startup', '--python-exit-code', '1', '--python-expr', "`"$job`""
```

`roast_retro_rib.glb` was removed: the retro roast has no bones. For other rib counts, scale
the length only (about 2.5 in per rib).

| Node | Tris | Notes |
|---|---|---|
| `Roast_Meat` | 3,036 | 48-point teardrop profile (~11 mm edges) x 27 stations (7.9 mm). Ends are rounded (15.8 mm radius, 3 steps) with a few mm of irregularity; end faces are 15 x 9 Coons quad grids. |
| `Roast_FatCap` | 2,804 | Crescent shell over the top and +Y (tapering) side, up to ~13 mm thick. |
| `Roast_Twine` | 4,608 | 6 closed loops, 8-sided tubes of 2.8 mm radius, at x = +-0.0158, +-0.0475, +-0.0792. They stand proud of the surface, sunk in by only 25% of their radius. |

The meat and fat surface is pinched in 4 mm under each loop and bulges 1 mm between loops,
which gives the scalloping. All three meshes are closed, all-quad 2-manifolds (0 non-manifold
edges). There is no crust and no bone object.

Same conventions as the main model: origin at the meat + fat bbox center, X = length, glTF
Y-up mapping `(x, y, z)_blender -> (x, z, -y)_three`, **scale the `Roast` root node**.
Reference size: **length 0.19 m (7.5 in), girth 0.5334 m (21 in)** at the cut (x = 0, between
loops). In the scaling snippet above use `measuredLength_m / 0.19` and
`measuredGirth_m / 0.5334`.

| three.js | min | max |
|---|---|---|
| body x | -0.098 | 0.098 (the irregular ends stick out up to 3 mm past +-0.095) |
| body y (up) | -0.061 | 0.061. **Pan level y = -0.061** |
| body z (+Y blender = -z: the fat / tapering side) | -0.099 | 0.099 (twine adds up to ~1.5 mm) |
| thermal center (y, z) | 0.0030 | 0.0361 (on the fuller side); max depth 0.0578 m |

End view: the fuller side is Blender -Y (three.js +z). The section tapers toward Blender +Y
(three.js -z), where the fat cap wraps around. The bottom is slightly concave near the middle,
about 11 mm deep and spanning most of the bottom width, where the rib rack sat. The roast rests on the two edges of that hollow.

**Vertex colors** are one flat color per face (corner domain), for a fixed mid-cook state:
95 F core, 140 F surface, 8 bands. Meat and fat are colored by 3D depth below the surface,
`min(distance to the outer polygon, distance to the nearest end)`. Every exported face is on
the surface, so the outside is red/orange. The twine is orange-amber (1.0, 0.42, 0.03 sRGB).
For a live cook, ignore `COLOR_0` on meat and fat and color from your temperature model. The
cut face is where the bands show, and it comes from the stencil cap.

### three.js recipe for the look

- `renderer.setClearColor(0x000000)`, `renderer.localClippingEnabled = true`.
- Fill: `MeshLambertMaterial({ vertexColors: true, flatShading: true })` with one dim
  directional light plus `emissive` ~0.3-0.45 of the fill (or `MeshBasicMaterial` with
  `vertexColors` for no shading). For live temperatures, replace the color in
  `onBeforeCompile` with `ramp(T(depth))`. Ramp stops (in `roast_retro_cross_section.json`):
  0 deep blue (0.02, 0.02, 0.45), 0.18 blue, 0.38 cyan, 0.56 green, 0.76 yellow, 0.90 orange,
  1.0 red (1, 0.05, 0.05). Quantize to 8 bands with `floor(v * 8) / 7` for the 90s banding.
- Wireframe on meat and fat: `new LineSegments(new WireframeGeometry(mesh.geometry), new LineBasicMaterial({ color: 0x26ffe6, transparent: true, blending: AdditiveBlending, depthWrite: false }))`,
  added as a child of each mesh. Use `EdgesGeometry(geom, 1)` instead to drop quad diagonals.
  Add `polygonOffset` (factor 1, units 1) on the fill so the lines win the depth test.
- Twine: `MeshBasicMaterial({ color: 0xff6a08 })` (orange-amber, self-lit, no wireframe), pushed
  above the bloom threshold (e.g. `color.multiplyScalar(1.8)` with `toneMapped: false`) so it
  glows on both halves and reads as string, not as a thermal band. Do not clip it, or clip it with the same plane and no cap.
- Floor: `GridHelper(1.2, 48, 0x1aff59, 0x1aff59)` at three.js y = -0.061 (x roast scale),
  additive, opacity ~0.5. Fog (`scene.fog = new Fog(0x000000, 0.5, 1.6)`) fades its far edge.
- Cutaway: a `Plane(new Vector3(-1, 0, 0), 0)` in `clippingPlanes` on meat and fat, capped
  with the stencil technique (`webgl_clipping_stencil`). The cap is a quad on the plane whose
  fragment shader computes depth below the `outer` polygon and colors it with the same banded
  ramp. Easiest: rasterize the JSON polygon into a ~128x80 signed-distance `DataTexture` on
  load and sample it by the cap's (z, y). Draw a coarse grid of lines on the cap (about 12 mm)
  to match the wireframe density. x = 0 lies between twine loops (nearest at +-0.0158).
- Probe: a line from above the top of the kept half down to `thermal_center`, drawn in the
  cut plane (x slightly negative) so it shows over the cap, with a magenta crosshair at the tip.
- Extras used in the preview: the removed half drawn as wire only and pulled back 0.13 m
  along -x, white bounding-box corner brackets, and a cyan HUD label.
- Glow: `EffectComposer` + `RenderPass` + `UnrealBloomPass(res, 0.8, 0.4, 0.2)`. Keep the
  fill below the bloom threshold and the lines and twine above it, or use selective bloom.

## Chicken (look `chicken`)

A whole bird, breast up, for the roast chicken profile. Built by `build_chicken.py`, which works in a
temporary scene and writes both files. It is the script to copy for a new look. The same axes and scaling
as the retro roast apply.

| File | What |
|---|---|
| `chicken.glb` | Root `Roast` + one mesh, `Roast_Meat`: body, legs and wings joined, with the body cavity cut out. 3,058 triangles, closed and 2-manifold. No fat cap and no twine. |
| `chicken_cross_section.json` | `outer`, `meat` (2 mm inside, so the skin shows as a duller rim) and `cavity` polygons at x = 0. |

- Reference size: body length 0.2032 m (8 in, neck to tail, without the legs), girth 0.4318 m (17 in).
  The body is drawn 7 in long for that on purpose: at true length it looks like a tube.
- Tail and legs at -X (the solid half in the viewer), neck and wings at +X. The cut at x = 0 goes through
  the breast. Probe 1 is in a breast lobe on the cut face, probe 2 in the inner thigh behind it.
- The cavity wall must face into the cavity. If it is flipped (`recalc_face_normals` does that), the
  viewer's stencil cap fills the cavity in.
- `max_depth_m` is the depth of the breast probe's tip, not the deepest meat. Anything deeper is drawn at the core
  temperature, because the engine's heat model is a solid cylinder and knows nothing of the cavity.
- `view` in the JSON tells the viewer the size to frame and where the probes go. It is optional; the
  defaults fit the rib roast.
- The look has its own color scale in `web/js/looks.js`: the beef scale is solid red at 160 F.

## Top loin (look `top_loin`)

A boneless strip roast, flat and roughly square, fat cap up, for the top loin profile. Built by
`build_top_loin.py` (Blender 4.x), which works in a temporary scene and writes both files. The same axes and
scaling as the retro roast apply.

| File | What |
|---|---|
| `top_loin.glb` | Root `Roast` + `Roast_Meat` and `Roast_FatCap`. 5,076 triangles, both meshes closed and 2-manifold. No twine. |
| `top_loin_cross_section.json` | `outer` (meat + fat) and `meat` polygons at x = 0. |

- Reference size: length 0.1905 m (7.5 in), girth 0.4699 m (18.5 in): a 4.8 lb roast, 7.5 x 7.5 x 2.5 in. The
  drawn size is about 0.3 in more each way and 0.2 in in height, because of the soft lumps and the bulging ends.
- The top is lower toward Blender +Y, the thinner edge of the cut. The fat cap is up to about 9 mm thick.
- The probes go in from opposite sides at about half the height, as the profile's probe hint says. Both tips are on the
  cut face, 45 mm apart.
- The surface lumps are one wave along X plus one along Y. A wave that mixes the two twists the quads, and
  the viewer then draws their diagonals as a messy wire.

## Tri-tip (look `tri_tip`)

A beef tri-tip (bottom sirloin), untied and trimmed, for the tri-tip profile. Built by `build_tri_tip.py`
(Blender 4.x), which works in a temporary scene and writes both files. The same axes and scaling as the retro
roast apply.

| File | What |
|---|---|
| `tri_tip.glb` | Root `Roast` + one mesh, `Roast_Meat`. 2,040 triangles, closed and 2-manifold. No fat cap and no twine. |
| `tri_tip_cross_section.json` | `outer` and `meat` polygons at x = 0. `meat` is 2 mm inside `outer`. |

- Reference size: length 0.2794 m (11 in, tip to tip), girth 0.3429 m (13.5 in): a 2.5 lb tri-tip. The section at
  x = 0 is about 5.6 x 2 in, a flat slab with rounded edges and a flat bottom. The volume is 0.89 L, about 2.1 lb at
  1.05 kg/L: a little under the 2.5 lb reference, and well under a solid cylinder of that girth.
- Seen from above it is a curved triangle: a long, slightly hollow edge on Blender -Y and a blunt corner on +Y at
  x = 0, the thickest part, where the cut is. The -X arm (the solid half in the viewer) is 5.5 in long, thins to
  about 0.5 in and ends in a point that bends toward -Y. The +X arm is shorter and wider and ends in a rounded
  end about 1.1 in thick. Change the outline in `ARMS`.
- The rings have 40 points through the middle and 20 toward the ends, so that the edges stay 5-9 mm long. The
  surface lumps are one wave along X plus one along Y, as on the top loin.
- The probes go in from opposite sides at half the height, as the profile's probe hint says. Both tips are on the
  cut face, 40 mm apart.
- The look uses the beef color scale: the 110 F pull is below its yellow at 118 F.

## Pork rack (look `pork_rack`)

A frenched bone-in pork rib roast, crust up, for the pork rib roast profile. Built by `build_pork_rack.py`
(Blender 4.x), which works in a temporary scene and writes both files. The same axes and scaling as the retro
roast apply.

| File | What |
|---|---|
| `pork_rack.glb` | Root `Roast` + one mesh, `Roast_Meat`: the loin with eight rib bones joined on. 4,536 triangles, closed and 2-manifold. No fat cap mesh and no twine. |
| `pork_rack_cross_section.json` | `outer` and `meat` polygons at x = 0. `meat` is 6 mm inside the top, so the crust shows as a duller rim. |

- Reference size: length 0.2032 m (8 in), girth 0.3937 m (15.5 in): a 5 lb center-cut roast. The girth is around the
  meat at the cut, without the bare bone tips.
- The section is that of a rib chop: the round eye of the loin, a square corner at the backbone, and a tail that runs
  up the bone. Change the outline in `CHOP`.
- The ribs are on the Blender +Y side, on the right in the viewer. They run up the side of the meat and curve out
  past the tail. There is one per inch. The cut at x = 0 lies just in front of one, so the face looks like a chop with
  its bone, but no bone crosses it. The number of ribs does not follow the cook's roast: a longer one is stretched.
- The ribs are outside `outer`, so the viewer colors them as surface. `outer` is also what it frames: the bones fit
  because the tops of the probes reach about as high.
- Both probes go in from the top and the loin side, away from the ribs.
- The look has its own color scale in `web/js/looks.js`, with yellow at the 140 F pull.

## Pork loin (look `pork_loin`)

A boneless center-cut pork loin roast, tied, fat cap up, for the pork loin profile. Built by `build_pork_loin.py`
(Blender 4.x), which works in a temporary scene and writes both files. The same axes and scaling as the retro
roast apply.

| File | What |
|---|---|
| `pork_loin.glb` | Root `Roast` + `Roast_Meat`, `Roast_FatCap` and `Roast_Twine`. 5,608 triangles (meat 2,032, fat 1,272, twine 2,304), all three closed and 2-manifold. |
| `pork_loin_cross_section.json` | `outer` (meat + fat) and `meat` polygons at x = 0, and the six twine positions. |

- Reference size: length 0.254 m (10 in), girth 0.3175 m (12.5 in): a 4.2 lb roast. The drawn section is about
  4.3 x 3.4 in.
- The section is a slightly oval superellipse, flatter on the bottom where it sits on the pan and a little fuller on
  the Blender -Y side. Change it with `HALF_W`, `HALF_H`, `SQ_TOP` and `SQ_BOT`.
- The fat cap covers the top and is thin, up to about 4.5 mm: loins are sold trimmed.
- Six loops of twine, evenly spaced, 1.67 in apart. The surface is pinched in 3 mm under each loop and swells about
  1 mm between them, so the tied shape shows even with the twine hidden (the viewer's default). The cut at x = 0 is
  halfway between two loops. The number of loops does not follow the cook's roast: a longer one is stretched.
- Probe 1 goes in from the top at a slant to the center, probe 2 from the side at about half the height. Both tips
  are on the cut face, 30 mm apart.
- The look shares the pork color scale in `web/js/looks.js`, with yellow at the 140 F pull.
