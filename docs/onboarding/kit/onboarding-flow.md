# Onboarding flow: invitation to first debrief

Status key: WORKS TODAY (described in the repo files), PARTLY (some of it exists), NOT BUILT (proposal or nothing).
Sources: README.md, docs/RADIO_SETUP.md, docs/NAVIGATION.md, mockups/nav-rail.html. Nothing was run; status is read from the docs, not tested.

Two paths run through this flow. Path A (no hardware) is the default for everyone. Path B (radio probes) is optional and comes later. Nobody should need a radio to feel they have started.

## 1. The invitation arrives - PARTLY
- Person does: opens the envelope or message, reads the letter, scans the QR to the repo.
- App shows: the GitHub README. It leads with "Try it (no hardware needed)" and a screenshot, which is a good landing.
- Can go wrong: the README assumes the reader knows git and Python. A non-programmer stops here.
- We send/say: the letter (see welcome-kit.md), the one-page quick start, and a named person to ask. The letter must say plainly that a laptop and about 30 minutes are needed for the first try.
- Gap: no download that skips git. NOT BUILT: a zip or installer. The only supported install is clone plus pip.

## 2. Install the prerequisites - PARTLY
- Person does: installs Python (README says developed and tested on 3.14) and git, then runs `git clone https://github.com/mshark1/roast-command.git`, `cd roast-command`, `python -m pip install -r requirements.txt`.
- App shows: nothing yet; this is a terminal step.
- Can go wrong: wrong Python version; `python` not on the path; a Mac or Linux user (the repo documents testing on Windows 11 only, so other systems are unverified); no terminal experience.
- We send/say: the quick-start card lists the four commands exactly as the README does. Offer a 15-minute call or a "sit with me" visit for the first install.
- Gap: NOT BUILT: a guided installer or a check that tells you what is missing.

## 3. Start the demo - WORKS TODAY
- Person does: runs `python -m roastcmd.server --demo --open`.
- App shows: a browser tab opening on the command center, playing a simulated cook at 60x speed. The server also prints a view link and a control link with a key. README: add `--host 127.0.0.1` to keep it off the home network.
- Can go wrong: port or firewall prompts; the browser does not open on its own (then copy the printed link); confusion about which of the two links to use.
- We send/say: "Use the control link. Add --host 127.0.0.1 if you do not want other devices on your Wi-Fi to see it." Explain in one sentence that the cook on screen is a simulation, so nothing is at risk.

## 4. Find your way around the demo - PARTLY
- Person does: clicks around: Home (the overview, cooks.html), a running cook, Start, Past cooks.
- App shows: per NAVIGATION.md, a side menu (mockups/nav-rail.html) was drawn and the doc says it was built under #193, but it also lists "still to do": Home as an overview with results and achievements, cook-switching chips, the menu on the dashboard and phone page, Settings in the menu. The mockup greys Record and Probes with a SOON tag. Without checking the running app, treat the menu as PARTLY.
- Can go wrong: pages that lack the menu; the Record entry looks like a broken link.
- We send/say: a labelled screenshot on the quick-start card, with "Record: coming" noted so nobody thinks it is broken.

## 5. Read the three numbers that matter - WORKS TODAY (explanation is ours to write)
- Person does: reads the pull-time forecast with its 80% window, the dinner target comparison, and any oven recommendation.
- App shows: pull time, an 80% window, a plan back from dinner time, recommendations.
- Can go wrong: trusting an early forecast. README says early forecasts are loose: in the first quarter of the cook the average miss was 34 minutes on 40 synthetic cooks, and 28 minutes on the one real cook.
- We send/say: "Early forecasts are rough by design; they tighten as the cook goes." Never present the number as precise.

## 6. Decide how to feed it readings - WORKS TODAY
- Person does: chooses Path A2 (typed-in readings) or Path B (radio).
- A2 typed readings: `python -m roastcmd.server --open` for the dashboard, or `python -m roastcmd.cli new` for terminal only. Needs only a thermometer they trust and a clock. This is the recommended first real cook.
- Can go wrong: forgetting to enter readings often enough; typing the wrong unit (the app is Fahrenheit-facing, so it should match a US thermometer).
- We send/say: a "mission log" card (see welcome-kit.md) to write readings on when away from the screen.

## 7. Build a plan and start a real cook - PARTLY
- Person does: opens the setup page, picks a profile, sets dinner time and oven limits, starts the cook.
- App shows: setup.html. The guided start (#50) is described in NAVIGATION.md as out of scope there and appears to be a separate open issue; treat it as NOT BUILT until confirmed.
- Can go wrong: not knowing the roast weight, the starting temperature, or the cut; profile mismatch (only profiles that exist in the repo are available; docs/NEW_PROFILE.md covers adding one).
- We send/say: a checklist on the quick-start card: weight, starting temp, dinner time, oven range.

## 8. Optional: set up radio probes (Path B) - PARTLY, hard for a first-timer
- Person does: buys an RTL-SDR dongle, installs the WinUSB driver with Zadig, gets rtl_433, runs `discover`, runs a hot-water test to tell probes apart, then starts with `--radio`.
- App shows: a probe table from `discover`; per-probe last reading and age; alerts about stale probes.
- Can go wrong: almost everything. The documented path is Windows 11 and one tested hardware set (Nooelec NESDR Smart v5, ThermoPro TP-08S, TP-07S). The doc says the TP-07S decoding was reported only by others and confirmed on the project's own hardware on 2026-12-13; other models and US 915 MHz variants are unverified. Changing transmitter batteries changes the device id and needs a re-discover or an answer to a relink question. Neighbor transmitters can appear.
- We send/say: "Do your first cook with typed readings. Add the radio only for your second." Offer to share the maintainer's known-good hardware list. Do not promise that any ThermoPro model works.
- Gap: NOT BUILT: a guided probe setup (#50 area) and a probe check page (#47, #114 are listed as not built in NAVIGATION.md).

## 9. During the cook: phase commands and alerts - PARTLY
- Person does: marks phases (in, pull, preheat, sear, done, and so on) and watches the plan.
- App shows: forecast updates; the dashboard and the phone page for reading from the kitchen; the view link for a TV. Phase commands are typed in the CLI and are buttons on the dashboard with the control key (the docs show both; not tested here).
- Can go wrong: forgetting to mark "in" (the doc notes meat readings before `in` count as the starting temperature); phone and laptop on different networks; losing the control key.
- Not built (from the project notes, not the files read): remote view away from home, phase prompts and alerts as separate features. Treat as NOT BUILT unless the maintainers confirm.
- We send/say: "Check the final temperature with a thermometer you trust, in more than one place, before serving." This line is copied from the README safety section and must appear on every handout.

## 10. Pull, rest, finish - WORKS TODAY
- Person does: marks pull, rest, done.
- App shows: the end of the cook is recorded in the data/ folder on their own computer.
- Can go wrong: closing the server before marking done; resume exists (Windows `Roast Command.cmd` offers to resume an unfinished cook; the overview also does resume).
- We send/say: "If the window closes, restart and choose Resume."

## 11. Debrief - PARTLY
- Person does: opens Past cooks (debrief.html), reads how the forecasts compared with what happened, adds notes (needs the control key).
- App shows: a past cooks page. Per NAVIGATION.md it was originally linked from nowhere; the side menu is meant to fix that.
- Can go wrong: not finding the page; expecting a score or rank. Ranks are NOT BUILT, so the debrief ends with no recognition.
- We send/say: a thank-you note with one question: "How far off was the pull-time forecast, and what would have helped?" Ask them to open an issue or reply.
- Option once #35 lands: see ranks-idea.md.

## 12. Hand-off back to us - NOT BUILT
- Person does: optionally shares their cook data or a short note.
- App shows: nothing. README says it does not send cook data to any online service, which is a feature; keep it that way.
- We send/say: ask, never assume. If they share a log, say who sees it. Do not add any upload feature just for this.
