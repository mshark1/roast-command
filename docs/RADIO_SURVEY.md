# Trying a new probe set on the radio

Use this before a cook with a new kind of probe, a new place for the receiver, or more probes than
before (for example the TP828B next to the TP-08S and TP-07S). It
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
  them the survey says it skipped the lines.
- Press Ctrl+C to stop. Each capture is a file; name them for what they show.

## What the new kit should look like to the radio

The kit was described as a TP828B with four probes. In `rtl_433`'s source (`thermopro_tp82xb.c`) the TP828B has two probes
and the four-probe unit is the TP829 / TP829B, so it is most likely a TP829B. Read the model off the transmitter or
the box. The capture below says which decoder hears it.

| Model | Probes | `rtl_433` decoder | `model` in the JSON | Per probe |
|---|---|---|---|---|
| TP828B | **2** | `-R 267` | `ThermoPro-TP828b` | `temperature_N_C`, plus the alarm targets `temperature_N_LO_C` and `temperature_N_HI_C` |
| TP829 / TP829B | **4** | `-R 259` | `ThermoPro-TP829b` (name not checked) | `temperature_N_C` only |

Facts from the decoder:

- The transmitter sends an 8-bit id, its display unit (C or F) and a checksum. It is not the same radio format as
  the TP-08S and TP-07S, so it needs its own decoder entry in Roast Command. Nothing in the app reads it yet.
- A jack with no probe in it is left out of the line, not sent as 320 C. The survey lists such a probe as having
  no reading.
- The alarm targets the person sets on the unit (LO and HI) are in the line too. Roast Command ignores them.
- The band is **915 MHz** for the US TP-829B, not 433.92 MHz. Mike's capture in #118 shows `freq1` 914.972 and
  `freq2` 915.028 (an FSK unit). The TP-08S and TP-07S are 433.92 MHz, so one dongle needs a different tuning for each.

**Probe count:** a four-probe kit next to the TP-08S (2) and TP-07S (1) makes seven probes in all. If the box turns out
to say TP828B, it has two probes and the total is five.

A short capture with only the new transmitter on confirms it:

1. Switch on only the new transmitter, with its probes plugged in, at room temperature.
2. Record 5 minutes: `rtl_433 -M level -M time:iso:usec -F json:new-alone.jsonl`.
3. Run `python -m roastcmd.radio_survey new-alone.jsonl`. If it says "No packets found", the unit is not
   decoded, or it is on a band this dongle is not tuned to. The TP-829B is on 915 MHz: record it with
   `rtl_433 -f 915M -s 250k -M level -M time:iso:usec -F json:new-alone.jsonl` (put `-s` after `-f`). Stop there and tell
   us what the label says if that is silent too.

Roast Command needs a decoder entry for the model before it can use these probes in a cook. That is a small
change once we have the capture: add the model to `THERMOPRO_MODELS` with its probe count, and widen the
`-R 84 -R 97` list that Roast Command starts `rtl_433` with.

## The four captures

All with the transmitters where they will be on the day, and the same distance to the dongle.

| Capture | What is on | Minutes | Why |
|---|---|---|---|
| `baseline.jsonl` | the TP-08S and TP-07S only, as in a cook | 20 | what "normal" is today |
| `new-alone.jsonl` | the new transmitter only | 10 | its own signal and timing (the 5-minute check above can be the first part of this) |
| `all.jsonl` | all of them together | 30 | the full set as it will be used |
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

The comparison exits with 1 when something needs checking and 0 otherwise.

## When one dongle hops between bands (#118)

Roast Command can tune the dongle between 915 MHz (the TP-829B) and 433.92 MHz (the TP-08S and TP-07S). While it is on
one band it hears nothing on the other, so each transmitter is heard in bursts: about one packet a minute on a 60 second
cycle for the 433 MHz probes, instead of one every 12 seconds. A survey of a hopping capture therefore shows long gaps and
"lost" packets that are the hop, not the air. Keep the two apart:

1. Survey each band on its own, with no hopping, for signal and overlaps: first 433.92 MHz alone, then 915 MHz alone
   with the `-f 915M -s 250k` command above.
2. Record one capture with hopping on, as the final check that the probes still arrive often enough. Read its gaps
   against the hop cycle, not against the 12 second normal gap. The app's weak limit of 90 seconds (#93) leaves
   only 30 seconds over a 60 second cycle.
3. Two bands cannot collide with each other. The "Overlaps" count only means something between transmitters on the
   same band.

A second dongle, one per band (#119), would avoid the hop and keep both bands listening all the time.

## Things that are not covered

- Whether the transmitters keep working for a six hour cook (battery, heat). Leave one running in the
  closed oven for a long capture before trusting it.
- Neighbours' transmitters. They appear in the report as extra devices. A busy band lowers the
  numbers for everyone.
- The kit's own receiver. It is not needed for Roast Command, which listens through the dongle. If it
  is on, it may transmit nothing, but keep it off for the captures so the baseline is not changed.
- Anything about Roast Command's own handling of the new model: the relinking after a battery change
  (#102) and the probe map need a capture of the new transmitter first.
