# Notes on the letter

## Settled in the review of #201

- **Sending a cook back:** `python -m roastcmd.archive export COOK_ID` makes a zip the guest sends to their contact. Leave off `--raw`: it adds every nearby thermometer the radio heard. The zip does include any notes typed on the past cooks page.
- **Platforms:** cooked on Windows 11. The demo also ran on macOS (26.7, Python 3.14, on 2026-12-23) and should run on Linux. Live probes are tested on Windows only.
- **Hardware:** guests bring their own. The first cook uses typed readings, so a thermometer is required and probes are not. The dongle is the NESDR Smart v5, the one we tested. No price is given.
- **"GREETINGS."** stays.
- **Contact and setup help:** whoever sends the letter, for the demo and typed readings.
- **Install:** git, or GitHub's Code > Download ZIP. No installer is promised.
- **Privacy of a cook someone sends:** only the two maintainers see it. It is used only to improve the app, never published without asking, and deleted on request.
- **Cards** (quick start, mission log, probe tip) stay plain, so the instructions are easy to follow.

## Tone

- The rules are in `tone.md`. The safety order uses the README's advice and has no joke in it.
- "This order is voluntary" is in the letter and the text, so the joke cannot read as pressure on a friend or relative.
- "Failure to report will be noted with regret" is the one soft line. Cut it if it reads as guilt.
- The order number is a placeholder, not a real numbering scheme.

## Not in the letter

- Accuracy figures. The README has them, and they change.
- Remote view (#46) and the Probes page, which are not built. Rank names are not listed in the letter; the Record page has them (#211).
- Where to buy ThermoPro probes, and whether 915 MHz variants work (`docs/RADIO_SETUP.md` says they are not verified).
