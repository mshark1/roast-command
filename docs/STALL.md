# Pork shoulder and the stall

`roastcmd/shoulder.py` models an unwrapped pork shoulder in a smoker. It is not connected to the
engine, the planner or the dashboard yet. Try it:

```
python -m roastcmd.shoulder_check          # model against published cooks
python -m roastcmd.shoulder_check --fit    # recalibrate, with leave-one-out errors (about a minute)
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
water and squeeze it outward. As the outside dries into bark the flow chokes, and the center climbs
again. The model is never told that a stall exists or when it ends.

| Part | Basis |
|---|---|
| Water the meat can hold at each temperature | van der Sman's curve, refitted to [shoulder weighed after 24 h at 57-74 C](https://stefangourmet.com/2020/09/08/pork-neck-or-pork-shoulder-sous-vide-temperature-experiment) (one piece per temperature) |
| Squeezing: Darcy flow, stiffness 12 to 83 kPa | [Feyissa thesis](https://www.food.dtu.dk/-/media/institutter/foedevareinstituttet/publikationer/pub-2011/ph-d-afhandling_aberham-feyissa.pdf), ch. 5 |
| Permeability 1.7e-16 m2 | Calibrated. Published values span 1e-19 to 1e-15 ([steak model](https://arxiv.org/pdf/1908.10787v1)) |
| Flow choking as tissue dries | Corey relative permeability; exponent calibrated |
| Evaporation | Heat/mass transfer analogy |
| Pit humidity | Balance of room air, fuel water, water pan and the meat's steam against airflow |

## Smokers

A smoker is described by airflow, convection at the meat, fuel water and water pan. These are
estimates, not measurements. Modelled 8 lb shoulder at 235 F (grate, not dome):

| | 145 to 180 F | to 195 F | to 203 F |
|---|---|---|---|
| Kamado, kettle, bullet, electric | 5.5 h | 16 h | 18 h |
| Pellet | 4.0 h | 13 h | 15 h |
| Offset | 3.6 h | 12 h | 14 h |

The difference comes from air speed at the meat. Pit humidity changes the first few hours but
hardly changes the finish.

## Accuracy

Six published cooks, 11 readings. They are home logs: lid thermometers, hand-held probes in several
spots, and some start temperatures, weights and end temperatures assumed.

* Mean error 7.8 F, or 8.2 F with each cook predicted by a model fitted without it. Late in a cook
  that is roughly 1.5-2 h.
* Five of the six cooks are on one bullet smoker. **None is a kamado.** Egg owners report 12-14 h for
  8 lb at a 250 F dome, which is quicker than this model says, so it may run slow there.
* `forecast` corrects the model with probe readings. It works on simulated cooks, but in the three
  real cooks with more than one reading, correcting with the first did not improve the later ones.
* The modelled stall ends too fast: between 165 and 185 F real meat climbs more slowly.
* `PRIOR_SD` in `forecast` is judgement, so its 10-90% window is not validated.

## What would improve it most

One unwrapped kamado cook, logging: center probe, a second probe about half an inch deep, grate-level
air probe, raw and cooked weight, length x width x height, and start temperature. One weighing partway
through would separate "wet surface" from "slow water" directly.

Not modelled: wrapping, bone, fat cap, spritzing, uneven shape.
