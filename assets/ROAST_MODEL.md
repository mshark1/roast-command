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
