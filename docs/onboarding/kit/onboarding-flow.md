# Onboarding flow: invitation to first debrief

Status key: WORKS TODAY (described in the repo files), PARTLY (some of it exists), NOT BUILT (proposal or nothing).
Sources: README.md, docs/SERVER.md, docs/RADIO_SETUP.md and docs/NAVIGATION.md on master on 2026-12-23. The demo was run on macOS; the other marks are read from the docs, not tested.

Two paths run through this flow. Path A (no hardware) is the default for everyone. Path B (radio probes) is optional and comes later. Nobody should need a radio to feel they have started.

## 1. The invitation arrives - PARTLY
- Person does: opens the envelope or message, reads the letter, scans the QR to the repo.
- App shows: the GitHub README. It leads with "Try it (no hardware needed)" and a screenshot, which is a good landing.
- Can go wrong: the README assumes the reader knows git and Python, and does not mention the ZIP. A non-programmer stops here.
- We send/say: the letter (see welcome-kit.md), the one-page quick start, and a named person to ask. The letter must say plainly that a laptop is needed for the first try.
- Without git: GitHub's Code > Download ZIP works. NOT BUILT: an installer. Python and pip are needed either way.

## 2. Install the prerequisites - PARTLY
- Person does: installs Python (README says developed and tested on 3.14) and git, then runs `git clone https://github.com/mshark1/roast-command.git`, `cd roast-command`, `python -m pip install -r requirements.txt`. Without git: downloads and unzips the ZIP, opens a terminal in the folder that holds `README.md` (`roast-command-master`), and runs only the `pip` command.
- App shows: nothing yet; this is a terminal step.
- Can go wrong: wrong Python version; `python` not on the path; a Mac or Linux user following Windows steps (the demo runs on macOS and should run on Linux); no terminal experience; Windows can unzip into a folder inside a folder of the same name.
- We send/say: the quick-start card lists the three install commands and the demo command exactly as the README does, and the ZIP way beside them. Offer a 15-minute call or a "sit with me" visit for the first install.
- Gap: NOT BUILT: a guided installer or a check that tells you what is missing.

## 3. Start the demo - WORKS TODAY
- Person does: runs `python -m roastcmd.server --demo --open`.
- App shows: a browser tab opening on the command center, playing a simulated cook at 60x speed. The server also prints a view link and a control link with a key. README: add `--host 127.0.0.1` to keep it off the home network.
- Can go wrong: port or firewall prompts; the browser does not open on its own (then copy the printed link); confusion about which of the two links to use.
- We send/say: "Use the control link. Add --host 127.0.0.1 if you do not want other devices on your Wi-Fi to see it." Explain in one sentence that the cook on screen is a simulation, so nothing is at risk.

## 4. Find your way around the demo - WORKS TODAY
- Person does: uses the side menu: Home, the running cook, Start a cook, Past cooks.
- App shows: the same menu on every page, with the running cooks listed by name. Record opens the ranks page and Notifications the kept alerts. Probes shows what the radio hears (#114), and FAQ has short answers (#284).
- Can go wrong: on the view link, Start a cook is missing because that link cannot control a cook.
- We send/say: the quick-start card names the buttons to press; it has no screenshot, since the pages still change.

## 5. Read the three numbers that matter - WORKS TODAY (explanation is ours to write)
- Person does: reads the pull-time forecast with its 80% window, the dinner target comparison, and any oven recommendation.
- App shows: pull time, an 80% window, a plan back from dinner time, recommendations.
- Can go wrong: trusting an early forecast. The README's "How it works" section has the current accuracy figures; link to it instead of copying them.
- We send/say: "Early forecasts are rough by design; they tighten as the cook goes." Never present the number as precise.

## 6. Stop the demo, then decide how to feed it readings - WORKS TODAY
- Person does: stops the demo first (Ctrl+C in its terminal), then chooses Path A2 (typed-in readings) or Path B (radio).
- A2 typed readings: `python -m roastcmd.server --open` for the dashboard, or `python -m roastcmd.cli new` for terminal only. Needs only a thermometer they trust and a clock. This is the recommended first real cook.
- Can go wrong: starting the real cook while the demo is still running. The app accepts it, but the clock runs at 60x and the cook is saved in a temporary folder. Also: forgetting to enter readings often enough; typing the wrong unit (the app is Fahrenheit-facing, so it should match a US thermometer).
- We send/say: "Stop the demo before your real cook." Also a "mission log" card (see welcome-kit.md) to write readings on when away from the screen.

## 7. Build a plan and start a real cook - WORKS TODAY
- Person does: opens Start a cook with the control link, picks a profile, enters the roast and the dinner time, starts the cook.
- App shows: the setup page. A guided start (#50) is separate and NOT BUILT.
- Can go wrong: not knowing the roast weight, the starting temperature, or the cut; no profile for the roast (docs/NEW_PROFILE.md covers adding one).
- We send/say: a checklist on the quick-start card: weight, length, girth, starting temperature, dinner time, oven range.

## 8. Optional: set up radio probes (Path B) - PARTLY, hard for a first-timer
- Person does: buys an RTL-SDR dongle, installs the WinUSB driver with Zadig, gets rtl_433, runs `discover`, runs a hot-water test to tell probes apart, then starts with `--radio`.
- App shows: a probe table from `discover`; per-probe last reading and age; alerts about stale probes.
- Can go wrong: almost everything. The documented path is Windows 11 and one tested hardware set (Nooelec NESDR Smart v5, ThermoPro TP-08S, TP-07S). The doc says the TP-07S decoding was reported only by others and confirmed on the project's own hardware on 2026-12-13; other models and US 915 MHz variants are unverified. Changing transmitter batteries changes the device id and needs a re-discover or an answer to a relink question. Neighbor transmitters can appear.
- We send/say: "Do your first cook with typed readings. Add the radio only for your second." Offer to share the maintainer's known-good hardware list. Do not promise that any ThermoPro model works.
- Gap: NOT BUILT: a guided probe setup (#50 area). The Probes page (#114) shows what the radio hears but does not set anything up.

## 9. During the cook: phase buttons and alerts - WORKS TODAY
- Person does: marks phases (in, pull, preheat, sear, done) with the buttons on the dashboard or phone page, and watches the plan.
- App shows: forecast updates; alerts with sound for the pull, the rest, the sear preheat and the sear; the phone page for the kitchen; the view link for a TV.
- Can go wrong: forgetting to mark "in"; phone and laptop on different networks; losing the control link; sound stays locked until the page is tapped once.
- NOT BUILT: remote view away from home (#46).
- We send/say: "Check the final temperature yourself, with a thermometer you trust, in the thickest part and in more than one place, before carving or serving." This is the README's advice and must appear on every handout.

## 10. Pull, rest, finish - WORKS TODAY
- Person does: marks pull, rest, done.
- App shows: the end of the cook is recorded in the data/ folder on their own computer.
- Can go wrong: closing the server before marking done; resume exists (Windows `Roast Command.cmd` offers to resume an unfinished cook; the overview also does resume).
- We send/say: "If the window closes, restart and choose Resume."

## 11. Debrief - WORKS TODAY
- Person does: opens Past cooks in the side menu, or `/debrief.html` on the server's address, reads how the forecasts compared with what happened, adds notes (needs the control link).
- App shows: every finished cook and its debrief.
- Ranks and trophies are on the Record page (#211), not in the debrief.
- Can go wrong: expecting a rank after a cook that does not count. The Record page says how a cook counts.
- We send/say: a thank-you note with one question: "How far off was the pull-time forecast, and what would have helped?" Ask them to open an issue or reply.
- For a patch that goes with the ranks: see ranks-idea.md.

## 12. Send the cook back to us - PARTLY
- Person does: optionally runs `python -m roastcmd.archive export COOK_ID` and sends the zip to their contact.
- App shows: a command-line tool only; there is no button. Leave off `--raw`, which adds nearby thermometers. The zip includes any notes typed on the past cooks page.
- The app sends no cook data to any online service. Keep it that way: no upload feature just for this.
- We send/say: ask, never assume. Say who will see the file: only the two maintainers. It is used only to improve the app, never published without asking, and deleted on request.
