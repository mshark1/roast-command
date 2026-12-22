Turn the 3 stories in `stories/` into simulated cooks, following `FORMAT.md`.

Work only inside this folder. Do not look anywhere else on this computer or online: the point is that
the cooks come from the stories and ordinary physics, not from any existing software. Python is
`py -3.14`, with numpy and scipy.

Build:
1. `scripts/`: one script per story.
2. `simulate.py`: a small standalone heat simulator, one command for all stories. Heat conduction in
   the food with surface convection, radiation if useful, and evaporation; a cooker with its own
   thermal lag; resting on the counter; optional sensor noise with a fixed seed. Same input must give
   identical output.
3. `cooks/`: its output for every version.
4. `tests/test_simulate.py` (pytest): the solver against a known analytic solution, energy or
   convergence checks, that every anchor is met, and that output is repeatable.
5. `NOTES.md`: at most one page, on physics choices, parameter values with reasons, and limits.

Rules:
- Tune only things the story leaves open (dimensions, start temperature, heat transfer, probe depth),
  within realistic ranges, and list each under `assumptions`. If a reading in the story still cannot be met,
  the story wins: use an `unexplained` effect as `FORMAT.md` describes, and say so in `plausibility`.
- Write `helper_questions` for every script, from the story alone.
- Never change a story or loosen a check to get a pass. A check that fails is a finding.
- Readings and true temperatures are separate. The cook knows only what the thermometer shows.
- Food safety: pork 145 F and a 3 minute rest, poultry 165 F, at the coldest point.
- Plain language, short sentences.

Finish by running everything, then report: anchors met or missed, checks per version, the values you
had to stretch, and anything in a story that seems inconsistent.
