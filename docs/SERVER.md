# Roast Command web server

`python -m roastcmd.server` runs the cook (engine, cook store, radio, clock) and serves the
command center to every screen on the LAN. Interface: `docs/VIEW_STATE.md`.
Install once: `pip install -r requirements.txt` (FastAPI + uvicorn).

## Running it

| What | Command |
|---|---|
| Live cook with the ThermoPro probes | `python -m roastcmd.server --radio` (add `--gain 49.6` if the TP-07S drops out) |
| Resume the latest cook recorded here (or the given ones) | `python -m roastcmd.server --radio --resume [COOK_ID ...]` |
| Demo: synthetic 4-rib, cold-start 250 F cook at 60x | `python -m roastcmd.server --demo [--speed 60] [--seed 7] [--loop]` |
| Demo with two simulated cooks on one clock (below) | `python -m roastcmd.server --demo --cooks 2 [--shared-oven]` |
| Replay a recorded cook | `python -m roastcmd.server --replay COOK_ID [--speed 60]` |

Other options: `--host` (default `0.0.0.0`, all interfaces), `--port` (8433), `--exe` (rtl_433
path), `--probes` (`data/probes.json`), `--data` (cooks directory; replay reads from it, demo
writes to a temp dir unless given).

Live mode without `--resume` starts with no cook (`cook_id: null`); start one from the setup
page (`POST /api/cook`). With `--radio`, rtl_433 starts with the server, and each probe's readings
go to `data/cooks/<id>/` of the cook that holds the probe (below). If rtl_433 fails, the server
keeps running: you get a notice, `radio.running` turns false, and manual readings still work. Starting
or resuming a cook tries the radio again.

## Several cooks at once

Starting or resuming a cook adds it to the ones already running; it no longer replaces them
(a cook that is already `done` is closed then). Each cook has its own commands, state, socket and
forecast schedule, so a slow forecast for one never delays the other (`docs/VIEW_STATE.md`,
"Several cooks"). `GET /api/overview` lists the active cooks; `POST /api/cooks/{id}/close` stops
holding one without changing its files.

The dashboard and phone pages take a cook id (`/?cook=<id>`, `/phone.html?cook=<id>`). Opened without
one they work as before while one cook is active; with two they go to the overview, `/cooks.html`,
which links to each cook's pages. The setup page lets you pick the new cook's probes.

### One radio, probes assigned to cooks

The server runs one rtl_433 for every cook. `data/probes.json` says which transmitter is which
probe (unchanged); the server says which cook holds each probe:

* `POST /api/cook` takes the cook's probe ids: `{"probes": ["rib-1", "rib-2", "air-a"], ...}`.
  If it names none and no other cook is running, the cook gets every probe in the map, as before.
  With another cook running it must name them (`[]` for none).
* A probe another running cook holds is refused (409) unless the request says `"move": [id]`, or,
  for an oven air probe in an oven both cooks share, `"share": [id]`. A meat probe is in one cook only.
* `GET /api/radio/heard` lists the devices the radio has heard since the server started that send a temperature (#114). With the control
  key it lists ours and the neighbors'; without it only ours, and `others` counts the rest (their ids are the
  neighbors', as in the raw log export): `{radio, running, full, others, devices: [{transport, model, device_id, band, ours, first_heard, last_heard, seconds_since,
  packets, packets_per_min, rssi_db, rssi_weakest_db, snr_db, signal_scale, battery_pct}]}`, ours first, then the
  most recently heard. `packets_per_min` is over the last 5 minutes and `rssi_weakest_db` over the last 10. Signal is
  rtl_433's own scale (`dbfs`), so compare devices, not units from another receiver. `battery_pct` is null for a
  device that does not report one (the ThermoPro radio probes do not). Without a radio: `{radio: false, ...,
  devices: []}`. Only devices the decoders in the rtl_433 command can decode, and that send a temperature, are heard at all.
  Each device also has `status` (`connected`, `weak` or `lost`, by the same limits as the pages' probe words: silent
  90 s is weak, 180 s lost, and a signal-to-noise ratio under 10 dB on rtl_433's scale is weak; `heard.py` and
  `LINK` in `web/js/util.js` are kept equal by a test), `rssi_avg_db`, `signal_drop_db` (how much weaker the last five
  minutes are than the best five minutes this run) and a `hint` when that drop is 10 dB or more (a guess for now: it
  says the distance, the oven door or the battery may be the cause, and leaves the battery out for a device that reports
  its own), and from the models table `name`, `tested` and `battery_reported` (null for a model not in it). The reply
  also has `summary`: `{ours, others, connected, weak, lost, not_heard, radio_silent, receiver_error, worst}` for a dashboard card. It starts
  from the probe map: `ours` counts the map's transmitters, and `not_heard` is those nothing has been heard from since the
  server started (a flat battery at the start looks like this), which `worst` ranks first, then lost, weak and connected;
  among equals `worst` is one with a hint. "Connected" means the transmitter is heard, not that a probe is plugged in
  (an unplugged jack still counts). When rtl_433 itself prints nothing, every transmitter turns "lost", so the card should
  check `radio_silent` first and say the radio is silent, as the pages do. `receiver_error` is what rtl_433 said when it keeps ending at once without printing (the `usb_open` or `usb_claim_interface` line when another program holds the USB receiver, "No supported devices found" when none is plugged in, otherwise its exit code; #274), otherwise null, and it clears when a run stays alive for 30 s or the radio is started again; the cook gets a notice too, and while it is set the silence notice, the Probes page and the home card leave out the advice to switch each transmitter off and on (the receiver message is the only advice), and every `not_heard` row's hint says what is wrong with the receiver, not that the battery is flat. A device that is not ours is named with "or a
  similar model", because the TP12 decoder also covers other ThermoPro models. `unheard` lists those never-heard
  transmitters in the shape of a device (with `probes`, `hint` and status `not_heard`, but no signal, first or last heard, or packet fields; `seconds_since` is a placeholder), so a page can show them.
  The 10 dB hint is a guess. In 4,795 packets from our logs (Dec 20 to 23) nothing was weaker than -12.1 dB, which looks like
  rtl_433's detection floor, and our best five-minute averages are -2.3 to +1.4 dB, so the hint can only fire when a probe is
  almost out of range. The logs hold no battery change, so they cannot say whether signal follows a dying battery. The
  simulated `fading` scenario goes to -34 dB, well past what can be received, so it makes the hint look more useful than it is.
  Each of our devices carries `probes`: `{probe_id, probe, label, role, cook_ids, temp_f, read_at}` for
  the probes mapped to it, with the cooks that hold them. Other devices carry `[]`. The Probes page and the Home card read this.
* `GET /api/radio/models` lists the supported probe models (`roastcmd/device_models.py`): `[{transport, model, name, band,
  probes, battery_reported, tested, note}]`. `tested` is `real cooks`, `decoder only` or `untested`.
* `POST /api/probes/assign` with `{"probe_id", "cook_id", "action": "move" | "share" | "remove"}`
  changes one during a cook. Readings already logged stay with the cook that had the probe then: they
  stay in its fit and chart, but from the move on its pull no longer waits for that probe, and it gives
  no warnings about it (`CookEngine.released`).
* Resuming a cook gives it back exactly the probes it holds in the log, even none. A cook from before
  assignments existed, resumed on its own, gets every probe.
* `GET /api/overview` lists every probe with the cooks holding it and its last reading.

Each cook warns about its own probes going quiet; a stopped radio is one notice for everyone.

**Alerts for the steps after the pull** (`alerts.step_alerts`, #51) are checked on every server tick, not with the
forecast, and need no new readings. They are ordinary notices (`docs/VIEW_STATE.md` "Transport"). Marking the next step takes
an alert down on every page and stops its sound (`alerts.ended_steps`, `alarm_over`).

Whether the oven is at the sear temperature is decided in one place, `CookEngine.sear_oven`, which the forecast,
its notes and the pages' text in the rest (State `rest_oven`) use too.

| Alert | Level | When |
|---|---|---|
| Start the sear preheat | `warn` | It is time to (the rest's end less the planned preheat, at least 2 min after the pull), it is not marked, and the oven probe does not already read hot |
| Preheat never marked | `alarm` | The rest is over, the preheat is still not marked, and the oven probe does not read hot |
| Roast in for the sear | `alarm` | The rest is over and the oven probe has reached the sear temperature in the last 10 min and is not now more than 75 F below it. With no recent probe reading: the rest and the planned preheat are both over |
| Oven not at sear temperature | `alarm` | Rest and planned preheat have been over for 5 min and the probe still reads low |
| Sear time is up | `alarm` | The planned sear time after the sear was marked |
| Rest is over | `warn` | Only for a cook with no sear |

Each is raised once, and again only if an undo, a corrected time or a longer rest moves its due time later. After a
resume, alerts from before the stop are not replayed. One that came due in the last 30 min while the app was
down is raised 20 s after the resume, when the pages have connected again. The CLI checks every 20 s while its radio runs,
otherwise each time it shows the status.

Files in `data/radio/` (gitignored, next to `data/cooks/`):

| File | What |
|---|---|
| `assignments.jsonl` | Each cook's chosen probes when it starts (even none), then every change of which cook holds which probe, with its time. Read at startup, so a restart (then `--resume`) gives each cook its probes back. |
| `unassigned.jsonl` | Readings from probes in the map that no running cook holds. They never enter a cook. |
| `rtl433_raw-YYYY-MM-DD.jsonl` | Everything rtl_433 printed, one file a day. Cooks from before keep theirs in their own folder. |

The CLI (`python -m roastcmd.cli ... --radio`) runs the same radio for its one cook, which gets
every probe, and also writes its raw log to `data/radio/`.

After a restart, `--resume A B` (or `--ask-resume`, which offers every unfinished cook from the last
24 h) brings back several cooks.

### Two roasts in two ovens

Example: a pork rib roast in one oven and a pork loin in the other, each with two meat probes and its
own oven air probe.

1. **Map the probes once**, with the server stopped: `docs/RADIO_SETUP.md`, section 5, "Two ovens, two
   of each model". Name them after the roast and oven, for example `rib-1`, `rib-2`, `air-rib`,
   `loin-1`, `loin-2`, `air-loin`.
2. **Start the server** with the launcher, `Roast Command.cmd`. It starts the radio and opens the
   control page. Keep its window open for the whole cook.
3. **Check the overview** (`/cooks.html`): all six probes should show a
   temperature, each marked "Not in any cook" for now. If one is missing, check that its transmitter is on.
4. **Set up the first cook** on the setup page. Under probes, select only its three: `rib-1`, `rib-2`
   and `air-rib`. (With more than one air probe in the map, the setup page starts with nothing selected,
   so you choose; #109.) Start it.
5. **Set up the second cook** the same way with `loin-1`, `loin-2` and `air-loin`. A probe the first
   cook holds is refused unless you say to move it. For two roasts in **one** oven, select the
   same air probe for both and choose to share it.
6. **Phones:** open the overview on each phone and tap its cook, or open `/phone.html?cook=<id>`.
   Alarms from either cook show on every page, with the cook's name.
7. **If a probe moves** (you put `rib-2` into the loin), reassign it: `POST /api/probes/assign` with
   `{"probe_id": "rib-2", "cook_id": "<loin's id>", "action": "move"}`, or from the
   overview (`/cooks.html`). Its earlier readings stay with the rib roast, and the rib roast's pull no longer
   waits for it.
8. **After a restart** (the PC rebooted, the window was closed): run the launcher again and answer
   `y`. It offers every unfinished cook from the last 24 h, and each cook gets back exactly the
   probes it had.

Demo mode drives `sim.make_cook` through the same session on a virtual clock. Readings arrive as
if from the radio (`tp08s-1`, `tp08s-2`, `tp07s-1`, source `sim`), and the phase events fire on
their own: `in` 3 min after start, `pull` when the simulated probe hits 118 F, `preheat` 2 min
later, `sear` when both the rest and the preheat are over, then `done`. After that the demo
holds, or with `--loop` it starts a new cook. Replay does the same with
`data/cooks/<id>/readings.jsonl` and `events.jsonl` (and the cook folder's `rtl433_raw.jsonl`, for old
cooks whose readings file has no radio readings), into a temp copy.

### Two-cook demo

`--demo --cooks 2` runs two simulated cooks on one virtual clock, for a rehearsal of a two-oven
cook. Both are made by `sim.make_cook`; nothing in them was measured.

| Cook | Profile | Probes |
|---|---|---|
| `demo-rib` | `prime-rib-cold-start`, 4 ribs | `rib-1`, `rib-2`, oven air `rib-air` |
| `demo-loin` | `top-loin-low-slow` (the simulated roast is made boneless, `top_loin`) | `loin-1`, `loin-2`, oven air `loin-air` |

The demo uses these two, not the pork rib roast and pork loin profiles.
The readings go through a simulated radio (`demo.SimRadio`) and the same routing as rtl_433:
each probe is assigned to its cook, and `GET /api/overview` lists both cooks with their probes.
`--cooks 1` (the default) is the one-cook demo above, unchanged.

`--shared-oven` puts both cooks in one oven: one air probe, `oven-air`, held by both cooks. The
loin then uses the rib roast's set point (250 F) and cold start. The air probe follows the rib
roast's oven the whole time, so it does not show the loin's own sear.

`--loop` starts both cooks over 10 minutes after the last item. `--seed` picks the rib roast; the
loin uses `seed + 500`.

### Simulated radio

`python -m roastcmd.server --radio-sim SCENARIO [--sim-speed N]` runs the live server on a made-up radio: no dongle, no
`rtl_433`. A small stand-in (`roastcmd/server/sim_rtl433.py`) prints the JSON lines `rtl_433` would for a TP-08S (id 56)
and a TP-07S (id 3508), at their real intervals, with signal strength, and the server reads them as it reads the real
thing, so `GET /api/radio/heard`, the probe map, relinks and the silence checks all run. It writes its own probe map
(`tp08s-1`, `tp08s-2`, `tp07s-1`) unless `--probes` names one. Scenarios: `basic`, `neighbors` (a neighbor's TP-08S and
TP-07S too), `fading` (our TP-08S gets weak, loses packets, comes back), `dropout` (our TP-07S silent for 5 minutes) and
`battery-change` (our TP-08S stops and a new id appears). `--sim-speed 10` makes packets come ten times as often, but the app's own time limits stay in real time: at speed 10 the
`dropout` silence lasts about 30 seconds, which is too short for a probe to go stale, and `battery-change` still takes 10
real minutes to ask its question. Use speed 1 for those two. The server keeps the simulated cooks and radio log in a new
temp folder (it prints where), never in `data/`, unless you give `--data`. `--sim-speed` and `--radio-args` are refused
when they would do nothing. The
temperatures mean nothing, and the timing and signal are not a model of a real transmitter: it is for trying the
screens and the radio code. Start a cook with those probes as in step 1 above to see readings reach it.

`--exe PROGRAM --radio-args "ARGS"` runs any other stand-in program in place of `rtl_433`, with exactly those arguments.

### Replay check

```
python -m roastcmd.server.replay_check COOK_ID [--data data/cooks] [--every 5]
```

Replays a recorded cook alone, as `--replay` does, and then next to a second, simulated cook (a top
loin) with the radio readings routed by probe assignment. The simulated cook also runs alone. Both
cooks predict every `--every` minutes on every run, and the check exits 1 if either cook's
predictions differ between alone and side by side. It checks both directions: the recorded cook
must not pick up the other cook's readings, and the simulated cook, standing in for a live one,
must not pick up the recorded cook's. It reads the cook and writes only to a temp folder.
`tests/test_two_cook_demo.py` does the same with a simulated cook.

## Copying a cook to another machine

```
python -m roastcmd.archive export COOK_ID [-o FILE] [--raw]     # writes cook-COOK_ID.zip
python -m roastcmd.archive import FILE
```

The server does the same with `GET /api/cooks/{id}/export` and `POST /api/cooks/import`, both with the
control key (`docs/VIEW_STATE.md`). A cook can be exported while it is running.

* The raw radio log is left out unless you ask for it (`--raw`, `?raw=1`), because it holds every nearby
  thermometer heard during the cook, not only yours, with their ids, so look before you share it. It comes from `data/radio/`, cut to the cook's time span (from 5 min before its first
  reading or event to 5 min after its last), or from the cook's folder for a cook from before. Nothing needs it unless the cook has no radio readings in `readings.jsonl`.
* The cook's notes from the past cooks page (`notes.txt`) and its kept alerts (`notices.jsonl`) go with it. A version from
  before alerts were exported refuses a zip that has them.
* An import never replaces or merges with a cook. If the id is taken, the cook gets a new one (`...-2`).
* An imported cook has an `imported.json` in its folder, with its original id and the import time. "Resume
  the latest cook" (`--resume`, `--ask-resume`, the API and the CLI) skips it; replay it, or resume it by id.
* The zip is checked before anything is written: only the cook's own files, no folders, at most 32 MB zipped
  and 96 MB unpacked, every line readable, times with a time zone, numbers in a plausible range.
* In demo and replay mode cooks are in a temp folder, so an import there is lost when the server stops.

## Desktop launcher and staying awake

`Roast Command.cmd` runs `python -m roastcmd.server --radio --ask-resume --open`: it offers to
resume the cooks from the last 24 h that never reached `done`, and opens the control page.

It uses `py -3.14`, not `python`: in a terminal where another project's virtual environment is
active, `python` is that environment's and fails with `No module named 'fastapi'`.

In live mode the server keeps the PC and its display awake until it stops (`--allow-sleep`
turns that off). This blocks idle sleep only, not choosing Sleep yourself.

## URLs and the control key

At startup the server prints:

```
  view:    http://192.168.1.23:8433/
  control: http://192.168.1.23:8433/?key=Xy12...
```

Open the control URL on the device you will command from (the laptop or your phone). Anyone
with the view URL sees everything but cannot change the cook. The key is new each run; pass
`--key` to fix it, or set `ROAST_KEY` (`--key` wins; empty means a new key each run). Pages: `/` command center, `/setup.html`, `/phone.html`, `/cooks.html` (every cook),
`/debrief.html` (past cooks), `/record.html`, `/notifications.html`, `/probes.html`, `/settings.html`, `/faq.html`, `/assets/...`.

### What the server refuses

The server is plain HTTP for a home network, with two checks against a web page on another site driving it:

* **Host.** A request is answered only if its `Host` is an IP address, `localhost`, a name with no dots
  (`brianserver`, a Docker service name), a name ending in `.local`, `.lan`, `.home`, `.home.arpa` or
  `.internal`, or a name you list. Anything else gets a 421 that names the fix. This stops DNS rebinding, where
  a hostile site points its own name at your server. Behind a reverse proxy or on a domain
  (`https://roast.example.com`), start with `--allow-host roast.example.com` (repeatable) or set
  `ROAST_ALLOWED_HOSTS=roast.example.com,*.ts.net` (comma separated; `*.` matches any name under that domain).
* **Origin.** A WebSocket, or a POST, PUT, PATCH or DELETE, that carries an `Origin` header is refused (403) unless
  that origin is the request's own `Host`. Requests with no `Origin` (curl, scripts) are not affected. If a proxy
  rewrites `Host`, pass it through unchanged.

Every response carries `Referrer-Policy: no-referrer` (the key in a control URL is not sent on to other sites) and
`X-Content-Type-Options: nosniff`. A JSON request body over 256 KB is refused with 413 (cook notes: 64 KB; a cook
import: 32 MB).

## Phones on the LAN, and Windows Firewall

Phones must be on the same Wi-Fi as the PC (not a guest network, which usually isolates
clients). The first time Python binds `0.0.0.0`, Windows Firewall asks whether to allow it:
check **Private networks** and allow. If you dismissed the prompt, either allow
`python.exe` under *Windows Security > Firewall > Allow an app*, or run once as admin:

```
netsh advfirewall firewall add rule name="Roast Command" dir=in action=allow protocol=TCP localport=8433 profile=private
```

Make sure the home Wi-Fi is set to a *Private* network in Windows. To test locally only, use
`--host 127.0.0.1`, which needs no firewall rule.

## Behavior notes

* Predictions, for each cook on its own: live, at most every 30 s, or right after a command, a typed
  reading or an alert in the rest. Demo and replay, every
  virtual minute. `prediction_history` keeps one point per 5 (virtual) minutes. Resuming a cook
  refills it from `predictions.jsonl`. Nothing is added once the cook is done.
* Readings go out in batches, at most once a second. `state` goes out on every change and at
  least every 60 s.
* `schedule` is derived: rest starts at the (predicted) pull. The oven heats to sear
  temperature during the rest, so the sear starts at max(pull + rest, pull + sear preheat), and
  done is the sear start + sear minutes. An oven probe that reads sear temperature after the pull removes the preheat:
  the sear then starts at the end of the rest, or now if that has passed. Phases that have already happened carry their actual
  time and `estimated: false`.
* `peak_temp_f` comes from the engine (`fitted_params.peak_temp_f`). Before the pull it is the
  planned pull temperature plus the predicted rise. After it, the engine refits the readings up to
  the logged pull and adds the rise to the temperature at that moment, so an early or late pull
  counts and a resumed cook gives the same number. Once the coolest probe has rested 5 min and risen 2 F,
  the model's rest curve is scaled to the rise it has read, so the peak follows the probe (only that one; the
  5 min, 2 F and scale limits are provisional, from two cooks: `engine.LIVE_PEAK_*`). A cut with a fixed
  carryover (`profiles.Cut.carryover_f`, pork) has no peak until then: before the rest its rise is a rule of
  thumb, not a prediction. Chicken never has one (hollow: the model's curve has the wrong shape). Readings
  after `done` count when no sear was logged, and the server keeps predicting for a done cook while such a
  rest may still be rising (`CookEngine.rest_rising`: up to `rest_min` + 45 min after the pull). Pages keep
  the safe temperature next to the peak while a "NOT SAFE" note is out (`notYetSafe` in `web/js/util.js`).
* Example of real demo output mid-cook: `docs/examples/state_demo.json` (from an older version: it lacks fields added since,
  such as `cook_name`, `profile`, `step_alerts` and `rest_oven`).
