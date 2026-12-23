# Cooker profile: spike findings

Research for [#135](https://github.com/mshark1/roast-command/issues/135), 2026-12-23. The app does not use any of
this yet. Code: `roastcmd/cooker_profile.py` (measures a run, learns a profile, predicts the air) and
`scripts/cooker_profile_check.py` (the comparison below).

## Answer

A learned profile is worth building, and **overshoot is the part that matters most**. Predicting each of three real
cooks from the other runs, the pull-time error that comes from the oven fell from 7.3 to 3.8 min on average.
The **offset should not be carried from one run to another yet**: adding it put the error back to 6.9 min.
There is not enough labelled data to say whether **auto-detect** can work.

## Data

All local logs from one ThermoPro TP07S/TP11 air probe, one reading every 12 s, not checked against a reference (#47).

| Run | Oven | What it adds |
|---|---|---|
| Calibration 2026-12-21 08:14 | top, empty | short hold, cooldown |
| Calibration 2026-12-21 09:01 | bottom, empty | cold preheat, cooldown; hold lost to a radio gap |
| Top loin, 2026-12-19 | not recorded | cold start, four set points from 170 to 205 F |
| Pork rib roast, 2026-12-20 | not recorded | 335, 375 and 350 F |
| Tri-tips, 2026-12-22 | not recorded | 220, 300 and 500 F, many door openings |

Left out: the pork loin of 2026-12-20 (typed readings, too sparse), and air readings taken after the probe came out
with the roast.

## What the ovens did

**Overshoot follows the set point, not the size of the step.**

| Set point | Step | Peak over the set point | Command to peak |
|---|---|---|---|
| 190 F | 65 to 190 (cold) | +6 | 11.3 min |
| 190 F | 159 to 190 | +19 | 4.7 min |
| 205 F | 182 to 205 | +21 | 3.8 min |
| 220 F | roast in | +14 | 8.1 min |
| 300 F | 236 to 300 | +28 or more (door opened) | |
| 335 F | roast in | +106 | 5.2 min |
| 350 F | 152 to 350 | +105 | 9.2 min |
| 375 F | 343 to 375 | +107 | 6.8 min |
| 500 F | sear preheat | +90 | 8.0 min |

Once settled, the pork cook's oven held within about 4 F on a 3 min cycle, yet a 32 F step sent it 107 F over. A slow
thermostat would not do both. The likely explanation is a separate preheat mode that runs after each new set point;
that is inferred, not confirmed.

This matters for the idea of **stepping the temperature up** to avoid the overshoot. If every step starts a preheat,
steps above about 300 F would each overshoot. The one small, hot step we have (343 to 375 F) points that way.

**Cooling is not one constant.** Cooldowns that began above 340 F had time constants of 34 to 46 min; those near 200 F with
the top loin in the oven had 44 to 68 min. The two empty ovens measured 36 and 42 min. Two late tri-tip stretches below
180 F gave 37 and 82 min and are too short or disturbed to trust. `oven.py` uses 60.

**The offset moves with the set point and the run:** -21 F at 205, +9 at 220, +5 at 300, +10 at 335, +20 and +2 at 350.
The top oven's dial was at +20 until 2026-12-21, and a set point changed on the oven but not in the app would look the
same, so some of this may not be the oven at all.

**Heating** ran at 13 to 34 F/min, slower at low set points. `oven.py` uses 12.

**Doors** took 11 to 31% of (air minus room). `oven.py` uses 30%. Most openings were not logged.

## Does a profile predict better?

Leave one cook out: learn from every other run, then predict the cook's air from its commands alone, as the first
forecast must. Pull error is the same roast model run on predicted and on measured air, so only the oven's part is
left. Negative is too early.

| | Top loin | Pork rib roast | Tri-tip | Average size |
|---|---|---|---|---|
| Today | -9.1 min | +8.9 | +4.0 | 7.3 |
| Overshoot only | -9.4 | -0.5 | +2.3 | 4.0 |
| Overshoot, heating, cooling, door | -10.9 | +0.5 | 0.0 | **3.8** |
| All of that and offset | -18.3 | +0.1 | +2.3 | 6.9 |

Average air error (rms) was 28 F today and 22 F with overshoot, heating, cooling and door. The order is the same with the
roast model's surface heat at 8, 10 or 14.

The top loin got slightly worse: its error is the -21 F offset, which no other run predicted. In the app the live offset
fit would correct that once readings arrive.

**Limits:** three cooks, one house. The runs mix two ovens because the cooks do not record which one they used, so this
tests "ovens like these", not a true per-cooker profile. The variants were compared on the same three cooks.
macOS was not tested; these numbers are from Windows 11, Python 3.14.

## Suggested changes to #135

1. Make overshoot a first-class parameter, stored per set point (or band), with the time spent over.
2. Store cooling and heating by temperature band rather than as one number.
3. Keep the offset live and per cook for now. Record the dial setting with a profile, and start a new one if it changes.
4. Drop cycle period as a detection clue: it shortens as the oven gets hotter (6.6 min at 205 F, 2.3 to 3 min at 300 F
   and up), so it says more about the set point than the oven.
5. Move auto-detect to a later issue. Ask which cooker is in use; those labels are what detection needs to be tested.
6. The measuring code must handle what these logs contain: unlogged doors, gaps, the probe leaving with the roast,
   and a probe warming up in a hot oven, which looks like an oven climbing at 78 F/min.

## Next run that would settle the most

One empty oven, about 2.5 h, every set point logged as it is pressed, and the oven named:

1. Cold to 225 F, hold 25 min.
2. To 325 F in one step, hold 25 min.
3. To 350 F, then 375 F, 20 min each. If both small steps overshoot by about 100 F, stepping up does not help.
4. Door open 30 s, hold 10 min.
5. Off, keep logging 40 min.

The same run on the second oven would show whether the two can be told apart.
