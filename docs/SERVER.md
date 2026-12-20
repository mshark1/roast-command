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
| Replay a recorded cook | `python -m roastcmd.server --replay COOK_ID [--speed 60]` |

Other options: `--host` (default `0.0.0.0`, all interfaces), `--port` (8433), `--exe` (rtl_433
path), `--probes` (`data/probes.json`), `--data` (cooks directory; replay reads from it, demo
writes to a temp dir unless given).

Live mode without `--resume` starts with no cook (`cook_id: null`); start one from the setup
page (`POST /api/cook`). The radio starts with the cook, and readings go to
`data/cooks/<id>/` exactly as with the CLI. If rtl_433 fails, the server keeps running: you get
a notice, `radio.running` turns false, and manual readings still work.

## Several cooks at once

Starting or resuming a cook adds it to the ones already running; it no longer replaces them
(a cook that is already `done` is closed then). Each cook has its own commands, state, socket and
forecast schedule, so a slow forecast for one never delays the other (`docs/VIEW_STATE.md`,
"Several cooks"). `GET /api/overview` lists the active cooks; `POST /api/cooks/{id}/close` stops
holding one without changing its files.

Today's pages do not take a cook id yet. They work as before while one cook is active. With two,
their requests get a 409 listing the cook ids, and the pages show nothing until one cook is closed.

**Radio, for now:** one rtl_433 per server, run by the first cook started with `--radio`. Later cooks
get a notice and take manual readings until that cook is closed; the radio does not move to
them. Sharing the radio between cooks and assigning probes to them is #98.

After a restart, `--resume A B` (or `--ask-resume`, which offers every unfinished cook from the last
24 h) brings back several cooks.

Demo mode drives `sim.make_cook` through the same session on a virtual clock. Readings arrive as
if from the radio (`tp08s-1`, `tp08s-2`, `tp07s-1`, source `sim`), and the phase events fire on
their own: `in` 3 min after start, `pull` when the simulated probe hits 118 F, `preheat` 2 min
later, `sear` when both the rest and the preheat are over, then `done`. After that the demo
holds, or with `--loop` it starts a new cook. Replay does the same with
`data/cooks/<id>/readings.jsonl` and `events.jsonl` (and `rtl433_raw.jsonl` when the readings file
has no radio readings), into a temp copy.

## Copying a cook to another machine

```
python -m roastcmd.archive export COOK_ID [-o FILE] [--raw]     # writes cook-COOK_ID.zip
python -m roastcmd.archive import FILE
```

The server does the same with `GET /api/cooks/{id}/export` and `POST /api/cooks/import`, both with the
control key (`docs/VIEW_STATE.md`). A cook can be exported while it is running.

* The raw radio log is left out unless you ask for it (`--raw`, `?raw=1`), because it can hold a neighbour's
  thermometer ids. Nothing needs it unless the cook has no radio readings in `readings.jsonl`.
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
`--key` to fix it. Pages: `/` command center, `/setup.html`, `/phone.html`, `/assets/...`.

## Phones on the LAN, and Windows Firewall

Phones must be on the same Wi-Fi as the PC (not a guest network, which usually isolates
clients). The first time Python binds `0.0.0.0`, Windows Firewall asks whether to allow it:
tick **Private networks** and allow. If you dismissed the prompt, either allow
`python.exe` under *Windows Security > Firewall > Allow an app*, or run once as admin:

```
netsh advfirewall firewall add rule name="Roast Command" dir=in action=allow protocol=TCP localport=8433 profile=private
```

Make sure the home Wi-Fi is set to a *Private* network in Windows. To test locally only, use
`--host 127.0.0.1`, which needs no firewall rule.

## Behavior notes

* Predictions, for each cook on its own: live, at most every 30 s or right after a command. Demo and replay, every
  virtual minute. `prediction_history` keeps one point per 5 (virtual) minutes. Resuming a cook
  refills it from `predictions.jsonl`. Nothing is added once the cook is done.
* Readings go out in batches, at most once a second. `state` goes out on every change and at
  least every 60 s.
* `schedule` is derived: rest starts at the (predicted) pull. The oven heats to sear
  temperature during the rest, so the sear starts at max(pull + rest, pull + sear preheat), and
  done is the sear start + sear minutes. Phases that have already happened carry their actual
  time and `estimated: false`.
* `peak_temp_f` comes from the engine (`fitted_params.peak_temp_f`). Before the pull it is the
  planned pull temperature plus the predicted rise. After it, the engine refits the readings up to
  the logged pull and adds the rise to the temperature at that moment, so an early or late pull
  counts and a resumed cook gives the same number. It is null for chicken and pork, whose carryover is a
  fixed rule of thumb (`profiles.Cut.carryover_f`) and not a prediction.
* Example of real demo output mid-cook: `docs/examples/state_demo.json`.
