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
| `/notifications.html` | Kept alerts of every cook and of the app (`GET /api/notices`). With `?cook=<id>`, just that cook's. An alert of a running cook (from the overview) links to its live screen, any other to its debrief. Its fixture is `web/fixtures/notices.json`. |
| `/record.html` | Rank and trophies (`GET /api/awards`). Its fixture is `web/fixtures/awards.json`. |
| `/probes.html` | Every device the radio hears and the supported models (`GET /api/radio/heard`, `GET /api/radio/models`, both in `docs/SERVER.md`). Its fixtures are `web/fixtures/heard.json` and `web/fixtures/models.json`. |
| `/settings.html` | Every setting of this browser. It reads `GET /api/awards` for the looks the Record unlocks. |
| `/faq.html` | Questions and answers (static text, no data). `faq.html#<id>` opens that question. It is not on the phone bar; the setup page links to it (in a new tab) and Home has a link at the foot. |
| `/cooks.html` | Overview of every cook (`GET /api/overview`): cards with links to each cook's pages, cooks that can be resumed, which cook holds each probe, close a cook, move or share a probe. It polls the overview and has no WebSocket, so it shows no notices and plays no alarm sound: alarms sound on each cook's dashboard and phone pages. It does show the radio's open battery-change questions (`radio.relink`) with **Accept** / **Not mine**. |
| `/roast3d/demo.html` | Standalone 3D viewer demo (3D agent). |
| `/assets/*` | The repository's `assets/` folder (glb and cross-section JSON). |

Every page also works with `?fixture=1`, which loads `web/fixtures/state.json` instead of
connecting, and with `?fixture=1&play=1`, which steps through `web/fixtures/cook_timeline.json`
when that file exists. The overview (and the cook count on the other pages) reads
`web/fixtures/overview.json` in fixture mode.

The dashboard and phone pages take `?cook=<cook_id>`: they open `WS /ws?cook=` and send commands to
`/api/cooks/{cook_id}/command`. Without it they use the bare paths, as before. When the server answers
409, or a socket gets a `cooks` message and is closed (4409, 4404), they go to `/cooks.html`. The setup
page stays: when the probe map has probes it shows a probe picker built from the overview, and after a start
or resume it opens `/?cook=<new id>`.

## Control vs. view

At startup the server makes a random control key and prints two URLs: a view URL and
`.../?key=<key>`, the control URL. Clients with the key may send commands and get
`can_control: true`; everyone else is read-only. Pages keep the key in `sessionStorage` and
send it as the `X-Roast-Key` header.

## Several cooks

The server can run several cooks at once (#21). Each cook has its own `State`, addressed by its
cook id. A cook is **active** while the server holds it: from when it is started or resumed until
it is closed (`POST /api/cooks/{cook_id}/close`), or until another cook is started or resumed
after it reached `done`. A cook that is done stays active until then, so its page still shows it
and `undo` still works. When a new cook closes it, its pages first get an `info` notice saying so. Cooks on disk that are not active are not addressable; resume them.

The paths without a cook id are the ones today's pages use. They mean "the only active cook":

| Active cooks | `GET /api/state` | `POST /api/command` | bare `WS /ws` |
|---|---|---|---|
| None | The State with no cook | `{ok: false}` (no cook) | The State with no cook |
| One | That cook's State | That cook | That cook |
| Two or more | 409 | 409 | One `cooks` message, then the server closes it (code 4409) |

The 409 body is `{"ok": false, "message": str, "cook_ids": [id, ...]}`. The server never guesses.
A bare socket that was open when a second cook started gets the same `cooks` message and is
closed. A page that gets either should let the person pick a cook (the overview).

| Path | What |
|---|---|
| `GET /api/cooks/{cook_id}/state` | That cook's `State`. 404 with `{ok, message, cook_ids}` if the cook is not active. |
| `WS /ws?cook={cook_id}` | That cook's messages, as below. Not active: one `cooks` message, then closed (code 4404). The socket of a cook that is closed later gets the same. |
| `POST /api/cooks/{cook_id}/command` | A command for that cook (see Commands). 404 if not active. |
| `POST /api/cooks/{cook_id}/close` | Stop holding the cook (control key). Its files stay; it can be resumed. 404 if not active. |
| `GET /api/overview` | The `Overview` below. No key needed. |

`cooks` message: `{"type": "cooks", "cook_ids": [id, ...], "message": str}`, the active cook ids.

```jsonc
// Overview
{
  "now": "...", "speed": 1, "mode": "live", "can_control": false,
  "radio": { "enabled": true, "running": true, "gain": 30, "last_packet": "...", "silent_since": null,  // the one radio
             "relink": [] },          // every open battery-change question (see the cook State)
  "probes": [                         // every probe in data/probes.json; [] without --radio
    { "probe_id": "tp07s-1", "role": "ambient", "label": "oven air",
      "cook_ids": ["20261224-1340-rib"],   // active cooks holding it; [] = unassigned: its readings
                                           // go to data/radio/unassigned.jsonl, not into a cook
      "last_seen": "...", "last_temp_f": 251.0 }   // last radio reading, assigned or not; or null
  ],
  "cooks": [                          // active cooks, in the order they were started
    { "cook_id": "20261224-1340-rib", "name": "Prime rib, medium-rare",  // name: as State.cook_name
      "phase": "low_roast",           // null only while the cook has been busy since it started
      "profile": { /* as State.profile */ },
      "meat_f": 92.7,                 // coolest meat probe heard within 3 min, or null
      "oven_f": 251.0,                // latest oven air reading heard within 3 min, or null
      "oven_setpoint_f": 250, "pull_temp_f": 118,
      "status": "on_track",           // prediction.status, or null before the first prediction
      "pull_time": "...", "dinner_ready_time": "...",   // from the prediction, or null
      "pull_due": null,               // prediction.fitted_params.pull_due in the low roast: show that the pull is due, not a time
      "probe_ids": ["tp08s-1", "tp08s-2", "tp07s-1"],  // radio probes this cook holds
      "attention": { "level": "alarm", "id": "20261224-1340-rib/n7", "t": "..." } }  // newest alarm or warning
                                      // (level "alarm" or "warn"; id = that notice's id), or null. Dropped
                                      // 10 minutes after `t`. The menu badges a cook you are not viewing
                                      // until the viewer's browser has seen that id (opening the cook counts).
  ],
  "resumable": ["20261223-1700-loin"] // unfinished cooks from the last 24 h that are not active
}
```

A cook busy with a slow forecast answers with the numbers from its last overview.

## Transport

* `GET /api/state` returns a full `State` snapshot (see Several cooks for which cook).
* `WS /ws` (append `?key=` to get control, `&cook=<id>` for one cook) sends:
  * on connect: `{"type": "snapshot", "state": State}`, including the full reading history;
  * `{"type": "readings", "readings": [Reading, ...]}`, batched, at most once a second;
  * `{"type": "state", "state": State}`, the same as a snapshot but with
    `readings` omitted. It is sent whenever the prediction, events, plan, phase or probe health
    change, and at least every 60 s;
  * `{"type": "notice", "id": str, "level": "info"|"warn"|"alarm", "text": str, "t": iso,
    "cook_id": str|null, "cook_name": str|null}`
    for radio relinks, dropouts, a stopped radio, command errors and similar, and the pull
    alerts from `roastcmd/alerts.py` (warn about 15 and 5 min before the forecast pull, alarm
    when the coolest meat probe reaches the pull temperature; and, at most twice, a `warn` that asks for a first meat
    reading while there is none: #231). Pages play a chime for `warn` (unless turned off in the settings)
    and a repeating alarm for `alarm` (`web/js/alerts.js`); `level` is the contract for that.
    Notices from **every** cook go to **every** socket, so an alarm for one cook shows on the
    other's pages: `cook_id` and `cook_name` say which cook it is about (null: about none, e.g.
    the server, or the radio: a stopped radio). A quiet probe is a notice of the cook that
    holds it, and so is a radio notice about probes (the battery-change question and its answer):
    it goes once to each active cook holding one of those probes, so a shared air probe's question
    comes twice, once per cook; with no cook holding them it has a null `cook_id`. The text does not name the cook; with several cooks, pages should show
    `cook_name` with it. `id` is unique across cooks.
    A pull alarm also has `"pull_alarm": str`. A missed one is raised again, as a new notice with a new `id`
    but the same `pull_alarm`: every 5 min with the reading now, or every 10 min when there is no recent
    reading (radio over 3 min old, typed in over 10 min for the first request). That goes on until the
    roast is marked pulled, the reason goes away, or the alarm is silenced (the `silence` command). The newest one
    replaces the older ones of its cook, whose readings are out of date.
    A silence covers only the alarm that was silenced, never the rest of the cook:
    a request to check stays silenced until there is a newer meat reading. If the readings then stop
    again, it asks again, at least 10 min after it last sounded. A pull alarm stays silenced until the coolest
    reading has been more than 2 F below the pull, or below it at all for 5 min. Either ends when the pull temperature is
    changed by 2 F or more. `pull_alarm` follows the same rule whether or not the server knows of a silence, so a
    page that can only remember the id stays silent, and sounds again, when the others do. An alarm that nobody
    silenced on the server sounds as soon as a short dip is over, with the same id. An alarm from a probe that may have moved is a separate one: silencing it does
    not silence the alarm that comes when the model's estimate also reaches the pull. After a silence ends, the next
    alarm has a new `pull_alarm`. A server restart forgets silences.
    An alert about a step has `"step_alert": str` instead, its kind: `pull-soon` (both warnings before the pull),
    `first-reading` (asks for a first meat reading; a reading or the pull ends it, and an undo does not raise it again), `preheat`,
    `preheat-missed`, `sear-in`, `oven-late`, `sear-out` or `rest-over`. If it is raised again while up, an `alarm_over` comes first. It is not for `silence`.
  * `{"type": "alarm_over", "pull_alarm": str, "cook_id": str}`, to every socket: that pull alarm no longer holds
    (a reading answered it, the roast was marked pulled, or another alarm took its place). Pages take down its notices and
    banner and stop its sound, and leave every other alarm alone. State has the one that still holds in `pull_alarm`.
    With `"step_alert": str` in place of `pull_alarm`, it ends that cook's alerts of that kind in the same way: a later
    step was marked (the pull, the preheat, the sear, done), or a changed time made it due later. `sear-in` stays up when only
    the preheat is marked, unless it went by the planned preheat time and that is now later. An undo of the pull ends all alerts
    for the steps after it; any other undo ends nothing. If the mark that ended an alert is undone, the alert
    is raised again. State has the kinds that still hold in `step_alerts`; for the **other** active cooks, a socket
    gets an `alarm_over` for each kind that is not up right after its snapshot, so a page that was away catches up.
    After a battery change the radio never switches a probe to a new transmitter on its own: it
    asks with an `alarm` notice that also has `"relink": {"model": str, "old_id": str, "new_id": str}`.
    Pages with the control key show **Accept** / **Not mine** on it, which call
    `POST /api/radio/relink` (below); the CLI answers with `relink yes` / `relink no`. The open
    questions are also in State (`radio.relink`), and pages show the question and its buttons from
    there: a page opened or reloaded after the notice still has it, and a question sent to two cooks
    shows once. An unanswered question is raised again (a new notice) every 20 min while the new
    transmitter is on the air, and withdrawn once it has gone quiet.
  `readings` and `state` go only to sockets of their cook, and to bare sockets while it is the
  only active cook.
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
  "cook_name": "Prime rib, medium-rare", // short name for this cook: the profile's name without
                                         // " (changed)", else the cut's; null with no cook
  "phase": "low_roast",                  // setup|low_roast|rest|sear_preheat|sear|done
  "oven_setpoint_f": 250,
  "roast": { /* models.Roast as a dict */ },
  "plan":  { /* models.CookPlan as a dict; dinner_time ISO or null */ },
  "profile": {                       // profiles.display_info(); null when there is no cook
    "id": "prime-rib-cold-start",    // id and name are null for cooks without a known profile
    "name": "Prime rib, medium-rare", // ends in " (changed)" if the cook departs from the method
    "cut": "prime_rib", "cut_name": "prime rib",
    "safe_temp_f": null,             // e.g. 165 for chicken, 145 for pork: must be reached before serving
    "safe_spot": "the thickest part", // what must reach it, for use in a sentence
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
  "radio": { "enabled": true, "running": true, "gain": 30, "last_packet": "...", "silent_since": null,
             "relink": [             // open battery-change questions about this cook's probes, or probes
                                     // no active cook holds (no cook: all of them); [] when none
               { "model": "Thermopro-TP12", "old_id": "53", "new_id": "118",
                 "probe_ids": ["tp08s-1", "tp08s-2"], "text": "tp08s-1 and tp08s-2 have been silent 12 min, ..." } ] },
                                     // enabled/running/gain: the server's one radio. last_packet: the last
                                     // radio reading from a probe this cook holds (no cook: from any probe)
                                     // silent_since: set once rtl_433 has printed nothing at all for 2.5 min while a cook holds probes: to
                                     // the last line it printed, or to when that cook began waiting if later. null again when
                                     // it prints. The pages then call a probe that was still heard at that time "radio
                                     // silent", not "lost". A radio that printed nothing this run is never silent: rtl_433 prints
                                     // nothing when no probe is on.
  "pull_alarm": null,                // id of the pull alarm whose reason still holds, silenced or not; see "Transport"
  "step_alerts": [],                 // kinds of step alert raised and still holding, e.g. ["sear-out"]; see "Transport". After a
                                     // server restart it may name one that was never raised
  "peak_temp_f": null,               // predicted carryover peak; null without meat readings or a logged pull, for chicken,
                                     // and for pork until it has risen in the rest (see below)
  "rest_oven": null,                 // in the rest and the preheat of a cook with a sear: what to do about the sear oven, e.g.
                                     // {"step": "heat", "rest_over": false, "marked": false, "target_f": 550, "oven_f": 252.1}
  "cookers": {}                      // the saved cookers plan.cookers names, by id: {"top-oven": {"name": "Top oven", "kind": "oven"}}
}
```

Notes for page builders:
* `plan.rest_uncovered` says how the roast rests (bare, or tented with foil). Don't infer it from
  `plan.cold_start`.
* `plan.serve_temp_f` is the serving temperature the cook is planned from, or null. When it is set,
  `plan.pull_temp_f` is worked out by the engine and changes during the cook, by several degrees after an oven change:
  always show the latest, as "about". It stops changing at the pull. A `pulltemp` command clears `serve_temp_f`. If a new
  cook sends both, `serve_temp_f` wins. For
  these cooks `prediction.fitted_params.carryover_f` is the rise counted on. No page uses it yet (#128).
* `plan.cookers` maps a phase to a cooker id. It is left out when the cook names no cookers.
  Show the name from `cookers`, and go by its `kind` (`oven`, `smoker` or `grill`), not by words in the id. An id is
  missing from `cookers` when this server has no record of it, e.g. for a cook from another computer: show the id then.
* The oven preheats for the sear during the rest, so dinner is ready `max(rest_min, sear_preheat_min) +
  sear_min` after the pull. An oven probe that reads sear temperature after the pull removes the preheat: the sear can
  start when the rest ends, or now if it has. `sear_min` 0 means no sear: dinner is ready `rest_min` after the pull,
  `schedule` has no `sear_preheat` / `sear` rows, and those commands are refused. Use `hasSear(plan)`. `schedule` and `prediction.dinner_ready_time` use the same calculation.
* `rest_oven` is the engine's answer (`CookEngine.rest_oven`) to what the cook should do about the sear oven. It is null
  outside the `rest` and `sear_preheat` phases and for a cook with no sear, and it is null in the preheat if no pull was logged (the pages then keep
  their older text). The oven note in `prediction.notes` (the rest note, or in the preheat "Preheating for the sear." and its relatives) agrees with it, and it goes by
  the same check as the "Roast in for the sear now" alarm, so don't judge the oven probe again in a page
  (`web/js/rest-oven.js` has the words). It is worked out for each State, so it can be up to one forecast (30 s) newer than the note.
  `rest_over`: the planned rest has ended. `marked`: the preheat was marked (always true in `sear_preheat`). `target_f`: the sear
  temperature, the one logged with the preheat if there is one. `oven_f`: the last oven reading, null with no recent one.
  `step`: `in` (the oven is at sear temperature: roast in when the rest ends, or now if `rest_over`), `heat` (it is not:
  heat it now), `heating` (it is not, but the preheat is marked) or `check` (the rest and the planned preheat are over and there is no recent
  oven reading: it may be there already, so look first; with no oven reading and the preheat marked, `step` stays `heating` until the
  planned preheat is over, as the alarm waits). An older server does not send the field.
  An alarm that is already up can outlast the answer: if the oven cools or its probe goes silent after "Roast in for the
  sear now", `step` changes and the alarm stays until the next step is marked.
* `prediction.profile` is `[[depth_fraction, temp_f], ...]` with 0 = surface and
  1 = thermal center. The 3D cutaway colors from it. The fraction is of the model's effective radius,
  `prediction.fitted_params.effective_radius_in`, not of `roast.girth_in / 2π`: depth in inches =
  fraction × that radius. It is missing before the first fit and after the pull (#122).
* `prediction.core_forecast` is `[[iso, temp_f], ...]`. There is no per-point
  uncertainty yet, so draw the cone from `pull_time_lo` and `pull_time_hi` only, and
  label it as the pull-time range.
* `prediction.notes` are plain strings. A note starting with "PULL NOW" (a meat reading is at the pull
  temperature) or "CHECK NOW" (only the model says so, and there is no fresh meat reading) is an alarm. Notes
  starting with "NOT SAFE" (poultry or pork below its safe temperature) and ones that mention "off-center",
  "hot" or "cold" are warnings. Pages must always show a "NOT SAFE" note, whatever else they cap.
* The coolest meat probe decides "PULL NOW", but only among probes heard within 3 minutes of the newest
  meat reading, the same limit as `probes[].stale`, or within 10 minutes
  for a typed-in reading. A note (a warning, with "colder" in it) names a probe left out.
* `prediction.fitted_params.pull_due` is null until the pull is due in the low roast, then
  `{"reading": bool, "estimated": bool, "doubt": bool, "past_f": n, "estimate_f": n, "read_f": n|null, "read_min": n|null,
  "read_at": iso|null, "since": iso|null, "well_past": bool}`.
  `reading`: a meat reading says so ("PULL NOW"); false: only the model does ("CHECK NOW"), and `since` is
  when the model passed the pull temperature. `past_f` is how far past it the meat is, by the model's
  estimate when `estimated` is true (the last reading, `read_f`, is `read_min` minutes old). Never show an estimate as a
  reading. `doubt`: the reading is from a probe that may have moved. `past_f` then goes by the model only and can be
  negative, and must not be shown as a fact. `well_past`: say how far past the pull it is, in place of the status (see `status` below).
  `pull_time` is then `computed_at`, so it moves with the clock: show that the pull is due, not a countdown.
* A meat probe that rises faster than meat heats may have moved (`spikes.moved_probes`, #194). A `warn` notice
  says so once. "PULL NOW" still appears, with what to check. After the pull the note stays "NOT SAFE YET"
  until a typed-in reading from another thermometer: if it agrees with the probe (within 2 F), the probe counts
  again; if not, the typed-in readings and the other probes decide. Putting the probe back does not clear it by
  itself. A probe that had already reached the safe temperature after the pull keeps that. A slip in small steps is
  found too, and the readings from where the rise began do not count (`ProbeMove.began`, #239).
* The safe-temperature note and the debrief use one rule (`roastcmd/safecheck.py`, #235). A hand check from the 10 minutes
  before the pull that was not repeated in the rest counts as that probe line's reading, so a low one keeps the note at
  "NOT SAFE YET" until that spot is checked again. It is left out only when it was in line with a probe that reached the
  safe temperature in the rest. Once a typed-in line has a reading in the rest, only the rest counts for it (the spot was
  checked again), so an early safe check cannot hide a later low one. When the lowest number is a hand check, the note
  names it and says where to enter the next one ("Your hand check read 140 F at 13:08 ... enter it as Meat 1"). A cook
  marked done with no pull logged uses the time it was marked done as the pull. A reading in the sear still counts on
  the live page; the debrief stops at the sear.
* `peak_temp_f` is a prediction for one probe, the coolest meat probe (after the pull: the coolest at the
  pull; the others don't change it), in every phase: label it "expected", not "peaked at". It assumes the roast keeps resting, and the peak often comes after `rest_min`. It is
  never below what that probe has read in the rest; sear readings do not count. Once the probe has
  rested 5 min and risen 2 F since the pull, it follows the probe: the model's rest curve is scaled to
  the rise read so far, and a note says "Expected peak ~X F around HH:MM". If that probe goes silent, the value holds at its last
  forecast, with no age limit (`probes[]` shows that it is stale). If it reads less than 2 F above the pull again,
  as when it is taken out of the meat, it is no longer followed: pork goes back to null, and other cuts to the
  model's own peak. How well the followed peak matches a real one is not yet checked (provisional, #128).
  It is null for a bird
  (chicken), and for a cut with a fixed carryover (pork) until then: before that the carryover is a
  rule of thumb, so show `profile.safe_temp_f`. A predicted peak never clears a "NOT SAFE" note: that
  goes by readings only. The server keeps predicting after `done` while an unseared rest may still be
  rising (`rest_min` + 45 min from the pull), so the value keeps moving after a cook is marked done.
* `prediction.status`: `insufficient_data` | `ahead` | `on_track` | `behind`. It stays `insufficient_data`, with no
  `recommendation`, until the coolest meat probe is a fifth of the way from its start to the pull temp;
  a note says at what temperature advice starts. The exception is a cook that is clearly late: from 20 min in, if
  even `pull_time_lo` misses the target pull by more than the on-track band (10-20 min), it is `behind` and can have a
  `recommendation` (never to lower the oven). It goes back to `insufficient_data` once `pull_time_lo` no longer
  misses the target, for example after the oven is raised. Once the roast is 5 F or more past its pull temperature
  (`pull_due.past_f`) and still in, it is `behind` with `minutes_vs_target` null, whatever the dinner time (#196), and
  `pull_due.well_past` is true. Both stay until it is less than 3 F past, so a wobble does not flip them. From the pull temperature on
  it is never `ahead`: a roast that is ready long before dinner is `on_track` with `minutes_vs_target` null, until the coolest
  reading is more than 2 F below the pull. A server restart forgets these margins and starts from the reading.
  If only a probe that may have moved says that the pull is due, it is `insufficient_data`: pages say "Check the probe".
* `prediction.minutes_vs_target`: + is ahead, - is behind, null without a dinner time. Until the pull it compares the
  forecast pull with the planned one, which is `plan.buffer_min` before the latest pull. From the pull on (rest, sear
  preheat, sear, done) the buffer no longer counts: it is the dinner time minus `dinner_ready_time`, and `status` follows
  it. So a cook with a buffer that is pulled exactly on plan goes from on track to ahead by the buffer (#243).
* In the `setup` phase the last note compares the oven probe with the start the plan assumes (`oven.oven_check`). It
  is a warning when a cold-start oven is already hot, or a preheated one is holding away from its set point (and has
  stopped climbing or cooling). A preheated oven whose air has held near the set point for 5 min gets a note that the
  air is up to temperature and the walls need about 10 min more; at 15 min it is ready, and the server also sends one
  `warn` notice, so the pages chime.

## Commands (need the control key)

`POST /api/cooks/{cook_id}/command` (or `POST /api/command` for the only active cook, see Several
cooks) takes `{"cmd": ..., "args": {...}, "t": iso | null}`, where `t` defaults to now
and lets a command be backdated by up to 48 hours. Temperatures outside a plausible range are refused
(`roastcmd/limits.py`); `POST /api/cook` checks its values the same way, as a 400 naming the field. The response is `{"ok": bool, "message": str}`, followed by a
pushed `state` update. A command with a bad value or an unknown name is still a 200, with `ok: false`; without the control key it is a 403.

| cmd | args | Same as CLI |
|---|---|---|
| `in` | `{"setpoint_f"?: n}` | `in [250]` (cold start: when the oven is switched on) |
| `pull` / `preheat` / `sear` / `done` | `{"setpoint_f"?: n}` | phase changes |
| `setpoint` | `{"setpoint_f": n}` | `sp 225` |
| `door` | `{}` | `door` |
| `reading` | `{"probe": "m"\|"m2"\|"o", "temp_f": n}` | manual reading |
| `dinner` | `{"time": "2030-01-01T18:30:00-08:00"}` | `dinner 18:30` (pages send ISO with the browser's offset; a bare `"18:30"` is read in the server's timezone) |
| `pulltemp` | `{"temp_f": n}` | `pulltemp 120` |
| `undo` | `{}` | `undo` |
| `silence` | `{"pull_alarm": str}` | none. Stops that alarm from repeating, on every screen. `ok` too when it is already over |

Other endpoints:
* `POST /api/cook` starts a new cook from `{roast: {...}, plan: {...}, label?, probes?, move?, share?}`,
  alongside any active cooks (it closes the ones already `done`), and returns `{ok, message, cook_id, probe_ids}`.
  `probes` is the list of radio probe ids the cook holds. Left out: with no other cook running, every probe
  in the map (as before); with one running, a 400 asking for them (`[]`: none). A probe another running cook
  holds is a 409 unless it is also in `move` (the other cook loses it) or, for an `ambient` probe, `share`
  (both cooks get its readings: one oven). A meat probe can't be shared (400). Without `--radio`, naming
  probes is a 400. `plan.profile` is the
  profile id (default: the first profile); its defaults, from `roastcmd/profiles.py`, fill in any plan
  field left out, plus `roast.cut` and `roast.bone_in`. An unknown id is a 400.
* `POST /api/probes/assign` (control key) with `{"probe_id": str, "cook_id": str | null, "action": "move" |
  "share" | "remove"}` changes one probe during a cook. `move` (the default) gives it to that cook only,
  `share` adds that cook (`ambient` probes only, while another cook holds it), `remove` takes it from that cook
  (`cook_id` null: from every cook). Readings already logged stay with the cook that had the probe then.
  The cook that loses a probe keeps its readings (chart, fit), drops it from `probes`, and from then on
  its PULL NOW does not wait for it and no note names it. That cook gets a notice saying where the probe
  went (`warn` for a meat probe: check that spot by hand); removing a meat probe says so in `message` too.
  Returns `{ok, message, cook_ids}`, the active cooks holding it now. 400 for an unknown probe or action, 404
  for a cook that is not active.
* `GET /api/profiles` returns `profiles.catalog()`: `{default: id, profiles: [...]}`. Each profile has
  `id`, `name`, `description`, `cut`, `cut_name`, `has_ribs`, `bone_in`, `visual`,
  `safe_temp_f`, `safe_spot`, `probe_hint`, `probe2_hint` (null, or the other muscle for a second probe),
  `length_hint` and `girth_hint` (null, or how to measure this cut), `example: [weight_lb, length_in, girth_in]`,
  `pull_options: [[temp_f, text], ...]` and the default for each `CookPlan` field it sets. No key needed.
  Fixture mode reads the same object from `web/fixtures/profiles.json`.
* Cookers: `GET /api/cookers` returns the user's saved ovens, `{cookers: [{id, name, kind, temp_min_f, temp_max_f,
  convection}]}`, by name. No key needed. `POST /api/cookers` (control key) with `{"name": str}` saves an oven and
  returns `{ok, message, cooker}`; 400 for a missing or bad name (1 to 40 characters), 409 for one already used.
  `plan.cookers` of `POST /api/cook`, e.g. `{"low_roast": "top-oven", "sear": "top-oven"}`, records which one a cook
  uses; an id that is not saved is a 400. No estimate depends on it yet.
* `POST /api/cook/resume` with `{"cook_id"?: str}` resumes a cook alongside any active cooks (a cook
  that is already active is left as it is); the default is the most recent one recorded on this
  machine. An imported cook is resumed only by its id. The response has `probe_notes`: probes the cook does
  not get back because another active cook holds them now (a meat probe is never in two cooks); the cook
  gets the same as `warn` notices. An unknown id, or nothing to resume, is a 404.
* `GET /api/cooks/{cook_id}/export` returns the cook as a zip (`application/zip`). `?raw=1` adds the raw radio
  log: every nearby thermometer heard during the cook, not only yours, with their ids. Needs the control key. Errors are `{ok, message}`: 404 for an
  unknown cook, 413 if it is too big.
* `POST /api/cooks/import` takes such a zip as the raw request body (not a form) and returns
  `{ok, message, cook_id, original_id}`. `cook_id` differs from `original_id` when that id was taken;
  `original_id` is null if the zip does not name one. It does not change the live cook or push a `state`.
  Needs the control key. Errors are `{ok, message}`: 400 for a bad zip, 413 over 32 MB or if its files are too big.
* `POST /api/radio/relink` with `{"model": str, "old_id": str, "new_id": str, "accept": bool}` answers
  the radio's question after a battery change (the `relink` notice). `accept: true` switches the old id's
  probes to the new id, saves the probe map and adds the readings held while asking; `false` drops them and
  ignores the new id until the server stops. Returns `{ok, message}`; needs the control key (403). 400 for a
  bad body; 404 when the radio is off or there is no such open question (answered already, or the old id
  came back). The radio is the server's, not a cook's, so no cook id is needed. The answer is a notice to
  the cooks holding those probes, and the question leaves `radio.relink` in the next `state`.
* `GET /api/plan_preview?weight_lb=&length_in=&girth_in=&...` takes any `Roast` or `CookPlan` field, with the
  same defaults as `POST /api/cook`, and returns the setup screen's numbers:
  `{prior_minutes: {p10, p50, p90}, put_in_by: iso|null, table: [{oven_f, p10, p50, p90, put_in_by}],
  notes: [str]}`. `p10` to `p90` is the 80% range to show. With a dinner time it assumes the cook follows the app's oven
  advice within the plan's oven limits; without one, that the oven is left alone. `put_in_by` is planned from a wider,
  more cautious range, so it can't be worked out from these. `notes` has the engine's "NOT SAFE" warning when the
  pull temperature may never reach the cut's safe minimum, in the same words as `prediction.notes` once the cook runs; otherwise, and with a
  `serve_temp_f` (refused if it is unsafe), it is empty.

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
| `temps` | For each meat probe `at_pull_f`, the highest reading in the rest `peak_f`, and `carryover_f` between them. `still_rising`: the rest ended before it peaked. `forecast_peak_f` is a prediction, not a reading. `reached_safe`: every probe that counts reached `safe_temp_f`; null when that is not known. `safe_why`: set when a probe that may have moved, with no hand check, is the reason. `safe_skipped_f`: the last hand check before the pull on each line, if it was below `safe_temp_f` and was left out of a `reached_safe` true. That takes every check on that line in the 10 min before the pull to read no more than 2 F below a probe that went on to reach it in the rest without a jump first. Each is compared with the probe's readings on both sides of it, the nearest within 10 min, and its warmest in the 30 min before |
| `oven` | Set point against the middle (median) probe reading for each `periods` entry, once settled and without the readings from the recovery after each logged door opening (the model's recovery time, about 4.5 min at 250 F, 11 min at 500 F); `offset_f` over all of them; `heatup_min` for a cold start; the hottest reading for the sear. A period with only recovery readings has the `why` "Every settled oven reading was just after a door opening." |
| `gaps` | Radio probes silent for longer than the stale limit, until the sear (meat) or done (oven); a cook never marked done ends at its last reading or button press |
| `alerts` | The notices the server raised during the cook, oldest first: `[{id, level, text, t, cook_id, cook_name, pull_alarm?}]` (see "Alerts"). A cook from before alerts were kept has `[]` |
| `profile`, `roast`, `plan` | As in State |
| `stale_after_min`, `radio_probes`, `manual_readings`, `door_openings` | The stale limit in minutes, and counts: radio probes with readings, typed-in readings, logged door openings |
| `notes`, `problems`, `can_control` | The free-text note; files that could not be read; whether this request had the control key |

  `error_min` is forecast minus actual: + means the forecast was too late. `late_min` is actual minus
  target: + means it happened late. A null value has its reason in the `why` beside it.
  Only forecasts made during the low roast and before the logged pull count. The targets come from
  the plan as it was last saved. Alerts are the one thing it does not work out: they are read as saved (`alerts`).
* `POST /api/cooks/{cook_id}/notes` (control key) takes `{"text": str}`, at most 10,000 characters, and
  replaces the note in the cook's `notes.txt`. It returns `{ok, message, notes}` with the text as saved.
  Too long is a 400, or a 413 when the request is over 64 KB.

## Alerts

Every notice the server sends (`notice` messages, above) is also kept, so a page opened later can list it (#203).
A cook's notices are appended to `notices.jsonl` in its folder; notices that belong to no cook (the radio
stopped, a question about a probe id) go to `app-notices.jsonl` in the cooks folder. One JSON object per line:
`{id, level: "info"|"warn"|"alarm", text, t, cook_id, cook_name}` (`text` cut to 500 characters). A pull alarm also has
`pull_alarm`: each repeat is kept as its own alert with the same `pull_alarm`, so a page can group them by `cook_id`
and `pull_alarm` (no page does yet). `step_alert` is not kept. It is otherwise the
notice as it was sent; nothing is added to `models.py`.

Only that a notice **happened** is kept. Silencing or dismissing one is not recorded, and neither is `alarm_over`.
Nothing is deleted: the files stay with the cook. The server hands each notice to one background writer with a
bounded queue, so a slow disk never delays the alarm that is being sent; a write that fails is logged once and
dropped, never raised into the cook. A cook's own file is kept whole (a 20 MB ceiling stops a runaway, and logs it).
The app file drops its oldest alerts past 1 MB, and logs that. A damaged line, one that is not UTF-8, or one whose
`t` is not text is skipped when reading, and a write cut short is closed off before the next line. Cooks from before this have
no file and no alerts. Reading needs no key.

* `GET /api/notices?limit=300&info=1` (limit 1 to 1000, anything else is a 422; `info=0` leaves info messages out before the cut) returns `{cooks: [...], app: [...], truncated}`, each newest first and
  cut to `limit`. `cooks` are the notices that name a cook, `app` the rest.
* `GET /api/cooks/{cook_id}/notices` returns `{cook_id, notices: [...]}`, oldest first. An unknown id is a 404.
* The same notices are `alerts` in the cook's debrief (Past cooks, above).
* The Notifications page asks for `?cook=<id>` through the cook's own endpoint, not the list above, so an older cook is never lost behind newer alerts.
* Exporting a cook takes its `notices.jsonl` along, and an imported cook lists those alerts like any other (#220). `cook_id` is always the
  id the cook has here, also when the import gave it a new one; `id` stays as it was sent. The app's own alerts are not exported. Importing
  sends no `notice`, so nothing sounds. A zip without the file imports as a cook with no alerts. One with an alert that has an unknown level,
  no text or more than 500 characters, or no time with a time zone is refused.

## Awards

`GET /api/awards` (`roastcmd/awards.py`, #35). Read only, no key. Nothing is stored: it is worked out from
the finished cooks each time (cached per cook until its files change), so changing a rule changes the
past too. Four kinds: **permanent** trophies with levels (some hidden until earned), **recurring** awards
(a calendar month, quarter or year), **seasonal** holiday editions (once a year) and **limited** editions
(open between two dates, closed for good after). `rules_version` says which rules made the answer. On a demo or replay server simulated cooks
count; on a live server they do not. Fixture: `web/fixtures/awards.json`.

Awards reward an accurate forecast and a cook done properly. Never speed, a lower pull temperature or a
shorter rest. A cook whose safe-temperature check is in doubt earns nothing.

A cook **counts** when it is finished, real (not simulated, not imported), at least 30 minutes from roast in
to pull, and, for a cut with a safe temperature, every meat probe that was used read it in the rest (the
debrief's `reached_safe` and each probe's own highest reading both have to agree). A hand check more than 10
minutes before the pull, not repeated in the rest, is not one of those probes; a later one can still count
against the cook (`safe_skipped_f` has the last one on a line if it was left out and was below the safe temperature). A counted cook is
**full method** when it was pulled at or after the pull temperature and at most 15 minutes after it was
reached, the whole rest was held (2 minutes of slack) and the pull temperature is one the profile offers (or
worked out from a serving temperature). The rest it must hold is the longer of the cook's own plan and its
profile's, at least 3 minutes for pork, and at most 2 hours, so planning no rest earns nothing. Accuracy and
discipline trophies need a full-method cook. A recurring award, once reached in a period, stays reached. A holiday
dinner finished before 3 am belongs to the day before. A limited edition that closed unearned is no longer listed.
The facts of a cook are cached until `roast.json`, `plan.json`, `events.jsonl`, `predictions.jsonl`,
`readings.jsonl`, `notes.txt` or `imported.json` changes.

```
{rules_version, counted_cooks,
 skipped: [{cook_id, label, why}],
 rank: {id, name, insignia: {kind: "bars"|"diamonds", count}, next: {id, name, need, have, left} | null},
 latest: [{id, name, group, level, levels, earned_on, cook_id, period?}],        // newest first, at most 5
 trophies: [{id, name, group, kind: "permanent", rule_text, levels: [{level, need}],
             earned: [{level, earned_on, cook_id}], progress: {level, have, need, unit, detail} | null,
             provisional, hidden, veiled}],   // veiled: hidden and not earned, so it has the name "Hidden trophy" and no progress
 seasonal: [{id, name, kind: "seasonal"|"limited", rule_text, when,
             current: {label, from, to, state: "earned"|"open"|"upcoming"},   // this year's edition, or the next one
             editions: [{label, year, earned_on, cook_id}]}],                          // every edition earned, kept
 recurring: [{id, name, group, period: {kind: "month"|"quarter"|"year", key, label}, rule_text, top,
              this_period: {level, earned, detail}, history: [{key, label, level, earned_on, cook_id}], periods_earned}],
 themes: [{id, name, unlocked, rank_id, rank_name, need, left, how}],   // looks the Record unlocks (Mission Ops at Senior Cook)
 in_progress: [trophy, ...],                                                       // closest to the next level, at most 3
 stats: {totals: {cooks, hours, pounds},                                           // counted cooks only; hours = roast in to pull
         by_cut: [{cut, name, cooks, pounds, avg_error_min, forecast_cooks}],      // most cooks first; the average miss is full-method cooks only, null with none
         by_month: [{key: "YYYY-MM", label, cooks}],                               // oldest first, the latest 12 months
         records: [{id, name, value, unit, text, earned_on, cook_id, label}],     // a record is left out when there is no data
         streak: {best, current}}}                                                 // weeks in a row; current is 0 when none is going
```

`stats.records` are personal bests, each with the cook that set it (the earlier cook when two tie): `heaviest-roast`,
`closest-forecast` (a full-method cook only, like the accuracy trophies), `longest-rest` (a full-method cook only; a rest over
2 hours is ignored, as it is a forgotten Done button) and `busiest-month` (`earned_on` is the first of that month; left out until
a month has at least 2 cooks, and when two months tie the later one is shown). `heaviest-roast` text is in pounds and ounces.
There is no longest-cook record: a longer cook is never rewarded. They are never a miss, a low or a broken run.
`avg_error_min` is the average distance between the forecast pull time and the real pull, in minutes, over the `forecast_cooks`
full-method cooks of that cut; the forecast used is the halfway one (the same `error_min` the accuracy trophies use).

`stats.streak` counts weeks in a row (Monday to Sunday) with at least one counted cook. A dinner finished before 3 am belongs to the
evening before, so a Sunday dinner finished at 12:30 am still counts for that Sunday's week. One missing week in each calendar
quarter is forgiven by itself: it does not break the run and does not count as a week. A missed week belongs to the quarter its
Monday is in. Two missing weeks in a row end the run. A second missing week in the same quarter also ends it, and the next run
restarts just after the first missing week of that quarter, so an extra earlier cook never shortens the count that follows
(weeks 2-5 and 7-9 give 7, and so do weeks 0, 2-5 and 7-9). `best` is the longest run (kept); `current` is the run that is still
going: its last week is this week or the one before, or it is two weeks back and the one full week missed can still be forgiven,
so a forgiven week never makes the run vanish. When that missed week's quarter has already used its skip, `current` counts from just
after that skip, as the next cook will (cooks in weeks 0 and 2-5 show 4 in week 7, the same as weeks 2-5 alone). Otherwise `current`
is 0 and the page shows only the best with no warning. `current` does not count the forgiven week.

The permanent trophy `weekly-streak` (service) has levels at 2, 4, 8, 12, 26 and 52 weeks. Hidden trophies, from #268: Operation Whole Hog (50 lb), Heavy Ordnance (full method, 20 lb), Light Duty
(full method, under 2 lb), Second Helping (the same cut on two different days of one week; two roasts in the oven together on one day do not count), Bullseye (all three checks within 2 minutes), Intercalary Service (February 29),
Ill-Omened Service (Friday the 13th) and Long Weekend Campaign (three days in a row), besides On the Minute and Full Muster.

`themes` lists the looks a rank unlocks (#258). Night, Day and High contrast are never in it: readability is not a reward. A look changes the
palette only; every text pair passes 4.5:1 (`tests/test_tokens.py`), and alarm words, shapes and sounds are the same in every look. It is unlocked
when `counted_cooks` reaches the rank's `need`. A live server saves that the first time it is earned, in `unlocks.json` in the cooks
folder (not inside a cook), and reads it back, so a look stays unlocked if a cook is later removed or cannot be read; a demo or replay
server neither reads nor writes it. Settings lists every look, shows a locked one with `how` and how many are left, and cannot pick it.
The browser only keeps which look is chosen (`rc-theme`: auto, night, day, contrast or mission), and Settings never changes a saved
look, even when the server says it is locked.

`GET /api/awards?reveal=hidden` returns the name, rule and progress of hidden trophies that are not earned yet (`veiled` is false, `hidden` stays
true). Anything else for `reveal` is ignored. The Record page asks for it only when the Settings option "Reveal hidden trophies"
(`revealHidden` in `rc-settings`, off by default, turned on only after an inline spoiler question) is on. A revealed trophy never appears in
`in_progress`. The Record page fetches the awards again on the `rc-prefs` event when that option changes, so turning it on or off
changes the page without a reload. A veiled trophy's `id` is not hidden: it is the trophy's key in the page and in this fixture, and it
is only a short name for the trophy, but anyone reading the API can see which ids exist. `rules_version` is 6.

`earned_on` is the date of the dinner in the cook's own time zone. Groups: `service`, `accuracy`,
`completion`, `craft`, `discipline` (and `season` for editions in `latest`). A holiday is judged on the cook's own calendar date.
`provisional` marks a cut whose profile is still experimental. A recurring award can be earned again each period; missing a period
costs nothing. A cook that cannot be read is listed in `skipped` and the rest still count.
