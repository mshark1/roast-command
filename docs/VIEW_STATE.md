# View-state contract: Python server ↔ browser

The server owns the cook. That means the engine, the cook store, the radio and the clock.
Browsers only render what the server sends and post commands back. This document is the
interface between `roastcmd/server/` (server agent) and `web/` (dashboard and 3D agents). Change
it only deliberately, and update the example fixture (`web/fixtures/state.json`) with it.

Base URL: `http://<pc>:8433/`, served on the LAN so the TV, laptop and phones can connect.

## Pages (static files from `web/`)

| Path | Page |
|---|---|
| `/` | Command center. This is mock-up A (`mockups/command-center.html`), wired to live data. |
| `/setup.html` | New-cook setup and planner (mock-up `setup.html`). |
| `/phone.html` | Phone status view (mock-up `mobile.html`). |
| `/debrief.html` | Past cooks. With `?cook=<id>`, that cook's debrief. Its fixture is `web/fixtures/debrief.json`. |
| `/roast3d/demo.html` | Standalone 3D viewer demo (3D agent). |
| `/assets/*` | The repository's `assets/` folder (glb and cross-section JSON). |

Every page also works with `?fixture=1`, which loads `web/fixtures/state.json` instead of
connecting, and with `?fixture=1&play=1`, which steps through `web/fixtures/cook_timeline.json`
when that file exists.

## Control vs. view

At startup the server makes a random control key and prints two URLs: a view URL and
`.../?key=<key>`, the control URL. Clients with the key may send commands and get
`can_control: true`; everyone else is read-only. Pages keep the key in `sessionStorage` and
send it as the `X-Roast-Key` header.

## Transport

* `GET /api/state` returns a full `State` snapshot.
* `WS /ws` (append `?key=` to get control) sends:
  * on connect: `{"type": "snapshot", "state": State}`, including the full reading history;
  * `{"type": "readings", "readings": [Reading, ...]}`, batched, at most once a second;
  * `{"type": "state", "state": State}`, the same as a snapshot but with
    `readings` omitted. It is sent whenever the prediction, events, plan, phase or probe health
    change, and at least every 60 s;
  * `{"type": "notice", "id": str, "level": "info"|"warn"|"alarm", "text": str, "t": iso}`
    for radio relinks, dropouts, a stopped radio, command errors and similar, and the pull
    alerts from `roastcmd/alerts.py` (warn about 15 and 5 min before the forecast pull, alarm
    when the coolest meat probe reaches the pull temperature). Pages play a chime for `warn`
    and a repeating alarm for `alarm` (`web/js/alerts.js`); `level` is the contract for that.
* Clients keep the reading history themselves: the snapshot, then appended `readings`
  batches. On reconnect they replace it with the new snapshot. Countdowns tick locally from
  `now` plus the local time elapsed × `speed`.

## State

All datetimes are ISO-8601 with offset. Temperatures are °F. Any field may be `null` when it is
not known yet, and pages must render `null` gracefully, as "--" or with the panel dimmed.

```jsonc
{
  "now": "2026-12-24T16:12:00-08:00",   // server clock (virtual clock in demo mode)
  "speed": 1,                            // demo/replay time multiplier; 1 = live
  "mode": "live",                        // "live" | "demo" | "replay"
  "can_control": true,
  "cook_id": "20261224-1340-xmas",       // null = no active cook: pages show the setup prompt
  "phase": "low_roast",                  // setup|low_roast|rest|sear_preheat|sear|done
  "oven_setpoint_f": 250,
  "roast": { /* models.Roast as a dict */ },
  "plan":  { /* models.CookPlan as a dict; dinner_time ISO or null */ },
  "profile": {                       // profiles.display_info(); null when there is no cook
    "id": "prime-rib-cold-start",    // id and name are null for cooks without a known profile
    "name": "Prime rib, medium-rare", // ends in " (changed)" if the cook departs from the method
    "cut": "prime_rib", "cut_name": "prime rib",
    "safe_temp_f": null,             // e.g. 165 for chicken: must be reached before serving
    "visual": "rib_roast"            // 3D look, see web/js/looks.js; unknown = standard roast
  },
  "events": [ { "t": "...", "phase": "low_roast", "oven_setpoint_f": 250, "note": "" } ],
  "readings": [ { "t": "...", "probe_id": "tp08s-1", "role": "meat", "temp_f": 92.7, "source": "rtl_433",
                  "signal": { "scale": "dbfs", "rssi_db": -9.1, "snr_db": 22.4, "noise_db": -31.5 } } ],
                                     // signal: only when the source reports it (see probes)
  "prediction": { /* models.Prediction.to_dict(), or null before the first prediction */ },
  "prediction_history": [            // at most 1 point per 5 min, oldest first
    { "computed_at": "...", "pull_time": "...", "pull_time_lo": "...", "pull_time_hi": "...",
      "dinner_ready_time": "..." }
  ],
  "probes": [
    { "probe_id": "tp08s-1", "role": "meat", "label": "probe 1", "source": "rtl_433",
      "last_seen": "...", "last_temp_f": 92.7, "stale": false,   // stale = silent > 3 min
      "signal": { "scale": "dbfs", "rssi_db": -9.1, "snr_db": 22.4, "noise_db": -31.5 } }
      // signal: of the last reading, or null (manual, sim, or a source without levels).
      // Compare values only within one scale: "dbfs" = rtl_433, relative to the receiver's
      // full scale; "dbm" = Bluetooth LE. Any of the three numbers may be missing.
  ],
  "schedule": [                      // planned phase starts; from the engine/plan
    { "phase": "rest", "start": "...", "estimated": true }
  ],
  "radio": { "enabled": true, "running": true, "gain": 30, "last_packet": "..." },
  "peak_temp_f": null                // predicted carryover peak; null without meat readings or a logged pull, and for chicken
}
```

Notes for page builders:
* `plan.rest_uncovered` says how the roast rests (bare, or tented with foil). Don't infer it from
  `plan.cold_start`.
* `plan.cookers` maps a phase to a cooker id. It is left out when the cook names no cookers, which is
  every cook until #22.
* The oven preheats for the sear during the rest, so dinner is ready `max(rest_min, sear_preheat_min) +
  sear_min` after the pull. `sear_min` 0 means no sear: dinner is ready `rest_min` after the pull,
  `schedule` has no `sear_preheat` / `sear` rows, and those commands are refused. Use `hasSear(plan)`. `schedule` and `prediction.dinner_ready_time` use the same calculation.
* `prediction.profile` is `[[depth_fraction, temp_f], ...]` with 0 = surface and
  1 = thermal center. The 3D cutaway colors from it.
* `prediction.core_forecast` is `[[iso, temp_f], ...]`. There is no per-point
  uncertainty yet, so draw the cone from `pull_time_lo` and `pull_time_hi` only, and
  label it as the pull-time range.
* `prediction.notes` are plain strings. A note starting with "PULL NOW" is an alarm. Notes
  starting with "NOT SAFE" (poultry below its safe temperature) and ones that mention "off-center",
  "hot" or "cold" are warnings. Pages must always show a "NOT SAFE" note, whatever else they cap.
* The coolest meat probe decides "PULL NOW", but only among probes heard within 3 minutes of the newest
  meat reading, the same limit as `probes[].stale`, or within 10 minutes
  for a typed-in reading. A note (a warning, with "colder" in it) names a probe left out.
* `peak_temp_f` is a prediction for the coolest meat probe, in every phase: label it "expected", not
  "peaked at". It assumes the roast keeps resting, and the peak often comes after `rest_min`. It is
  raised if that probe reads higher during the rest; sear readings do not count. It is null for cuts
  with a fixed carryover (chicken): that is a rule of thumb, so show `profile.safe_temp_f` instead.
* `prediction.status`: `insufficient_data` | `ahead` | `on_track` | `behind`. It stays `insufficient_data`, with no
  `recommendation`, until the coolest meat probe is a fifth of the way from its start to the pull temp;
  a note says at what temperature advice starts.

## Commands (need the control key)

`POST /api/command` takes `{"cmd": ..., "args": {...}, "t": iso | null}`, where `t` defaults to now
and lets a command be backdated by up to 48 hours. Temperatures outside a plausible range are refused
(`roastcmd/limits.py`); `POST /api/cook` checks its values the same way, as a 400 naming the field. The response is `{"ok": bool, "message": str}`, followed by a
pushed `state` update.

| cmd | args | Same as CLI |
|---|---|---|
| `in` | `{"setpoint_f"?: n}` | `in [250]` (cold start: when the oven is switched on) |
| `pull` / `preheat` / `sear` / `done` | `{"setpoint_f"?: n}` | phase changes |
| `setpoint` | `{"setpoint_f": n}` | `sp 225` |
| `door` | `{}` | `door` |
| `reading` | `{"probe": "m"\|"m2"\|"o", "temp_f": n}` | manual reading |
| `dinner` | `{"time": "18:30"}` | `dinner 18:30` |
| `pulltemp` | `{"temp_f": n}` | `pulltemp 120` |
| `undo` | `{}` | `undo` |

Other endpoints:
* `POST /api/cook` starts a new cook from `{roast: {...}, plan: {...}, label?}`. `plan.profile` is the
  profile id (default: the first profile); its defaults, from `roastcmd/profiles.py`, fill in any plan
  field left out, plus `roast.cut` and `roast.bone_in`. An unknown id is a 400.
* `GET /api/profiles` returns `profiles.catalog()`: `{default: id, profiles: [...]}`. Each profile has
  `id`, `name`, `description`, `cut`, `cut_name`, `has_ribs`, `bone_in`, `visual`,
  `safe_temp_f`, `probe_hint`, `probe2_hint` (null, or the other muscle for a second probe), `example: [weight_lb, length_in, girth_in]`,
  `pull_options: [[temp_f, text], ...]` and the default for each `CookPlan` field it sets. No key needed.
  Fixture mode reads the same object from `web/fixtures/profiles.json`.
* `POST /api/cook/resume` with `{"cook_id"?: str}` resumes a cook; the default is the most recent one
  recorded on this machine. An imported cook is resumed only by its id.
* `GET /api/cooks/{cook_id}/export` returns the cook as a zip (`application/zip`). `?raw=1` adds the raw radio
  log, which can hold neighbours' thermometer ids. Needs the control key. Errors are `{ok, message}`: 404 for an
  unknown cook, 413 if it is too big.
* `POST /api/cooks/import` takes such a zip as the raw request body (not a form) and returns
  `{ok, message, cook_id, original_id}`. `cook_id` differs from `original_id` when that id was taken;
  `original_id` is null if the zip does not name one. It does not change the live cook or push a `state`.
  Needs the control key. Errors are `{ok, message}`: 400 for a bad zip, 413 over 32 MB or if its files are too big.
* `GET /api/plan_preview?weight_lb=&length_in=&girth_in=&...` takes any `Roast` or `CookPlan` field, with the
  same defaults as `POST /api/cook`, and returns the setup screen's numbers:
  `{prior_minutes: {p10, p50, p90}, put_in_by: iso|null, table: [{oven_f, p10, p50, p90, put_in_by}]}`.

## Past cooks

The server computes these from the cook's folder each time (`roastcmd/debrief.py`), so nothing is
saved and they work for any cook, finished or not. Times, units and errors (`{ok, message}`) are as
above. Reading needs no key. An id that is not in the cooks folder is a 404; a cook whose files are
missing or can't be read is a 400 (and listed with a `problem`).

* `GET /api/cooks` returns `{cooks: [...]}`, newest first. Each cook has `id`, `label`, `created` (the clock
  time in the id, which does not say its time zone, sent as UTC: show it in UTC),
  `start` (roast in, or null), `cut_name`, `weight_lb`, `finished` (marked done), `phase`,
  `error_min` (below, or null) and `problem`: null, or why the cook's files could not be read.
* `GET /api/cooks/{cook_id}/debrief` returns the same fields (without `error_min` and `problem`) plus:

| Field | What |
|---|---|
| `accuracy` | The headline. `error_min` is the error of the last forecast at or before `halfway` between roast in and pull. Also that `forecast`, and `in_window`: was the pull inside its 80% window |
| `forecast` | `points`, at most one per 5 min for the chart, and `checkpoints` at 0, 25, 50, 75 and 100% of the way to the pull. Each has `computed_at`, `pull_time`, `pull_time_lo`, `pull_time_hi`, `error_min` |
| `pull`, `dinner` | `t` (actual), `target`, `late_min`. The pull also has `reached`: when the coolest meat probe first read the pull temperature |
| `phases`, `rest` | Time in each phase. `rest.minutes` is the whole time from the pull to the sear, or to done without one |
| `temps` | For each meat probe `at_pull_f`, the highest reading in the rest `peak_f`, and `carryover_f` between them. `still_rising`: the rest ended before it peaked. `forecast_peak_f` is a prediction, not a reading |
| `oven` | Set point against the middle (median) probe reading for each `periods` entry, once settled; `offset_f` over all of them; `heatup_min` for a cold start; the hottest reading for the sear |
| `gaps` | Radio probes silent for longer than the stale limit, until the sear (meat) or done (oven); a cook never marked done ends at its last reading or button press |
| `notes`, `problems`, `can_control` | The free-text note; files that could not be read; whether this request had the control key |

  `error_min` is forecast minus actual: + means the forecast was too late. `late_min` is actual minus
  target: + means it happened late. A null value has its reason in the `why` beside it.
  Only forecasts made during the low roast and before the logged pull count. The targets come from
  the plan as it was last saved. Alarms are not recorded, so they are not reported.
* `POST /api/cooks/{cook_id}/notes` (control key) takes `{"text": str}`, at most 10,000 characters, and
  replaces the note in the cook's `notes.txt`. It returns `{ok, message, notes}` with the text as saved.
