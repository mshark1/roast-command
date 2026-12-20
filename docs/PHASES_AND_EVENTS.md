# Phases and events: options for #62, #63 and #71

**Status: proposal.** Nothing here is built, and nothing in `CONTRACT.md` or `models.py` changes until it is agreed. The aim is to settle three related changes together, so the shared contract changes once instead of three times.

| Issue | Change |
|---|---|
| #62 | Show the rest and the sear preheat as overlapping steps |
| #63 | A holding period after the cook is done, with an elapsed time and a reminder |
| #71 | More event markers during a cook, and a way to correct an earlier phase time |

## What the code does today

- **Phases are events.** `CookEngine.phase_at(t)` is the phase of the last event at or before `t`, ignoring events whose note starts with `door` or `setpoint` (`roastcmd/engine.py`). `phase_start(phase)` is the first event of that phase.
- **A marker is an event with a note.** `session.door()` adds a `PhaseEvent` in the current phase with `note="door"`. The oven model puts a dip in the air temperature at each one (`roastcmd/oven.py`). The browser repeats the same rule in `phaseTimes` (`web/js/util.js`: `/^(door|setpoint)$/`), so the list of marker kinds lives in two places.
- **The rest and the preheat already overlap in the forecast.** `post_pull_times` takes the sear start as `max(pull + rest, oven hot)`, and `restEnd` in `util.js` stops the rest at the sear start. What doesn't overlap is `phase`. Pressing PRE-HEAT during the rest moves the cook to `sear_preheat`, and the rest guidance in `_predict_post` (which exists only in the `rest` branch) goes with it.
- **DONE means served.** `Phase.DONE` is commented "served". Once the phase is DONE, the server stops predicting (`Hub._predict_due`), so nothing that runs inside `predict()` runs after done.
- **Corrections today.** The dashboard's **When** selector backdates a phase button by up to 30 minutes, the API accepts up to 48 hours, and **Undo** removes the most recent entry and rewrites `events.jsonl`. So the log isn't append-only today: an undone event is gone.

## #62: show the rest and the preheat as overlapping

**Option A: a derived field (recommended).** Add `state.rest`: `{active, started_at, ends_at, remaining_min}`, worked out in one place on the server from the pull time (`phase_start(REST)`, else `SEAR_PREHEAT`), `plan.rest_min` and the sear start, the same arithmetic `restEnd` uses. It is active while the cook is in `rest` or `sear_preheat` and the rest hasn't ended. `_predict_post` keeps its rest notes while it is active. The dashboard shows "Resting, 12 min left" next to the oven's climb.
- No new event types, no change to `Phase`, and no change to cooks already recorded: they get the field when opened.
- The browser stops computing the rest end for itself and reads `state.rest`, which removes a second copy of the arithmetic.
- It doesn't record when the rest actually ended, only when it was due to.

**Option B: record the steps.** Marker events `rest-start` and `rest-end` (and the same for the preheat), written when the cook moves between phases or the rest is ended by hand. The debrief can then say what happened rather than what was planned. It builds on the marker mechanism in #71, so it costs little once that exists, and it can follow A.

**Option C: `phase` becomes a set** (`["rest", "sear_preheat"]`). The most direct, and the most disruptive: every consumer of `phase` (the engine, the alerts, three pages, the fixtures, the replay of old cooks) changes. Not recommended.

## #63: the holding period

**Option A: a marker, not a new phase (recommended).** `Phase.DONE` keeps its value but means "cooking finished", and a `served` marker ends the hold. The hold is derived: phase is `done` and there is no `served` marker. Old cooks end at DONE with no `served`, which reads as "served time not recorded".
- The button labels change ("Done cooking", "Served"), and the comment on `Phase.DONE` changes. The enum doesn't.
- The reminder can't be raised from `predict()`, which stops at DONE. It needs a small timer on the session that runs while the cook is in the hold, and uses the same notice levels as `alerts.py` (#58).
- The probes keep recording through the hold, which shows how the roast cools. The forecast stays off.

**Option B: a new `Phase.SERVED` after DONE.** Clearer in the log, but it adds an enum value that older readers (and any replay of an older cook) don't know. Worth it only if more phases follow.

## #71: more markers, and correcting a time

**Markers.** Add the kinds `baste`, `probe-moved` and `note <text>` to the existing `door` and `setpoint`. Both the engine and `phaseTimes` already skip marker events when working out phases. The list should live in one place: the server sends it in the state (`state.marker_kinds`) and the browser stops carrying its own regex. A `probe-moved` marker tells the fitter to give that probe's position a fresh start from that time.

**Correcting a time.** An earlier phase press recorded late is the problem. Options:
- **Append a correction (recommended).** A marker `retime <phase> <original time>` carrying the new time as the event's `t`. When the engine loads the events, it applies the correction in memory, so everything downstream (forecast, schedule, the pages) sees the corrected time, while the file keeps both the press and the correction for the debrief.
- **Edit in place.** Simplest, and what Undo already does, but the original press is lost and the debrief can't show how late it was.

Undo should then also be able to remove a correction, and Undo's rewrite of the file should be noted as the one place the log loses history.

## What each option changes

| | `models.py` | `docs/VIEW_STATE.md` and fixtures | `events.jsonl` | Old cooks |
|---|---|---|---|---|
| #62 A | no | `state.rest` | no | work, field derived |
| #63 A | no (comment only) | `served` marker, a `holding` field | `served` kind | work, "not recorded" |
| #71 markers | no | `state.marker_kinds` | new note kinds | work |
| #71 retime A | no | retime events in `events` | `retime` kind | work |

The recommended options need no change to `models.py`, so the shared dataclasses stay as they are. They add note kinds to events and fields to the state. `CONTRACT.md` and `docs/VIEW_STATE.md` still change when these are built, with `web/fixtures/state.json` in the same change.

## Order and checks

1. #71 markers and the shared marker list, since #62 B and #63 A use the same mechanism.
2. #62 A, then #63 A, then the retime.
3. Each step comes with engine and session tests. The engine changes touch the post-pull notes and the event loading, not the fitter or planner, so the backtest numbers should not move. They are still run before and after, as `AGENTS.md` asks.

## Questions for Mike

1. Is "marker as a note kind" the right mechanism to keep growing, or should events get a `kind` field before there are more than four?
2. For #63, is a new enum value acceptable if you'd rather the log say `served` outright?
3. The retime keeps the original in the file but Undo does not. Should Undo become append-only (an `undo` marker) as part of this?
4. Should `state.rest` use the planned rest length or the recorded one when both exist?
