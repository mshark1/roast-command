# Notes

## Assumptions
- Recipients are non-technical friends and family who can install Python and run a command; letter says "we will help with setup".
- Facts used: README (purpose, demo, typed readings, hardware tested, MIT, local data, safety section), RADIO_SETUP (dongle models; "about $40" is for the RTL-SDR Blog V4, which is a different model from the NESDR we named, so "roughly $40" is loose).
- "Share the saved cook" assumes cook logs in `data/` can be sent by the user; no sharing mechanism is documented.
- "Debrief" step assumes the past cooks page (debrief.html) is usable; NAVIGATION.md says it exists but was unlinked at that time, and the new side menu (#193) is only mocked up in what I read.
- Contact and date are placeholders.

## Could not verify
- Whether macOS or Linux works. Only Windows 11 is stated as tested; commands in the README look generic.
- Whether the side menu is merged. The letter does not mention it.
- Whether the TP-08S/TP-07S decoding works on other units or 915 MHz variants (RADIO_SETUP flags this).
- How a probe-owning friend would get ThermoPro probes; the letter does not say where to buy them.
- Roast types supported beyond prime rib, pork loin, etc. The letter just says "a roast".

## Left out because not true yet
- Ranks, commendations, achievements (#35): mentioned once as "coming, not built".
- Any accuracy figure. README says most accuracy is from simulation, there is one real cook, and early forecasts are loose; the letter only says early forecasts can be well off.
- Phone-only use, remote view (#46), alerts and pre-cook checks, Probes and Record pages: not stated as built.
- Any claim of food-safety function.

## Questions for the maintainers
1. Is there a real way for crew to send back a saved cook (zip of `data/`, issue attachment), and what in that folder is private?
2. Should we say macOS/Linux are untested, or ask for a Windows machine, and who does the setup help?
3. Do we want to supply probes and a dongle (and the patch) to crew, or ask them to buy their own?
