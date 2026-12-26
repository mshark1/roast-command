# Cooking stories, and simulated cooks made from them

Short stories about people cooking a roast, and simulated cooks made from them that the app can be run against, to see
whether it helps the person cooking at the right moment. [The stories](#the-stories) are listed at the end, with their status.

- **To write a story,** follow [WRITING.md](WRITING.md).
- **To test the app with a story,** follow [PROCESS.md](PROCESS.md).

**Do not use these to judge prediction accuracy.** The people and cooks are invented, and the heat simulation is
tuned to match the story, not a real roast.

| Step | Files | Knows the app? |
|---|---|---|
| 1. Story to script | `stories/` to `scripts/`, in the format of `FORMAT.md` | No |
| 2. Script to temperatures | `simulate.py`, output in `cooks/`, physics in `NOTES.md` | No |
| 3. Temperatures to app | `run_app.py`, settings in `app_setup/`, reports in `out/` (not committed) | Yes |
| 4. Judge the app | `results/`, one page a story | Yes |

The files in `stories/` are the originals. The first 17 began as issues under
[#162](https://github.com/hyperfocus-studios/roast-command/issues/162) and keep their issue numbers. Newer ones have only a name.

```
python -m scenarios.run_app                    # every cook, a report for each in scenarios/out/
python -m scenarios.run_app --story 176 --kit app
python scenarios/simulate.py                   # rebuild cooks/ after a script changes
python -m pytest scenarios/tests tests/test_scenarios.py
```

Each story has up to two fixed versions: `does_nothing` and `responds_well`. The cook never reacts to the app, so a
report shows what the app said, not what would have happened if the cook had listened.

Each version runs with two kits: `own` (the story's thermometer, typed in when the cook looks at it) and `app` (a leave-in
probe and an oven air probe). A report lists what the app said next to the true temperatures and the hidden events.

**Story readings always win.** If physics cannot explain a reading in a story, the simulator adds a hidden heat loss or
gain with an unknown cause, so the cook really is at that temperature and carries on from there. Only #176 needs it so
far. `result.json` records its size.

**Judging the app.** Each script has `helper_questions`, written from the story without knowing the app: what a good
helper would have said, and by when. Each report ends with them. A person answers them from the log. The `checks` in a
script judge the cook, not the app.

Limits of the adapter:

- Readings come once a minute; a real probe sends about every 12 seconds. So the app can discard one real dip in oven air
  when a door opens, and say it ignored a bad reading.
- The cook does not tell the app about door openings or the power outage, and the app keeps running through it.
- A report shows notices, notes, advice and forecasts, not the pages themselves.

## Keeping the app out of the cooks

- Steps 1 and 2 were done by an agent in a folder outside the repo. It had only the stories, `FORMAT.md` and
  `BRIEF.md`. Those two files were written by an agent that had read this repo's docs, but not its code.
- The scripts were committed before `run_app.py` was written, and later script changes before the app was run on them.
- The second round (story readings, helper questions) was done the same way, without showing the agent any app result.
- If a story does not fit the app, or the app handles it badly, that is a finding. Do not change the script to suit.

## The stories

"What is new" is a first look at what a story needs before the app can be run on it, not a check. Start with the ones where
nothing is expected.

Status is "Not started", "Cook made" (there is a script) or "Judged" (there is a results page).

| Story | Skill | Complexity | Food | Cooker | Themes | Status | What is new |
|---|---|---|---|---|---|---|---|
| [163 The late guests](stories/163-the-late-guests.md) | occasional | simple | bone-in beef rib roast | oven | schedule-change, holding, planning-the-day, shared-oven | Judged: [results](results/163-the-late-guests.md) | |
| [165 The roast that stopped cooking](stories/165-the-roast-that-stopped-cooking.md) | first-timer | simple | pork shoulder | smoker | stall, running-late, overnight, conflicting-advice | Not started | A smoker, a stall and an overnight cook. No profile in the app |
| [166 Too fast](stories/166-too-fast.md) | occasional | simple | beef sirloin roast | oven | running-early, holding, inaccurate-oven | Not started | No profile in the app, so a stand-in |
| [167 Two roasts, one oven](stories/167-two-roasts-one-oven.md) | confident | moderate | beef roast and pork loin | oven | two-roasts, shared-oven, food-safety, mixed-doneness | Not started | Two foods: `run_app.py` runs one cook at a time |
| [168 The number that doesn't make sense](stories/168-suspicious-reading.md) | occasional | simple | pork loin | oven | bad-reading, food-safety, distracted-cook | Judged: [results](results/168-suspicious-reading.md) | |
| [169 An ordinary Sunday](stories/169-ordinary-sunday.md) | confident | simple | whole chicken | oven | baseline, nothing-goes-wrong | Judged: [results](results/169-ordinary-sunday.md) | |
| [170 Ice in the middle](stories/170-ice-in-the-middle.md) | first-timer | simple | pork loin | oven | frozen, late-start, food-safety, fixed-deadline | Not started | Frozen in the middle: `simulate.py` has no thawing |
| [171 The old hand](stories/171-the-old-hand.md) | expert | simple | bone-in leg of lamb | oven | skeptical-cook, inaccurate-oven, running-late | Not started | No profile in the app, so a stand-in |
| [172 Too late to fix](stories/172-too-late-to-fix.md) | occasional | simple | pork loin | oven | overdone, running-early, bad-news, holding | Judged: [results](results/172-too-late-to-fix.md) | |
| [173 The beep nobody heard](stories/173-the-beep-nobody-heard.md) | confident | simple | whole chicken | oven | accessibility, missed-alarm, cooking-alone | Judged: [results](results/173-the-beep-nobody-heard.md) | |
| [174 The recital](stories/174-the-recital.md) | confident | moderate | bone-in pork rib roast | oven | away-from-home, helper, food-safety, schedule-change | Judged: [results](results/174-the-recital.md) | |
| [175 Two on the grill](stories/175-two-on-the-grill.md) | confident | moderate | two tri-tips | gas grill | two-roasts, equipment-failure, mixed-doneness, one-thermometer | Not started | Two foods: `run_app.py` runs one cook at a time. Also a grill |
| [176 Lights out](stories/176-lights-out.md) | occasional | moderate | beef rib roast | electric oven | power-cut, equipment-failure, running-late, hidden-problem | Judged: [results](results/176-lights-out.md) | |
| [177 The handoff](stories/177-the-handoff.md) | first-timer | moderate | boneless beef top loin roast | oven | handoff, distracted-cook, equipment-failure | Judged: [results](results/177-the-handoff.md) | |
| [178 The dinner that kept moving](stories/178-the-dinner-that-kept-moving.md) | confident | complex | beef rib roast | oven | schedule-change, repeated-changes, holding, portions | Not started | A sear at the end, which `run_app.py` does not enter yet, and dinner moves three times |
| [179 Brisket for forty](stories/179-brisket-for-forty.md) | expert | complex | whole beef brisket | pellet smoker | overnight, equipment-failure, holding, food-safety, schedule-change, weather | Not started | A smoker, a stall and an overnight cook. No profile in the app |
| [180 The first turkey](stories/180-the-first-turkey.md) | first-timer | complex | whole turkey | oven | holiday, bad-reading, food-safety, conflicting-advice, too-many-cooks, frozen | Not started | No profile in the app, so a stand-in |
