Some stories in `stories/` have no script yet. Turn each of them into simulated cooks, following
`FORMAT.md`. The finished ones are examples of the format and level of detail.

Work only inside this folder. Do not look anywhere else on this computer or online: the point is that
the cooks come from the stories and ordinary physics, not from any existing software. Python is
`py -3.14`, with numpy and scipy.

For each new story, make:
1. `scripts/<story>.json`, with `helper_questions` written from the story alone.
2. `cooks/<story>/`, by running `simulate.py`.
3. Tests that only this story needs, if any, in `tests/test_<story>.py`, with `_` for `-` in the name. The tests in
   `tests/test_simulate.py` already run on every script.

Rules:
- You may be told to correct a finished story. Then change that story's script and cooks, and nothing else.
- Otherwise do not change existing stories, scripts, cooks, `FORMAT.md` or this brief.
- Change `simulate.py` only if a story needs something it cannot do. Then existing cooks must stay the same
  to the last byte, and the physics gets a test and a line or two in `NOTES.md`. Findings about a story go in
  that script's `plausibility`, not in `NOTES.md`.
- Tune only things the story leaves open (dimensions, start temperature, heat transfer, probe depth),
  within realistic ranges, and list each under `assumptions`.
- Story readings always win. If one still cannot be met, use an `unexplained` effect, as `FORMAT.md` describes.
- Never change a story or loosen a check to get a pass. A check that fails is a finding.
- Readings and true temperatures are separate. The cook knows only what the thermometer shows.
- Food safety: pork 145 F and a 3 minute rest, poultry 165 F, at the slowest-heating point.
- Plain language, short sentences.

Finish by running everything, then report for each story: readings met, checks per version, the size of any
unexplained effect, the values you had to stretch, the helper questions in short, and anything in the story that
seems inconsistent. Say what you changed in `simulate.py`, and what you doubt.
