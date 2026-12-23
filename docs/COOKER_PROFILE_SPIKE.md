# Oven model and oven detection: spike findings

Research for [#135](https://github.com/mshark1/roast-command/issues/135), 2026-12-23. The app does not use any of this.
Focus: predict how an oven's air will behave, and tell which oven is in use.

## Answer

- **Prediction works for the bottom oven.** On cooks the model had not seen, its error over the next hour of oven air was
  15.8 F, against 30.3 F for today's model (rms of 5-min means, average of three cooks).
- **The bottom oven heats hard after every new set point, even a lower one.** This is the largest effect in the data.
- **Detection looks possible but is not proven.** All three bottom cooks were recognised. The one top-oven radio run was
  not, because nobody changed its set point during the run.

## Data

| Run | Oven | Air readings |
|---|---|---|
| Calibration 2026-12-21 09:01 | bottom, empty | radio; hold lost to a gap |
| Top loin 2026-12-19, pork rib roast 2026-12-20, tri-tips 2026-12-22 | bottom (from the cook's memory) | radio |
| Calibration 2026-12-21 08:14 | top, empty | radio: door recovery, 11 min of hold, cooldown |
| Pork loin 2026-12-20 | top | 34 typed readings |

The typed readings are from a different thermometer or place: 36 F under the 350 F set point, when the radio probe the
next morning, with the dial still at +20, read about 20 F over. Only their shape is used. No probe was checked against a
reference (#47).

## What the bottom oven does

| Command | Air at the time | Peak over the new set point |
|---|---|---|
| cold to 190 | 65 | +6 |
| 190 **lowered** to 170 | 165 | +27 |
| 170 to 190 | 159 | +19 |
| 190 to 205 | 182 | +21 |
| roast in at 220 | 198 | +14 |
| 220 to 300 | 236 | +28 or more (door opened) |
| roast in at 335 | not known | +106 |
| cold to 350 | 152 | +105 |
| 335 to 375 | 343 | +107 |
| 375 **lowered** to 350 | 385 | +93 |
| to 500 for the sear | 366 | +90 |

The peak depends on the set point and hardly at all on where the air started. A door opening alone does not set it off.
So **stepping the temperature up in several steps is likely to make it worse in this oven**: each step above about 300 F
would add its own peak. A slow thermostat was tested as the other explanation and fits worse (table below).

The offset moved between runs, not only with the set point: about -22 F on 2026-12-19 and -2 to +7 F on the others. A
changed calibration dial would look like this, but nobody has confirmed one. The model therefore fits the offset from
each cook's own readings.

## The model

`roastcmd/oven_model.py`: element, air, walls and thermostat sensor, plus a boost after each command. Fitted with
`scripts/oven_model_fit.py`, always leaving out the cook it is scored on.

Every 10 min of an unseen cook, use the readings so far, then predict the next 60 min. Every model is told the set points
that were later dialed; none is told about doors. Error is rms in F:

| | Top loin | Pork rib roast | Tri-tips | Average |
|---|---|---|---|---|
| Today (`oven.py`, live offset) | 14.4 | 28.0 | 48.4 | 30.3 |
| Simple learned profile | 16.4 | 19.1 | 47.5 | 27.7 |
| Oven model, slow sensor instead of boost | 18.0 | 22.5 | 39.2 | 26.6 |
| **Oven model with boost** | 15.2 | 9.6 | 22.5 | **15.8** |

It is no better than today on the top loin. One reason: at a 200 F set point the fitted model peaks 53 F over, where the
real peaks near there were 6 to 27 F. The tri-tip numbers include the sear and its
unlogged doors. With no readings at all, as in a first forecast, the model is better on the pork (10.5 against 37.6) and
tri-tips (18.6 against 44.5) and worse on the top loin (24.1 against 16.6), because of that day's offset.

## Which oven is it?

Two clues separate the ovens in these logs:

1. **The boost.** The top oven's typed log has two raised set points and one lowered, to 310, 250 and 350 F, and none is
   followed by a peak. The bottom oven peaked 90 F or more after every command from 335 F up.
2. **The cycle while holding near 350 F.** Top: 2.2 to 2.4 min, about 5.5 F from low to high. Bottom: 2.6 to 3.4 min,
   about 8 F. It must be compared at the same temperature, as cycles are longer at low heat (bottom: 6 to 7 min at
   205 F). The top oven was empty and the bottom one held a roast, which may explain part of the difference.

Offset and cooling rate do not help: the offset moves from run to run, and one oven's cooling varies more than the two
ovens differ.

`scripts/oven_detect_check.py` asks which oven's model better explains the start of a run (miss in F, bottom / top):

| Run | 15 min | 30 min | 60 min |
|---|---|---|---|
| Top loin (bottom) | 22.7 / 36.8, right | 18.6 / 38.4, right | 16.6 / 39.2, right |
| Pork rib roast (bottom) | 4.1 / 27.2, right | 4.4 / 21.3, right | 3.3 / 15.1, right |
| Tri-tips (bottom) | 15.2 / 21.4, right | 20.6 / 31.3, right | 20.2 / 33.1, right |
| Calibration (top) | 3.2 / 4.6, **wrong** | 4.8 / 23.6, **wrong** | 13.9 / 29.2, **wrong** |

The three right answers are weaker than they look. The top model rests mostly on one typed log, so part of what is being
recognised may be the thermometer. The wrong one had no set point change, and its top model came from the typed log alone.
There is no "unknown oven" answer yet.

## Limits

One house, four bottom runs, almost no top-oven data. The boost rule was found by looking at these same cooks, so leaving
one out does not fully protect the scores; a new cook is the fair test. Windows 11, Python 3.14; macOS not tested.

## Next

1. **A top-oven radio run, about 75 min, empty:** cold to 350 F, hold 30 min; lower to 325 F, 15 min; raise to 375 F,
   15 min; off, 15 min. Log each set point and the dial. This gives the first real top model and a fair detection test.
2. Record the oven with each cook. This is the label everything here depends on.
3. Then: an "unknown" answer, and the bottom model behind `oven.air_series`, with the backtest before and after.
