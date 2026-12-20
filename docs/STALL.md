# Pork shoulder and the stall (experimental)

**Status: research code, not used by the app.** At 225-250 F the modelled center slows to a crawl near
155-165 F and then speeds up again. It follows two logged unwrapped shoulders to 2-3 F on average after
fitting, and to 4-6 F when that cook is kept out of the fit. Its stall is too shallow in a hot pit, and
it has never been checked against a kamado. Read "Accuracy" before using any number from it.

Methods, results and every equation, in plain language: [shoulder-stall-paper.pdf](shoulder-stall-paper.pdf).

**Not a food-safety tool.** An 8 lb shoulder at 235 F is modelled to take about 5 hours to reach
140 F at the center. Boned, tied, injected or probed meat can carry bacteria inside. Follow
current USDA guidance and check with a thermometer you trust.

`roastcmd/shoulder.py` is not connected to the engine, the planner or the dashboard. Try it:

```
python -m roastcmd.shoulder_check             # model and a no-water baseline against published cooks
python -m roastcmd.shoulder_check --fit --loo # recalibrate, then refit with each cook left out (minutes)
python -m roastcmd.shoulder_check --window    # does the forecast window hold the truth? (minutes)
```

```python
from roastcmd.shoulder import SMOKERS, forecast, simulate
r = simulate(8, 235, SMOKERS["kamado"])
r.hours_to(203), r.stall(1.05), r.bark_in[-1]           # finish, (stall temperature, F/h), bark depth
simulate(8, 235, SMOKERS["kamado"], wrap=(6, "foil")).hours_to(203)
forecast(8, 235, SMOKERS["kamado"], [(2, 72), (4, 115), (6, 138)], target_f=203)
simulate(8, 235, SMOKERS["kamado"], elevation_ft=5280).hours_to(195)   # the same cook in Denver
```

## Why there is a stall, and why it ends

At the surface, heat from the pit = heat conducted inward + water evaporated x latent heat.

1. **Proteins set.** Around 67 C (153 F) this takes about an hour; a few degrees cooler, many hours. Set
   meat holds less water, so juice is freed. During the stall the whole piece is near one temperature,
   so most of it lets go at about the same time.
2. **The juice runs out along the seams** between muscles and wets patches of the surface. They evaporate
   like open water, which takes nearly all the heat coming in: the center stalls.
3. **The juice runs out** and the center climbs again. Take the seam flow out of the model and it only
   eases off, with no recovery (`test_freed_juice_is_what_ends_the_stall`).
4. **Bark.** The rest of the surface dries. Water there evaporates below the surface and has to diffuse out
   through the bark, which conducts about a third as well as moist meat and seals up as it sets. This is
   why meat stalls hotter than a wet surface: a wet sponge in a 225 F smoker sat at 120-134 F
   ([graph](https://amazingribs.com/wp-content/uploads/2020/10/stall-chart2.jpg)); the model gives 120 F
   for a fully wet surface in an electric smoker.

Adding the pieces one at a time to the same fit: bark alone gave the right temperatures but no recovery;
setting over time gave a recovery at 3 lb but not at 8 lb; seam flow gave one at 8 lb. Without the sealing
the fit was clearly worse (cost 50 against 45).

| Part | Basis |
|---|---|
| Water set meat can hold at each temperature | van der Sman's curve, refitted to [shoulder weighed after 24 h at 57-74 C](https://stefangourmet.com/2020/09/08/pork-neck-or-pork-shoulder-sous-vide-temperature-experiment) (one piece per temperature; 3 points of the loss assumed to be fat and gelatin). Above 165 F it is extrapolated |
| Slow squeezing: Darcy flow, stiffness 12 to 83 kPa | [Feyissa thesis](https://www.food.dtu.dk/-/media/institutter/foedevareinstituttet/publikationer/pub-2011/ph-d-afhandling_aberham-feyissa.pdf), ch. 5; permeability calibrated, within the 1e-17 to 1e-16 m2 a [steak model](https://arxiv.org/pdf/1908.10787v1) adopts |
| Setting rate, seam flow, surface film, bark | Form is this project's own, constants calibrated. No direct measurement of any of them |
| Evaporation | Heat/mass transfer analogy |
| Foil | Passes 47% of the heat and about 1% of the steam; calibrated on two cooks |
| Pit humidity | Balance of room air, fuel water, water pan and the meat's steam against airflow. Hardly affects the finish |

## Predictions, 8 lb, kamado (grate temperature, not dome)

| Pit | Center rate at 135 / 145 / 155 / 165 / 175 / 185 / 195 F, F/h | Slowest | To 195 F | To 203 F | Water lost |
|---|---|---|---|---|---|
| 225 F | 11.7 / 6.7 / 2.6 / 3.7 / 4.0 / 3.7 / 2.9 | 156 F | 20.6 h | 23.8 h | 40% |
| 235 F | 13.3 / 8.6 / 4.0 / 4.1 / 4.7 / 4.6 / 4.0 | 159 F | 16.9 h | 19.1 h | 38% |
| 250 F | 15.8 / 11.5 / 7.2 / 5.5 / 5.9 / 6.0 / 5.6 | 165 F | 13.1 h | 14.6 h | 36% |
| 275 F | 20.6 / 16.9 / 13.3 / 10.4 / 9.4 / 9.0 / 8.5 | none | 9.2 h | 10.3 h | 32% |

Foiled at 6 h, the 235 F shoulder takes 13.2 h instead of 19.1 and loses 25% instead of 38%. Bark (drier than
0.6 lb water per lb of dry lean) ends up about 0.2 in deep.

Other smokers at 235 F, to 203 F: bullet 18.4 h, kettle and electric 19 h, pellet 20.4 h, offset 15 h. Only the
bullet and pellet heat transfer are calibrated. The rest are estimates, and radiation matters a lot: with the
pellet's calibrated emissivity (about 0.6) instead of the assumed 0.9, the kamado takes 23.7 h.

## Elevation

`simulate`, `forecast` and `wet_surface_f` take `elevation_ft` (default 0, up to 10,000 ft). The pressure comes
from the standard atmosphere; weather moves it by 1-2%. Thinner air changes three things:

1. **Water boils cooler** and evaporates more easily at a given temperature, so the surface runs cooler.
2. **Vapour diffuses faster** through the bark (diffusion in a gas goes as 1 / pressure).
3. **Air carries less heat.** The smoker values are taken as sea level. Convection is scaled by
   (pressure ratio)^0.5, which holds for natural convection and for a gentle breeze, and the air drawn through
   the pit and held in it by the pressure ratio, since vents and fans move about the same volume.
   Radiation does not change. `thinner_air` does this. A forecast also fits the convection to the readings,
   which can absorb part of a wrong guess here.

8 lb, kamado, 235 F:

| Elevation | Pressure | Water boils | Slowest | To 195 F | To 203 F | Water lost | Foiled at 6 h, to 203 F |
|---|---|---|---|---|---|---|---|
| Sea level | 101.3 kPa | 210.7 F | 159 F, 3.6 F/h | 16.9 h | 19.1 h | 38% | 13.2 h |
| 2,000 ft | 94.2 kPa | 207.1 F | 159 F, 3.4 F/h | 17.4 h | 19.7 h | 39% | 13.5 h |
| 5,280 ft | 83.4 kPa | 201.3 F | 157 F, 3.2 F/h | 18.3 h | *21.2 h* | 41% | *14.0 h* |
| 8,000 ft | 75.3 kPa | 196.4 F | 157 F, 3.1 F/h | 19.3 h | *23.7 h* | 43% | *14.5 h* |
| 10,000 ft | 69.7 kPa | 192.8 F | 157 F, 2.9 F/h | *20.6 h* | *26.2 h* | 46% | *14.9 h* |

The model's vapour pressure formula puts boiling about 1 F under the true value (212 F at sea level, 202.4 F in
Denver). Leaving it alone keeps every sea-level result exactly as it was.

*Italic: the target is above boiling.* Nothing boils inside the meat in this model, so the center keeps
climbing past the boiling point, more and more slowly. Whether real meat does is untested: no cook here was
logged at elevation, and at sea level no target comes near boiling. `forecast` warns when the target is at or
above boiling at the given elevation.

The published cooks did not give their elevation, so all are treated as sea level. If one was cooked at 5,000 ft, the
model run at sea level would reach 195 F about 1.3 h before that cook did.

## Accuracy

Every cook here was published by someone else; none was logged with Roast Command. Two sources have continuous
curves, each with a bare and a foiled shoulder, and five cooks from The Virtual Weber Bullet have 1-3 late
readings. Mean error per cook:

| | Model, fitted to all | Model, cook left out | No-water baseline, fitted | Baseline, cook left out |
|---|---|---|---|---|
| Bare 3 lb, 230 F (Blonder) | 2.0 F | 6.4 F | 6.9 F | 8.3 F |
| Bare ~8.5 lb, 275 F (ThermoWorks) | 3.0 F | 4.3 F | 8.6 F | 9.6 F |
| All 7 unwrapped cooks | 5.7 F | 7.6 F | 6.2 F | 7.8 F |
| Foiled, 3 lb / 8.5 lb | 1.0 / 4.6 F | | | |

The baseline is an exponential lag toward a point below the pit, with two fitted constants. The model has 23
adjustable values, held near prior guesses, so "cook left out" is the column to trust. There the water
physics clearly helps on the two continuous curves and does slightly worse on the five Virtual Weber Bullet cooks (8.4 F
against 7.4 F). The rules themselves were chosen with all these cooks in view, so a new cook may do worse.

* **The stall is too shallow when the pit is hot.** Between 6.7 and 8.1 h the 275 F butt crawled at 2.1 F/h;
  the model gives 8.5. Constants that get nearer need 100 times the permeability and make the other cooks
  worse. `test_hot_pit_stall_is_deep_enough` is an expected failure until this is resolved.
* With the cook left out, the 3 lb stall is also shallower than measured (2.8 against 0.3 F/h).
* The 3 lb curve also flattens a second time near 175 F (1.7 F/h); the model does not (5.1).
* **ThermoWorks' photo and graph disagree.** A photo in the same article shows the naked butt at 186.9 F at
  2:05 PM; the graph has it near 163 F then. They may be different cooks, so treat that curve with care.
* The long flat stall graph on AmazingRibs (`stall-chart1.jpg`) is a brisket of unstated weight, so it is not
  used. It held 154 F for 2.5 h; at 225 F the model never warms slower than about 2 F/h at 1.5-8 lb.
* Curves were read off graphs (about 2 F). For ThermoWorks three gaps of about an hour were put back from the
  clock labels, the weight is a guess between the 8 and 10 lb mentioned, and pit dips from an empty hopper
  and an open lid have assumed depths. Probe positions were not published and are fitted.
* **Forecasts.** On synthetic cooks with other juice, setting and bark constants and a pit reading off by 12 F
  (1 sd), the 10-90% window held the truth 90-92% of the time. If the meat had no stall at all it held it only
  15-60%: the forecast now assumes a stall. From partway through the two real bare curves it held the finish
  in 5 of 6 tries and missed the sixth by 0.2 h, but the model was fitted to those curves.
  (40 cooks of each kind, Windows, Python 3.14.)
* Water and heat are conserved to rounding error. Halving the grid and the time step moves the finish by under
  0.2 h.

## What would improve it most

One unwrapped kamado cook, logging: center probe, a second probe about half an inch deep, grate-level air probe,
raw and cooked weight, length x width x height, and start temperature. One weighing partway through would say
directly how much water leaves during the stall. See "Picking this up" for how to add it.

Not modelled: butcher paper (a `Wrap` can be passed, but there is nothing to calibrate it on), bone, fat cap,
spritzing, uneven shape, pits over 350 F, boiling inside the meat, weather changes in air pressure.

## Picking this up

State on 2026-12-20: PR #89, a draft held until after the next test cook. Issue #88 is the checklist for that
cook. The app does not import the model.

Already tried, so there is no need to repeat it:

* **Bark alone**, and **bark with proteins that set over time**: neither makes an 8 lb center speed up again.
  Seam flow was needed.
* **Forcing a flatter 275 F stall through the constants**: needs about 100 times the permeability and makes the
  other cooks worse. The fix is probably a missing rule, not a better fit.
* **An explicit surface film**: it broke the heat and water balance and went unstable. It is now solved exactly at
  the end of each step; keep it that way.
* **Boosting evaporation near boiling under foil**: it made foiled cooks slower than bare ones. The boost now
  applies to bare meat only.
* **A butcher paper preset**: removed, because there was nothing to calibrate it on.

To add a logged cook:

1. Write down the model's prediction first, and compare before refitting anything. Note the cook's elevation
   and pass it as `elevation_ft`.
2. Add a `Trace` to `TRACES` in `shoulder_check.py`. `simulate_cook` treats every `Trace` as a pellet smoker and
   `curve` picks the fitted probe depth by weight, so a kamado cook needs both of those extended.
3. Run `shoulder_check --fit --loo`, then copy any new constants into `PORK`, `SMOKERS` and `WRAPS` by hand.
4. Update the tables here. The PDF is a snapshot and does not update itself; it predates the elevation input.

Synthetic cook logs are not evidence. Use only real cooks to fit or score the model.
