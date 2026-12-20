# Roast Command

Mission control for a reverse-seared prime rib. Roast Command predicts when the roast will hit
its pull temperature, plans back from your dinner time, and recommends oven changes when you're
running early or late. It reads wireless ThermoPro probes live, or you can type readings in.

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

### Probe hardware

Live readings need an RTL-SDR USB dongle and [rtl_433](https://github.com/merbanan/rtl_433).
Tested on Windows 11 with a Nooelec NESDR Smart v5, a ThermoPro TP-08S (two meat probes) and a
TP-07S (oven air). Setup steps are in [docs/RADIO_SETUP.md](docs/RADIO_SETUP.md).

## How it works

A radial heat-conduction model of the roast, paired with an oven air model, is refitted to your
probe readings as they arrive. Each forecast gives a pull time with an 80% window, and the planner
compares it with your dinner target, allowing for the rest and the sear.

**Most accuracy figures are from simulation.** On 40 synthetic cooks, made by a separate 2D
simulator, 91% of predictions from the halfway point on were within 10 minutes of the true pull
time. Early predictions are much looser: in the first quarter the average miss was 34 minutes.
Reproduce it with `python -m roastcmd.backtest`.

**One real cook so far, which is not proof.** It was a 4.8 lb boneless top loin, started in a cold
oven and logged with radio probes. Replayed with the current code, which was changed after that cook
and partly because of it:

| Part of the cook | Average miss, real cook | Average miss, 40 synthetic cooks |
|---|---|---|
| First quarter | 36 min, always too early | 34 min |
| Second quarter | 7 min | 13 min |
| Third quarter | 4 min | 6 min |
| Last quarter | 2 min | 2 min |

In the first quarter, the 80% window held the true pull time in only 4 of 9 forecasts. Score your own
cook with `python -m roastcmd.backtest --cook <cook_id>`, and compare what the model learned from
several with `--fitted <cook_id> <cook_id> ...`.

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
| `web/` | Dashboard, setup and phone pages, and the three.js roast |
| `assets/` | 3D roast models and the Blender scripts that build them |
| `mockups/` | Early design directions |
| `docs/VIEW_STATE.md` | Server-to-browser data format |
| `docs/NEW_PROFILE.md` | How to add a cook profile and its 3D model |

Run the tests with `python -m pytest`. Cook logs and your probe map stay in `data/`, which git
ignores.

## License

[MIT](LICENSE). The bundled three.js is also MIT
([its license](web/vendor/three/LICENSE)). This project isn't affiliated with ThermoPro.
