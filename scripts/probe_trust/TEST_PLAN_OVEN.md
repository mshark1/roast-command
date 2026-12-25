# Test plan: can the check recognize an oven change nobody logged?

Written and committed before any test seed was run. The settings are frozen in `oven_check.py` and `frozen_oven.json`. The old check
(`check.py`, `frozen.json`) is not changed.

## The new check, only for a roast without an oven probe

- **The old check still raises "this probe is off"**, as before. Nothing about it changes.
- **A second, longer look raises "the oven changed"** when P(oven changed) is above 90%. It judges all the readings since the roast went in, minute by minute,
  and compares three explanations: all in place, one or more probes moved, the oven was set 30 to 120 F higher or lower at some minute (every 5 min
  since the start). The app's oven and heat models give what each probe would then read.
- **The name.** Whichever of the two speaks up first, the longer look says which is more likely at that minute: the oven or a probe.
- With an oven probe the new part is off, so the result is the old check's.

## What was chosen on the tuning cooks (3D seeds 400-514, normal and faulty) and the real roasts already seen

- Chance beforehand of an unlogged oven change 1%, the same as for a moved probe. Typical size 60 F.
- The heat model's own error is a slow one of limited size, about 1 F over half an hour, plus a small steady one. The old check's error grows without limit,
  which over 45 minutes hides an oven change. It was learned from normal cooks: the real roasts of other days and 3D seeds 400-424, no oven probe.
  Learned from the real roasts alone it is wider (1.5 F), and about half as many oven changes are caught.
- The longer look's own P(a probe is off) is not used as an alarm. It flagged the real tri-tips at 53 min and added nothing on simulated cooks.
- The oven's effect may come as at a spot up to 0.3 of the radius nearer the surface. All three real oven changes reached the probe 5 to 15 min sooner than the
  app's round model says.
- On tuning seeds 425-514 (78 cooks, 51 oven changes that matter): 65% caught, old check 10%, drift sum 31%, 1 false alarm. No probe fault was called an oven change.

Known before the test, real roasts without an oven probe: the old check's false alarms on both tri-tips stay (69-70 min), and the new part adds one
on the pork at 111 min. With the logged change removed, the name on the tri-tips and the pork goes back and forth, and is mostly wrong.

## The test

- **Seeds not used before:** 3D 5000-5199 and 2D 9000-9039, no oven probe. If fewer than 100 oven changes matter, 5200-5249 are added.
- **Faults:** as in `TEST_PLAN.md`, each made once per cook: oven change (3D), stuck, swapped (two probes), put back (3D), and two slips of 14 to 25 F over 0.5 to
  10 min. A slip has until 8 min after it ends. The rest keep their deadlines (oven 45 min, stuck 30, swapped and put back 15).
- **Counting:** a fault matters if a reading is more than 3 F off by the deadline. Caught means a method speaks up in time and had not on the same cook without the fault.
- **False alarms:** the same cooks without faults; again with lost packets and no oven probe; and with an oven probe (`trial.py clean --seeds 3000`: 3D 5000-5059, 2D
  11000-11019, and the real roasts as logged).
- **Too small to see:** the share of oven changes that a judge who knew the minute and the size would have less than an even chance of calling by the deadline.

## Pass marks

1. Oven changes: at least 31% caught, and the low end of the 95% range (bootstrap over cooks) of the new check above the old check's rate on the same cooks.
2. Stuck, swapped, put back and slips: each within 2 points of the old check.
3. False alarms: at most 1 in 20 simulated cooks as logged, without an oven probe, and with lost packets. None on the real roasts as logged.
4. Naming: at least 80% of the oven changes caught are called an oven change; at most 5% of the probe faults caught are. One-probe and two-probe cooks are shown apart.

## Run it

```
PYTHONPATH=. py -3.14 scripts/probe_trust/oven_trial.py <cooks folder> freeze                # tuning only; makes frozen_oven.json
PYTHONPATH=. py -3.14 scripts/probe_trust/oven_trial.py - run --from 5000 --count 30 --from2d 9000 --count2d 6 --out a.json    # add --lost for lost packets
PYTHONPATH=. py -3.14 scripts/probe_trust/oven_trial.py <cooks folder> real --out real.json
PYTHONPATH=. py -3.14 scripts/probe_trust/oven_trial.py - score a.json real.json
```
