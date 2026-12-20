# Phases and events: the design for #62, #63 and #71

**Status: proposal, with the direction agreed in review.** Nothing here is built. `models.py`, `CONTRACT.md` and `docs/VIEW_STATE.md` change when the steps below are built, each in its own PR. The aim is to settle three related changes together, so the shared contract changes once instead of three times.

| Issue | Change |
|---|---|
| #62 | Show the rest and the sear preheat as overlapping steps |
| #63 | A serving window after the cook is done, with an elapsed time and a reminder |
| #71 | More event markers during a cook, and a way to correct an earlier phase time |

## What the code does today

- **Phases are events.** `CookEngine.phase_at(t)` is the phase of the last event at or before `t`, ignoring events whose note starts with `door` or `setpoint` (`roastcmd/engine.py`). `phase_start(phase)` is the first such event of that phase.
- **A marker is an event with a note.** `session.door()` adds a `PhaseEvent` in the current phase with `note="door"`. The oven model puts a dip in the air temperature at each one (`roastcmd/oven.py`). The browser repeats the rule in `phaseTimes` (`web/js/util.js`: `/^(door|setpoint)$/`), and a pending PR (#78) adds checks of its own, so the list of marker kinds lives in several places.
- **The rest and the preheat already overlap in the forecast.** `post_pull_times` takes the sear start as `max(pull + rest, oven hot)`, and `restEnd` in `util.js` stops the rest at the sear start. What doesn't overlap is `phase`. Pressing PRE-HEAT during the rest moves the cook to `sear_preheat`, and the rest guidance in `_predict_post` (which exists only in the `rest` branch) goes with it.
- **DONE means served.** `Phase.DONE` is commented "served". Once the phase is DONE, the server stops predicting (`Hub._predict_due`), so nothing that runs inside `predict()` runs after done, including the `NOT SAFE YET` note.
- **A done cook is finished.** `launch.unfinished_cook` treats any cook with a `done` event as finished, and ADR 0001 says a cook stops being active when it reaches `done`.
- **The log is not append-only.** `session.undo` removes the latest event from the engine's list and rewrites `events.jsonl` from it. The undo stack lives in memory, so it only covers this server session.

## Decisions

These come from review of the first version of this note.

1. **Events get a `kind` field**, not more note text.
2. **Served is a marker**, not a new phase.
3. **Undo becomes append-only**, in its own PR, before any time correction.
4. **`state.rest` uses the recorded rest length when there is one**, otherwise the planned length.

## The `kind` field (`models.py` changes)

`PhaseEvent` gains one field:

```python
kind: str = ""   # "" = a phase press; anything else is a marker and never changes the phase
```

Values (in one list, `MARKER_KINDS`, in `models.py`):

| kind | Meaning | `note` holds |
|---|---|---|
| `""` | A phase press (today's events) | free text, as now |
| `door` | Oven door opened | |
| `setpoint` | Oven set point changed (the value is `oven_setpoint_f`) | |
| `baste` | Basted. Counts as a door opening for the oven model | |
| `probe_moved` | A probe was moved | the probe id |
| `note` | A free note | the text |
| `served` | Dinner is served; ends the serving window | |
| `reminder` | A serve reminder was sent (so it is not sent again after a restart) | the reminder number |
| `retime` | A time correction (below) | what it corrects |
| `undo` | An undo (below) | what it undoes |

- **Old logs.** An event saved without `kind` loads with `kind` worked out from the first word of its note, if that word is in `MARKER_KINDS` (`door 1` becomes `door`), otherwise `""`. Nothing is rewritten. New events save `kind` only when it is not empty, so a plain phase press looks exactly as it does today.
- **One place for the rule.** `is_marker(e)` in `models.py` replaces `_note_kind` in the engine, the regex in `phaseTimes` and the checks in #78. The server sends `state.marker_kinds`, and the browser stops carrying its own list.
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
  - `due`: the planned end has passed, the sear has not started and the roast is still out. The rest notes stay, including "Remove the probe before the sear", because the roast is still resting.
  - `ended`: the sear has started, or the cook is done. The rest notes go.
- `_predict_post` keeps its rest notes for as long as the state is `resting` or `due`, in either phase (`rest` or `sear_preheat`).
- The browser stops computing the rest end for itself and reads `state.rest`.
- No change to `Phase`, and old cooks get the field when opened.

## #63: the serving window

`Phase.DONE` keeps its value and its place. Its comment changes to "cooking finished". The window after it is derived, not stored:

- **Starts** at the `done` event. For a cook without a sear this is when the person presses Done after the rest, so the window never starts at the pull.
- **Ends** at a `served` marker, or by itself two hours after the done event, whichever is first.
- If the window ended by the two-hour limit, the cook reads "served time not recorded". Every old cook with no `served` marker is in that state, so none of them counts as still serving.
- The state field is `state.serve`: `{open, started_at, served_at, elapsed_min, reminders_sent}`. (Not `holding`: ADR 0001 already uses "hold" for a possible future cooking phase.)

**On-time figures use the done time.** The debrief and the accuracy numbers measure the plan against `done`. The serving time and the length of the window are shown next to them, separately.

**A cook stays active and resumable until it is served or reaches the two-hour limit.** This changes two things, and the build PR changes both:
- `launch.unfinished_cook` stops treating a `done` event as the end; a cook is unfinished while its window is open.
- ADR 0001's rule "a cook stops being active when it reaches `done`" becomes "when its window ends".

**Reminders.** The reminder can't come from `predict()`, which stops at done. A small timer on the session runs while the window is open.
- First reminder 10 minutes after the done event, then every 10 minutes, at the `warn` level of `alerts.py` (the sound and the banner from #58). Up to six, which fits the two hours.
- It uses `session.now()`, so the demo and replay speeds work.
- Each one is saved as a `reminder` marker. `alerts_fired` is only in memory today, so after a restart the session reads the markers and does not repeat a reminder.
- Never a reminder for a cook opened after its window has ended.

**Safety rules for the window.**
- No serve reminder while the safety note reads `NOT SAFE YET`. The reminder waits until it clears.
- The safety note keeps updating through the window. Today it freezes at done because predictions stop, so the build adds a small safety-only check that runs during the window (`_safe_note` on the readings so far).
- The probes keep recording through the window. For a sear profile the probe is out before the sear, so the window will not show how the roast cools; for a cook without a sear it does. The forecast stays off.

## #71: more markers, and correcting a time

**Markers.** The table above. `baste`, `probe_moved` and `note` are new, and the engine and `phaseTimes` skip every marker when working out phases.
- `baste` counts as a door opening for the oven model, so the air-temperature dip applies. (Open question below.)
- `probe_moved` is only a record with the probe id for now. Making the fitter start that probe's position afresh from that time is a change to the fitter, so it comes in its own PR with backtest numbers before and after.

**Append-only Undo (its own PR, before the correction).** Today `undo` rewrites `events.jsonl` from the engine's list, which would write a corrected view over the original presses.
- `events.jsonl` is only appended to. Undo appends an `undo` marker that names the event it removes.
- The engine keeps the raw list and builds the effective list (undone events dropped, corrections applied) in one function, `effective_events(raw)`. Everything downstream reads the effective list.
- The undo stack is rebuilt from the file, so Undo also works after a restart and can remove a correction.
- Reading removal (`rewrite_readings`) is the other place the log loses history. It stays as it is for now and is noted as the remaining one.

**Correcting a time.** An earlier phase press recorded late. A `retime` marker names the press (its phase and its original time) and carries the corrected time in `t`. `effective_events` applies it in memory, so the forecast, the schedule and the pages see the corrected time, while the file keeps both the press and the correction for the debrief.

**The backtest.** `backtest.recorded_truth` reads events straight from the store today. It goes through `effective_events` too, so a corrected rest time is used as the truth, and the backtest report counts the cooks that carry corrections.

## What each step changes

| Step | `models.py` | `docs/VIEW_STATE.md` and fixtures | `events.jsonl` | Old cooks |
|---|---|---|---|---|
| 1. `kind` field | `PhaseEvent.kind`, `MARKER_KINDS` | `state.marker_kinds` | `kind` when not empty | load, `kind` derived from the note |
| 2. Append-only Undo | no | none | `undo` kind | work |
| 3. `state.rest` (#62) | no | `state.rest` | no | work, field derived |
| 4. Serving window (#63) | comment on `Phase.DONE` | `state.serve`, `served` and `marker` commands | `served`, `reminder` | work, "not recorded" |
| 5. Markers (#71) | no | commands for `baste`, `probe_moved`, `note` | those kinds | work |
| 6. Retime (#71) | no | corrected events in the state | `retime` kind | work |
| 7. Fresh fit after `probe_moved` | no | none | no | needs backtest numbers |

New commands also go in `cli.py`: `served`, `marker`, `retime` and `undo` (which already exists).
`CONTRACT.md` and `docs/VIEW_STATE.md` change in the same PR as the code, with `web/fixtures/state.json`.

## Order and checks

1. Step 1, then 2, since steps 4 to 6 use both.
2. Steps 3 and 4 can then follow in either order.
3. Steps 5 and 6, then 7.
4. Each step has engine and session tests. Steps 1 to 6 don't touch the fitter or planner, so the backtest should not move; it is run before and after, as `AGENTS.md` asks. Step 7 does move it and needs both sets of numbers.

## Questions left

1. Should `baste` count as an oven door opening? The note assumes yes, because the door is open.
2. Are 10 minutes and six reminders the right first numbers for the serving window?
3. Should reading removal also become append-only, or is that left for later?
