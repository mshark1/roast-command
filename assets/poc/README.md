# Phase-transition animations (proof of concept)

Six-second animations that mark a cook's move from one phase to the next. They are not wired into the app.

| Folder | Transition |
|---|---|
| `oven_entry/` | Setup to Low roast |
| `pull/` | Low roast to Rest |
| `preheat/` | Rest to Sear preheat |
| `sear/` | Sear preheat to Sear |
| `served/` | Sear to Served |
| `served_no_sear/` | Rest to Served, for a cook with no sear |

`full_cook.mp4` plays the first five in a row (30 seconds, stronger compression). Each clip starts where the one before it
ends, apart from the oven brackets and the embers; the meat has also cooked between `oven_entry` and `pull`.

Each folder holds `<name>.mp4` (1600x900, 30 fps, H.264, no sound), `poster.png` (its last frame), `<name>.blend`
(Blender 4.5 or later) and `build_<name>.py`. The scripts share `transition_kit.py`: the oven, roast, floor, light, camera
and render setup.

They follow the look of `../preview_retro.png` and `web/roast3d`: the meat and fat cap of `roast_retro.glb`, the beef
false-color scale in 10 °F bands, cyan wire, green grid, white brackets, the scan sweep and bloom. The twine is off, as
in the viewer (`TWINE` in the kit turns it on).

Embers rising off the meat mean it is hot. Coils that pulse, about once a second, mean the oven is at searing heat.

They show no probes, foil tent, slicing or temperatures. Those differ per cook, and a picture of them could be read as
advice. The surface colors change faster than in a real cook; they are not a forecast. The oven is drawn smaller than a
real one.

## Rebuild

Run in the clip's folder, here for `pull`:

```
blender --background --factory-startup --python build_pull.py -- OUT_DIR 1-180 100
blender --background --factory-startup --python build_pull.py -- OUT_DIR none 100 blend encode check
```

The first command renders the frames; ranges such as `1-90` and `91-180` can run at the same time. The second saves the
`.blend`, joins the frames into the video, and writes `hits.txt`, a list of frames where the roast, door or oven run into
each other. With Blender from the Microsoft Store, use `blender-launcher` instead.
