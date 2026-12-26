# Radio setup: ThermoPro TP-08S / TP-07S -> rtl_433 -> Roast Command (Windows 11)

This guide covers buying an RTL-SDR dongle, installing the driver, running `rtl_433`, and
mapping each physical probe to a Roast Command `probe_id`. Sections 0-8 were written before the
hardware arrived, so **VERIFY** marks what was still uncertain then. Section 9 records what has
since been confirmed on real hardware.

## 0. What the research says

| Your device | rtl_433 decoder | `model` in JSON | Fields | Confidence |
|---|---|---|---|---|
| TP-08S (2 probes) | `-R 97` "ThermoPro TP08/TP12/TP20 thermometer" ([thermopro_tp12.c]) | `Thermopro-TP12` | `id`, `temperature_1_C` (probe 1, "Food"), `temperature_2_C` (probe 2, "Barbecue"), `mic` | **High** for the TP-08 (support was added for it in [PR #750]). **Medium** for the TP-08S. It's the same family, but no one has reported testing the "S" variant. |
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
  first device ID it hears."* **Change one transmitter's batteries at a time;** Roast Command
  asks whether a new id is yours (section 9); otherwise re-run `discover`. A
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
[PR #750]: https://github.com/merbanan/rtl_433/pull/750
[mailing-list thread]: https://groups.google.com/g/rtl_433/c/PmxGj7p1Vms
[rtl_433_tests]: https://github.com/merbanan/rtl_433_tests

## 1. Buy a dongle

You need any RTL2832U-based USB SDR. At a few feet from the transmitters, range doesn't matter.

* **RTL-SDR Blog V4** (about $40 with the dipole antenna kit). It's good hardware. On Windows,
  rtl_433 may need the RTL-SDR Blog build of `rtlsdr.dll` beside it (see step 3).
* **RTL-SDR Blog V3** or **Nooelec NESDR Smart v5** (R820T2 tuner). These work with the
  `librtlsdr.dll` that ships inside the rtl_433 Windows zip, so there's no driver juggling. Pick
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
   includes `rtl_433.exe` and `librtlsdr.dll`. You can also use
   `winget install BenjaminLarsson.Rtl_433.MSVC`, but in that build the plain `rtl_433.exe` has no
   RTL-SDR support: run `rtl_433-rtlsdr`, and add `--exe rtl_433-rtlsdr` to every Roast Command radio
   command (`discover`, `listen`, `roastcmd.server --radio`, `roastcmd.cli ... --radio`). `Roast Command.cmd`
   does not pass `--exe`, so add it to the server line in your copy.
2. Unzip it to `C:\rtl_433\`.
3. **RTL-SDR Blog V4 only:** If step 4 finds the dongle but then stalls or decodes nothing,
   unzip `rtl_433-win-msvc-x64-<version>.zip` from the same page into `C:\rtl_433\` instead, and use
   `rtl_433-rtlsdr.exe` wherever this guide says `rtl_433.exe`. Add
   `--exe C:\rtl_433\rtl_433-rtlsdr.exe` to every radio command, as in step 1; without it Roast Command
   starts the plain `rtl_433.exe`. (The `-rtlsdr` program loads `rtlsdr.dll`; the build in
   step 1 loads `librtlsdr.dll`, so it would ignore the new file.) Then download the Windows release
   of the RTL-SDR Blog drivers from https://github.com/rtlsdrblog/rtl-sdr-blog/releases and copy its
   x64 `rtlsdr.dll` into `C:\rtl_433\`, overwriting the existing file (**VERIFY:** not tried with a V4).
4. Smoke test in PowerShell:
   ```powershell
   C:\rtl_433\rtl_433.exe -R 84 -R 97 -F json
   ```
   You should see `Found Rafael Micro R820T/R828D tuner`, then JSON lines within a minute of
   switching the TP-08S and TP-07S transmitters on. Press Ctrl+C to stop.

## 4. The command Roast Command runs

```
rtl_433 -f 433.92M -R 84 -R 97 -F json -M time:iso:usec -M level -g 30
```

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
  readings, try `--gain 49.6` on the cook tool or the web server.

To override the flags, pass `--rtl-args ...` as the **last** option of `discover` or `listen`
(sections 5 and 6), or `args=` to `Rtl433Source`. The web server's `--radio-args` is for stand-in
programs (`docs/SERVER.md`).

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
| `--seconds N` | How long to listen (default 90). |
| `--auto` | No prompts; maps every probe heard with the defaults, except a jack that never sent a temperature. |
| `--merge` | Keeps unrelated entries already in the file. Without it, the file is replaced. |
| `--all` | Also shows non-ThermoPro devices. Live, it needs `--rtl-args` too: the usual command decodes only the two ThermoPro models. |
| `--input file.jsonl` | Works from a recording instead of a live radio. |

**After changing transmitter batteries, one at a time, run discover again** unless Roast Command
asked about the new id and you accepted it (section 9). The id changes. Until you do,
`listen` logs a warning: "heard unmapped Thermopro-TP12 id=...".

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
names don't say which roast or oven a probe is in, which is easy to get wrong when you select probes for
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
| `No supported devices found` (the app says "No USB receiver was found. Is it plugged in?") / `usb_claim_interface error -3` | Redo Zadig (step 2) for this USB port. Close SDR#, SDR++, or anything else using the dongle. |
| Tuner found, then nothing at all (V4) | Use the RTL-SDR Blog `rtlsdr.dll` (section 3, step 3). |
| No ThermoPro lines | Is the transmitter on? Check that the receiver shows temps. Try running without `-R` (all decoders); this is a known workaround in issue #1941. Try `-Y classic`. Try `-f 915M` in case your unit is a 915 MHz variant. |
| The cook tool says "The USB receiver could not be opened", or rtl_433 exits at once with `usb_open error -3` | Another program holds the receiver, often an `rtl_433` left running after an earlier start, or the driver or permissions are wrong (Zadig on Windows, udev rules on Linux). Find it (`Get-Process rtl_433` on Windows, `pgrep rtl_433` elsewhere), check that it is not something you want, and stop the one that started before the server. The cook tool gets the receiver on its next retry, so no restart is needed. |
| Lots of missed packets with the transmitter right beside the dongle | Move it 1-3 m away. Use a USB extension cable. Collapse the antenna. |
| Temperature jumps to "unplugged" | The probe jack is loose, or a cable got pinched in the oven door. The parser drops these values. |
| Readings stop after a battery change | The id changed. The cook tool asks whether the new id is yours after 10 min (section 9); if it warns instead, re-run `discover`. |
| Radio stops for many minutes, then restarts by itself; the log says `rtl_433 printed nothing for 120 s after its last line` | rtl_433 hung without exiting (a dongle that fails on USB, often "PLL not locked" lines, points at heat or weak USB power). The listener kills it when 120 s pass after a line with no further one, and starts it again. A radio that has printed nothing yet (no probe switched on) is left alone, and when the last probe is switched off it costs one restart, after which the idle radio is left alone again. Try a powered USB hub or a different port, and move the dongle away from the oven. |
| The app says the radio has heard nothing, and the dongle and antenna are fine | The cause is not confirmed; one transmitter may be blocking the channel for the others. On 2026-12-22 two transmitters came back together after one was switched off and on (#204). Use the power switch, not the batteries (new batteries change the id). Switch each transmitter off and on, one at a time, and wait about a minute after each so it is clear which one fixed it. If it happens again and no cook needs the readings, first stop the app and record a minute of raw signal (`rtl_433 -w silent.cu8 -T 60`, about 30 MB), to help tell a jammed channel from a deaf receiver. |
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
* With the web server, the **Probes** page shows each of your transmitters as connected, weak, lost or
  not heard, with its packets a minute, signal, last readings and the cook that holds each probe. It
  only shows; it changes nothing. Other transmitters' ids need the control link.
* **Battery changes.** **Change one transmitter's batteries at a time, and only while it is
  switched on in the cook tool's sight:** let the tool hear it first, then swap the batteries
  and switch it straight back on. That is the case the tool can recognize. A wrong match
  would show another roast's (or a neighbor's) temperature as this probe's, so **the tool never
  switches a probe to a new transmitter on its own: it asks you** (decided by mshark1, #102).
  When it is unsure, it warns and waits for you to re-run `discover` (hot-water test).

  It asks about a ThermoPro under a new id when all of these hold:
  * the old id has been silent for 10 min. A probe shows as stale after 3 min; normal
    dropouts (closed oven, the weaker TP-07S) last a minute or two, and a few minutes at
    worst. Until then the probe has no readings, but it does show as stale;
  * the old id wasn't heard after the new id's first transmission (a transmitter can't be on
    the air under two ids at once, so one that was is a neighbor's);
  * the new one has sent at least 6 separate transmissions in 5 min (it sends about 5 a
    minute, and the TP-07S got 4-5 a minute through in testing), and it is the only unknown
    transmitter of that model on the air;
  * the old id was heard in the 30 min before the new one appeared, and the new id's first
    readings carry on where the old ones left off: within 20 F for a meat probe, 80 F for an
    oven probe.

  **A mapped transmitter that hasn't been heard since the tool started is never asked about.**
  There is nothing to check its temperatures against: it might be a second cook's TP-08S
  that isn't switched on yet, and a neighbor's could look like it. Switch every
  mapped transmitter on before starting, or remove unused ones from `data/probes.json`. This
  also blocks following a battery change of another transmitter of the same model, and
  changing batteries before starting the tool always needs `discover`.

  **The question** is an alarm, for example: "tp08s-1 and tp08s-2 have been silent 12 min, and a
  new transmitter, id 118, is on the air: tp08s-1 was 118 F, new id 118 reads 131 F; tp08s-2 was
  120 F, new id 118 reads 133 F. Is it yours? (It would replace
  Thermopro-TP12 id 53.) Answer relink yes or relink no." Check the new readings against the
  roast (or do the hot-water test on that probe), then answer:
  * in the CLI, type `relink yes` or `relink no` (add the new id if more than one question is
    open: `relink yes 118`);
  * on the dashboard or phone page (with the control key), press **Accept** or **Not mine**.

  With the web server the question goes to every cook that holds one of those probes (a shared
  oven-air probe: both cooks, once each), or to everyone when no cook holds them. The page shows
  it until it is answered, also after a reload. Answering on one page answers it for all.

  **A question nobody answers** is looked at again after 20 min. If the new transmitter is still
  on the air, the question is raised again (a new alarm, with its current readings), and its
  readings stay held. If it has gone quiet, the question is withdrawn and its readings dropped,
  so another new id (the real one, say, if the first was a neighbor's) can be asked about. While
  a question is open, no other new id is asked about for that old id.

  Until you answer, the new transmitter's readings are held, not shown, and the probe shows
  as stale. **Accept** switches the probe to the new id, saves `data/probes.json` and adds
  the held readings (with the radio's next packet). **Not mine** drops them and ignores that
  id until the tool stops. If the old id is heard again before you answer, the question is
  withdrawn and the held readings dropped. After an Accept, the old id is remembered until the
  tool stops: if it is heard again, its probes link back to it, the map is saved again and a
  warning says so. `listen` has no way to answer, so there it only warns.
* **Several transmitters of one model** (say two TP-08S and two TP-07S). If only one of them
  has gone quiet, the new id is matched to that one by the rules above. If two or more have, the
  new id is a match only when each went quiet at most 5 min before it appeared, and its first
  readings carry on from exactly one of them and clearly not from the others: every other
  one must miss the 20 F / 80 F limit, and miss it by at least a quarter of that limit more
  (5 F meat, 20 F oven) than the best match. Only then is it asked about. The 5 min limit is there because a roast keeps
  rising while its transmitter is silent, so older readings would favor whichever roast was
  hotter. Otherwise the tool warns once and waits. That decision holds while the same ones stay
  silent, for up to 30 min. Not yet tested with real hardware (#99).
