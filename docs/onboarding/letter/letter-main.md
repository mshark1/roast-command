# NOTICE OF INDUCTION

**ROAST COMMAND. FIRST CREW.**

Order no.: [Number]
Date of notice: [Date]
Issued to: [Name]

---

**GREETINGS.**

You have been selected for service in Roast Command.

This order is voluntary. It will be treated as binding.

**MISSION**

Roast Command is a free, open-source program (MIT license). It reads the temperature probes in your roast. It forecasts when the roast reaches its pull temperature. It plans backward from the time you want to eat. When you run early or late, it recommends oven changes.

It runs on your own computer. It shows a live dashboard on a TV or laptop, and a view for your phone. Your cook data stays on your machine.

**EQUIPMENT**

- One roast.
- One oven or cooker you can adjust.
- One thermometer you trust. Typed readings and the final check both need it.
- One computer with Python installed. Cooked on Windows 11. The demo also runs on macOS and should run on Linux. Live probes are tested on Windows only.
- Optional, for live readings: ThermoPro wireless probes (tested: TP-08S, two meat probes; TP-07S, oven air) and an RTL-SDR USB radio dongle (tested: Nooelec NESDR Smart v5). Setup assistance will be provided.
- No hardware? Acceptable. A demo plays a simulated cook. Readings can be typed in by hand.

**ORDERS**

1. Get the program: https://github.com/mshark1/roast-command. The first section there has the commands. The first one needs git. No git: choose Code, then Download ZIP. Unzip it, open a terminal in the folder that holds `README.md`, and start at the `pip install` command. Run the demo. Watch one simulated cook from start to finish.
2. Stop the demo first (Ctrl+C in its terminal). A cook started in the demo runs at 60 times speed and is not kept with your cooks. Run `python -m roastcmd.server --open`. Start a real cook. Type in readings. If you have probes set up, add `--radio`.
3. Debrief. Open Past cooks in the menu, or `/debrief.html` on the same address. Review the finished cook.
4. Report what broke, confused you, or felt wrong. Small things count. Do not omit them.
5. Optional: send the saved cook to [Contact]. `python -m roastcmd.archive export COOK_ID` writes it to one zip file; COOK_ID is at the end of its debrief page's address. The zip includes any notes you typed on the Past cooks page. It stays private unless you choose to send it. If you do, only the two maintainers see it. It is used only to improve the program. It is never published without asking you, and it is deleted if you ask.

**STANDING ORDER: SAFETY**

The forecast is a guess. Early in a cook it can be well off. A probe can sit in the wrong spot, touch bone, or read wrong.

Roast Command never decides that food is safe. Check the final temperature yourself, with a thermometer you trust, in the thickest part and in more than one place, before carving or serving. Follow official food-safety guidance.

This order is not to be overridden by the program, the forecast, or this letter.

**RANK**

Ranks and commendations are worked out from finished cooks. Open Record in the menu. The demo does not count. You hold none until you finish a cook.

**REPORTING**

Report to [Contact] by [Date].

Failure to report will be noted with regret.

*The Maintainers*
*Roast Command*
