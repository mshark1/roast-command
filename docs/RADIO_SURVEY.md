# Trying a new probe set on the radio

Use this before a cook with a new kind of probe, a new place for the receiver, or more probes than
before (for example a four-probe kit next to the TP-08S and TP-07S, seven probes in all). It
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

## Find out what the new kit is first

The kit's model number is on the transmitter or the box. `rtl_433` knows several ThermoPro four-probe
units (for example `-R 259`, "TP829B 4 probes with temp only"), but a name like "TempSync Plus" does
not tell us which. A short capture with only the new transmitter on shows what it is called and
whether `rtl_433` decodes it:

1. Switch on only the new transmitter, with all four probes plugged in, at room temperature.
2. Record 5 minutes: `rtl_433 -M level -M time:iso:usec -F json:new-alone.jsonl`.
3. Run `python -m roastcmd.radio_survey new-alone.jsonl`. If it says "No packets found", the unit is
   not decoded, or it is a 2.4 GHz or Bluetooth unit that this dongle cannot hear at all. Then stop
   here and tell us the model number.

Roast Command also needs a decoder entry for the model (its field names and the number of probes)
before it can use the probes in a cook. That is a small change once we have this capture.

## The four captures

All with the transmitters where they will be on the day, and the same distance to the dongle.

| Capture | What is on | Minutes | Why |
|---|---|---|---|
| `baseline.jsonl` | the TP-08S and TP-07S only, as in a cook | 20 | what "normal" is today |
| `new-alone.jsonl` | the new transmitter only | 10 | its own signal and timing |
| `all.jsonl` | all of them together | 30 | the seven-probe setup |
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
  normal with seven transmitters. A pair that overlaps often and loses packets is the sign to move one.
- **Comparison.** Each transmitter heard in both captures is checked. `CHECK` appears when its packets
  per minute fell by more than 10%, its median snr fell by more than 3 dB, or its lost packets rose a lot.
  These limits are guesses; no one has measured what a real disturbance looks like. If everything
  shows small changes in the same direction, look at the numbers instead of the word.

The comparison exits with 1 when something needs checking and 0 otherwise.

## Things that are not covered

- Whether the transmitters keep working for a six hour cook (battery, heat). Leave one running in the
  closed oven for a long capture before trusting it.
- Neighbours' transmitters. They appear in the report as extra devices. A busy band lowers the
  numbers for everyone.
- The kit's own receiver. It is not needed for Roast Command, which listens through the dongle. If it
  is on, it may transmit nothing, but keep it off for the captures so the baseline is not changed.
- Anything about Roast Command's own handling of the new model: the relinking after a battery change
  (#102) and the probe map need a capture of the new transmitter first.
