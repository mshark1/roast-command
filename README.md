# Roast Command

Mission control for a reverse-seared prime rib. Roast Command predicts when the roast will hit
its pull temperature, plans back from your dinner time, and recommends oven changes when you're
running early or late. It reads wireless ThermoPro probes live, or you can type readings in.

It also has experimental profiles for top loin, tri-tip, pork rib roast, pork loin and chicken.

![Command center during a demo cook](web/screens/index-live.png)

## Try it (no hardware needed)

You need Python; it's developed and tested on 3.14.

```
git clone https://github.com/mshark1/roast-command.git
cd roast-command
python -m pip install -r requirements.txt
python -m roastcmd.server --demo --open
```

That plays a simulated cook at 60x speed in your browser. Add `--host 127.0.0.1` to keep it off
your network.

## Cook with it

| How | Command |
|---|---|
| Dashboard with live probes | `python -m roastcmd.server --radio --open` |
| Dashboard, typing readings in | `python -m roastcmd.server --open` |
| Terminal only, typing readings in | `python -m roastcmd.cli new` |

On Windows, double-clicking `Roast Command.cmd` starts the live-probe dashboard and offers to
resume an unfinished cook. It expects Python 3.14.

The server prints two links: a view link for any TV, laptop or phone on your Wi-Fi, and a control
link with a key that can change the cook. It uses plain HTTP and is meant for a home network, so
don't expose it to the internet.

### Self-host it

To leave it running on a home server, there is a Dockerfile and `compose.yaml`: run `docker compose up -d`
and see [docs/SELF_HOSTING.md](docs/SELF_HOSTING.md) for the control key, time zone, backups and updating.
Docker support is experimental in this release, and there is no published image: you build it yourself.

### Probe hardware

Live readings need an RTL-SDR USB dongle and [rtl_433](https://github.com/merbanan/rtl_433).
Tested on Windows 11 with a Nooelec NESDR Smart v5, a ThermoPro TP-08S (two meat probes) and a
TP-07S (oven air). Setup steps are in [docs/RADIO_SETUP.md](docs/RADIO_SETUP.md).

## How it works

A radial heat-conduction model of the roast, paired with an oven air model, is refitted to your
probe readings as they arrive. Each forecast gives a pull time with an 80% window, and the planner
compares it with your dinner target, allowing for the rest and the sear.

**Most accuracy figures are from simulation.** On 40 synthetic cooks, made by a separate 2D
simulator, 87% of predictions from the halfway point on were within 10 minutes of the true pull
time. Early predictions are much looser: in the first quarter the average miss was 45 minutes.
Reproduce it with `python -m roastcmd.backtest`.

**The starting assumption follows real roasts, not the simulator.** Five roasts from three cook days
(a beef top loin, a pork rib roast, a pork loin and two tri-tips) all heated slower than the model
first assumed, so its default surface heat was lowered from 14 to 10 W/m2K in December 2026. Replayed
through the app, the average miss over the first fifth of those cooks fell from 21 minutes to 6. The
value was chosen from the same five roasts, so expect less on the next one: choosing it without the
cook day being scored gave an average miss of 9 minutes, against 20 before, given the measured oven
air. The synthetic cooks heat faster than these roasts did, and score a little worse for it.

**The first real cook, in detail, before that change.** It was a 4.8 lb boneless top loin, started in a cold
oven at 190 F and logged with radio probes. The oven dial was changed three times: to 170 F at +24
minutes, back to 190 F at +46 and to 205 F at +67. The roast was pulled at +166 minutes. The table
compares the forecasts shown on the day with a replay of the same log through the code at commit
`c28abf3`, in which each forecast sees only the readings and dial changes up to its own time:

| Part of the cook | Average miss, shown on the day | Average miss, replayed at `c28abf3` | Average miss, 40 synthetic cooks, at `c28abf3` |
|---|---|---|---|
| First quarter | 28 min, nearly always too early | 27 min, always too early | 34 min |
| Second quarter | 9 min | 3 min | 13 min |
| Third quarter | 8 min, mostly too late | 4 min | 6 min |
| Last quarter | 1 min | 2 min | 2 min |

Early in the cook the replay is no better than what was shown on the day. In the first quarter the
80% window held the true pull time in 6 of 9 replayed forecasts, and in 48 of 83 on the day.

Limits of these figures:

- The code was changed after that cook, partly because of what it showed, so the replay is not an
  independent test. The gains in the middle of the cook may not carry over to the next one.
- The cook log is private, so the real-cook figures cannot be reproduced from this repository. The
  synthetic figures can.
- They are for commit `c28abf3`, measured on Windows 11 with Python 3.14, and will drift as the
  engine changes.
- On the day a forecast was saved about every 30 seconds; the replay makes one every 5 minutes.

Score your own cook with `python -m roastcmd.backtest --cook <cook_id>`, and compare what the model
learned from several with `--fitted <cook_id> <cook_id> ...`.

## Safety: roast at your own risk

Roast Command is a planning aid, not a food-safety device.

- **Times are estimates.** They come from a heat model and your probe readings, and they can be
  wrong, most of all early in a cook.
- **It never decides that food is safe to eat.** A note that a probe reached a temperature reports
  that one reading. A probe can sit in the wrong spot, touch bone, or read off.
- **Check the final temperature yourself** with a thermometer you trust, in the thickest part and
  in more than one place, before carving or serving.
- **Follow official guidance** for safe minimum temperatures and holding times, such as the USDA's
  in the United States or your local food-safety authority's.

The software comes with no warranty; see the [license](LICENSE).

It runs on your own computer and saves cook data there, in the `data/` folder by default. It doesn't
send cook data to any online service. While the server is running, any device on your network that
opens the view link can see the cook; start it with `--host 127.0.0.1` to prevent that.

## Find your way around

| Path | What |
|---|---|
| `roastcmd/` | Heat model, fitter, planner, simulator, CLI |
| `roastcmd/ingest/` | rtl_433 probe reader |
| `roastcmd/server/` | Local web server, demo and replay modes ([docs](docs/SERVER.md)) |
| `web/` | The pages (home, dashboard, phone, setup, past cooks and more, listed in [docs/NAVIGATION.md](docs/NAVIGATION.md)) and the three.js roast |
| `assets/` | 3D roast models and the Blender scripts that build them |
| `mockups/` | Early design directions |
| `site/` | The public landing page ([how to build it](site/README.md)) |
| `scenarios/` | Cooking stories and simulated cooks for testing the app ([docs](scenarios/README.md)) |
| `scripts/` | Repo checks, the post-roast report and the design token build |
| `docs/VIEW_STATE.md` | Server-to-browser data format |
| `docs/NEW_PROFILE.md` | How to add a cook profile and its 3D model |
| `docs/POST_ROAST.md` | What to do after a roast: report, questions, write-up |

Run the tests with `python -m pytest`. Cook logs and your probe map stay in `data/`, which git
ignores.

## License

[MIT](LICENSE). The bundled three.js is also MIT
([its license](web/vendor/three/LICENSE)). This project isn't affiliated with ThermoPro.
