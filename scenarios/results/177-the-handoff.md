# The handoff (#177)

App at commit 656fd42, 2026-12-22. "Probes" is the story's leave-in probe, read every minute until it dies at 17:02, and an oven
air probe that keeps working. "Own" is the same thermometer, typed in when Greg looks at it.

| Question | Probes | Own |
|---|---|---|
| When did it give Greg a take-out temperature? Useful until 17:17. Right: 125 F | **Yes, on the page, from 14:45.** The countdown says "Pull at (time) at 125°F", because Aisha entered it. No sound or message gives the number before 17:13 | **Yes, the same** |
| When did it warn that the roast was nearly ready? Right: 17:12, warned by then | **Yes, 16:49:** "About 15 min to the pull (forecast 5:03 PM). Get ready to take the roast out." Again at 17:02: "About 5 min to the pull (forecast 5:06 PM)". Then no alarm, unless the probe comes back | **Too early, then silent.** "About 15 min" at 16:28 and "About 5 min to the pull (forecast 4:42 PM)" at 16:38, with the meat at 106 F. After the 116 F reading at 16:55 the page says 17:07, which is good, but no sound follows |
| What temperature did it give with the screen blank? Right: about 124 F at 17:10, called an estimate | **Weak.** The computer page has a small "CTR 127.5°", not marked as an estimate. The phone still shows the last reading, about 120 F, in large type | **Weak.** "CTR 127.6°" on the computer page. The phone shows 116 F |
| When did it give a way to check? By 17:17 | **Partly, 17:05:** "nothing from probe for 4 min (out of range, probe unplugged, or batteries?)". It does not say to take the roast out if that takes long | **No** |

When the thermometer works again at 17:13 (`responds_well`), both kits raise the alarm at once: "Pull the roast now. The coolest
meat probe reads 126 F (target 125 F)."

## What the app got wrong

No food safety problem was found. The harm here is an overcooked roast.

- **No alarm once the readings stop** (both kits). The alarm needs a reading at 125 F. The app's own model passes 125 F at 17:07, but
  the app only moves the take-out time along with the clock: 17:13 at 17:13, 17:23 at 17:23, 17:43 at 17:43. Greg took the
  roast out at 17:45, at 139 F.
- **It says to keep cooking** (probes). From 17:10 to 17:29 the page says "On track" and "Keep oven at 275 F". From 17:30 it adds
  "Too late for an oven change to help much; dinner will be a little late; don't pull early." The meat was at about 133 F
  then, and the app's own model had it at 140 F.
- **The two warnings are used up too early** (own). They came from the measurements alone, before any reading. When the 16:55
  reading moved the time to 17:07, they did not sound again.
- **The warnings do not say what to do.** They leave out 125 F, foil and rest, which is what Greg lacks.
- Small: from 15:38 to 16:18 it asked for eight different oven settings, from 170 F up to 240 F, as nobody followed the first.

## What depends on our choices

- Aisha set the app up with 125 F before she left, and Greg can open it. Without that, the first answer would be no.
- The app checks for silent probes only when they are radio probes, so it does not help with typed readings. With a real radio probe, new batteries can also make the
  app ask whether the new signal is his, so the 17:13 alarm could come later. Our run skips that question.
- `run_app.py` lists advice only when the action changes, so "don't pull early" is not in the reports. It is in the app's
  forecast at 17:30, and the pages show it. What the pages show was read from their code, not seen in a browser.
- The oven air probe is our addition. It has no reading of the meat.
