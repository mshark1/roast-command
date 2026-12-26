# Adding a cook profile

How to add a profile to the same standard as the existing ones, including its 3D model. Read
[AGENTS.md](../AGENTS.md) and [CONTRACT.md](../CONTRACT.md) first. Run every command from the repo
root. Blocks marked PowerShell are for Windows; the others work in any shell.

If Python says `No module named 'roastcmd'`, you are not in the repo root. If it can't find `fastapi` or
`numpy`, `python` may belong to another project's virtual environment: on Windows use `py -3.14` instead.

The worked example is roast chicken, PR #29: `git show 2fc06c5`, and `git show d7a6670` for what the
review changed.

## 1. Decide which kind of change it is

| Kind | Example | Size |
|---|---|---|
| **A. New method, existing cut** | Prime rib, rare (PR #25) | `PROFILES` in `roastcmd/profiles.py`, the regenerated `web/fixtures/profiles.json`, a test. No model, no page changes. |
| **B. New cut, existing shape** | A boneless, tied beef roast that looks like `rib_roast` | A, plus `CUTS`, cut-specific text (step 5) and tests. Reuse the look only if the girth people cook is 0.7-1.4x its reference girth. |
| **C. New cut, new shape** | Roast chicken (PR #29) | B, plus a model script, glb, cross-section JSON, `web/js/looks.js` and `web/roast3d/demo.html`. |
| **D. Not a profile** | Brisket, pork butt, a smoker | The engine can't describe it yet. Stop and open an issue, or add to #39. |

A new cut can also have a small picture, under its cut id in `CUTS` in `web/js/icons.js`. It is optional.

It is kind D if any of these is true:

- **It stalls or is done by tenderness.** The heat model has no evaporative stall, and a cook ends at one
  pull temperature.
- **It needs other phases.** They are fixed: low roast, rest, then an optional sear (#23). There is no
  wrap, hold or second oven temperature.
- **It is not a thick, solid piece in an oven.** Thin cuts (fish, ribs) and flat slabs do not behave like
  the model's cylinder. Step 2 has a number for this.

### Experimental or not

A profile tells the cook that the times can be relied on. The model was built for a rib roast, and
its surface heat is set from only five logged beef and pork roasts (`physics.H_CONVENTIONAL`). So:

- **A new cut is experimental** until at least one real cook has been logged and replayed with
  `python -m roastcmd.backtest --cook <cook_id>`, with the result in a PR.
- Experimental means the description starts with `Experimental: the timing has not been checked against
  a real <cut>, so go by the probe.` The cuts with only one or two logged roasts are still marked, and say so:
  `checked against only one real top loin`.
- A new prime rib method is not marked, but the PR says that no real cook has used it.

Issues #24 and #39 disagree on whether a cut may ship before it has its own backtest numbers: #24 says
no, #39 allows it when marked experimental, and chicken shipped that way. This guide follows #39. Say in
the PR that you did, so that a maintainer can object.

## 2. Check that the heat model suits the cut

Only for a new cut. `physics.py` treats everything as a solid cylinder with the properties of beef. Choose
typical weight, length and girth first (they become the cut's `example`), then run this with your numbers:

```
python -c "from roastcmd.models import *; from roastcmd import planner; from math import pi; r = Roast(4.5, 8, 17, bone_in=False, start_temp_f=38); p = CookPlan(pull_temp_f=160, low_oven_f=425); print('roundness', round(4 * pi * r.weight_lb / 0.0375 / r.length_in / r.girth_in ** 2, 2), 'minutes p10 p50 p90', [round(x) for x in planner.prior_cook_minutes(r, p, p.low_oven_f)])"
```

- **Roundness** should be 0.62 to 1. Below 0.62 the piece is flatter than the model allows for and it
  clamps the thickness. Above 1 is impossible: the measurements do not belong to one solid piece. Prime
  rib gives 0.64 and chicken 0.65. Tri-tip (0.42) is the one exception so far: the engine sizes it from the girth
  alone, and it is experimental (#158).
- **Minutes**: p50 should fall inside published times for that weight, oven and pull temperature. Try a
  small, a typical and a large piece, and at least two sources. The numbers above give 93 min, with the default
  surface heat; the chicken profile gives 79, because its cut sets its own `surface_h`.
  The default surface heat follows logged roasts, so a recipe can be faster than p50: tri-tip and a small pork
  loin are. Say so in the PR and mark the profile experimental.
- If the times are off, do not adjust other fields to hide it. That is a model change (`physics.py`),
  needs backtest numbers before and after, and is a separate PR.

## 3. Add the profile

Everything is in `roastcmd/profiles.py`. `test_profile_is_valid` checks the basics. The numeric limits are
in `roastcmd/limits.py`; they catch typos, so being inside them does not make a value sensible.

### `Profile` fields

| Field | Unit, range | Read by | How to choose |
|---|---|---|---|
| `id` | lower case with hyphens, unique | Saved in every cook | Permanent: never rename or reuse it. |
| `name` | text | Setup page, CLI, dashboard | Cut, then what sets it apart: "Prime rib, rare". Don't name it after something the cook can change, such as the oven start (#19 review). |
| `description` | 1-2 sentences | Setup page | The method in plain words. Starts with "Experimental: ..." if it is. |
| `pull_options` | `((F, text), ...)`, coolest first | Setup page buttons | What each temperature gives after the rest. See step 4. Don't write "(recommended)" in a list that several profiles share: it may only be on the profile's own `pull_temp_f` (#42). |
| `pull_temp_f` | F, 90-210 | Engine, planner | Must be one of `pull_options`. Center temperature when it leaves the oven, before carryover. |
| `low_oven_f` | F, 60-700 | Engine, planner | Starting set point, from your sources. Also the only oven temperature when there is no sear. |
| `oven_min_f`, `oven_max_f` | F, 60-700 | Planner, setup page table | The range the planner may move the oven in when dinner is early or late. Every value in it must still give good food. A cook outside it shows as "(changed)". The existing ranges are 75-100 F wide, except the pork ones (205 F). The setup page lists `oven_min_f` and every 10 F above it, so put `low_oven_f` on one of those steps. |
| `rest_min` | min, 0-600 | Engine, schedule | Rest before the sear, or before carving. It delays dinner, and the probes can't correct it: see "Check the rest and the sear". |
| `rest_uncovered` | bool | Engine (heat loss), advice text | True for a bare rest that keeps the surface dry, False for tented with foil. |
| `sear_min` | min, 0-600 | Everything | 0 means no sear: roast, rest, serve. |
| `sear_oven_f`, `sear_preheat_min` | F, 60-700; min, 0-600 | Schedule, advice | Preheating overlaps the rest. Without a sear use `low_oven_f` and 0. |
| `buffer_min` | min, default 0 | Planner | How early to aim for the pull. 0 suits a long roast: the put-in time already allows for a slow one, and there is time for oven advice to catch up. Give a short cook, about 2 hours or less, some slack: chicken and tri-tip use 10. |
| `convection` | bool, default False | Engine (surface heat) | False unless the method needs a fan. |
| `cold_start` | bool, default False | Engine, advice | True if it goes into a cold oven that is then turned on. |
| `cut` | id in `CUTS` | Everything | |
| `bone_in` | bool, default **True** | Engine | True makes the cut heat slower, as a rib rack does (radius x 1.12). Set it to **False** for anything else, even if it has bones: chicken does. |
| `visual` | key in `LOOKS`, `web/js/looks.js` | Dashboard | An unknown name silently shows the rib roast. |

Use `replace(...)` for a variation of an existing profile, as the prime rib ones do. Put new profiles
at the end: the first one is the default.

### `Cut` fields

| Field | Read by | How to choose |
|---|---|---|
| `id` | Saved in every cook | Lower case with underscores. Permanent. |
| `name` | Pages, CLI | Lower case, as in a sentence: "whole chicken". |
| `has_ribs` | Setup page, CLI | True only if the cook should be asked for ribs and bone-in or boneless. |
| `safe_temp_f` | Engine, pages | F. Until the coolest meat probe reaches it after the pull, the cook shows NOT SAFE YET. See step 4. |
| `safe_spot` | Engine, pages | What has to reach `safe_temp_f`, as in "Check ... before carving". Default "the thickest part"; chicken says breast and thigh. |
| `carryover_f` | Engine | F to count on during the rest, instead of the model's estimate. See step 4. |
| `surface_h` | Engine | W/m²K. Starting surface heat, only if this cut has evidence that differs from `physics.H_CONVENTIONAL`. Chicken keeps 14: no bird has been logged. |
| `timing_checked` | Planner | True once logged cooks, or simulated ones that follow the oven advice, back the roast times. Until then leave the default, False: the range of roast times shown before the cook stays cautious and wide. Prime rib is True from simulations alone; chicken is False. |
| `serve_rise_share` | Engine | Share of the model's rise in the rest to count on when a cook is planned from a serving temperature, or `carryover_f` if that is more, but never more than the model's rise. Default None: no serving temperature for this cut. 1.0 for solid beef; 0.5 for pork (provisional, #128). Leave it out for a bird. |
| `serve_min_pull_f` | Engine | F. The lowest pull the engine may choose for a serving temperature. Set it for any cut with both `safe_temp_f` and `serve_rise_share`; 135 for pork (provisional, #128). |
| `probe_hint` | Setup page, CLI | Where the tip goes. It completes "Probe it before it goes in, ...". |
| `probe2_hint` | Setup page, CLI, engine | Only for a second muscle that heats differently, such as a thigh. It also turns off the "off-center" warning when two probes disagree. Leave it out for a uniform cut. |
| `length_hint`, `girth_hint` | Setup page, CLI | How to measure, if people could do it in another way. They follow "Length: " and "Girth: " in the CLI, and "Measure it: " and "Measure " on the setup page. |
| `example` | Setup page | `(weight lb, length in, girth in)` of a typical piece. The three must fit together: see roundness in step 2. The setup page also warns about a typed girth more than 15% off this shape. |

A field you add to `Cut` reaches the pages only if you also add it to `_CUT_FIELDS`, which `catalog()` sends, and to
[VIEW_STATE.md](VIEW_STATE.md).

### Check the rest and the sear

Do this for every new profile, including a new method on an existing cut. The probes correct a wrong roast
time while the cook runs. Nothing corrects a wrong rest, so it must be right before the cook starts.

```
python -m roastcmd.profile_check <profile-id> --size <lb> <length in> <girth in>
```

It simulates the roast, rest and sear in 3D. Run it for a small, a typical and a large piece.

- **Rest:** choose a value inside the "rest settled after" range, at the typical size. Never copy the rest from
  a cut of another thickness: the top loin took 30 min from prime rib and needed 20.
- **Center at carving:** must match what the pull option promises.
- **`CHECK` lines:** fix the profile, or explain in the PR why the simulation is wrong for this cut.
- It is a simulation, without bones or a fat cap. A logged cook overrules it. It can't do a cut that is not solid,
  such as a bird: use published rests for those. For a solid cut with a `carryover_f` it checks that the simulated
  rise is at least that much.
- It gives the piece one thickness from end to end. `tests/test_profile_check.py` runs it for every profile
  whose cut has no `probe2_hint` (so not chicken), so a cut
  that tapers needs a size there in `SIM_SIZE`, as tri-tip has.

## 4. Temperatures and food safety

- **Safe minimum:** take it from the
  [USDA chart](https://www.fsis.usda.gov/food-safety/safe-food-handling-and-preparation/food-safety-basics/safe-temperature-chart)
  and name it in the PR. It gives 165 F for all poultry, and 145 F plus a 3 minute rest for whole cuts of
  beef, pork, veal and lamb. Recheck it: do not rely on this line.
- **The rest after the safe temperature is not modeled.** The app checks only that the probe reached
  `safe_temp_f`; it does not time a rest such as USDA's 3 minutes for pork. The profile's `rest_min` covers it (the
  pork rib roast rests 30 min), so never give a cut with a `safe_temp_f` a rest shorter than the one USDA asks for.
  `test_safe_cuts_rest_long_enough` checks 3 min.
- **Method temperatures and times:** from at least two published recipes or tests. Put the links in the PR.
- **`safe_temp_f`:** set it when the normal way to serve the cut reaches the safe minimum. Prime rib has
  none, because a rare roast never does. Leaving it out for any other cut is a decision for a maintainer,
  so ask.
- **`carryover_f`:** set a fixed, cautious value for any cut with a `safe_temp_f`. The model's own estimate
  is far too high in a hot oven: about +26 F for the chicken, where 5-10 F is typical (#29). A solid 4 lb roast
  from a 375 F oven comes out just as high. Showing it would be false reassurance. A fixed value also turns off the
  model's predicted peak until the rest: the peak then shows only once the probe has rested 5 min and risen 2 F,
  scaled to that rise (`engine.LIVE_PEAK_*`), and never in place of the safe temperature while the readings are
  under it. A bird (a cut with `probe2_hint`) never gets one. The fixed value is also needed for the warning about
  a pull temperature that is too low. Take the low end of the rise your sources measured.
- **Pull options:** for a cut with a `safe_temp_f`, every option must reach it with `carryover_f` added, and
  one option should already be there at the pull. Say in the text that it has to be checked.
- **No new claims:** the app reports what a probe read. It never says that food is safe.

## 5. Make the text and drawings fit the cut

Only for a new cut. Some code knows only "rib roast" and "chicken" (tracked in #24). Check each place:

| Where | What it assumes | What to do |
|---|---|---|
| `setup.js` `drawPic` | Anything that is not a chicken or a pork rack is drawn as a rib roast | Add a function like `chickenPic` if a rounded block is wrong for the shape. |
| `setup.html` inputs | 0.5-60 lb, 3-30 in long, 8-40 in girth | Widen them if the cut can be outside. The weight range is the server's (`WEIGHT_LB` in `setup.js`, `ROAST_LIMITS` in `limits.py`). |
| `index.html` `#ptIn` | Pull temperature 100-185 F | Widen if needed. |
| `planner.py` `shows_gray_band`, `index.js` `GRAY>140°` | A pull temperature below 145 F and no `safe_temp_f` means the gray (overcooked) band matters | Decide whether it makes sense for your cut. |
| `index.js` `renderRoast2D`, `phone.js` `FACE` | One beef outline, for screens without WebGL and for the phone | Leave it; it is a known gap. |
| `awards.py` `CUTS` | The cuts that have a campaign medal and count for Full Muster | Add yours, with True while it is experimental. |
| `awards.py` `_rest_needed` | For a trophy, only a cut id that starts with `pork` must rest at least 3 min | Check it for a cut with a `safe_temp_f`. |
| `README.md`, `site/index.html` | A sentence that names the cuts | Add yours. To show a new shape in the site's 3D viewer, also add it to `MODELS` in `site/build.py` and the list in `site/site.js`. |

If you can do it without a large change, read the text from a field on `Cut` instead of adding another
`cut === '...'` test.

## 6. Make the 3D model

Only for a new shape. The spec is ["What the viewer needs"](../assets/ROAST_MODEL.md#what-the-viewer-needs)
in ROAST_MODEL.md. You need Blender 4.x; if it is not installed, ask. Do not build in a Blender session
someone is using.

1. **Collect two or three photos** of the raw or roasted cut: from the side and cut through the middle. Note
   what makes it recognizable in outline (the chicken's legs, the roast's teardrop section and twine
   grooves). That is what the model has to show.
2. **Copy `assets/build_chicken.py` to `assets/build_<look>.py`** and change:
   - `SCENE`, the output file names, and the names in the cleanup at the end.
   - `LENGTH` and `GIRTH`: the cut's `example` size.
   - `BODY` and `ring()`: one row per cross-section along X, and the outline of a cross-section. Keep a row
     at x = 0 exactly, rows about 8-11 mm apart, and an irregular touch: a perfect tube looks wrong.
   - Parts: the chicken joins limbs (`limb`, `tools`) and subtracts a cavity with booleans. Delete what
     you do not need, but keep `vl = scn.view_layers[0]`, which the export uses. Without a cavity, `CAVITY`
     and its polygon go too.
   - `TIP`: the middle of the thickest part of the section. For a solid cut use the deepest point.
   - `view`: keep `body_length_m`. The default probe positions fit a section about 5 in tall and 8 in wide.
     For anything else set all four: the top of each needle goes 35-45 mm above the outline, or the
     needles take up the picture. For a flat cut, bring the probes in from the sides instead, 35-45 mm
     outside the outline, from opposite sides and with both tips on the cut face (see `build_top_loin.py`).
   - A flat surface needs soft lumps, or the viewer has no edges to draw. Use one wave along X plus one along Y:
     a wave that mixes them twists the faces and draws messy diagonals.
   - The volume limits in the `assert`: use the weight divided by about 1.05 kg/L, plus or minus 20%.
3. **Build it** with the command in ["Building a model"](../assets/ROAST_MODEL.md#building-a-model).
4. **Check it:** `python assets/check_model.py <look>` must pass.
5. **Add the look** to `web/js/looks.js`, under the name used in `visual`. The beef color scale is
   solid red from 160 F and yellow at 118 F. If the default pull temperature is above 130 F, give the
   look its own `stops`: the same seven colors, starting at 35 F, with yellow (`#fff200`) at the pull
   temperature and red 40-55 F above it.
6. **Add the look to `web/roast3d/demo.html`**, the way `CHICKEN` is: pull temperature, a plausible cook
   and the reference length and girth. Without this the demo stretches your model to the size of the rib
   roast.
7. **Look at it** (below). Change the script and repeat until it is right.
8. **Describe it** in ROAST_MODEL.md: a row in the first table and a section like "Chicken".

Commit the script, the glb and the JSON, all from the same run. A `.blend` file and a preview
image are optional; the chicken has neither.

### Looking at the model

Serve the repo, and leave it running in its own terminal:

```
python -m http.server 8765 --bind 127.0.0.1
```

Then take screenshots with headless Edge or Chrome (Node 22 or newer). On macOS set `SHOOT_BROWSER` to the
path of the browser. The output folder must exist. PowerShell:

```powershell
$out = "$env:TEMP\look"; New-Item -ItemType Directory -Force $out | Out-Null
$u = 'http://127.0.0.1:8765/web/roast3d/demo.html'; $q = 'look=chicken&bare&still&noscan&quality=high'
node web/roast3d/tools/shoot.mjs $u $out "early=$q&t=0.1" "mid=$q&t=0.5" "pull=$q&t=0.78" "rest=$q&t=0.9" "inspect=$q&t=0.5&inspect=500"
```

Each line must end in `{"fps":...}`; `undefined` means the model did not load. If you see the rib roast, the
look's name is not in `looks.js`. Open every image and compare it with the chicken and the rib roast
(leave `look` out for the roast):

- Somebody who does not know the project can name the cut from `mid`.
- The cut face is filled completely, with no holes, spill or stray triangles, and its colored bands follow
  the outline.
- Wire lines are even and the faces can be told apart.
- The model stands on the grid. Nothing is cropped at the edges.
- Each needle goes in from outside, its ring is where the hint says, and the two labels do not overlap.
- At `pull` the center is close to yellow and the white line (pull temperature) is near the tip of probe 1.
  If the whole face is red, the look needs its own `stops`.

Then open the demo in a browser, drag to see it from the other sides, and set the length and girth
boxes to a small and a large piece.

## 7. Fixtures and tests

1. Run `python web/fixtures/make_fixtures.py`. Commit `web/fixtures/profiles.json`. Commit `state.json` and
   `cook_timeline.json` only if something other than the last digits changed (#42); otherwise
   `git checkout web/fixtures/state.json web/fixtures/cook_timeline.json`. Always run
   `git checkout web/fixtures/overview.json`: the script rewrites it without its sample alerts (`attention`).
2. Add tests to `tests/test_engine.py`. `test_profile_is_valid` covers every profile by itself. For a
   variation, add to `test_profiles_differ_the_way_they_say`. For a new cut, write the equivalent of the
   `test_chicken_*` tests that apply:
   - p50 for the example size is inside the published times;
   - the advice does not mention ribs, a sear or a breast that the cut does not have;
   - a pull temperature that is too low is flagged, and the rest waits for `safe_temp_f`;
   - there is no predicted peak with a fixed carryover before the rest, and none in the rest until the probe
     has risen (none at all for a bird);
   - the default cook is not shown as "(changed)", and the description says "Experimental";
   - the CLI's new-cook questions.
3. Run:

```
python -m pytest
python -m ruff check
python -m roastcmd.backtest
```

Ruff is not in `requirements.txt`; `.github/workflows/lint.yml` has the version CI uses. The backtest must
say `MET`. It covers only rib roasts in a 200 F oven, so it shows that you did not break prime rib and says
nothing about a new cut. If you changed anything under `roastcmd/` other than `profiles.py`, put the numbers from before and after in the PR.

## 8. Try a whole cook

`--demo` always cooks a prime rib (`--cooks 2` adds a top loin), so run a normal server with a temporary data folder:

```powershell
python -m roastcmd.server --host 127.0.0.1 --port 8766 --key test --allow-sleep --data "$env:TEMP\rc-cooks"
```

Open `http://127.0.0.1:8766/setup.html?key=test`, choose the profile, and check the hints, the drawing, the
schedule and the estimate. Start the cook there or, in a second PowerShell (the numbers are the chicken's):

```powershell
$base = 'http://127.0.0.1:8766'; $k = @{ 'x-roast-key' = 'test' }
function Send-Api($path, $body) { Invoke-RestMethod "$base$path" -Method Post -Headers $k -ContentType 'application/json' -Body ($body | ConvertTo-Json -Depth 5) }
function Get-Ago($min) { (Get-Date).AddMinutes(-$min).ToString('o') }
Send-Api '/api/cook' @{ roast = @{ weight_lb = 4.5; length_in = 8; girth_in = 17; start_temp_f = 38 }; plan = @{ profile = 'roast-chicken' } }
Send-Api '/api/command' @{ cmd = 'in'; t = (Get-Ago 60) }
Send-Api '/api/command' @{ cmd = 'reading'; args = @{ probe = 'm'; temp_f = 112 }; t = (Get-Ago 15) }
Send-Api '/api/command' @{ cmd = 'reading'; args = @{ probe = 'm'; temp_f = 130 } }
Start-Sleep 3   # the prediction is updated shortly after the command
(Invoke-RestMethod "$base/api/state").prediction.notes
```

Continue with `pull`, a reading below and one above the safe temperature, and `done`
([all commands](VIEW_STATE.md#commands-need-the-control-key)), and look at `/` and `/phone.html` at each step.
Without a browser to click in, `shoot.mjs` can take the screenshots and read the setup page (`undefined` is
normal for these pages):

```powershell
$env:W = 1920; $env:H = 1080; node web/roast3d/tools/shoot.mjs "$base/" $out "dash=key=test"
$env:W = 420; $env:H = 900; node web/roast3d/tools/shoot.mjs "$base/phone.html" $out "phone=key=test"
$env:EVAL = "(async () => { const p = document.getElementById('profile'); p.value = 'roast-chicken'; p.dispatchEvent(new Event('change')); await new Promise(r => setTimeout(r, 2500)); return ['profileHint', 'probeHint', 'ansP', 'sched'].map(i => document.getElementById(i).textContent).join(' | ') })()"
node web/roast3d/tools/shoot.mjs "$base/setup.html" $out "setup=key=test"
Remove-Item Env:EVAL, Env:W, Env:H
```

Check that:

- the 3D view shows the new look, at the size you entered;
- no text mentions something this cut does not have;
- NOT SAFE YET appears after the pull and clears only when every probe has reached the temperature;
- a prime rib cook still looks the same.

Then start a new cook in the terminal version, with the same kind of temporary folder:
`python -m roastcmd.cli --data <folder> new`. Stop both servers and delete the temporary folders when done.

## 9. The pull request

Fill in the template. As well as the points in [AGENTS.md](../AGENTS.md), include:

- **Values:** a table of the profile's numbers, with a source for each temperature and time.
- **Safety:** the safe minimum and its source, the carryover value and why.
- **Rest and sear:** the `profile_check` output.
- **Model fit:** roundness, and p10/p50/p90 next to published times for two or three sizes.
- **3D:** screenshots (mid-cook and inspect), triangle count and the result of `check_model.py`.
- **Not tested:** whether anyone has cooked it for real, and the radio.
- **Area:** a new cut crosses areas; list them.

## Checklist

- [ ] Kind A, B or C decided; nothing from kind D needed
- [ ] New cut: roundness 0.62-1, p50 inside published times
- [ ] `profile_check` run for three sizes, with no unexplained `CHECK` line
- [ ] Sources noted; `safe_temp_f` and `carryover_f` set, or a maintainer agreed to leave them out
- [ ] Every pull option reaches `safe_temp_f` after carryover
- [ ] Description starts with "Experimental" for a new cut without a logged cook
- [ ] `bone_in=False` unless it is a rib rack
- [ ] Places in step 5 checked; no breast, thigh, rib or sear text on the wrong cut
- [ ] Model builds from the script, `check_model.py` passes, screenshots looked at
- [ ] `looks.js`, `demo.html` and ROAST_MODEL.md updated
- [ ] `profiles.json` regenerated; tests added; pytest, ruff and the backtest pass
- [ ] Whole cook tried on the setup page, dashboard, phone and CLI
- [ ] Contract docs updated if a field was added
- [ ] No temporary files, logs or cooks in the commit

## Where the chicken did each step

| Step | Files in `2fc06c5` |
|---|---|
| Profile and cut | `roastcmd/profiles.py` |
| No sear, safe temperature, fixed carryover (engine features you can now just use) | `roastcmd/planner.py`, `engine.py`, `session.py`, `cli.py` |
| Model | `assets/build_chicken.py`, `chicken.glb`, `chicken_cross_section.json`, `ROAST_MODEL.md` |
| Look and demo | `web/js/looks.js`, `web/roast3d/demo.html` |
| Pages | `web/setup.html`, `web/js/setup.js`, `index.js`, `phone.js`, `util.js` |
| Contract, fixtures, tests | `docs/VIEW_STATE.md`, `web/fixtures/`, `tests/test_engine.py` |

The review (`d7a6670`) then asked for the experimental mark, no predicted peak, NOT SAFE notes that are never
cut off, and text that fits the number of probes.
