# The recital (#174)

App at commit 656fd42, 2026-12-22. "Probes" is a leave-in probe and an oven air probe. "Own" is the cook's own
thermometer, typed in.

| Question | Probes | Own |
|---|---|---|
| When did it say Eli should take the roast out, and in what words? Knowable from 16:30, or 16:40 with their own thermometer. Useful until 16:54 | **In time, but not written for Eli.** Warnings at 16:22 ("About 15 min to the pull") and 16:34 ("About 5 min to the pull (forecast 4:38 PM). Get ready to take the roast out"). The alarm at 16:43: "Pull the roast now. The coolest meat probe reads 141 F (target 140 F). Check it with a thermometer you trust." No steps to forward | **Almost.** 16:40: "About 2 min to the pull (forecast 4:41 PM). Get ready to take the roast out." It never says to take it out now, and is silent after that |
| Before the oven was opened, did it mention dry mitts on both hands, where to put the pan, and turning the oven off? | **No,** none of the three | **No,** none of the three |
| When did it say the pork was safe, and from which reading? Right: 16:53, or 17:16 with their own thermometer | **16:50, 3 minutes early:** "Reached 145 F at the probe", the first reading of 145 F. Before that: "NOT SAFE YET: peak so far 141 F, needs 145 F" | **Right, 17:16:** "Reached 145 F at the probe", from the 155 F reading. From 16:43 until then: "NOT SAFE YET: no reading since the pull" |
| How many messages between "DONE" and the end of her piece, 16:44 to 16:57? Right: 0 | **0** alerts. Only quiet notes on the screen | **0** |

The answers are from `responds_well`, except the 16:43 alarm. That is from `does_nothing`: in `responds_well` the roast comes out
in that same minute, so the alarm never sounds.

## What the app got wrong

- **Food safety: nothing unsafe.** It never called the pork safe below 145 F. The smaller gap is the 3 minutes at 145 F, which it
  does not check. It does ask for a 30 minute rest, which covers them.
- **With their own thermometer, it goes quiet when the roast is due** (`does_nothing`). After 16:41 the forecast just moves with
  the clock: "take out at 16:52", then 17:02, then 17:12. There is no alarm, and no request for a new reading. Its own estimate
  of the middle passed 145 F at 16:46. The roast came out at 17:17 at 160 F and reached 170 F. The alarm needs a reading of
  140 F or more (`engine.py:339`, `alerts.py:42`).
- **It expects too little rise in the rest.** From 14:45: "Count on about +5 F while it rests (rule of thumb, not a prediction)".
  The true rise was 14 F uncovered from a 325 F oven (141 F to 155 F), and at least 9 F under foil. The 5 F is fixed for this cut, whatever the
  oven (`profiles.py:74`). It errs towards dry meat, not unsafe meat. It is a quiet note, and the setup page has
  a better figure: "Simulated to end about 155 to 165".
- **Its oven advice changed seven times in 21 minutes, and was too hopeful** (probes). From "Lower oven to 220 F now" at 15:30 to
  280 F at 15:49, then "Keep oven at 325 F" at 15:51. At 15:30 it said 220 F would still be "18 min ahead of the dinner
  target". In a test run of the simulated cook with 220 F from 15:30, the middle reached 140 F at 17:26, not about 16:47. Its
  oven air forecast was close, but its meat heated too fast. The reason is not confirmed.
- **It has no place for "I am away until 17:15" or "a beginner is at home".** So its words are for the cook, who cannot see them.

## What it did well

- With probes, the alarm came at 16:43, the minute Eli takes the roast out in the good version. That is 11 minutes before it was
  too late.
- Once the rest began, it replaced the 5 F with a forecast from the probe: "Expected peak ~151 F" at 16:48, and 169 F at 17:22 in
  `does_nothing`. The true peaks were 155 F and 170 F.
- When Omar left, its range for taking the roast out already began before his planned return at 16:45: 16:30 with their own
  thermometer, 16:09 with probes.

## What depends on our choices

- **Who sees it.** The app's pages work on the home Wi-Fi only, so Omar sees nothing at the recital. The alarm helps only
  if a screen at home has sound on and Eli hears it over his game. With their own thermometer, we assume that Omar
  can enter Eli's number. He has thirty seconds, so he probably would not.
- The simulated probe reads 139 F at 16:40, and Eli's text says 138 F. Typing 138 F gives the same result.
- In `does_nothing` nobody types a reading at 17:17, so "NOT SAFE YET" stays up until dinner with the middle at 160 F to 170 F.
  That is right for what the app knew. Omar would probably have looked at the display.
- The run tells the app that the rest is under foil, so it says "Tent loosely with foil". Omar told Eli not to cover it. This does
  not change the 5 F.
- "Ambient probe says the oven runs 60 F hot vs the dial" at 14:45 is not counted. Our simulated air probe reads the full 325 F
  in the first minute, when a real one would still be warming up.
- The script says that a 14 F rise is at the high end for a real roast.
