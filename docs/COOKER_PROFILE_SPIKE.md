# Oven model and oven detection: spike findings

Research for [#135](https://github.com/mshark1/roast-command/issues/135), 2026-12-23. The app does not use any of this.
Focus: predict how an oven's air will behave, and tell which oven is in use.

## Answer

- **The two ovens behave very differently.** After every new set point, even a lower one, the bottom oven heats far past
  it: 67 to 107 F over at 325 F and up. The top oven stays within 18 F.
- **Prediction works.** Models made before the two-oven test were scored on it untouched. Next hour of air, rms: bottom
  13.2 F against 30.3 F for today's `oven.py`; top 8.4 F against 10.7 F.
- **Detection works on what we have:** 6 of 7 radio runs right, none wrong, 1 "unknown", each judged without its own data.
  The rules were adjusted on these same runs, so new runs are the real test.

## Data

| Run | Oven | Air readings |
|---|---|---|
| Two-oven test 2026-12-23 | both, empty, at the same time | radio, TP-08S, one probe each |
| Calibration 2026-12-21 08:14 | top, empty | radio, TP-07S |
| Calibration 2026-12-21 09:01 | bottom, empty | radio, TP-07S; hold lost to a gap |
| Top loin 2026-12-19, pork rib roast 2026-12-20, tri-tips 2026-12-22 | bottom (from the cook's memory) | radio, TP-07S |

Left out: the pork loin of 2026-12-20 (top oven, 34 typed readings). It disagrees with the radio probe by about 55 F, and
an earlier detector that relied on it called both ovens "bottom" in the two-oven test.

**Two corrections to the two-oven test,** made in copies (`oven-cal_2026-12-23_094117_*`); the originals are kept:

1. The probes were swapped. The logged top door shows only in the probe filed as bottom, and the other way round. The
   overshoots agree with the 2026-12-21 runs once swapped.
2. The bottom oven's 350 F was tapped 14 min late. It is placed at 10:02, as noted during the run.

## Two-oven test, side by side

| | Top | Bottom |
|---|---|---|
| Cold to 225 F, first peak | +8 | +78 |
| 225 to 350 F | +18 | +84 |
| 350 **lowered** to 325 F | no rise, just cooled | **+67** |
| 325 to 375 F | +12 | +84 |
| Time more than 10 F over, per command | 0 to 3 min | 11 to 14 min |
| Settled mean, minus set point | +2 to +7 F | -4 to -5 F |
| Cycle while holding 325 / 350 / 375 F | 3.1 / 2.3 / 2.4 to 2.7 min | 3.7 / 3.4 / 3.2 min |
| Door open about 35 s, air lost | 12% | 38% |
| Cooling time constant after off | 50 min | 44 min |

Both ovens now settle within about 7 F of the set point. On 2026-12-19 the bottom oven settled about 21 F low. Its
calibration may have been moved up and back to zero since; the cause is not known.

**Heat passing between the ovens could not be measured.** Apart from the doors, both ovens were changed at nearly the
same times.

**Stepping the temperature up will not avoid the peak in the bottom oven:** each new set point starts another. What might
work, untested: dial the final temperature once and wait about 20 min before the roast goes in.

## The models

`roastcmd/oven_model.py`: element, air, walls and thermostat sensor, plus a boost after each command. Fitted by
`scripts/oven_model_fit.py`, scored by `scripts/oven_rolling_check.py`. Every 10 min of a bottom-oven run the model was
not fitted to, it uses the readings so far and predicts the next 60 min. All models are told later set points, none is
told about doors. Rms in F:

| | Top loin | Pork rib roast | Tri-tips | Two-oven test | Average |
|---|---|---|---|---|---|
| Today (`oven.py`, live offset) | 14.4 | 28.0 | 48.4 | 30.3 | 30.3 |
| Simple learned profile | 16.6 | 12.4 | 43.2 | 28.5 | 25.1 |
| Oven model, slow sensor instead of boost | 15.1 | 24.0 | 36.9 | 19.7 | 23.9 |
| **Oven model with boost** | 14.7 | 8.4 | 22.9 | 13.2 | **14.8** |

There is no gain on the top loin. Low heat is the weak spot: near 200 F the bottom oven peaked 6 to 27 F over with a roast
in it and 78 F over when empty, and one boost value cannot fit both. The top oven's fitted boost is 6 to 7 F, against 38
to 73 F for the bottom.

## Detection

`roastcmd/oven_detect.py` compares two things with each oven's earlier runs near the same set point: the overshoot after
a command, and the cycle time while holding. It answers "unknown" when no oven fits or two fit about equally.
`scripts/oven_detect_runs.py`:

| Run | Oven | 15 min | 30 min | 60 min | Whole run |
|---|---|---|---|---|---|
| Top loin | bottom | unknown | right | right | right |
| Pork rib roast | bottom | right | right | right | right |
| Tri-tips | bottom | right | unknown | unknown | unknown |
| Calibration 2026-12-21 | bottom | right | right | right | right |
| Two-oven test | bottom | unknown | unknown | unknown | right |
| Calibration 2026-12-21 | top | unknown | right | right | right |
| Two-oven test | top | unknown | unknown | right | right |

It is quick and sure at 325 F and up. At low heat it is weak: each two-oven run is the only one of its kind near 225 F, so
holding it out leaves nothing similar to compare. Doors opened during a climb (tri-tips) also hide the clue.

## Limits

One house, two ovens, two top-oven runs, both empty. The probes were not checked against a reference (#47), and the
newest run used a different probe model. The oven used for each cook is from memory, though the pork rib roast and the
high-heat part of the tri-tips match the bottom oven. Windows 11, Python 3.14; macOS not tested.

## Next

1. Record the oven with each cook, and suggest it from the readings for the user to confirm.
2. A real cook in the top oven with a radio air probe.
3. Put the oven model behind `oven.air_series` for a known oven, with the backtest before and after.
