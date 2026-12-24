# Test plan: does the probe check catch faults it was not built for?

Written and committed before any of the four new faults was generated. The settings are frozen in `check.py`, `resting.py` and
`frozen.json`. Only normal cooks, slips and drops were used to choose them.

## What changed since the pilot, all on normal cooks, slips and drops

- All probes of a roast are judged together: one covariance, and each probe may have moved or not.
- A probe is judged only once the fit has seen it warm by 10 F. Before that, the forecast cannot know how deep the probe is. On harder
  3D simulated roasts this gave false alarms at 35 to 45 minutes. The cost: faults in the first 40 to 60 minutes are seen late.
- The depth of a probe is stepped by a full spread when its effect on the forecast is worked out. A small step at the middle has no effect.
- A minute's mean is centered on the minute, and a minute needs two packets. Lost packets gave false alarms without this.
- Kept from the pilot: off by more than 3 F, 90%, prior 1%, move size 15 F, fit 15 min behind, refit every 5 min.
- Drift sum: k 0.2, both ways. Its limits (2.0 F up, 2.5 F down) are the lowest that flag no real roast and at most 1 in 20 tuning cooks.

Known before the test: with the oven probe's readings taken away, both real tri-tips give a false alarm at 69 to 70 min. In the
rest, both tri-tips give one at 11 to 13 min.

## Methods compared

- **Bayesian check**: P(off by more than 3 F) above 90% for any probe.
- **Drift sum**: either sum over its limit for any probe.
- **Today's app**, any of: the moved-probe rule; a probe silent for over 3 min; "Readings fit the model poorly"; "Heating much faster
  than expected"; two probes over 5 F apart.

**Caught** means the method speaks up between the start of the fault and the deadline, at a minute when it says nothing on the same
cook without the fault. So a method gets no credit for a message that was up anyway, or for a cook it had already flagged. The check and the
drift sum stay up once raised, like the moved-probe rule. The other messages come and go. Naming the wrong probe still counts.

## The faults

| Fault | How it is made | Deadline |
|---|---|---|
| Stuck | The probe repeats its last value from the start on | 30 min |
| Swapped | The two probes' names are exchanged from the start on. Two-probe roasts only | 15 min |
| Oven | The oven is turned by 50, 75 or 100 F, up or down, and not logged. No oven probe. 3D simulation with the same seed. Real roasts: the oven probe and one logged change are removed, so the readings are real | 45 min |
| Put back | Out for 1 to 3 min, then in a spot 0.5 to 1.2 in from the middle (3D), or where the other probe is (real pork and beef). Half the time the probe sends counter-top readings while out, half the time nothing | 15 min |

- **Cases.** Real: every 20 min from minute 40, each probe. Simulated: one start per fault and cook, drawn evenly from minute 40 to near the pull,
  20 cooks from `sim.py` (seeds from 8000; stuck and swapped only) and 60 seeds of 3D roasts (from 2000; those under 75 min are left out).
- **Which count.** A fault counts if a reading is more than 3 F from what it would have been by the deadline. A real unlogged oven change counts if it was
  40 F or more (both tri-tips, the pork). All faults are reported too.
- Faults added to real logs are simulated faults.

## Pass

The check generalizes if both hold:

1. The mean of the four catch rates (each fault weighs the same) is higher than today's and higher than the drift sum's.
2. No false alarm on the four real roasts as logged, and at most 1 in 20 simulated cooks, for each of: as logged, no oven probe, lost packets.

The rate over all cases together is reported as a second view. If the two views disagree, that is said.

## The other marks

- **Slips of 14 to 25 F** over 0.5 to 10 min at random times. "Safe" is 12 F above the reading at the slip, and the meat itself never gets there. Wrong if the
  app would say "Reached" 8 min after the slip ends. Scored for today's rule, the check alone, and the check with today's rule kept inside.
  Mark: under 5% before the pull and in the rest; over 3 min or less no worse than today.
- **The 80% range** holds 75 to 85% of the real readings, as logged, with widths from other days.
- **The rest**: the real rests, and the 3D rests for 60 min. Chicken has no rest forecast, so it is not tested.
