# Notes

Run `py -3.14 simulate.py` for every cook, and `py -3.14 -m pytest tests` for the tests.

## Physics
- **Food** is a solid cylinder, or a hollow one for the chicken. Heat conduction is solved in radius and length, on cells of about 3 mm, with explicit steps of at most 2 s.
- **Surface**: convection, radiation from the oven walls, and evaporation. Evaporation follows the vapor pressure of water at the surface, times a wetness between 0 and 1.
- **Oven**: heavy walls and light air, a thermostat that cycles, and heat lost to the room and through the open door. Steam builds up inside and leaves by a vent. This matters when the oven is off and shut.
- **Counter**: 70 F still air. Loose foil cuts losses.
- **Before cooking**: food with `"starts_in": "fridge"` stays at its start temperature until it goes in the oven. A cooker with `"starts_off": true` starts at room temperature and unlit, until `oven_on`. Without these, food starts on the counter and the oven starts hot.
- **Thermometers** show the temperature at their tip, plus lag, error, seeded noise and rounding to 1 F. Actions with `decided_by` are tested against the display, not the true temperature.
- **Safety and doneness** use the slowest-heating point: every part of the meat must reach the target at some time. The `coldest` column is the coldest point at that minute. During a rest that is often a corner that was cooked long before, so it can fall while the middle still rises.
- **Warm when served**: the rule `coldest_at_serving_at_least` compares the coldest point at the minute of serving with `f`.
- **Kept warm** (the `kept_warm` check) uses the true coldest point, every minute from a given time until serving. That is often the surface or a corner, not the middle.

## Main values
| Value | Used | Why |
|---|---|---|
| Conductivity | 0.43 to 0.47 W/mK | Raw meat; lower with more fat |
| Heat capacity | 3100 to 3400 J/kgK | Same |
| Convection | 7 oven, 5 counter, W/m2K | Still air |
| Surface wetness | 0.2 to 0.3 | Tuned. Gives 10 to 21% water loss; the most is in roasts that stay in too long or are kept warm |
| Oven walls, heat loss | 15 kJ/K, 5 W/K | Cools with a time constant near 50 minutes |
| Oven vent | 1.5 L/s hot | A guess. It slows as the oven cools |

These come from general knowledge, not from measurements. Each script lists its own under `assumptions`.

## Unexplained effects
Story readings always win. If physics cannot meet one, the simulator adds a hidden heat loss (or gain) of unknown cause.
- **Where**: each point loses heat in proportion to how far it is above the coldest point in the food at the start. So the hot outer meat loses most, and nothing can fall below that coldest point. A gain works the same way, from the hottest point.
- **When**: it grows smoothly over the first 15% of the period and then fades to nothing at the reading.
- **Size**: found by trying the stretch again until the thermometer, without noise, shows the story's number. After that, only ordinary physics.
- The energy check counts it. `simulate(..., physics_only=True)` leaves it out.

## Limits
- Real shapes, bones, fat, stuffing, pans and oven hot spots are left out. So are changes in meat as it cooks.
- Wetness stays constant, so there is no real crust. Surface temperatures are the least certain output.
- `cooker_set_f` is blank when the oven is off, whatever the cook believes.
- Side dishes and beans are not simulated. The beans check uses timing only.
- "Knows" and "tells" checks look for a marked action in the script. They test the script's logic, not a real person.
- Medium-rare beef is below the 145 F usually advised for whole beef.
