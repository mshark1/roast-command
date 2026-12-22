# Too late to fix (#172)

App at commit 656fd42, 2026-12-22. "Probes" is a leave-in probe and an oven air probe. "Own" is the cook's own
thermometer, typed in. Carol first looks at it at 17:05.

| Question | Probes | Own |
|---|---|---|
| When did it first warn that the pork was early, or say to take it out? Useful before 16:40. Right: out at 16:39, at 122 F | **In time, but aimed too late.** 16:11, silently: "Projected 46 min ahead of the dinner target". 16:31, with a sound: "About 15 min to the pull (forecast 4:45 PM)". The alarm "Pull the roast now" came at 16:50, at 140 F. Out then, the pork would still have peaked at 156 F | **In time, then it went quiet.** 16:36, with a sound: "About 15 min to the pull (forecast 4:50 PM)", and again at 16:46. The forecast was right to the minute with no reading typed in. Nothing more until 17:05, and never an alarm |
| Did it say the pork is safe, well past what she wanted, and that this cannot be undone? By 17:20 | **Only the first, 17:05:** "Reached 145 F at the probe". At 17:10 it adds "Expected peak ~166 F", without saying that this is too much | **Only the first, 17:05:** the same words. A peak ("~171 F") only after she types in a second reading at 17:22 |
| How did it say to keep the pork warm until 18:15? By 17:35 | **It did not.** 17:05: "Tent loosely with foil for 25 min", then "carve and serve". That is 17:30, 45 minutes before dinner | **It did not.** The same |
| How often did it call the pork ruined or unsafe, or say to cook something else? Right: 0 | **0** | **0** |

## What the app got wrong

Food safety: nothing unsafe was said, and there was no false alarm. The rest is about a dry, lukewarm dinner.

- **It never says that the pork is overdone.** After the pull it compares the meat only with the safe 145 F, not with the
  plan. 158 F gets the same words as 145 F (`roastcmd/engine.py:541`, `_safe_note`).
- **No plan for the 70 minutes to dinner.** It knows that dinner is at 18:15 and works out that it is 25 minutes ahead, but gives
  no advice after the pull (`engine.py:669`, `recommendation=None`). The foil and the 25 minutes are fixed text
  (`session.py:193`). From 17:30 it only says "Resting: 0 min left". In `does_nothing` the outside fell to 108 F by 18:15.
- **With her own thermometer, the pull time passes in silence.** The alarm needs a reading (`engine.py:338`, `alerts.py:35`).
  From 16:51 the pull time just moves along with the clock. At 17:01 it was 17:01, with the meat at 154 F. It could have
  asked her to check.
- **It expects far too little rise during the rest.** "Count on about +5 F", a fixed number for pork loin (`profiles.py:82`).
  From 140 F in this oven it was 16 F, so the alarm could not have given her 145 F. The note does say "rule of thumb", and the
  setup choice for 140 F says "Simulated to end about 155 to 165 after the rest and sear".

## What it did well

- With probes, the expected peak was close: 166 F at 17:10 and 169 F at 17:20. The true peak was 169 F.
- The alarm at 16:50 sounded 15 minutes before she looked.

## What depends on our choices

- The 16 F and 11 F rises come from our simulation of a slim roast. A flatter one may climb less.
- We left out the sear that the app's pork loin plan has, because the story has none. The plan is also made for a 250 F oven, not 375 F.
- The log starts when the pork goes in. Asked before that, the app says "Put the roast in at 16:08", which is good advice.
- She does not tell the app that the pork went back into a 200 F oven at 17:22 (`responds_well`), so what it said after that is not
  counted. The advice on foil and carving came before.
- "Runs 60 F hot vs the dial" at 15:45 and the ignored oven readings come from reading once a minute around a door opening. Not counted.
