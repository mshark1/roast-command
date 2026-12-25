# Oven entry (proof of concept)

A 6-second animation of the roast going into the oven, to mark the move from `setup` to `low_roast`.
It is not wired into the app.

| File | What |
|---|---|
| `oven_entry.mp4` | The animation: 1600x900, 30 fps, H.264, no sound |
| `poster.png` | The last frame |
| `oven_entry.blend` | The scene, for Blender 4.5 or later |
| `build_oven_entry.py` | Builds the scene and renders it |

It follows the look of `../../preview_retro.png` and `web/roast3d`: the meat and fat cap of `roast_retro.glb`, the beef
false-color scale in 10 °F bands, cyan wire, green grid, white brackets, the scan sweep and bloom. The twine is off, as
in the viewer (`TWINE` in the script turns it on). No probes are drawn, so that nobody takes
their position here as advice.

| Time | What happens |
|---|---|
| 0-1.3 s | The oven is hot. The door opens while the cold roast waits on its pan. |
| 1.3-3.2 s | The roast glides onto the rack. |
| 3.2-4.1 s | The door closes and the brackets close in on the oven. |
| 4.2-6 s | A scan sweeps across, the display changes from SETUP to LOW ROAST, and the surface starts to warm. |

The colors at the end are sped up for effect; they are not a forecast. The oven is drawn smaller than a real one.

## Rebuild

```
blender --background --factory-startup --python build_oven_entry.py -- OUT_DIR 1-180 100
blender --background --factory-startup --python build_oven_entry.py -- OUT_DIR none 100 blend encode
```

The first command renders the frames; ranges such as `1-60` and `61-120` can run at the same time. The second saves the
`.blend` and joins the frames into the video. With Blender from the Microsoft Store, use `blender-launcher` instead.
