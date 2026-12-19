# Pork shoulder and the stall (experimental)

**Status: research code, not used by the app, and not yet a working stall model.** With the shipped
constants the center slows down but never speeds up again, and a two-constant formula with no water
in it fits the available cooks better. Read "Accuracy" before using any number from it.

**Not a food-safety tool.** An 8 lb shoulder at 235 F is modelled to take about 6 hours to reach
140 F at the center. Boned, tied, injected or probed meat can carry bacteria inside. Follow
current USDA guidance and check with a thermometer you trust.

`roastcmd/shoulder.py` models an unwrapped pork shoulder in a smoker. It is not connected to the
engine, the planner or the dashboard yet. Try it:

```
python -m roastcmd.shoulder_check          # model and a no-water baseline against published cooks
python -m roastcmd.shoulder_check --fit    # recalibrate, with leave-one-out errors (about a minute)
python -m roastcmd.shoulder_check --window # does the forecast window hold the truth? (minutes)
```

```python
from roastcmd.shoulder import SMOKERS, forecast, simulate
simulate(8, 235, SMOKERS["kamado"]).hours_to(195)
forecast(8, 235, SMOKERS["kamado"], [(2, 72), (4, 115), (6, 138)], target_f=203)
```

## Why there is a stall

At the surface, heat from the pit = heat conducted inward + water evaporated x latent heat. When
evaporation takes nearly all of it, the center stops climbing.

The stall is not simply the wet-bulb temperature. A fully wet surface in a 225 F pit with a 60 F
dew point settles near 120 F, well under the 150-170 F where shoulders stall. The surface has to be
partly dry, so what matters is how fast the meat can deliver water to it. Heated proteins let go of
water and squeeze it outward, and as the outside dries into bark the flow chokes. In a real stall the
center then climbs again.

The equations can do that, but the shipped constants do not. Center heating rate, 8 lb, kamado, 235 F:

| Core | 135 F | 145 F | 155 F | 165 F | 175 F | 185 F | 195 F |
|---|---|---|---|---|---|---|---|
| Shipped constants, F/h | 9.0 | 7.1 | 6.7 | 6.5 | 5.9 | 4.8 | 3.5 |
| Permeability x3, `dry_exp` 1, F/h | 2.2 | 2.0 | 4.5 | 6.9 | 7.7 | 7.5 | 6.5 |

The second row looks like a stall, but it misses the published cooks by 29 F on average and loses
58% of the weight, so it is not a better answer. `test_shipped_constants_stall_and_recover` is marked
as an expected failure until this is resolved.

| Part | Basis |
|---|---|
| Water the meat can hold at each temperature | van der Sman's curve, refitted to [shoulder weighed after 24 h at 57-74 C](https://stefangourmet.com/2020/09/08/pork-neck-or-pork-shoulder-sous-vide-temperature-experiment) (one piece per temperature; 3 points of the loss assumed to be fat and gelatin). Above 165 F it is extrapolated |
| Squeezing: Darcy flow, stiffness 12 to 83 kPa | [Feyissa thesis](https://www.food.dtu.dk/-/media/institutter/foedevareinstituttet/publikationer/pub-2011/ph-d-afhandling_aberham-feyissa.pdf), ch. 5 |
| Permeability 1.7e-16 m2 | Calibrated. Above the 1e-17 to 1e-16 a [steak model](https://arxiv.org/pdf/1908.10787v1) adopts; that paper quotes 1e-19 to 1e-17 for food tissue and up to 1e-15 for ground beef |
| Flow choking as tissue dries | Corey relative permeability; exponent calibrated |
| Radiation | Effective emissivity 0.9, a guess. It matters: 0.6 moves the finish from 18.4 to 24.2 h |
| Evaporation | Heat/mass transfer analogy |
| Pit humidity | Hardly affects the finish. Balance of room air, fuel water, water pan and the meat's steam against airflow |

## Smokers

A smoker is described by airflow, convection at the meat, fuel water and water pan. These are
estimates, not measurements. Modelled 8 lb shoulder at 235 F (grate, not dome):

| | 145 to 180 F | to 195 F | to 203 F |
|---|---|---|---|
| Kamado, kettle, bullet, electric | 5.5 h | 16 h | 18 h |
| Pellet | 4.0 h | 13 h | 15 h |
| Offset | 3.6 h | 12 h | 14 h |

The difference comes from air speed at the meat (`h_conv`). Pit humidity does not separate them: a
room dew point of 0 or 70 F, or five times the airflow, moves the finish by under 0.05 h. A pit error
matters far more: to 203 F takes 24.9 h at 225 F, 18.4 h at 235 F and 13.3 h at 250 F.

The shipped `perm`, `perm_raw_ratio` and `dry_exp` (1.7e-16, 0.3, 1.95) were rounded by hand from an
early fit. `--fit` now returns 1.3e-16, 0.29 and 1.8 with convection x0.92, which is no better supported.

## Accuracy

Six published cooks, 11 readings. They are home logs: lid thermometers, hand-held probes in several
spots, and some start temperatures, weights and end temperatures assumed.

| Mean error, 11 readings | Fitted to all | Each cook left out |
|---|---|---|
| This model, as shipped | 7.8 F | |
| This model, refitted | 7.4 F | 8.2 F |
| Baseline: exponential lag toward 33 F below the pit, time ~ weight^(2/3) | 5.2 F | 7.4 F |

* **These cooks do not support the extra physics.** They have one to three readings each, all late, so
  they cannot show a stall. The baseline has two fitted constants and no water.
* Five of the six cooks are on one bullet smoker and none is a kamado. Egg owners report 12-14 h for
  8 lb at a 250 F dome, quicker than this model at 235 F. Some sources give only "170s" or "180s".
* `forecast` fits size, permeability, convection, emissivity and a pit offset, then adds model error.
  On synthetic cooks with different physics and a pit reading off by 12 F (1 sd), its 10-90% window
  held the truth 85-92% of the time, except 68% for no-water cooks forecast from 175 F (40 cooks of
  each kind, Windows, Python 3.14). Synthetic cooks only; real coverage is unknown.
* On the three real cooks with more than one reading, correcting with the first one did not improve
  the later ones.
* The center keeps nearly all its raw moisture even at 200 F. Real pork does not.
* Water is conserved exactly. Heat is off by 1.4% at 235 F and 4% at 350 F (time-step error), so
  hotter pits are refused.

## What would improve it most

Recalibration is on hold until there is a continuous core trace. One unwrapped kamado cook, logging:
center probe, a second probe about half an inch deep, grate-level
air probe, raw and cooked weight, length x width x height, and start temperature. One weighing partway
through would separate "wet surface" from "slow water" directly.

Not modelled: wrapping, bone, fat cap, spritzing, uneven shape.
