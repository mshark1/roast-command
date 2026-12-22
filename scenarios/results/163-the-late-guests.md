# The late guests (#163)

App at commit 656fd42, 2026-12-22. "Probes" is a leave-in probe and an oven air probe. "Own" is the cook's own
thermometer, typed in.

| Question | Probes | Own |
|---|---|---|
| When did it say to be home, or to put the roast in? Right: in at 14:00 for a 250 F oven, said before 13:30 | **Yes, 07:00.** "Put the roast in at 13:20 at 250 F (preheated)", planned "to pull by 17:10". Names the oven setting and leaves time to rest. 40 minutes earlier than needed, on purpose | **Yes, 07:00.** The same |
| After the texts, what did it say to change? By 16:25 | **Right at first, 16:00.** "Lower oven to 200 F now (... Still early at the minimum: plan a longer rest.)" If she had not done it, the advice faded: 210 F at 16:05, 240 F at 16:16, and "Keep oven at 250 F" at 16:19. No new time to take the roast out | **No.** It gave no advice, and did not ask for another reading |
| When did it say to take the roast out? Right: 125 to 128 F, near 18:00 | **Too early.** "Pull the roast now. The coolest meat probe reads 118 F" at 17:20 (`responds_well`) | **Too early.** The same alarm at 17:30, when she typed 120 F. Warned at 16:56 that it was "About 14 min" away |
| False warnings from 14:00 to 16:00? Right: 0 | **0 about the roast.** "Keep oven at 250 F (Projected 1 min ahead of the dinner target.)" at 15:20. Two brief notes said the oven "runs 35 F hot vs the dial" (14:00) and "15 F hot" (14:07). It was not | **0** |

## What the app got wrong

No food safety mistake in this story. The beef ends below the 145 F advised for whole beef, but that is Jane's choice, and the
app treats it as one. The rest are about the quality of dinner, the most important first.

- **After the delay it still says to take the roast out at 118 F.** That number suits a 250 F oven. At 200 F the meat rises
  less while it rests. Simulated again with the roast out at 17:20, the middle peaks at 128 F, under the 130 F she wants, and
  the coldest edge is at 93 F by 18:45. The alarm looks only at the reading, not at the oven or the new dinner time
  (`engine.py:338`).
- **The right advice disappears.** It picks an oven setting only by when the roast will be ready, and a cooler oven moves that by about
  2 minutes. So as time passes, a small penalty for bigger changes wins (`planner.py:149`). The real gain is a gentler rise, which
  the app knew: with the oven at 200 F, its own expected peak fell from 146 F to 139 F.
- **It has no plan for keeping the roast warm.** After the pull it says "Resting: 30 min left ... Then carve and serve"
  (`engine.py:628`), and the phone page says to rest until then and carve. In `does_nothing` that is 17:40, over an hour
  before dinner, with the middle at 126 F and still rising. Before the pull it says to rest only "a little longer (up to
  ~30 min)", when it is about 50 minutes early (`planner.py:128`).
- **"Running late" when she was not.** From 13:21 to 13:59 it says "Running late: put it in NOW", first at 240 F, cooler than the
  250 F plan, then hotter in steps to 300 F. The oven was still off at 13:21. The 240 F comes from two estimates that use a different number of
  random samples (`planner.py:234` uses 24, `planner.py:184` uses 60). The 300 F comes from planning for a slow roast: by its own middle
  estimate, going in at 14:00 at 250 F was on time, and it was. At 300 F the middle would reach 118 F at 16:47, not 17:17.
- **Before the roast is in, the forecast assumes it goes in this minute** (`engine.py:179`). At 07:00 that is "take out at 10:11, dinner
  ready 10:41", and it slides all morning. The phone page shows "Pull at 10:11 AM" and the list of cooks shows both times,
  with no explanation. The dashboard adds "if in now". The advice to put it in at 13:20 is on the phone page and dashboard too.
- **With one typed reading it gives no oven advice, and does not say why.** It needs two (`engine.py:354`). One more check after
  the texts might have been enough; that was not tried.
- Small: from 18:36 the status is "Behind", although the roast has finished its rest and dinner is at 18:45. It counts a rested roast
  as ready "now", then takes off a 20 minute margin (`engine.py:531` and `engine.py:651`).

## What it did well

- The morning estimate of 3h12m to 118 F was very close: it took 3h17m.
- With one typed reading, 77 F at 15:58, it forecast 17:08 for the pull. The middle reached 118 F at 17:17.
- During the rest with probes, it expected a peak of 132 to 135 F. The middle peaked at 133 F in both versions.

## What depends on our choices

- Jane enters the new dinner time at 16:00 in both versions. In `does_nothing` she might not have, and then the app would have
  said nothing new.
- She follows her own plan, in at 14:00, not the app's 13:20. That is why "Running late" appears.
- She picks 118 F, the app's "Medium-rare after carryover". At 200 F, 125 F is reached at about 17:50, close to the right
  time.
- The app has no place to enter the potatoes, so it could not plan for them. A 17:20 pull would have left the oven free.
- The oven notes at 14:00 and 14:07 partly come from reading the air once a minute, and from starting the air probe only when the
  roast goes in. The 14:00 reading is from just before the door opened.
- The page texts were read from the code in `web/js/`, not seen in a browser.
