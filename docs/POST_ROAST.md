# After a roast

How to learn from a finished cook the same way every time. Do it soon: how it ate is only in the cook's memory.

1. **Check that it is over.** Leave a running cook alone.
2. **Run the report.** It saves a backup first and never changes the log.

   ```
   python scripts/post_roast.py <cook_id>
   ```

   The result is in `data/analysis/cooks/<cook_id>/`: `report.md`, `report.json` and `backup.zip`. All of it is local
   and gitignored, because a log shows when a household was home.
3. **Ask the cook** the questions at the top of the report, all at once. Do not answer them from the readings alone.
4. **Record the answers** in `data/analysis/real_cooks.json`: that the cook was real, which oven, whether to compare its heat
   with other cooks (`"use": ["heat"]`; without it, later reports leave it out), and any corrections
   (a pull marked late, a button pressed by mistake, an oven setting nobody logged). The fields are described at the top
   of `scripts/real_cooks.py`. Then run the report again; the questions about the log should be gone. The last
   three are asked every time; their answers go in the write-up.
5. **Work out what happened,** with a number for each: dinner on time or not, when the forecast became good, heat against
   the other cooks, the rest against the model, and what the cook tasted against what the probes read.
6. **Write it up** in an issue called "Post-mortem: <roast>, <date>", without names or addresses. File each bug separately.

One cook never moves a default. Changing one takes several cook days that agree, and the backtest before and after.

## Reading the heat table

"Best h" is the surface heat (W/m2K) that would have timed the roast right, given the measured oven air and the size and
start temperature as entered. It also absorbs errors in the size and the probe's position, so use it to compare cooks,
not as a measurement. The error at the default is negative when the model would have been ready too early; "never
reached" means it would not have been ready even 10 hours after the real pull. If a cook is "not computed" because its
log or its corrections are wrong, the reason is under the table. Two roasts in one oven count as one cook day.
