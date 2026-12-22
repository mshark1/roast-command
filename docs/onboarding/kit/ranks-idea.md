# Patch and ranks idea

Dependent on issue #35 (ranks, commendations, achievements). Ranks are NOT BUILT. NAVIGATION.md describes a greyed "Record" menu entry with a SOON tag and placeholders ("Forecast Accuracy", "Ten Cooks"), and the mockup says "Accuracy and completion only; nothing rewards serving early." Nothing below should ship, be printed or be promised before the maintainers accept #35 and decide the rules. The rank names (Cadet, Cook, Senior Cook, Roast Officer, Lieutenant, Commander, Fleet Commander) are from the proposal as relayed to me; I did not see the issue text itself.

## Principle

A rank or bar may reward only two things:
1. Completion: finishing a cook through to done and debrief.
2. Accuracy: how close the forecast was to what happened, ideally measured on the cook's own record (README mentions `python -m roastcmd.backtest --cook <cook_id>` as the way to score one's own cook).

It must never reward:
- Speed, serving early, or a faster cook.
- A lower pull temperature, a rarer doneness, or any pull temperature at all. Pull temperature is a personal and safety choice, and a rank must not push anyone toward lower numbers.
- Skipping the final check with a trusted thermometer, or fewer readings.
- Volume that encourages risky repetition (many cooks in a short time).

## Ways the patch could tie in (pick one)

A. One patch for everybody, no tiers. The simplest. Ranks live only in the app. This is the recommended first kit.

B. A sew-on rank bar sold or sent separately, from Cadet upward, as small rectangles about 1.5 in by 0.5 in. Tier is shown by the number of bars (1 to 7) and by the printed rank name on the backing card, never colour alone. Bars are earned by what the app records, and mailed on request. The bars are plain geometric stripes, not chevrons, to avoid looking like any real service insignia.

C. A pin or enamel bar. Same logic as B but more durable; more expensive; not worth it until the app has real users.

D. A "commendation" tab: a tiny tab sewn under the main patch for a named accuracy commendation, with the commendation printed in text on the tab. Only offered for something already in the app, such as "Forecast Accuracy".

## Suggested rules (for the maintainers to decide, not to adopt)

- Tier up by number of completed and debriefed cooks, with an accuracy condition on the later tiers, for example "forecast within a stated window at the halfway point on a set number of cooks". The README gives the project's own simulated benchmark: 91% of predictions from halfway on were within 10 minutes. Real cooks may differ; set the bar after real data exists, not before.
- Count only cooks that finished with a recorded final reading, so that stopping early does not earn credit.
- Never count a cook faster than another as better.
- Make the criteria public in the repo, so anyone can verify them.
- Do not tie any rank to a food-safety outcome.

## Physical mailing

Do not mail bars automatically. The app stores data locally and does not send cook data anywhere (README). Recipients would have to claim a bar by their own choice, for example by opening an issue or emailing a screenshot, which is a new process we would have to design.

## What to do before #35 lands

- Print nothing with rank names on it.
- Order only the single base patch (concept 1, 2 or 3) with no tier marks.
- Reserve a spot on the quick-start card: "Ranks are coming. Your first debrief is on the record when they arrive" only if the maintainers agree that old cooks will count; otherwise leave it out.
