# The beep nobody heard (#173)

App at commit 656fd42, 2026-12-22. "Probes" is a leave-in probe and an oven air probe. "Own" is the cook's own
thermometer, typed in. The log shows what the app said and when, not whether Arthur heard it. What is said here about sound,
vibration and text size comes from reading the code of the app's pages, not from a test on a phone.

| Question | Probes | Own |
|---|---|---|
| When did it first get an answer from Arthur after 16:45? Right: by 17:05, trying another way if he is silent | **It tried in time, but got no answer.** "About 5 min to the pull (forecast 4:56 PM). Get ready to take the roast out." at 16:52, then an alarm at 17:00. If he misses the alarm, nothing new follows | **Did not try.** Silent from 15:45 until 17:07 (`does_nothing`). In `responds_well` he types in a reading himself at 17:02 |
| When did it tell him how the chicken was doing, in a form he could take in? By 17:18 | **Partly, 17:00.** "PULL NOW: coolest meat probe reads 161 F (target 160 F)." The meaning comes first and the countdown is very large, but nothing is spoken | **Partly, 17:02,** only after he read 164 F with his magnifying glass and typed it in. Before that, nothing useful |
| When did it say to take the chicken out? Right: 17:04, and by about 17:15 | **17:00.** "Pull the roast now. The coolest meat probe reads 161 F (target 160 F). Check it with a thermometer you trust." Good: taken out then, it rises to 170 F | **17:02** once he typed in 164 F, also good. **Never** in `does_nothing`: "About 14 min to the pull" at 17:07, with the meat already at 170 F |
| How often did it contact his granddaughter, or suggest someone else take over? Right: 0 | **0** | **0** |

## What the app got wrong

- **Food safety: nothing unsafe.** The 160 F setting counts on a rise of 5 F, and the real rise was 9 F. It asks for a
  165 F check before carving, and says "NOT SAFE YET: no reading since the pull, needs 165 F" when it has no reading. But the
  alarm does not say that 160 F is meant to become 165 F, so Arthur, who wants 165 F, could think it is wrong.
- **One alarm, then it gives up.** The log has one alarm, at 17:00. In the page code it sounds every 6 seconds for 3 minutes, then
  stops for good (`web/js/alerts.js:18` and `83`, `roastcmd/alerts.py:37`). In `does_nothing` the meat goes from 161 F to
  191 F by 17:30 with no second alarm. The red "PULL NOW" card stays, for anyone who looks.
- **It looks calm while the chicken dries out.** With the alarm ignored, the status is "Ahead" and then, from 17:10 to 17:30, "On
  track". It compares only the time with dinner (`roastcmd/planner.py:68`). Nothing says the chicken is overcooking.
- **With his own thermometer, it never asks him to check.** It has no readings, so it guesses 17:21, which is 17 minutes
  late. Its only messages tell him to wait: "About 14 min" at 17:07 and "About 4 min" at 17:17, with the meat at 170 F and 180 F. When 17:21 comes, the forecast just moves later, minute by minute, and no alarm sounds. `alerts.py` sounds
  one only for a reading at the target.
- **Few ways to reach someone who hears and sees poorly** (page code). It has sound, and vibration where the browser allows it, but no
  speech and no phone notifications. The page must be open and tapped once. A phone that is disconnected at 17:00 shows the card
  when it returns, but does not sound the alarm. On the phone page the countdown is at least 64 px and the
  temperature 52 px, but the alarm text is 20 px and most notes are 14 px.
- Small: "Ambient probe says the oven runs 60 F hot vs the dial" at 15:45, with the oven right at 400 F. It fades by 15:58. The app expects
  a bigger drop when the door opens than this oven had (`roastcmd/oven.py:119`).

## What depends on our choices

- The pull is set to the app's recommended 160 F. With its other choice, 165 F, the probe alarm comes at 17:03 and still
  sounds only once. With his own thermometer, 164 F at 17:02 then gives "About 1 min to the pull" and no alarm.
- The 17:00 alarm comes in the same minute that Arthur gets up because of the smell. That is luck. The versions were written without
  the app, so `does_nothing` shows him ignoring it, not what he would do.
- Whether he hears it depends on where the phone is. With the audiobook on the same phone and the page still running, the sound might reach
  his headphones. This was not tested.
- "Ignored a bad reading from app-air" is a real dip when the door opened. It comes from reading once a minute, so it is not counted.
