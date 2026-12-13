# Roast 3D model (reference standing rib roast)

Procedural, stylized bone-in standing rib roast (prime rib), 3 ribs, built in Blender 4.5 by
`build_roast.py`. Everything is in meters at real-world scale.

![preview](preview.png)

`preview.png` shows a mid-length cutaway. The temperature-style gradient on the cut face was
made with a material used only for the preview. It is **not** in the glb.

## Files

| File | What |
|---|---|
| `roast.glb` | glTF binary (Y-up, transforms applied). Root node `Roast` with 4 mesh children. About 0.7 MB, 38.4k triangles. |
| `roast_rib.glb` | One rib bone (`Roast_Rib`) centered at x = 0, for building 2-7 rib roasts. 1.3k triangles. |
| `roast_cross_section.json` | 2D outlines (meat, fat cap, outer, rib profile) at the mid-length slice. |
| `roast.blend` | Blender source. Scene `RoastCommand`, collection `RoastCommand`, plus a preview camera and light. |
| `build_roast.py` | Generator script. Run it inside Blender to rebuild. Parameters are at the top. |
| `preview.png` | Render with a cutaway. |

## Objects (glTF node and mesh names)

| Node | Material (`baseColorFactor`, linear) | Tris | Notes |
|---|---|---|---|
| `Roast` | - | - | Root node with identity transform at the origin. **Scale this node.** |
| `Roast_Meat` | `Roast_Meat_Raw` red (0.45, 0.022, 0.025), roughness 0.55 | 10,400 | Lean rib-eye block. A closed, watertight 2-manifold with outward normals and even quad density (about 5-6 mm edges). The ends are flat cut faces with a 10 mm rounded edge. |
| `Roast_FatCap` | `Roast_Fat` cream (0.89, 0.77, 0.51), roughness 0.45 | 8,424 | Closed crescent shell over the top and the +Y (outer) side. It is up to about 16 mm thick and tapers to about 1.5 mm at its edges. Its inner surface sits 0.8 mm inside the meat to avoid gaps. |
| `Roast_Crust` | `Roast_Crust_Browned` brown (0.15, 0.036, 0.010), roughness 0.7 | 15,680 | Thin closed tube (about 3.3 mm thick: 0.8 mm outside the meat/fat surface and 2.5 mm inside it) that wraps the outer surface. It is open at the flat ends, so the ends show meat and fat. Each end is closed by an annulus, so the mesh is still watertight. **Show it for the seared or browned look. Hide it, or fade it in, for the raw look.** |
| `Roast_Bones` | `Roast_Bone` (0.81, 0.71, 0.54), roughness 0.5 | 3,936 | 3 rib bones, each closed. They sit under the meat (the roast stands on them) and stick out about 35 mm past the fat cap on the +Y side (frenched tips). |

All materials are plain Principled BSDF values: base color and roughness, metallic 0, no textures.
They export as standard `MeshStandardMaterial`. No vertex colors or UVs are needed.

## Axes and dimensions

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

## Scaling to a measured roast

Set the scale on the root `Roast` node, not on the children:

```js
const sx = measuredLength_m / 0.28;
const sg = measuredGirth_m / 0.5588;
roast.scale.set(sx, sg, sg);   // three.js: x = length; y,z = cross-section
```

The body is close to a prism along X. Its gentle wobble, rounded ends and fat taper still look
right under non-uniform scaling from about 0.5x to 2.5x in X and 0.7x to 1.4x in girth.
three.js corrects normals for non-uniform scale through `normalMatrix`.

### Rib count (2-7)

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

## Cutaway / clipping notes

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

## `roast_cross_section.json`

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

## Rebuilding

Open `roast.blend`, or any Blender 4.x session. Then run:
`exec(open(r".../assets/build_roast.py").read())`. It rebuilds the objects in the
`RoastCommand` collection of scene `RoastCommand`. It does not export anything; the export
settings were the defaults for GLB with selection only, `export_yup=True`, and
`export_apply=True`. The parameters at the top are length, profile semi-axes and exponents,
fat thickness and range, rib count, bone size, and target girth. The YZ scale is recalibrated
automatically so the outer perimeter equals `TARGET_GIRTH`.

## Retro variant ("90s CG" look)

![retro preview](preview_retro.png)

Generated by `build_roast_retro.py` (Blender 4.5). It is a separate, lower-poly model for a
Jurassic Park / Hackers style screen: flat-shaded facets, glowing wireframe, false-color
thermal fill. `roast.glb` and `build_roast.py` are unchanged.

| File | What |
|---|---|
| `roast_retro.glb` | Root `Roast` + `Roast_Meat`, `Roast_FatCap`, `Roast_Bones`. **5,696 triangles**, flat normals, vertex colors (`COLOR_0`), one material `Retro_Thermal` (white base color x vertex color). About 0.4 MB. |
| `roast_retro_rib.glb` | One rib `Roast_Rib` at x = 0 (380 tris) for N-rib roasts. |
| `roast_retro_cross_section.json` | `outer` (meat + fat) and `meat` polygons at x = 0 (48 points each, same `(u, v)` convention as `roast_cross_section.json`), thermal center, max depth, and the color ramp. |
| `roast_retro.blend` | Copy of the Blender file. Scene `RoastCommand`: export objects in collection `RoastCommand` (hidden), style-test rig in `RoastCommand_Preview`. |
| `preview_retro.png` | 1600x900 EEVEE style test: half roast cut at x = 0, removed half pulled back as wire-only ghost. |
| `build_roast_retro.py` | Generator. Run in Blender, then `render_preview()`, `export_all()`, `save_blend_copy()` (or set `RUN_OUTPUT = True` before `exec`). |

| Node | Tris | Notes |
|---|---|---|
| `Roast_Meat` | 2,460 | 48-point profile x 21 stations (~11 mm quads) with a 2-step 10 mm chamfer at each end; the flat ends are Coons-patch quad grids (15 x 9). |
| `Roast_FatCap` | 2,096 | Crescent shell over the top and +Y side, up to ~13 mm thick. |
| `Roast_Bones` | 1,140 | 3 ribs, 10-sided sections, frenched tips 35 mm past the fat. |

All three are closed 2-manifolds (0 non-manifold edges), all-quad except the bone tip fans.
There is **no crust object** in the retro variant.

Same conventions as the main model: origin at the meat + fat bbox center, X = length, glTF
Y-up mapping `(x, y, z)_blender -> (x, z, -y)_three`, **scale the `Roast` root node**.
Reference size: **length 0.19 m (7.5 in), girth 0.5334 m (21 in)**, 3 ribs at x = -0.0633, 0,
+0.0633. So in the scaling snippet above use `measuredLength_m / 0.19` and
`measuredGirth_m / 0.5334`, and `-0.095 + (i + 0.5) * 0.19 / N` for rib positions.

| three.js | min | max |
|---|---|---|
| body x | -0.095 | 0.095 |
| body y (up) | -0.0615 | 0.0616 |
| body z | -0.0977 | 0.0977 |
| bones y (pan level) | -0.0784 | -0.0395 |
| bones z (tips toward -z) | -0.1394 | 0.0702 |

**Vertex colors** are one flat color per face (corner domain), for a fixed mid-cook state:
95 F core, 140 F surface, 8 bands. Meat and fat are colored by 3D depth below the surface,
`min(distance to the outer polygon, distance to the nearest end)`. Every exported face is on
the surface, so the outside is red/orange; bones are a fixed dark navy (0.03, 0.06, 0.16 sRGB).
For a live cook, ignore `COLOR_0` (or use it only for the bones) and color from your
temperature model. The cut face is where the bands show, and it comes from the stencil cap.

### three.js recipe for the look

- `renderer.setClearColor(0x000000)`, `renderer.localClippingEnabled = true`.
- Fill: `MeshLambertMaterial({ vertexColors: true, flatShading: true })` with one dim
  directional light plus `emissive` ~0.3-0.45 of the fill (or `MeshBasicMaterial` with
  `vertexColors` for no shading). For live temperatures, replace the color in
  `onBeforeCompile` with `ramp(T(depth))`. Ramp stops (in `roast_retro_cross_section.json`):
  0 deep blue (0.02, 0.02, 0.45), 0.18 blue, 0.38 cyan, 0.56 green, 0.76 yellow, 0.90 orange,
  1.0 red (1, 0.05, 0.05). Quantize to 8 bands with `floor(v * 8) / 7` for the 90s banding.
- Wireframe: `new LineSegments(new WireframeGeometry(mesh.geometry), new LineBasicMaterial({ color: 0x26ffe6, transparent: true, blending: AdditiveBlending, depthWrite: false }))`,
  added as a child of each mesh. Use `EdgesGeometry(geom, 1)` instead to show only the facet
  edges and skip quad diagonals (the quads are planar enough that threshold ~1 degree works).
  Add `polygonOffset` (factor 1, units 1) on the fill so the lines win the depth test.
- Floor: `GridHelper(1.2, 48, 0x1aff59, 0x1aff59)` at three.js y = -0.0784 (x roast scale),
  additive, opacity ~0.5. Fog (`scene.fog = new Fog(0x000000, 0.5, 1.6)`) fades its far edge.
- Cutaway: a `Plane(new Vector3(-1, 0, 0), 0)` in `clippingPlanes` on meat and fat (keep the
  bones unclipped, as before). Cap it with the stencil technique (`webgl_clipping_stencil`).
  The cap is a quad on the plane whose fragment shader computes depth below the `outer`
  polygon and colors it with the same banded ramp. Easiest: rasterize the JSON polygon into a
  ~128x80 signed-distance `DataTexture` on load and sample it by the cap's (z, y). Draw a
  coarse grid of lines on the cap (about 12 mm) so it matches the wireframe density.
  `thermal_center` gives the probe target and crosshair position.
- Extras used in the preview: a removed half drawn as wire only and pulled back 0.13 m along
  -x, amber bounding-box corner brackets, a white probe line to the thermal center with a
  magenta crosshair, and a cyan HUD label.
- Glow: `EffectComposer` + `RenderPass` + `UnrealBloomPass(res, 0.8, 0.4, 0.2)`; keep the
  fill below the bloom threshold and the lines above it, or use selective bloom on the lines.
