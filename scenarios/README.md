# Simulated cooks from the scenario stories

The stories in [#162](https://github.com/mshark1/roast-command/issues/162) as cooks the app can be run against,
to see whether it helps the person cooking at the right moment. This is a pilot with three of them.

**Do not use these to judge prediction accuracy.** The people and cooks are invented, and the heat simulation is
tuned to match the story, not a real roast.

| Step | Files | Knows the app? |
|---|---|---|
| 1. Story to script | `stories/` to `scripts/`, in the format of `FORMAT.md` | No |
| 2. Script to temperatures | `simulate.py`, output in `cooks/`, physics in `NOTES.md` | No |
| 3. Temperatures to app | `run_app.py`, reports in `out/` (not committed) | Yes, only this file |

`stories/` holds copies of the issues as they were on 2026-12-22. The issues are the originals.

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
- The cook does not tell the app about door openings or the power cut, and the app keeps running through the cut.
- A report shows notices, notes, advice and forecasts, not the pages themselves.

## Keeping the app out of the cooks

- Steps 1 and 2 were done by an agent in a folder outside the repo. It had only the stories, `FORMAT.md` and
  `BRIEF.md`. Those two files were written by an agent that had read this repo's docs, but not its code.
- The scripts were committed before `run_app.py` was written, and later script changes before the app was run on them.
- The second round (story readings, helper questions) was done the same way, without showing the agent any app result.
- To add stories, do the same: copy `FORMAT.md`, `BRIEF.md`, `simulate.py`, `tests/` and the new stories to an empty
  folder, and start an agent there, not in the repo.
- If a story does not fit the app, or the app handles it badly, that is a finding. Do not change the script to suit.
