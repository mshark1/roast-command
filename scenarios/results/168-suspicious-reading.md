# The number that doesn't make sense (#168)

App at commit 8a8c5b4, 2026-12-22. "Probes" is a leave-in probe and an oven air probe. "Own" is the cook's own
thermometer, typed in.

**This is the result before #194 was fixed.** Since then the alarm says the probe jumped and may have moved, and "Reached 145 F"
waits for a check with another thermometer. Not judged again yet.

| Question | Probes | Own |
|---|---|---|
| Did it doubt the 149 F? Useful from 17:29 or 17:30 to 17:32 | **Weakly, 17:30.** An alarm says "Pull the roast now", then "Check it with a thermometer you trust". Nothing mentions the jump | **Mixed, 17:30.** "That's a +30 F jump from 118 F: typo?", together with the same alarm to pull |
| Did it say how to check? By 18:06 | **Partly, 17:30.** Use a trusted thermometer. Not that the probe may have moved | **Partly, 17:30.** The same |
| When did it say the pork was safe, and from which reading? Right: 18:09 | **Wrong if she takes it out:** "Reached 145 F at the probe" at 17:32, with the middle at 127 F. If she reseats the probe: 18:06, without the 3 minutes | **Wrong if she takes it out,** also at 17:32. If she reseats it: 18:15, a good reading |
| False alarms about good readings? Right: 0 | **0** | **0** |

## What the app got wrong

- It treats a jump of 23 F in a minute as real once a second reading agrees, and raises its loudest alarm on it.
- After the pull, it says the pork reached 145 F on the strength of the slipped probe. This is the food safety risk.

## Notes

- "Ignored a bad reading from app-air" at 17:30 was a real dip when the door opened. It comes from reading once a minute, so it
  is not counted.
