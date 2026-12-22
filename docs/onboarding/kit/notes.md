# Notes

## Assumptions
- Everything about app behaviour comes from reading README.md, docs/RADIO_SETUP.md, docs/NAVIGATION.md and mockups/nav-rail.html in /tmp/wt-nav. I did not run the app, so the status marks (WORKS TODAY, PARTLY, NOT BUILT) show what the documents say, not what I saw working.
- The tone of the command language was taken from the brief and the README ("mission control"); the README itself is plain.
- Rank names and the "issue #35" content come from the brief and from the mockup's placeholders, not from the issue itself.
- The recipient is a US home cook with a laptop, not a developer. Imperial units throughout.
- The kit goes out in small numbers (a dozen or two), hand-delivered or mailed in the US.

## Could not verify
- Whether the side menu from #193 is built and merged, and which pages have it. NAVIGATION.md says "Changed after trying it (#193)" and also lists work still to do.
- Whether guided setup (#50), remote view (#46), phase prompts, alerts, debrief changes and probe check (#47, #114) exist. NAVIGATION.md lists Probes and Record as not built.
- Whether the app works on macOS or Linux. Documented testing is Windows 11 and Python 3.14 only. RADIO_SETUP.md is Windows-only (Zadig, WinUSB).
- Any price, minimum order quantity, lead time or production limit in the kit and patch files. They are my estimates, marked as unchecked, with no supplier or price lookup.
- Embroidery line thickness and text height figures. These are rules of thumb; a maker may differ.
- Whether the QR and printed material may name the third-party tools (rtl_433, ThermoPro) as plain text. The README does, and says the project is not affiliated with ThermoPro. The safe approach is plain text, no logos.
- Whether any of my three patch shapes resembles an existing patch or logo. I did not search. A reverse image search on the final art is needed before ordering.
- The real-world accuracy of the forecasts. Only one real cook is on record per the README.

## Questions for the maintainers
1. Is a zip or one-click install planned? The git and pip steps will lose most non-technical invitees.
2. Which platforms are supported for the demo? Can we say "Windows, Mac and Linux" or only "Windows tested"?
3. Is there a recommended first-cook hardware list, or should invitees use typed-in readings only? Should we name the tested probe models in the letter?
4. Will ranks (#35) count cooks that happened before ranks exist? Who decides the accuracy threshold?
5. Who owns the app's mark (blue ring, red roast, white dot)? Can it go on a patch, and under which license (the repo is MIT licensed; the mark itself may need a note)?
6. Who pays, and is a patch order acceptable for an MIT project run by individuals? Who ships?
7. Should invitees be asked for feedback or data after the first cook? If so, how, and what do we promise about privacy?
8. Is the letter in the maintainers' voice or ours? It should be signed by a real person.
9. Are there plans for a "Probes" check page that would make the radio path safer for beginners?
10. Do we want the motto on the patch to be safety-flavoured (concept 3, VERIFY AT THE TABLE) or operational (concept 1, PLAN BACK FROM DINNER)?
