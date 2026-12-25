# Results: recognizing an oven change nobody logged

December 24, 2026. Windows 11, Python 3.14. Offline only: nothing in the app changed. `TEST_PLAN_OVEN.md` and the frozen settings were committed (`8ab9dd3`)
before any test seed was run, and have not changed since.

**Short answer: it works on simulated cooks, not yet on real ones.** Simulated, it catches 65% of unlogged oven changes (old check 8%) and names all
of them right. On the three real changes, already seen before the test, it said "oven" once. One mark fails: false alarms with lost packets, 12 of 195 where 9 are allowed.
Ten of those 12 are the old check's.

## Faults, no oven probe

Simulated cooks on fresh seeds: 155 in 3D, 40 in 2D. Faults that put a reading more than 3 F off, caught in time.

| Fault | Cases | Today's app | Drift sum | Old check | New check |
|---|---|---|---|---|---|
| **Oven change not logged** | 111 | 5% | 29% | 8% | **65%** (95% range 56 to 73) |
| Stuck probe | 195 | 34% | 90% | 94% | 94% |
| Two probes swapped | 88 | 81% | 86% | 98% | 98% |
| Put back in another spot | 147 | 82% | 84% | 97% | 97% |
| Slip of 14 to 25 F | 390 | 81% | 89% | 97% | 97% |

- The new check beats the old one by 48 to 66 points on oven changes (95% range). Half of the catches come within 22 minutes.
- **One probe: 49% of 35. Two probes: 72% of 76.**
- **Too small to see: 35 of 111 (32%).** Even a judge who knew the minute and the size would have less than an even chance by the deadline. The check
  caught 3 of those, and 69 of the other 76.
- If a reading ends up 3 to 6 F off, 23 of 60 are caught; 6 F or more, 49 of 51. Counting the changes that never put a reading 3 F off as well, 48% are caught.
- The probe faults score the same by design: the old check still raises them.

## Naming

| | One probe | Two probes | All |
|---|---|---|---|
| Oven changes caught and called an oven change | 17 of 17 | 55 of 55 | **72 of 72** |
| Probe faults caught and called an oven change | 0 of 295 | 1 of 495 | **1 of 790** |

One-probe cooks were expected to be a toss-up. They are not, for these faults: stuck, put back and slips of 10 minutes or less are all quicker than an oven change.
A slip that takes 20 to 40 minutes with one probe was not tested, and is the likely case for confusion.

## False alarms before the pull

| Cooks | Drift sum | Old check | New check |
|---|---|---|---|
| Real roasts, as logged | 0 of 4 | 0 of 4 | 0 of 4 (same check: they have an oven probe) |
| Simulated, as logged | 0 of 66 | 0 of 66 | 0 of 66 (same check) |
| Simulated, no oven probe | 8 of 195 | 0 of 195 | **0 of 195** |
| Simulated, lost packets, with an oven probe | 0 of 46 | 1 of 46 | 1 of 46 (same check) |
| Simulated, lost packets, no oven probe | 9 of 195 | **10 of 195** | **12 of 195** |
| Real roasts, no oven probe | 0 of 4 | 2 of 4 | **3 of 4** |

- **Lost packets with no oven probe was not tested in the first trial.** The old check alone is already just over 1 in 20 there. The longer look adds 2, and
  in 9 of the old check's 10 it gives both "the oven changed" and "a probe moved" under 5%, so it could be used to hold those back. Not tried.
- **A flaw in the naming rule, found here:** in 7 of those 10 it said "oven" only because that was the larger of two tiny chances. "Oven" should need P(oven changed)
  above, say, 50%. All 72 oven changes caught were above 90%, so this would not cost any. The rule was not changed after the test.
- The real false alarms: both tri-tips as before (69 and 70 min, called a probe), and now the pork at 111 min, two minutes before the pull, called an oven change. That oven
  did run 56 to 68 F over the log for about 20 minutes.

## Real roasts: not a fresh test

These were seen in the first trial and while building this one. One logged change and the oven probe were removed; the readings are real.

| Roast | Change | Old check | New check |
|---|---|---|---|
| Tri-tip 1 | +80 F at 42 min | missed | caught at 57 min, called the oven |
| Tri-tip 2 | +80 F at 42 min | caught at 65 min | caught at 65 min, **called a probe** |
| Pork | +40 F at 59 min | missed | **missed**; the longer look was sure a probe had moved |

- On both tri-tips the answer flips every few minutes between "oven" and "a probe moved", each at over 90%. A cook could not act on that.
- **Why:** the meat felt the real change 5 to 15 minutes sooner than the app's one-dimensional heat model says. A probe that may move in any way fits that better than an oven
  change of the wrong shape. Letting the effect come sooner was added before the freeze because of these roasts, and it did not cure them.
- The real probe faults (added by the script) are as with the old check: stuck 22 of 22, swapped 3 of 3, put back 14 of 15, slips 23 of 24. None was called an oven change.

## The marks

| Mark | Result |
|---|---|
| Oven changes: at least 31% caught | **Pass** (65%) |
| Oven changes: low end of the range above the old check | **Pass** (56% against 8%) |
| Stuck, swapped, put back, slips within 2 points of the old check | **Pass** (the same) |
| False alarms at most 1 in 20: as logged | **Pass** (0 of 66) |
| ... without an oven probe | **Pass** (0 of 195) |
| ... with lost packets, no oven probe, as planned | **Fail** (12 of 195, 6%; the old check 5%) |
| ... with lost packets, with an oven probe | **Pass** (1 of 46) |
| No false alarm on the real roasts as logged | **Pass** (0 of 4) |
| At least 80% of the oven changes caught are called that | **Pass** simulated (72 of 72); 1 of 2 on the real ones |
| At most 5% of the probe faults caught are called an oven change | **Pass** (1 of 790) |

## What made the difference

Two things, on tuning cooks. Judging all the readings since the start, not only the last 15 minutes; and a heat model error of limited size (about 1 F over half an hour).
The first trial's error grows without limit, to about 5 F over 45 minutes. With that, none of 21 tuning oven changes could be seen, even by a judge who knew when and how much. So the
first trial's guess about the shared slow error was right in kind.

## Not tested

- A fresh real roast with an unlogged oven change. There are only three real changes, from two days, and all had been seen.
- **How much the simulator flatters it.** The simulated meat is 3D and its oven differs from the app's in speed, offset and cycling, but its meat did not show the early response of the real roasts.
- The error's size leans on simulated cooks. Learned from the four real roasts alone it is wider, and on 111 tuning oven changes the catch fell from about 60% to 20%. (The plan says "about half as many"; a third is right.)
- Slips slower than 10 minutes against the oven explanation, an oven change and a probe fault together, a door left open, bone-in roasts, chicken, and the rest after the pull.

## Recommendation

**Leave it out of `trust.py` for now, and keep it on this branch.** The method is sound on simulated cooks, but on real meat it cannot yet tell the oven from the probe, and that
is the whole point of a name. Before trying again:

1. Get more real oven changes. Every roast logged with an oven probe and an oven change is a test: hide the probe and the log entry afterward. Five or more would do.
2. Find out why real meat responds sooner than the model. That matters to the app's forecast too.
3. Then fix the naming rule, let the longer look hold back the old check's lost-packet alarms, and test on new seeds.

## Run it again

The commands are in `TEST_PLAN_OVEN.md`. The test used 3D seeds 5000-5199 and 2D 9000-9039, with and without `--lost`. On a busy 16-core PC, 20 cooks with faults took about a minute.
