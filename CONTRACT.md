# Roast Command: shared contract

Goal: predict (within ±10 min from the cook's halfway point on) when a bone-in prime rib
reaches its pull temperature, plan back from a target dinner time, and recommend oven
set-point changes. Method: Alton Brown-style reverse sear (low oven ~200 °F to ~118 °F core,
rest, then a ~500 °F sear). Conventional (non-convection) oven by default. Christmas
deadline: 2026-12-25. Smoker/stall support is explicitly deferred.

Hardware: ThermoPro TP-08S (2 probes, 433 MHz RF) and TP-07S (1 probe, 433 MHz RF).
Intended setup: 2 meat probes (different spots) + 1 ambient probe. Readings arrive via
`rtl_433` + an RTL-SDR dongle, or by manual entry.

## Package layout (Python 3.14, package `roastcmd`)

| Path | Owner | What |
|---|---|---|
| `roastcmd/models.py` | lead | Shared dataclasses. Do not change without telling the lead. |
| `roastcmd/profiles.py` | lead | Cook profiles: the only place a method's defaults are written down |
| `roastcmd/physics.py`, `oven.py`, `fit.py`, `planner.py`, `engine.py`, `spikes.py`, `safecheck.py`, `store.py`, `sim.py`, `backtest.py`, `profile_check.py`, `cli.py` | engine agent | Core engine + manual-entry CLI |
| `roastcmd/ingest/` | ingest agent | `rtl_433` reader → `Reading` objects |
| `assets/` | blender agent | 3D models, their build scripts and the spec (`ROAST_MODEL.md`) |
| `mockups/` | UI agent | Static HTML mock-ups of the command center |
| `roastcmd/cookers.py`, `roastcmd/session.py`, `roastcmd/alerts.py`, `roastcmd/radio.py`, `roastcmd/heard.py`, `roastcmd/device_models.py`, `roastcmd/radio_survey.py`, `roastcmd/ble_survey.py`, `roastcmd/limits.py`, `roastcmd/archive.py`, `roastcmd/server/` | server agent | Shared cook session, alert rules and radio (CLI + server), supported probe models, cook export and import, local web server, demo mode |
| `roastcmd/debrief.py`, `roastcmd/server/debrief_routes.py` | server agent | Past cooks: list, debrief computed from a saved cook, notes |
| `roastcmd/notices.py`, `roastcmd/server/notices_routes.py` | server agent | Kept alerts: `notices.jsonl` per cook, `app-notices.jsonl`, `GET /api/notices` (`docs/VIEW_STATE.md` "Alerts") |
| `roastcmd/awards.py`, `roastcmd/server/awards_routes.py` | server agent | Rank and trophies (`GET /api/awards`), computed from finished cooks; rules in `docs/VIEW_STATE.md` "Awards" |
| `web/` (except `web/roast3d/`, `web/vendor/`) | dashboard agent | Command center, setup, phone and past cooks pages (`debrief.html`, `js/debrief.js`, `css/debrief.css`), Home (`cooks.html`, `js/cooks.js`, `js/home.js`, `css/cooks.css`), Probes (`probes.html`, `js/probes.js`, `css/probes.css`), the side menu (`js/nav.js`, `css/nav.css`), Record (`record.html`, `js/record.js`, `css/record.css`), Notifications (`notifications.html`, `js/notifications.js`, `css/notifications.css`), FAQ (`faq.html`, `js/faq.js`, `css/faq.css`), Settings (`settings.html`, `js/settingspage.js`, and `js/settings.js`, `js/theme.js`, `css/settings.css` for the popup and the page), the design tokens (`web/tokens/`, built into `css/tokens.css`) and style guide (`styleguide.html`) |
| `site/` | dashboard agent | The public landing page, built into `_site/` by `site/build.py` with the viewer, models and screenshots from elsewhere in the repo |
| `web/roast3d/`, `web/vendor/` | 3D agent | three.js roast viewer, animation, vendored three.js |
| `scenarios/` | scenario agent | Cooking stories, and simulated cooks made from them. Only `run_app.py` may import `roastcmd`. To write a story, follow [WRITING.md](scenarios/WRITING.md); to test the app with one, [PROCESS.md](scenarios/PROCESS.md) |
| `scripts/` | lead | `check.py`: what CI runs, plus the rules in `AGENTS.md`. `post_roast.py` and `real_cooks.py`: the report on a finished cook (`docs/POST_ROAST.md`). `build_tokens.py`: writes `web/css/tokens.css` from `web/tokens/tokens.json`. `hooks/`: the opt-in git hooks. Plain Python, so it runs on Windows and macOS |
| `tests/` | each agent, `tests/test_<area>.py` | pytest; the page tests are in `tests/browser/` |

## Key interfaces

- `Reading`, `Signal`, `PhaseEvent`, `Roast`, `Cooker`, `CookPlan`, `Prediction`, `Recommendation`: see `roastcmd/models.py`.
- Cook profiles: `profiles.plan_for(profile_id, **changes)` makes a `CookPlan`. The values are copied into
  the cook, so editing a profile never changes a saved cook; only its name and 3D look are looked up by id
  (`CookPlan.profile`). To add one, follow `docs/NEW_PROFILE.md`. `CookPlan.sear_min` 0 means no sear (`planner.has_sear`). `CookPlan.rest_uncovered` is the rest style; don't infer it from `cold_start`.
- Serving temperature: `CookPlan.serve_temp_f` (None = pull at `pull_temp_f` as entered) is the coolest meat probe's
  temperature at the end of the rest, before any sear. When it is set, `CookEngine.predict` works out `pull_temp_f`
  again on every call until the pull and writes it to the plan, so everything else keeps reading `pull_temp_f`. The rise
  it counts on is per cut (`profiles.Cut.serve_rise_share`, `serve_min_pull_f`); chicken can't have one. Typing a pull
  temp clears it (`CookSession.set_pull_temp`). `limits.check_cook` refuses one below the cut's safe temperature.
- Cookers: `Cooker` is an oven, smoker or grill. A cook can use several: `CookPlan.cookers` pairs each phase spent
  in a cooker with a cooker id, saved in `plan.json` as `{"low_roast": "smoker", "sear": "kitchen-oven"}` and
  left out when empty (one unnamed oven). `cookers.CookerStore` saves the user's ovens in `data/cookers/<id>/cooker.json`
  (gitignored). `limits.check_cook` takes only saved ids, on `low_roast`, `sear_preheat` and `sear`; when `sear_preheat`
  names none, it is in the sear's cooker. So far this only records which oven a cook used (for #135): the engine ignores
  `cookers`, and cooks do not share a cooker's set point or readings. #22 builds the rest. An id means something only on
  the computer that saved it: do not match an imported cook's to a local oven.
- Engine entry point (engine agent defines it, everyone else consumes it):
  `CookEngine(roast, plan)`, `.add_reading(r)`, `.add_event(e)`, `.predict(now) -> Prediction`.
- Ingest sources yield `Reading`s; any source must be pluggable into `CookEngine.add_reading`.
  A source that knows how strongly a packet was received sets `Reading.signal` (`Signal`: scale, rssi,
  snr, noise). The scale names the units, so values are compared only within one source: `"dbfs"` for
  rtl_433, `"dbm"` for a future Bluetooth LE source. Manual and simulated readings leave it `None`.
- Radio: one `rtl_433` per process, owned by the server's `Hub` (or the CLI), not by a cook: `radio.RadioService`
  wraps `Rtl433Source`, `ProbeMap` and `AutoRelinker`. Each reading goes to the cook(s) holding its probe
  (`radio.ProbeAssignments`, an append-only log in `data/radio/assignments.jsonl`: each cook's chosen probes,
  then probe -> cooks changes, each from a time). A probe that leaves a cook is passed to its engine as
  `CookEngine.released[probe_id] = time`: its readings stay in the fit, but the pull stops waiting for it then. An oven air probe may be held by several cooks; a meat probe by one. Readings from a mapped probe no
  active cook holds go to `data/radio/unassigned.jsonl` and never into a cook. `data/probes.json` keeps its format.
  After a battery change the radio asks before following a new transmitter id (#102): the question
  (`RadioService.pending()`, State `radio.relink`, a notice with `relink`) goes to the cooks holding
  those probes and is answered once, for all, at `POST /api/radio/relink`; until then the new id's
  readings are held and reach no cook. Unanswered, it is raised again after 20 min while the new id is
  on the air, or withdrawn once it is quiet (`AutoRelinker(ask_s=)`).
- Radio readings pass `spikes.SpikeFilter` in `CookSession.ingest_reading`: a jump waits for the probe's next
  reading, so one bad packet never reaches the engine, the log or the pages. `CookStore.load` applies it to old logs.
  A jump that stays is kept, but `spikes.moved_probes` marks a meat probe that rose faster than meat heats: it does
  not count as having reached the safe temperature until a hand check (`CookEngine.probe_moves`, also in the debrief).
- Cook storage: `data/cooks/<cook_id>/` holding `roast.json`, `plan.json`, `readings.jsonl`,
  `events.jsonl`, `predictions.jsonl`, `notices.jsonl` (the alerts raised during the cook, from #203), and `notes.txt` once someone writes a note. Every cook gets logged so it can be replayed in the backtester.
  `unlocks.json` in the cooks folder itself holds the looks the Record has unlocked (#258). A live server writes it the first time the
  Record or Settings is read after a look is earned, not at the moment the cook ends. A demo or replay server never reads or writes it.
  An unreadable file is kept as `unlocks.json.bad` and entries this version does not know are kept.
  Alerts that belong to no cook are in `app-notices.jsonl` in the cooks folder itself. Export and import carry a cook's
  `notices.jsonl`; the folder it is in, not the `cook_id` in its lines, says whose alerts they are.
  The raw rtl_433 log is shared by all cooks in `data/radio/rtl433_raw-YYYY-MM-DD.jsonl`; `archive.export_cook(raw=True)`
  cuts it to the cook's time span. Cooks from before have `rtl433_raw.jsonl` in their own folder instead.
  A cook imported from another machine also has `imported.json` (`archive.is_imported`); anything that picks
  "the latest cook" must use `archive.own_cooks`, which leaves those out.
- Forecast accuracy of a cook is one number: `debrief.debrief(store, cook_id)["accuracy"]["error_min"]`, the signed error
  (forecast minus actual, minutes) of the last forecast made at or before halfway between roast in and the logged pull.
  It reads the forecasts shown on the day, and is None without a pull. The debrief is computed when opened, never saved.
- Server <-> browser: see `docs/VIEW_STATE.md`.
