# Working on Roast Command

Notes for anyone changing this repo, human or agent. `CONTRACT.md` is the source of truth for
who owns which files and for the interfaces between areas; read it first. This file covers how
to work here.

## Setup and checks

Python 3.14.

```
python -m pip install -r requirements.txt
python -m pytest                           # must pass before a PR
python -m roastcmd.backtest                # prediction accuracy on 40 synthetic cooks
python -m roastcmd.backtest --radio        # the same cooks with radio probes (slow: minutes)
python -m roastcmd.server --demo --open    # simulated cook in the browser, no hardware
```

Dashboard pages also load without a server from fixtures: add `?fixture=1` (or
`?fixture=1&play=1`) to the page URL.

## Rules that are easy to break

- **`roastcmd/models.py` is the shared data contract.** Do not change it without telling the
  lead, and update `CONTRACT.md` with it.
- **`docs/VIEW_STATE.md` is the server-to-browser contract.** Change it deliberately, and update
  `web/fixtures/state.json` in the same change.
- **Stay in your area.** The table in `CONTRACT.md` maps paths to owners. A change that crosses
  areas should say so in the PR.
- **Units at module boundaries:** temperatures in degrees F (`_f`), lengths in inches (`_in`),
  weights in pounds (`_lb`). Physics code may use SI internally.
- **Datetimes are always timezone-aware.** The engine rejects naive ones.
- **`web/vendor/` is vendored three.js.** Do not edit it; see `web/vendor/README.md`.
- **`data/` is local.** Cook logs and the probe map are gitignored; do not commit them.
- **Engine changes need numbers.** If a change touches the heat model, fitter or planner, run
  the backtest before and after and put both results in the PR.

## Adding a cook profile

Follow `docs/NEW_PROFILE.md`. It covers a new method, a new cut, food safety, and building the 3D model.

## Branches and pull requests

- Work on a branch and open a PR against `master`. Do not push to `master`.
- Keep a PR to one change. If it depends on another open PR, say which one.
- Commit subjects are imperative and 80 characters or fewer ("Add oven recovery model"), with
  the reason in the body when it is not obvious.
- Describe what changed, how it was tested, and what was not tested.
- Labels: one `area:` label, plus `bug`, `enhancement`, `accuracy`, `security`, `tests`, `ci`,
  `dependencies` or `documentation` as they apply.
- Milestones group work by release: the next cook, hardening, public release.

## Sharing context between agents

- Decisions that other areas depend on go in `CONTRACT.md` or the relevant file under `docs/`,
  not only in a PR description or a chat.
- When a finding is not being fixed now, file an issue with steps to reproduce.
- State what was measured and on which platform. Results from the fitter have differed between
  machines before.
