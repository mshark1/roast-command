# Trying a Bluetooth probe set

Use this before Roast Command can read a Bluetooth thermometer, to find out how it talks: what it advertises, which
services it has, and what bytes it sends. The result is a small log you can keep, and test a decoder on. The tool
knows no brand, and it tells you nothing about food safety.

## Set up

Bluetooth is optional, so its one library is not in `requirements.txt`:

```
python -m pip install -r requirements-ble.txt
```

On macOS the first run asks for Bluetooth permission for the terminal program; allow it. On Windows 10 and later no
setup is needed (an adapter with Bluetooth 4.0 or newer). On Linux `bluetoothd` has to be running.

## Look first (reads only)

1. Charge the thermometer, switch it on, and close its phone app. A Bluetooth device usually serves one connection at a
   time, and a phone that holds it hides it from this tool.
2. `python -m roastcmd.ble_survey scan --seconds 15 --name TP930 --out scan.jsonl`

It lists each device it heard with its short label, name, signal and the services it advertises. Nothing in an
advertisement is a temperature for the units seen so far. Switch the thermometer off and scan again to be sure the
device you see is yours.

## Listen (reads only)

`python -m roastcmd.ble_survey watch TP930 --seconds 30 --out watch.jsonl` connects, lists every service and
characteristic, and subscribes to each one that notifies, which is what a phone app does. (Subscribing switches
notifications on in the device, so it is not strictly nothing.) It skips the firmware update service: it never
subscribes to it. Some thermometers send
nothing until they get a handshake. The tool then says so, and exits 1.

If a characteristic refuses notifications, the tool skips it and says so. If the link drops, a `disconnect` record with
the time (seconds since connecting) goes in the log, and the listening ends there. If the connection fails, or fails
while closing, what was heard so far is still saved to `--out`, and the exit code is 1.

## Handshake (writes once)

A write is a command to the device, so the tool only does it when you name both the characteristic and the bytes:

```
python -m roastcmd.ble_survey watch TP930 --write-to <uuid of one characteristic> --handshake "01 09 8A ..."
```

It writes once, after subscribing, and logs what comes back. It refuses a characteristic in the firmware update service
(`0000fe59-...`): a write there put a TP930 into update mode. That unit came back after being switched off and on, but
nothing here should ever do it, and the refusal is tested. Take the characteristic and the bytes from a source you
trust for that model, and read the bytes before you send them.

## What to record

Name each log for what it shows, and keep the thermometer's display in view so you can write down what it said.

| Capture | What it tells you |
|---|---|
| `scan` with the thermometer on and the app closed | what it advertises |
| `scan` with the app connected | whether it keeps advertising while connected |
| `watch`, all probes in room air | the frame layout and the update rate |
| `watch`, one probe in warm water at a time | which slot is which probe |
| `watch`, one probe unplugged | how "no probe" looks |
| `watch`, then the phone app | which one gets the connection |
| `watch`, walking away | the range, how it drops, and how long it takes to reconnect |

## Sharing a log

A log can hold the device's address, which says which device and where it was used. By default it has a short label,
the same for one run and different in the next, so two logs cannot be matched by label. `--show-address` puts the real
address in; do not post a log made with it. Device names and the manufacturer bytes stay in.

Exit codes: 0 fine, 1 nothing heard or sent, or the connection failed (the message names the kind of failure, never a device address), 2 a usage error, no Bluetooth library, a device `watch` could not find, or a write it refused.
