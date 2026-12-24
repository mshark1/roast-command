# Patch and ranks idea

Ranks and trophies (#35) are on the Record page, built in #211. The app decides the rules (`docs/VIEW_STATE.md`, "Awards") and the rank names: Cadet, Cook, Senior Cook, Roast Officer, Lieutenant, Commander, Fleet Commander. This file is only about how a patch could go with them. The rules can still change, so do not print a rank name or promise a rank on anything we hand out yet.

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

B. A sew-on rank bar sold or sent separately, from Cadet upward, as small rectangles about 1.5 in by 0.5 in. Tier is shown as in #211 (one to four bars, then one to three diamonds) and by the printed rank name on the backing card, never color alone. Bars are earned by what the app records, and mailed on request. The bars are plain geometric stripes, not chevrons, to avoid looking like any real service insignia.

C. A pin or enamel bar. Same logic as B but more durable; more expensive; not worth it until the app has real users.

D. A "commendation" tab: a tiny tab sewn under the main patch for a named accuracy commendation, with the commendation printed in text on the tab. Only offered for something already in the app, such as "Forecast Accuracy".

## Physical mailing

Do not mail bars automatically. The app stores data locally and does not send cook data anywhere (README). Recipients would have to claim a bar by their own choice, for example by opening an issue or emailing a screenshot, which is a new process we would have to design.

## For now

- Print nothing with rank names on it.
- If a patch is ordered, order one base patch with no tier marks.
- Ranks are worked out from the saved cooks each time, so cooks finished before #211 can count.
