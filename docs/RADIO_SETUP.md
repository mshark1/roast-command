# Radio setup: ThermoPro TP-08S / TP-07S / TP-829B -> rtl_433 -> Roast Command (Windows 11)

This guide covers buying an RTL-SDR dongle, installing the driver, running `rtl_433`, and
mapping each physical probe to a Roast Command `probe_id`. Sections 0-8 were written before the
hardware arrived, so **VERIFY** marks what was still uncertain then. Section 9 records what has
since been confirmed on real hardware. Section 10 covers the 915 MHz TP-829B and listening on both
bands with one dongle.

## 0. What the research says

| Your device | rtl_433 decoder | `model` in JSON | Fields | Confidence |
|---|---|---|---|---|
| TP-08S (2 probes) | `-R 97` "ThermoPro TP08/TP12/TP20 thermometer" ([thermopro_tp12.c]) | `Thermopro-TP12` | `id`, `temperature_1_C` (probe 1, "Food"), `temperature_2_C` (probe 2, "Barbecue"), `mic` | **High** for the TP-08 (support was added for it in [PR #750]). **Medium** for the TP-08S. It's the same family, but no one has reported testing the "S" variant. |
| TP-829B (4 probes, **915 MHz**) | `-R 259` "ThermoPro Meat Thermometers, TP829B 4 probes with temp only" ([thermopro_tp82xb.c]) | `ThermoPro-TP829b` | `id`, `temperature_1_C` .. `temperature_4_C`, `display_u`, `flags`, `mic` ("CHECKSUM") | **High:** heard on 2026-12-20 (section 10). |
| TP-07S (1 probe) | `-R 84` "Thermopro TP11 Thermometer" ([thermopro_tp11.c]) | `Thermopro-TP11` | `id`, `temperature_C`, `mic` | **Medium-low.** In PR #750, a user said "my TP07 has been decoding reliably with the existing TP-11 code". A [mailing-list thread] reports a TP07**B** at **915 MHz** decoding as `Thermopro-TP11`. That only worked with `-Y classic` (or from a recording). No report covers the TP-07S. |

Details from the decoder source:

* **Example lines** (from the rtl_433 test corpus, [rtl_433_tests]/tests/thermopro-tp12 and thermopro-tp11):
  ```
  {"time" : "@0.211640s", "model" : "Thermopro-TP12", "id" : 56, "temperature_1_C" : 43.400, "temperature_2_C" : 24.300, "mic" : "CRC"}
  {"time" : "@0.279980s", "model" : "Thermopro-TP11", "id" : 3508, "temperature_C" : 14.300, "mic" : "CRC"}
  ```
  Live, `"time"` holds a wall-clock time. Roast Command runs rtl_433 with `-M time:iso:usec` (the unix time variants are broken in the 25.12 Windows build).
* **Units:** Both decoders output Celsius with 0.1 °C resolution: `(raw12bit - 200) / 10`. The
  representable range is **-20.0 to 389.5 °C**. Roast Command converts to °F. If you add
  `-C customary`, rtl_433 renames the keys to `temperature_1_F` and so on. The parser accepts
  either form.
* **Unplugged probe:** The decoders have no flag for this. The TP-08S and TP-07S send exactly
  **320.0 °C (608 °F)** for a jack with no probe in it (seen 2026-12-19 on all three jacks, and once
  for a single packet mid-cook on a probe that was plugged in). The parser drops that value, the two
  ends of the raw range (-20.0 and 389.5 °C) and anything outside -19.5 to 330 °C. Any other one-off
  jump is held until the probe's next packet backs it up (`roastcmd/spikes.py`).
* **Device id:** The TP-12/TP-08 id is 8 bits (0-255), and the TP-11 id is 12 bits (0-4095). The
  source comment says: *"the device ID changes randomly each time you replace the battery ...
  When you replace the receiver batteries or long-press its power button, it pairs with the
  first device ID it hears."* Roast Command follows the new id on its own (section 9). A
  neighbor's TP-08/TP-12/TP-20 shows up with the same `model` and a different `id`.
* **Repeats and interval:** Each transmission is a burst of repeated rows: 3 on the TP08, 16-17
  on the TP12, and 4 on the TP11. rtl_433 usually reports one event per burst. It can report
  more, so Roast Command drops identical packets from the same device within 4 s. No source
  gives the transmit interval. Expect roughly every 5-15 s (**VERIFY**). The engine doesn't rely
  on it.
* **Band:** rtl_433 listens on 433.92 MHz by default. Your units are 433 MHz models, but the TP07B
  in that thread was a 915 MHz US variant. **VERIFY:** check the FCC ID or label on the
  transmitter. If you hear nothing at 433.92M, try `-f 915M`.

[thermopro_tp12.c]: https://github.com/merbanan/rtl_433/blob/master/src/devices/thermopro_tp12.c
[thermopro_tp11.c]: https://github.com/merbanan/rtl_433/blob/master/src/devices/thermopro_tp11.c
[thermopro_tp82xb.c]: https://github.com/merbanan/rtl_433/blob/master/src/devices/thermopro_tp82xb.c
[PR #750]: https://github.com/merbanan/rtl_433/pull/750
[mailing-list thread]: https://groups.google.com/g/rtl_433/c/PmxGj7p1Vms
[rtl_433_tests]: https://github.com/merbanan/rtl_433_tests

## 1. Buy a dongle

You need any RTL2832U-based USB SDR. At a few feet from the transmitters, range doesn't matter.

* **RTL-SDR Blog V4** (about $40 with the dipole antenna kit). It's good hardware. On Windows,
  `rtl_433.exe` may need the RTL-SDR Blog build of `rtlsdr.dll` beside it (see step 3).
* **RTL-SDR Blog V3** or **Nooelec NESDR Smart v5** (R820T2 tuner). These work with the
  `rtlsdr.dll` that ships inside the rtl_433 Windows zip, so there's no driver juggling. Pick
  one of these if you want the fewest moving parts.

**Antenna:** The stock telescopic or dipole antenna is plenty at kitchen range. An upgrade won't
help. For 433 MHz, extend each dipole element to about 16-17 cm (a quarter wavelength). Use a
short USB extension cable so the dongle isn't right next to the PC; USB noise is the usual
problem. Very close range can also overload the receiver (rtl_433 [issue #1941]). If decoding
is flaky with the transmitter right beside the antenna, move it a few feet away.

[issue #1941]: https://github.com/merbanan/rtl_433/issues/1941

## 2. Install the WinUSB driver with Zadig

1. Plug in the dongle. Windows may install a "DVB-T" TV-tuner driver. That driver is wrong for
   this use.
2. Download Zadig from https://zadig.akeo.ie and run it.
3. Choose **Options -> List All Devices**.
4. In the drop-down, pick **Bulk-In, Interface (Interface 0)**. On some dongles it's "RTL2838UHIDIR"
   or "RTL2832U". Check that the USB ID reads `0BDA 2838`. Don't pick your mouse, keyboard, or
   any other device.
5. Set the target driver to **WinUSB** and click **Replace Driver** (or **Install Driver**).
6. Unplug and replug the dongle.

If you later move the dongle to a different USB port, Windows may need Zadig run again for that
port.

## 3. Get rtl_433 for Windows

1. Download `rtl_433-win-x64-<version>.zip` from
   https://github.com/merbanan/rtl_433/releases (version 25.12 at the time of writing). It
   includes `rtl_433.exe` and `rtlsdr.dll`. You can also use
   `winget install BenjaminLarsson.Rtl_433.MSVC`.
2. Unzip it to `C:\rtl_433\`.
3. **RTL-SDR Blog V4 only:** If step 4 finds the dongle but then stalls or decodes nothing,
   download the Windows release of the RTL-SDR Blog drivers from
   https://github.com/rtlsdrblog/rtl-sdr-blog/releases. Copy its x64 `rtlsdr.dll` (and the
   `libusb-1.0.dll` next to it) into `C:\rtl_433\`, overwriting the existing files.
4. Smoke test in PowerShell:
   ```powershell
   C:\rtl_433\rtl_433.exe -R 84 -R 97 -F json
   ```
   You should see `Found Rafael Micro R820T/R828D tuner`, then JSON lines within a minute of
   switching the TP-08S and TP-07S transmitters on. Press Ctrl+C to stop.

## 4. The command Roast Command runs

Roast Command picks the command from the bands in `data/probes.json`. With only 433 MHz
transmitters (TP-08S, TP-07S) it is:

```
rtl_433 -f 433.92M -R 84 -R 97 -F json -M time:iso:usec -M level -g 30
```

With a TP-829B in the map as well, it hops between the bands (section 10). With only a TP-829B it
listens on 915 MHz: `rtl_433 -f 915M -s 250k -R 259 -F json -M time:iso:usec -M level -g 40`.

* `-R 84 -R 97` enables only the TP11 and TP12 decoders. This cuts out neighbors' weather
  stations and reduces false positives. Run `rtl_433 -R help` to confirm the numbers haven't
  moved in your version.
* `-F json` prints one JSON object per line.
* `-M time:iso:usec` stamps each line with local wall-clock time to the microsecond.
* `-M level` adds `rssi`, `snr` and `noise` to each line, in dB relative to the receiver's full
  scale (so `rssi` is negative, and closer to 0 is stronger). They are saved with each reading
  as `signal` and shown per probe in the view state (#48).
* `-g 30` fixes the tuner gain. With auto gain, the TP-07S got through only about once a
  minute; at gain 30 it was 4-5 times a minute (tested 2026-12-13). If the closed oven drops
  readings, try `--gain 49.6` on the cook tool.

To override the flags, pass `--rtl-args ...` as the **last** CLI option, or `args=` to
`Rtl433Source`.

## 5. Discover your probes and write `data/probes.json`

1. Plug all three probes in and switch both transmitters on. The TP-08S has 2 probes and the
   TP-07S has 1.
2. From the project root, run:
   ```powershell
   python -m roastcmd.ingest.rtl433 discover --exe C:\rtl_433\rtl_433.exe --seconds 120
   ```
   Every 10 s it prints a table like this:
   ```
   model             id     probe  temp      packets  last heard
   Thermopro-TP11    3508   1        68.9 F  9           4s ago
   Thermopro-TP12    56     1        69.4 F  11          2s ago
   Thermopro-TP12    56     2        69.8 F  11          2s ago
   ```
3. **Hot-water test:** dip one probe at a time in a mug of hot water (or hold it in your hand)
   and watch which row climbs. That's how you tell probe 1 from probe 2 and your transmitters
   from a neighbor's. On the TP-08S, probe 1 is the jack the manual calls "Food"/"Meat" and
   probe 2 is "BBQ"/"Oven" (**VERIFY**).
4. When the listening time ends (or you press Ctrl+C), it asks for each probe:
   * a `probe_id`. The defaults are `tp08s-1`, `tp08s-2`, and `tp07s-1`.
   * a role: `meat` or `ambient`. The defaults match the intended setup: the TP-08S probes are
     meat, and the TP-07S probe is oven ambient.
   * an optional label, such as "center, thickest end".

   Type `skip` for a neighbor's device.
5. It writes `data/probes.json`:
   ```json
   {"version": 1, "probes": [
     {"model": "Thermopro-TP12", "id": 56, "channel": null, "probe": 1,
      "probe_id": "tp08s-1", "role": "meat", "label": "center"}, ...]}
   ```
   You can edit this file by hand. `"id": null` matches any id for that model. That's handy
   after battery swaps, but only safe if no neighbor has the same model.

Flags:

| Flag | Effect |
|---|---|
| `--auto` | No prompts; maps everything heard with the defaults. |
| `--merge` | Keeps unrelated entries already in the file. |
| `--all` | Also shows non-ThermoPro devices. |
| `--input file.jsonl` | Works from a recording instead of a live radio. |
| `--band 915` / `--band both` | Listens for a TP-829B (915 MHz), or hops between 915 and 433 MHz to find all of them. The default, `433`, is the TP-08S / TP-07S command above. |

**After changing transmitter batteries** the id changes, and Roast Command follows it on its own
(section 9). Run discover again only if it warns that it can't tell which thermometer changed (for
example when a neighbor's thermometer of the same model is on the air at the same time).

### Two ovens, two of each model

For two roasts in two ovens you need six probes: in each oven a TP-08S (two meat probes) and a
TP-07S (oven air). Map them once, before the cook:

1. **Stop the Roast Command server first** (close its window). It holds the dongle from the moment
   it starts, and discover can't use the dongle while the server has it.
2. Switch on all four transmitters with every probe plugged in, and run discover **without**
   `--auto`:
   ```powershell
   python -m roastcmd.ingest.rtl433 discover --exe C:\rtl_433\rtl_433.exe --seconds 180
   ```
   You will see two `Thermopro-TP12` rows per id (one id per TP-08S) and one `Thermopro-TP11` row
   per TP-07S.
3. Hot-water test **one probe at a time**: dip it, watch which row climbs, and write down which
   roast or oven it is for. Do all six.
4. When it asks, give each probe a name that says what it is for, and a label:

   | probe_id | role | label (example) |
   |---|---|---|
   | `rib-1` | meat | rib roast, center |
   | `rib-2` | meat | rib roast, thick end |
   | `air-rib` | ambient | oven with the rib roast |
   | `loin-1` | meat | pork loin, center |
   | `loin-2` | meat | pork loin, end |
   | `air-loin` | ambient | oven with the loin |

   A name can be used once only: if you type one that is taken, it asks again. (A map file with a name
   used twice is refused when it is loaded, because the two probes' readings would be mixed.)
5. Then start the server (`docs/SERVER.md`, "Two roasts in two ovens").

`discover --auto` names them `tp08s-1` to `tp08s-4` and `tp07s-1`, `tp07s-2`. That works, but the
names don't say which roast or oven a probe is in, which is easy to get wrong when you tick probes for
each cook.

## 6. Watch live readings

```powershell
python -m roastcmd.ingest.rtl433 listen --exe C:\rtl_433\rtl_433.exe --raw-log data\cooks\<cook_id>\rtl433_raw.jsonl
```

This prints one `Reading` per line as JSON. `--raw-log` keeps the untouched rtl_433 output so the
cook can be replayed:

```powershell
python -m roastcmd.ingest.rtl433 replay --input data\cooks\<cook_id>\rtl433_raw.jsonl
```

From code:

```python
from roastcmd.ingest.rtl433 import ProbeMap, Rtl433Source
src = Rtl433Source(ProbeMap.load("data/probes.json"), exe=r"C:\rtl_433\rtl_433.exe",
                   raw_log_path=f"data/cooks/{cook_id}/rtl433_raw.jsonl")
src.start(engine.add_reading)   # background thread; restarts rtl_433 if it dies
...
src.stop()
```

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| `rtl_433 executable not found` | Pass `--exe C:\rtl_433\rtl_433.exe`. |
| `No supported devices found` / `usb_claim_interface error -3` | Redo Zadig (step 2) for this USB port. Close SDR#, SDR++, or anything else using the dongle. |
| Tuner found, then nothing at all (V4) | Use the RTL-SDR Blog `rtlsdr.dll` (step 3.3). |
| No ThermoPro lines | Is the transmitter on? Check that the receiver shows temps. Try running without `-R` (all decoders); this is a known workaround in issue #1941. Try `-Y classic`. Try `-f 915M` in case your unit is a 915 MHz variant. |
| Lots of missed packets with the transmitter right beside the dongle | Move it 1-3 m away. Use a USB extension cable. Collapse the antenna. |
| Temperature jumps to "unplugged" | The probe jack is loose, or a cable got pinched in the oven door. The parser drops these values. |
| Readings stop after a battery change | The id changed. It is followed on its own within a few minutes; re-run `discover` only if a notice says it can't tell which thermometer changed. |
| TP-07S never decodes | See section 8. |

## 8. Verifying TP-07S (and anything else uncertain) once the dongle arrives

1. Run the TP-07S alone, with the TP-08S off:
   `rtl_433 -F json` (all decoders). Does a `Thermopro-TP11` line appear, and does its
   temperature match the receiver display?
2. If nothing decodes, record raw signals:
   `rtl_433 -S unknown` saves a `g001_433.92M_250k.cu8` file for each signal it couldn't decode.
   Replay one with `rtl_433 -r g001_433.92M_250k.cu8`, or analyze it with
   `rtl_433 -A -r g001_...cu8`. You can also upload it to https://triq.org/pdv/. Try
   `-Y classic` and `-f 915M` as well.
3. To record a whole session: `rtl_433 -w tp07s.cu8 -T 120`, then replay with `-r tp07s.cu8`.
4. If the TP11 decoder doesn't match, a TP-07S sample with known temperatures (`-S all`, plus a
   note of the displayed temperature) is what the rtl_433 maintainers need to add support. In
   the meantime, a flex decoder could cover it. The fallback is to use the TP-07S receiver
   display and enter oven temperatures manually.
5. If an unplugged probe shows a temperature other than 320.0 °C, add that value to
   `KNOWN_SENTINELS_C` in `roastcmd/ingest/rtl433.py`.

## 9. Live radio in the cook tool (tested 2026-12-13)

Hardware verified: Nooelec NESDR Smart v5 with Zadig's WinUSB driver and rtl_433 25.12 in
`C:\rtl_433\`. The TP-08S decodes as `Thermopro-TP12` and the TP-07S as `Thermopro-TP11`.
Both transmit about every 12 s, and the TP-07S signal is the weaker of the two.

```powershell
python -m roastcmd.cli new --radio        # or: python -m roastcmd.cli resume --radio
```

* Probe readings arrive on their own. Phase commands (`in`, `pull`, `preheat`, `sear`, `done`,
  `sp`, `door`) are still typed. `radio` shows each probe's last reading and its age.
* The prediction reprints every 5 min (`--refresh N` changes this). If a probe is silent for
  3 min, you get a warning.
* Put the meat probes in the roast before starting: meat readings before `in` count as the
  starting temperature.
* The raw radio data is saved to `data/radio/rtl433_raw-YYYY-MM-DD.jsonl`, one file a day for
  every cook (older cooks have theirs in `data/cooks/<id>/rtl433_raw.jsonl`). `python -m
  roastcmd.archive export COOK_ID --raw` cuts it to one cook.
* With the web server, one radio serves several cooks, and each probe belongs to a cook (two ovens:
  each its own meat probes and air probe; one oven: the air probe shared). See `docs/SERVER.md`,
  "One radio, probes assigned to cooks".
* **Battery changes are picked up automatically.** A ThermoPro under a new id is adopted, and
  `data/probes.json` rewritten, when all of these hold:
  * the old id has been silent for 2 min (or was never heard since startup);
  * the new one has sent at least 2 separate transmissions;
  * it is the only unknown transmitter of that model on the air;
  * if the old id was heard recently, its temperatures carry on where the old ones left off.

  Otherwise the tool warns and you re-run `discover` (hot-water test).

## 10. TP-829B on 915 MHz, and both bands with one dongle (tested 2026-12-20)

The TP-829B has four meat probes and sends on 915 MHz about every 4 s. rtl_433 decodes it with
`-R 259` as `ThermoPro-TP829b`, for example:

```
{"model":"ThermoPro-TP829b","id":5,"display_u":"Fahrenheit","temperature_1_C":21.2,"temperature_2_C":21.5,
 "temperature_3_C":21.3,"temperature_4_C":21.3,"flags":15,"mic":"CHECKSUM","mod":"FSK","rssi":0.814,"snr":42.1,"noise":-42.1}
```

* **Always pass `-s 250k` on 915 MHz.** rtl_433 25.12 switches to a 1 MS/s sample rate for any
  frequency above 800 MHz ("New defaults active"), and decoded nothing from the TP-829B that way.
  **`-s` must come after the last `-f`**: rtl_433 applies the switch while reading each `-f`, so
  `-s 250k -f 915M` still runs at 1 MS/s (seen 2026-12-20: "Exact sample rate is: 1000000" and no
  TP-829B packets). Roast Command passes `-f ... -s 250k` in that order.
* **Unplugged probe:** rtl_433 leaves out that probe's `temperature_N_C` key (the decoder's "no
  probe" raw value is 0xedd, 330.5 °C). Roast Command treats a missing key as unplugged; discover
  shows it as "unplugged". The range is -50.0 to 359.5 °C; the same -19.5 to 330 °C window applies.
* **Discover:** `python -m roastcmd.ingest.rtl433 discover --exe C:\rtl_433\rtl_433.exe --band both
  --seconds 180` finds the TP-829B and the 433 MHz transmitters together. Its probes default to
  `tp829b-1` .. `tp829b-4`, role meat.

### Hopping between 915 and 433 MHz

One dongle hears one band at a time. When `data/probes.json` holds both a TP-829B and 433 MHz
transmitters, Roast Command runs:

```
rtl_433 -f 915M -f 433.92M -H 45 -H 15 -s 250k -R 84 -R 97 -R 259 -F json -M time:iso:usec -M level -g 30
```

rtl_433 stays 45 s on 915 MHz, then 15 s on 433.92 MHz, and repeats (each `-H` goes with the
`-f` in the same place). 915 MHz gets the longer stay because the TP-829B carries the meat probes.
The trade-off: a 433 MHz probe (the oven air) is heard about once a minute instead of every
12 s, and the TP-829B is unheard for 15 s each minute. A map with one band only runs exactly as
before, without hopping.

Change the stays with `--hop 915:45,433:15` on `python -m roastcmd.server` or on `listen`. Keep the
433 MHz stay at 13 s or more (one TP-08S / TP-07S transmission is about every 12 s), and the whole
round under a minute or so: a 433 MHz probe that misses two stays in a row is silent for three
rounds, and at 3 min it is marked stale and the "nothing from" warning appears.

What the hopping changes elsewhere:

* **Battery-change relinking** waits for the old id to be silent for three rounds (180 s with the
  default stays) instead of 2 min, so a 433 MHz transmitter that was only unheard during the
  915 MHz stay is never taken for a battery change.
* **Repeated packets:** identical packets within 4 s of the first copy are dropped (#111). The
  TP-829B sends every 4 s, so a steady probe still gets a reading through at least every 8 s.
* The stale limit (3 min), the oven-ready check and the spike filter are unchanged; the
  measured gaps are well inside them (below).

**Gain:** one `-g` applies to both bands. At a few feet both gains decoded every packet heard; gain 30 gave the TP-08S
a better SNR (25 dB vs 18 dB at 40, where the strong signal starts to overload) and the TP-829B the
same (38 dB), so hopping uses `-g 30`. `--gain` still overrides it. Not yet tested with the
transmitters at their oven positions.

Measured 2026-12-20, Windows 11, Nooelec NESDR Smart v5, rtl_433 25.12, transmitters a few feet
from the dongle (TP-829B id 5, TP-08S id 53; no TP-07S on):

| Run | TP-829B packets/min | worst gap | TP-08S packets/min | worst gap |
|---|---|---|---|---|
| 915 MHz only, `-g 40`, 2 min | 15 | 4 s | - | - |
| 433 MHz only (today's command, `-g 30`), 2 min | - | - | 5 | 12 s |
| Hopping 45/15 s, `-g 40`, 5 min | 11 | 20 s | 1 | 60 s |
| Hopping 45/15 s, `-g 30`, 4 min | 12 | 16 s | 1 | 60 s |

No 433 MHz stay was missed in these runs, but they were short (about 9 rounds in all).

A second dongle, one per band, removes the trade-off; see the issue filed with the TP-829B pull request.
