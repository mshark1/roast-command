# Trying a new probe set on the radio

Use this before a cook with a new kind of probe, a new place for the receiver, or more probes than
before (for example the TP-829B next to the TP-08S and TP-07S). It
answers three questions with numbers: is the new set heard, how strong and steady is its signal,
and does it disturb the probes we already use?

`python -m roastcmd.radio_survey` reads what `rtl_433` recorded. It does not know any one brand, so it
works for a model Roast Command cannot decode yet. It tells you nothing about food safety.

## What to record

Stop the Roast Command server first: only one program can use the dongle. Then, on the PC with the
dongle:

```
rtl_433 -M level -M time:iso:usec -F json:capture.jsonl
```

- Leave out `-R`. Roast Command's own `-R 84 -R 97` would hide a new model.
- `-M level` adds signal strength and `-M time:iso:usec` gives the timing the survey needs. Without
  `-M level` the survey says the capture has no signal. Lines with no usable time are skipped and counted,
  but times in whole seconds are accepted, and then the gaps and overlaps are only rough.
- Press Ctrl+C to stop. Each capture is a file; name them for what they show.

## What the new kit should look like to the radio

The kit is a TP-829B with four probes, on 915 MHz, decoded by `rtl_433 -R 259`. The 2-probe TP828B is `-R 267`.
In `rtl_433`'s source (`thermopro_tp82xb.c`) the TP828B has two probes and the four-probe unit is the TP829 / TP829B.
Read the model off the transmitter or the box if in doubt; the capture below says which decoder hears it.

| Model | Probes | `rtl_433` decoder | `model` in the JSON | Per probe |
|---|---|---|---|---|
| TP828B | **2** | `-R 267` | `ThermoPro-TP828b` | `temperature_N_C`, plus the alarm targets `temperature_N_LO_C` and `temperature_N_HI_C` |
| TP829 / TP829B | **4** | `-R 259` | `ThermoPro-TP829b` | `temperature_N_C` only |

Facts from the decoder:

- The transmitter sends an 8-bit id, its display unit (C or F) and a checksum. It is not the same radio format as
  the TP-08S and TP-07S, so it needs its own decoder entry in Roast Command. Nothing in the app reads it yet.
- A jack with no probe in it is left out of the line, not sent as 320 C. The survey does not list such a
  probe at all ("no reading" is for a TP-08S or TP-07S jack, which does send 320 C).
- The alarm targets the person sets on the unit (LO and HI) are in the line too. Roast Command ignores them.
- The band is **915 MHz** for the US TP-829B, not 433.92 MHz. mshark1's capture in #118 shows `freq1` 914.972 and
  `freq2` 915.028 (an FSK unit). The TP-08S and TP-07S are 433.92 MHz, so one dongle needs a different tuning for each.

**Probe count:** a four-probe kit next to the TP-08S (2) and TP-07S (1) makes seven probes in all. A TP828B would have two
probes and make five.

A short capture with only the new transmitter on confirms it:

1. Switch on only the new transmitter, with its probes plugged in, at room temperature.
2. Record 5 minutes: `rtl_433 -M level -M time:iso:usec -F json:new-alone.jsonl`.
3. Run `python -m roastcmd.radio_survey new-alone.jsonl`. If it says "No packets found", the unit is not
   decoded, or it is on a band this dongle is not tuned to. The TP-829B is on 915 MHz: record it with
   `rtl_433 -f 915M -s 250k -M level -M time:iso:usec -F json:new-alone.jsonl` (put `-s` after `-f`). Stop there and tell
   us what the label says if that is silent too.

Roast Command needs a decoder entry for the model before it can use these probes in a cook. That is a small
change once we have the capture: add the model to `MODELS` in `roastcmd/device_models.py` with its probe count,
let it into `THERMOPRO_MODELS` in `roastcmd/ingest/rtl433.py` (which picks its models from that table by name), and
widen the `-R 84 -R 97` list that Roast Command starts `rtl_433` with.

## The four captures

All with the transmitters where they will be on the day, and the same distance to the dongle.

| Capture | What is on | Minutes | Why |
|---|---|---|---|
| `baseline.jsonl` | the TP-08S and TP-07S only, as in a cook | 20 | what "normal" is today |
| `new-alone.jsonl` | the new transmitter only | 10 | its own signal and timing (the 5-minute check above can be the first part of this) |
| `all.jsonl` | all the transmitters on one band together (the TP-829B is on 915 MHz and is not in this file, see below) | 30 | the full set as it will be used |
| `all-oven.jsonl` | all of them with the probes and the TP-07S in the closed oven, door shut | 30 | what it will be like in a cook |

Then:

```
python -m roastcmd.radio_survey baseline.jsonl all.jsonl
python -m roastcmd.radio_survey baseline.jsonl all-oven.jsonl
python -m roastcmd.radio_survey new-alone.jsonl
```

## Reading the report

- **Packets per minute and gaps.** Each transmitter should send steadily. "About N lost" counts the
  packets that a gap longer than 1.5 times the usual one must have missed. The longest gap matters
  most: the app calls a probe stale after 3 minutes (see #93, where the first real cook's longest gap
  was 36 to 48 seconds).
- **Signal.** `rssi` and `snr` are in dB on `rtl_433`'s own scale (dBFS), so compare them only with each
  other, not with a number from another receiver. A higher snr is better. The weakest tenth shows
  the dips. Watch the TP-07S in the oven: it is known to drop out behind a closed door (docs/SERVER.md).
- **Overlaps.** Two transmitters sending within half a second may have collided on the air. A few are
  normal with several transmitters. A pair that overlaps often and loses packets is the sign to move one.
- **Comparison.** Each transmitter heard in both captures is checked. `CHECK` appears when its packets
  per minute fell by more than 10%, its median snr fell by more than 3 dB, or its lost packets rose a lot.
  These limits are guesses; no one has measured what a real disturbance looks like. If everything
  shows small changes in the same direction, look at the numbers instead of the word.

The TP-829B is surveyed on its own at 915 MHz (`new-alone.jsonl`) and is not part of `all.jsonl`.

Exit codes: 0 fine, 1 something to check or no packets found, 2 usage error or a missing or unreadable file
(including a UTF-16 file). A transmitter heard in the baseline but not the trial counts as something to check only if
the baseline heard it at least 20 times; too few packets to judge is said, not flagged.

## Hopping between bands (future work)

Hopping one dongle between 915 MHz and 433.92 MHz (#118) and a second dongle, one per band (#119), are on hold.
Nothing here depends on either; this survey is for one band at a time.

## Things that are not covered

- Whether the transmitters keep working for a six hour cook (battery, heat). Leave one running in the
  closed oven for a long capture before trusting it.
- Neighbors' transmitters. They appear in the report as extra devices. A busy band lowers the
  numbers for everyone.
- The kit's own receiver. It is not needed for Roast Command, which listens through the dongle. If it
  is on, it may transmit nothing, but keep it off for the captures so the baseline is not changed.
- Anything about Roast Command's own handling of the new model: the relinking after a battery change
  (#102) and the probe map need a capture of the new transmitter first.
