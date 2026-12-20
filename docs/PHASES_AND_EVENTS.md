# Phases and events: the design for #62, #63 and #71

**Status: proposal, with the direction agreed in review.** Nothing here is built. `models.py`, `CONTRACT.md` and `docs/VIEW_STATE.md` change when the steps below are built, each in its own PR. The aim is to settle three related changes together, so the shared contract changes once instead of three times.

| Issue | Change |
|---|---|
| #62 | Show the rest and the sear preheat as overlapping steps |
| #63 | A serving window after the cook is done, with an elapsed time and a reminder |
| #71 | More event markers during a cook, and a way to correct an earlier phase time |

## What the code does today

- **Phases are events.** `CookEngine.phase_at(t)` is the phase of the last event at or before `t`, ignoring events whose note starts with `door` or `setpoint` (`_note_kind` in `roastcmd/engine.py`). `phase_start(phase)` is the first such event of that phase. `add_event` keeps the list sorted by `t`.
- **A marker is an event with a note.** `session.door()` adds a `PhaseEvent` in the current phase with `note="door"`. The oven model puts a dip in the air temperature at each one (`roastcmd/oven.py`). The same rule is repeated in several places (see "One place for the rule").
- **The rest and the preheat already overlap in the forecast.** `post_pull_times` takes the sear start as `max(pull + rest, oven hot)`, and `restEnd` in `util.js` stops the rest at the sear start. What doesn't overlap is `phase`. Pressing PRE-HEAT during the rest moves the cook to `sear_preheat`, and the rest guidance in `_predict_post` (only in the `rest` branch) goes with it.
- **DONE means served.** `Phase.DONE` is commented "served". `Hub._predict_due` stops the regular predictions once the phase is DONE. A prediction still runs once after every event, plan change or undo, and when a cook is opened, so `NOT SAFE YET` is only refreshed at those moments.
- **A done cook is finished.** `launch.unfinished_cook` treats any cook with a `done` event as finished, and ADR 0001 says a cook stops being active when it reaches `done`.
- **The log is not append-only.** `session.undo` removes the latest event or typed-in reading from memory and rewrites `events.jsonl` or `readings.jsonl` (`store.rewrite_events`, `rewrite_readings`). The undo stack lives in memory, so it only covers this server session.

## Decisions

From review of the first version and the second.

1. **Events get a `kind` field**, not more note text.
2. **Served is a marker**, not a new phase.
3. **Undo becomes append-only**, in its own PR, before any time correction. This includes typed-in readings, in the same PR.
4. **`state.rest` uses the recorded rest length when there is one**, otherwise the planned length.
5. **`baste` counts as a door opening** for the oven model.
6. **Serve reminders:** first at 10 minutes after done, then every 15 minutes until the window ends, at most 8, none before the planned dinner time.

## The marker fields (`models.py` changes once, in step 1)

`PhaseEvent` gains four fields, so no later step changes `models.py` again:

```python
kind: str = ""                  # "" = a phase press; anything else is a marker and never changes the phase
target: int | None = None       # undo, retime: which logged line this refers to (below)
target_log: str = "events"      # undo only: "events" or "readings"
corrected_t: datetime | None = None   # retime only: the corrected time
```

Values of `kind` (one list, `MARKER_KINDS`, in `models.py`):

| kind | Meaning | `note` holds |
|---|---|---|
| `""` | A phase press (today's events) | free text, as now |
| `door` | Oven door opened | `door` (so older builds still read it) |
| `setpoint` | Oven set point changed (value in `oven_setpoint_f`) | `setpoint` (same reason) |
| `baste` | Basted. Counts as a door opening | |
| `probe_moved` | A probe was moved | the probe id |
| `note` | A free note | the text |
| `served` | Dinner is served; ends the serving window | |
| `reminder` | A serve reminder was sent (so it is not repeated after a restart) | the reminder number, or `safety` |
| `retime` | A time correction | |
| `undo` | An undo | |

- **`t` of a marker is the time it was entered**, never the time it refers to. For `retime`, the time that is meant goes in `corrected_t`. A marker never changes the order of the file, which is also the order Undo uses.
- **How a marker names its target.** `target` is the position (0 for the first line) of the event in `events.jsonl`, or of the reading in `readings.jsonl` when `target_log` is `readings`. The file is only appended to, so a position never moves. A marker whose target is missing, is not earlier in the file, or is itself an `undo` or `reminder` is ignored, and the debrief lists it as ignored. Two markers on one target: `undo` wins over `retime`; a later `retime` replaces an earlier one.
- **Old logs.** An event saved without `kind` loads with `kind` worked out from the first word of its note, but only `door` and `setpoint`, the two words old logs can hold. Any other note stays a phase press with `kind=""`, so an old press whose note starts with "served" or "undo" is not changed. Nothing is rewritten. New events save `kind` only when it is not empty, so a plain phase press looks exactly as it does today.
- **Older builds** reading the same folder still get `door` and `setpoint` right, from the note. The other kinds are written in the current phase, so an older build sees a repeated press of that phase, which changes nothing. It does not understand `undo` or `retime`.
- **One place for the rule.** `is_marker(e)` in `models.py` replaces every copy of the rule:
  - `_note_kind` in the engine (`phase_at`, `phase_start`, `schedule`), and so the oven model;
  - `phaseTimes` in `web/js/util.js` and the system log in `web/js/index.js` (`renderLog`), which today read the note;
  - `backtest.replay`, which starts from `not e.note` and feeds raw `low_roast` events;
  - `sim.py`, which writes `door` events (it writes `kind="door"` too);
  - `session.door()` and `show_history` in `cli.py` (which prints the note);
  - `archive._check_event`, below;
  - the checks in #78.
  The server sends `state.marker_kinds`, and the browser stops carrying its own list.
- **The archive refuses what it doesn't know.** Imported zips are untrusted. `archive._check_event` refuses an unknown `kind`, a `target` that is not a whole number earlier than the event itself, a `target_log` that is not `events` or `readings`, a `corrected_t` that is not a past time, like the other fields.
- **Order.** This PR comes first. #78 reads `kind` when it lands after this, and adapts if it lands before.

## #62: show the rest and the preheat as overlapping

Add `state.rest`, worked out in one place on the server:

```
state.rest = { phase: "resting" | "due" | "ended" | null,
               started_at, due_at, ended_at, remaining_min }
```

- **Start:** the first `rest` event, else the first `sear_preheat` event (a preheat pressed with no rest).
- **Length:** the recorded rest (`ended_at - started_at`) once it has ended, otherwise `plan.rest_min`. The forecast uses the planned length until then.
- **Three states, not two:**
  - `resting`: the planned rest has not ended. Shows "Resting, 12 min left".
  - `due`: the planned end has passed, the sear has not started and the roast is still out. The rest notes stay, including "Remove the probe before the sear".
  - `ended`: the sear has started, or the cook is done. The rest notes go.
- `_predict_post` keeps its rest notes while the state is `resting` or `due`, in either phase (`rest` or `sear_preheat`).
- The browser stops computing the rest end for itself and reads `state.rest`.
- No change to `Phase`, and old cooks get the field when opened.
- A cook without a sear never gets `done` from the sear. If the person never presses Done, the rest stays `due` and the serving window never opens. That is fine; the cook reads as unfinished.

## #63: the serving window

`Phase.DONE` keeps its value and its place. Its comment changes to "cooking finished". The window after it is derived, not stored:

- **Starts** at the `done` event. For a cook without a sear this is when the person presses Done after the rest, so the window never starts at the pull.
- **Ends** at a `served` marker, or by itself two hours after the done event, whichever is first.
- If the window ended by the two-hour limit, the cook reads "served time not recorded". Every old cook with no `served` marker is in that state, so none of them counts as still serving.
- The state field is `state.serve`: `{open, started_at, served_at, elapsed_min, reminders_sent}`. (Not `holding`: ADR 0001 already uses "hold" for a possible future cooking phase.)

**On-time figures use the done time.** The debrief and the accuracy numbers measure the plan against `done`. The serving time and the length of the window are shown next to them, separately.

**A cook stays active and resumable until it is served or reaches the two-hour limit.** The build PR changes:
- `launch.unfinished_cook`: a cook is unfinished while its window is open.
- ADR 0001, in both places that state the done rule: the definition of **Active** ("it has not reached `done`") and the closing sentence ("a cook stops being active when it reaches `done`"). Both become "when its window ends".

**Reminders.** They can't come from `predict()`, which stops at done.
- **Where the timer runs.** The `Hub` loop already ticks for `_predict_due`. A small check next to it calls `session.serve_tick()` while a window is open. The CLI has no background loop, so it runs the same check each time the person presses Enter or a command, and prints the reminder line then.
- **When.** First reminder 10 minutes after the done event, then every 15 minutes until the window ends (10, 25, 40, 55, 70, 85, 100 and 115 minutes), so at most 8. None before the planned dinner time (`plan.dinner_time`), because the plan aims to finish `buffer_min` early and a "serve" reminder before dinner is noise. A reminder that would fall before dinner time waits and is sent at dinner time, and the count still stops at the window end.
- **How.** At the `warn` level of `alerts.py` (the sound and the banner from #58), using `session.now()` so the demo and replay speeds work.
- **Saved.** Each one is written as a `reminder` marker. `alerts_fired` is only in memory today, so after a restart the session reads the markers and does not repeat a reminder. A `reminder` marker is written with `changed("reminder")`, which the `Hub` does not turn into a prediction.
- Never a reminder for a cook opened after its window has ended.

**Safety rules for the window.**
- The safety note keeps updating through the window. A small safety-only check (`_safe_note` on the readings so far) runs on the same tick, and writes its text into `prediction.notes`. That is where pages already look, and `VIEW_STATE.md` already says pages must always show a `NOT SAFE` note. The rest of the prediction stays as it was at done.
- **While the note reads `NOT SAFE YET`** the regular reminders are held back. The first time one falls due, one warning is sent instead: "Time to serve, but the roast has not reached the safe temperature at every probe. Check the temperature before serving." It is saved as a `reminder` marker with note `safety`, does not count toward the 8, and is not repeated. When the note clears, the regular reminders go on from where they were.
- The probes keep recording through the window. For a sear profile the probe is out before the sear, so the window will not show how the roast cools; for a cook without a sear it does. The forecast stays off.

## #71: more markers, and correcting a time

**Markers.** The table above. `baste`, `probe_moved` and `note` are new, and the engine and `phaseTimes` skip every marker when working out phases.
- **`baste` counts as a door opening** in the oven model, so one air-temperature dip per baste. The backtest's synthetic cooks have no bastes, so its numbers won't show the change; real recorded cooks with bastes will move.
- `probe_moved` is only a record with the probe id for now. Making the fitter start that probe's position afresh from that time is a change to the fitter, so it comes in its own PR with backtest numbers before and after.

**Append-only Undo (its own PR, before the correction).** Today `undo` rewrites `events.jsonl` and `readings.jsonl` from memory, which would write a corrected view over the original presses.
- The two files are only appended to. Undo appends an `undo` marker that names its target (`target`, `target_log`).
- **What Undo can remove:** the person's last action, that is a phase press, a user marker (`door`, `setpoint`, `baste`, `probe_moved`, `note`, `served`), a `retime`, or a typed-in reading. It skips what the system writes: `reminder` is never on the stack, so Undo after a reminder removes the person's last action, not the reminder. Radio readings are not undoable, as now.
- **Can an undo be undone?** No. There is no redo; pressing Undo again goes one step further back. An `undo` marker is never a target.
- **The stack is rebuilt from the file** by walking it in order: every action pushes, every `undo` pops its target. The two files are merged by time entered (a typed-in reading counts at its own time). Undo therefore also works after a restart, and **can remove an event from an earlier server session**. Today it says "nothing to undo (this session)"; this change is intended, and the message becomes "nothing to undo".
- **Typed-in readings are append-only too**, in this same PR. They share one stack with events, and a removed hand check can change the NOT SAFE note, so the debrief keeps it. `rewrite_readings` and `rewrite_events` go away.

**Where the corrected view is built.** In `CookStore.load`, not only in the engine. One function, `effective(raw_events, raw_readings)`, drops undone targets, applies each `retime` to its target (the press keeps its phase and gets `corrected_t`), and removes the `undo`, `retime` and ignored markers themselves. Then:
- `store.load` returns this corrected view, so every reader gets it with no change: `launch.unfinished_cook` (a `done` that was undone no longer counts, and the cook can be resumed), the backtest, the archive export and #78's past-cooks page.
- `store.load_raw(cid)` returns the file as written, with every marker, for the debrief and for tests.
- The session keeps the raw list for the undo stack, and after each undo or retime it rebuilds the corrected list and sets it on the engine (as `session.undo` already resets the warm start). The engine's `add_event` keeps sorting by `t`, which is correct because a corrected event already carries its corrected time.

**Correcting a time.** An earlier phase press recorded late. A `retime` marker has `target` (the press), `corrected_t` (the time it should have been), and `t` (when the correction was typed in). Because `t` is the entry time, the marker never sorts in before the press it corrects. The forecast, the schedule and the pages see the corrected time; the file keeps both the press and the correction.

**Replay paths.** All three read `store.load`, which now gives the corrected view, and change as follows.
- `backtest.recorded_truth` reads the corrected events, so a corrected rest time is the truth, and the backtest report counts the cooks that carry corrections.
- `backtest.replay` starts at the first press with `kind == ""` and low-roast phase (not `not e.note`, which skips a press with a typed note), and feeds the low-roast presses plus the oven-model markers (`door`, `setpoint`, `baste`). Nothing else.
- The server replay (`demo.replay_timeline`, played by `TimelineDriver`, which calls `session.add_event`) passes `kind` through, since `add_event` gains a `kind` argument; today it keeps only phase, time, set point and note. It does not play back recorded `reminder` markers, because the window timer sends its own reminders at the replay speed, and it never sees `undo` or `retime` markers, because the corrected view has already applied them. Recorded `served` and `done` events replay as presses and markers.

## What each step changes

| Step | `models.py` | `docs/VIEW_STATE.md` and fixtures | Logs | Old cooks |
|---|---|---|---|---|
| 1. Marker fields | `kind`, `target`, `target_log`, `corrected_t`, `MARKER_KINDS`, `is_marker` | `state.marker_kinds`, one `marker` command that takes `kind` (`door` stays as it is) | `kind` when not empty | load; `kind` derived for `door` and `setpoint` only |
| 2. Append-only Undo and readings | no | none | `undo` kind; no rewrites | work |
| 3. `state.rest` (#62) | no | `state.rest` | no | work, field derived |
| 4. Serving window (#63) | comment on `Phase.DONE` | `state.serve`; `served` and `reminder` go through `marker` | `served`, `reminder` | work, "not recorded" |
| 5. Markers (#71) | no | `baste`, `probe_moved`, `note` through `marker` | those kinds | work |
| 6. Retime (#71) | no | a `retime` command (target, time) | `retime` kind | work |
| 7. Fresh fit after `probe_moved` | no | none | no | needs backtest numbers |

In `cli.py` there is also one `marker <kind> [text]` command (`door` and `undo` stay), and `retime`. `CONTRACT.md` and `docs/VIEW_STATE.md` change in the same PR as the code, with `web/fixtures/state.json`.

## Order and checks

1. Step 1, then 2, since steps 4 to 6 use both.
2. Steps 3 and 4 can then follow in either order.
3. Steps 5 and 6, then 7.
4. Each step has engine and session tests. `backtest.py` itself changes in steps 2 and 6 (it reads the corrected view), and step 5 changes what the oven model is given, but none of them touches the fitter or planner. The synthetic cooks have no bastes, no corrections and no undos, so the backtest should not move for them; it is run before and after each step, as `AGENTS.md` asks. Step 7 does move it and needs both sets of numbers.
