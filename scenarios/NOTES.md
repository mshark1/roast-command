# Notes

Run `py -3.14 simulate.py` for every cook, and `py -3.14 -m pytest tests` for the tests.

## Physics
- **Food** is a solid cylinder, or a hollow one for the chicken. Heat conduction is solved in radius and length, on cells of about 3 mm, with explicit steps of at most 2 s.
- **Surface**: convection, radiation from the oven walls, and evaporation. Evaporation follows the vapour pressure of water at the surface, times a wetness between 0 and 1.
- **Oven**: heavy walls and light air, a thermostat that cycles, and heat lost to the room and through the open door. Steam builds up inside and leaves by a vent. This matters when the oven is off and shut.
- **Counter**: 70 F still air. Loose foil cuts losses.
- **Thermometers** show the temperature at their tip, plus lag, error, seeded noise and rounding to 1 F. Actions with `decided_by` are tested against the display, not the true temperature.
- **Safety and doneness** use the slowest-heating point: every part of the meat must reach the target at some time. The `coldest` column is the coldest point at that minute. During a rest that is often a corner that was cooked long before, so it can fall while the middle still rises.

## Main values
| Value | Used | Why |
|---|---|---|
| Conductivity | 0.43 to 0.47 W/mK | Raw meat; lower with more fat |
| Heat capacity | 3100 to 3400 J/kgK | Same |
| Convection | 7 oven, 5 counter, W/m2K | Still air |
| Surface wetness | 0.2 to 0.3 | Tuned. Gives 11 to 16% water loss, a normal amount |
| Oven walls, heat loss | 15 kJ/K, 5 W/K | Cools with a time constant near 50 minutes |
| Oven vent | 1.5 L/s hot | A guess. It slows as the oven cools |

These come from general knowledge, not from measurements. Each script lists its own under `assumptions`.

## Findings
- **Story 176, 93 F at 4:50 does not fit.** The simulation gives about 120 F, and the anchor is left failing. A one-off sweep of 864 cases (not kept here) found nothing below 102 F.
- **Story 168**: taking the pork out at 5:32 leaves it only just unsafe. Do not read much into the margin.

## Limits
- Real shapes, bones, fat, stuffing, pans and oven hot spots are left out. So are changes in meat as it cooks.
- Wetness stays constant, so there is no real crust. Surface temperatures are the least certain output.
- `cooker_set_f` is blank when the oven is off, whatever the cook believes.
- Side dishes and beans are not simulated. The beans check uses timing only.
- "Knows" and "tells" checks look for a marked action in the script. They test the script's logic, not a real person.
- Medium-rare beef is below the 145 F usually advised for whole beef.
