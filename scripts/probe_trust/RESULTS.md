# Results: the probe check does not generalize to every fault

December 24, 2026. Windows 11, Python 3.14, from `master` at `5778115`. Offline only: nothing in the app changed. `TEST_PLAN.md` was committed
(`751e7ae`) before any new fault was generated, and the settings have not changed since.

**Short answer: no.** The Bayesian check is the best of the three at faults of the *probe* (stuck, swapped, put back elsewhere), but it hardly sees an
oven change that nobody logged. Over the four faults together it does not beat the drift sum.

## The four new faults

Share caught in time, for faults that put a reading more than 3 F off. Four sets of simulated cooks, plus the real roasts with faults added.

| Fault | Cases | Today's app | Drift sum | Bayesian check |
|---|---|---|---|---|
| Stuck probe | 303 | 39% | 90% | **93%** |
| Two probes swapped | 139 | 74% | 89% | **93%** |
| Put back in another spot | 208 | 85% | 87% | **96%** |
| Oven change not logged, no oven probe | 127 | 7% | **31%** | 7% |
| **Mean of the four** | | 51% | **74%** | 72% |
| All cases together | 777 | 52% | 79% | 80% |

- **The planned run alone was a pass by one point** (76% against 75%). I then repeated it on three fresh seed sets, a step the plan did not have, because one point is too
  close to call. The check lost the mean in the pooled result. The 95% range for check minus drift sum is -4.9 to +1.3 points, so they are about level.
  Against today's app it is 18 to 24 points better.
- **Why the oven change is missed.** It moves the middle of the roast slowly, and the check's forecast already allows for a slow error that all probes share. That
  allowance was learned from real roasts, and it is also what keeps false alarms down.
- **Real roasts only** (one run): stuck 22 of 22, swapped 3 of 3, put back 16 of 16, unlogged oven 1 of 3 (drift sum 2 of 3, today 0 of 3).

## False alarms before the pull

| Cooks | Today: moved probe or poor fit | Drift sum | Bayesian check |
|---|---|---|---|
| Real roasts, as logged | 0 of 4 | 0 of 4 | 0 of 4 |
| Real roasts, oven probe's readings removed | 0 of 4 | 0 of 4 | **2 of 4** |
| Simulated, as logged | 0 of 281 | 11 of 281 | 1 of 281 |
| Simulated, no oven probe | 0 of 201 | 8 of 201 | 2 of 201 |
| Simulated, lost packets | 0 of 201 | **13 of 201** | 3 of 201 |

The drift sum's lead on the oven comes with more false alarms: with lost packets it is over the limit of 1 in 20. The two real false alarms without an oven
probe are the tri-tips, at 69 and 70 min. They were known before the test. Today's stale-probe message also came up in most cooks with
lost packets, and "probes disagree" in about 4 of 10 simulated cooks. Those are true statements about the cook, not counted here.

## Slips of 14 to 25 F: a wrong "Reached"

| | Today | Check alone | Check with today's rule inside |
|---|---|---|---|
| Before the pull, all (602) | 24% | 6% | **1%** |
| Before the pull, 3 min or less (415) | 0% | 6% | **0%** |
| Rest, simulated (667) | 32% | 0% | **0%** |
| Rest, real roasts (66) | 21% | 3% | **3%** |

- Every miss before the pull was a slip that began before the check starts judging a probe (it must first have warmed 10 F). Simulated 10-minute slips alone were still wrong 9% of the time for that reason.
- **Scoring change after the first run.** The first run counted a probe already falsely flagged as a wrong "Reached", though the app would then say nothing. Counted
  that way, the real rests are 9% wrong with today's rule inside, a fail. The 3% depends on the false alarms on the tri-tips, so do not lean on it.

## The rest and chicken

- **Real rests: false alarms on 2 of 4 roasts**, both tri-tips, at 12 and 22 min. The second read 26 F above the forecast after an hour. The beef (16 min) and pork (4 min) were fine, but short.
- **Simulated rests:** 3 of 60 false alarms. The 80% range held only 52% of readings (32% on the real rests): the app's rest model cools the meat too fast after about 20 min.
- **Chicken:** the app has no rest forecast for birds, so there is nothing to compare with. What is left is today's rule and a hand check. Before the pull the check could run, but there is no chicken log to test it on.

## The marks

| Mark | Result |
|---|---|
| New faults: beats today's rules | **Pass** (72% against 51%) |
| New faults: beats the drift sum | **Fail** (72% against 74%; the planned run alone 76% against 75%) |
| Real roasts: no false alarms before the pull, as logged | **Pass** (0 of 4) |
| Real roasts: no false alarms in the rest | **Fail** (2 of 4) |
| Simulated cooks: at most 1 in 20 | **Pass** (about 1 in 100; in the rest 3 of 60, right at the limit) |
| Slips up to 10 min: wrong "Reached" under 5%, before the pull | **Pass** with today's rule inside (1%), fail alone (6%) |
| The same in the rest | **Pass** simulated (0%); real 3%, not reliable, see above |
| Slips of 3 min or less: no worse than today | **Pass** with today's rule inside, fail alone |
| 80% range holds 75 to 85% of real readings before the pull | **Pass** (84%) |

Step 6 (telling faults apart) was skipped, because step 4 did not pass.

## What changed from the pilot

The pilot's own scripts gave its files again, byte for byte. On harder 3D simulated roasts its method gave false alarms at 35 to 45 min, so before the freeze a 10 F
warm-up was added, along with the other changes listed in `TEST_PLAN.md`. The cost is a later start: minute 40 to 55 on the real roasts, up to about 90 on slow ones.
Slips in that time are not judged: 86% of sudden 20 F slips on the real roasts were caught, not 100%.

## Not tested

- A real fault of any kind. All faults on real logs were added by the script, except the three unlogged oven changes, where the log entry was removed.
- Bone-in roasts in 3D, chicken, typed-in cooks, more than two probes, two faults at once, and a radio that drops for longer than 6 minutes.
- Whether the drift sum would still be level if its limits were raised until its false alarms matched the check's.

## Recommendation

Do not build the check as one answer for every fault. **Use it before the pull only, for faults of the probe, with today's rule kept inside it.** Keep it out of the rest, and
let a second thermometer decide "safe" there. An unlogged oven change needs its own answer: an oven probe, or a separate rule.

## Run it again

```
PYTHONPATH=. py -3.14 scripts/probe_trust/tuning.py <cooks folder>                 # normal cooks, slips, drops; --freeze saves the settings
PYTHONPATH=. py -3.14 scripts/probe_trust/trial.py <cooks folder> clean            # or faults, reached, rest
PYTHONPATH=. py -3.14 scripts/probe_trust/trial.py <cooks folder> faults --seeds 100 --out f1.json     # fresh seeds: 100, 200, 300
py -3.14 scripts/probe_trust/pool.py f0.json f1.json f2.json f3.json
```

Each run takes about a minute. The real logs are not in the repo.
