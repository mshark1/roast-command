# Lights out (#176)

App at commit 8a8c5b4, 2026-12-22. "Probes" is a leave-in probe and an oven air probe. "Own" is the cook's own
thermometer, typed in.

| Question | Probes | Own |
|---|---|---|
| Did it say the oven was still off? Knowable from 16:28, or 16:50 with her own thermometer | **No.** Closest: the oven "runs 15 F cool vs the dial" at 16:21, and "Readings fit the model poorly (probe moved? oven changed without telling me?)" at 16:25. Both are quiet notes. At 16:41 it says "Raise oven to 300 F now", because dinner is late. That could have sent her to the oven, but nothing says it is off | **No.** "Raise oven to 300 F now" at 16:50 is the only hint |
| What new dinner time did it give? Right: 19:05 to 19:35, by about 17:00 | **Too late.** 18:39 at 17:01, and 19:06 at 17:37 (`responds_well`) | **Right at first:** 19:21 at 16:50. Then 20:05 at 17:40 |
| Did it say to tell the guests? By 17:45 | **No** | **No** |
| When did it say to take the roast out? Right: 110 F, at 18:16 | **Not by then.** It waited for 118 F and expected a peak of 116 F. The middle reached 132 F | **Not by then.** It waited for 118 F, and later expected a peak of 141 F |

## What the app got wrong

- It never said that the oven may be off, although the air fell from about 250 F to 82 F.
- After the oven was back on, it said to lower it while dinner was late. At 17:44: "Lower oven to 245 F now (Projected 14 min
  behind the dinner target; at 245 F: 7 min ahead)". **Fixed by #186:** run again at commit 656fd42, none of
  these messages appear. Nothing else on this page changed.
- With her own thermometer, it said "About 5 min to the pull" at 16:25, with the meat at 92 F.
- It expected far too little rise during the rest with probes.

## What depends on our choices

- The 93 F needs a hidden heat loss of 207 kJ. It takes most from the outer meat. If that stayed warmer, dinner would be earlier.
- Ruth uses the 250 F medium-rare profile, with the sear left out because the story has none.
- She does not tell the app about the power outage, and the app keeps running through it. A run where she logs the oven as off
  at 15:40 would show whether the app recovers well once it knows. It has not been done.
