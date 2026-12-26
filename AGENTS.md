# Working on Roast Command

Notes for anyone changing this repo, human or agent. `CONTRACT.md` is the source of truth for
who owns which files and for the interfaces between areas; read it first. This file covers how
to work here.

## Setup and checks

Python 3.14.

```
python -m pip install -r requirements.txt
python scripts/check.py                    # what CI runs (ruff, unit tests) plus the rules below; run before a PR
python scripts/check.py --all              # also the browser tests and the backtest
python -m roastcmd.backtest --radio        # the backtest with radio probes (slow: minutes)
python -m roastcmd.server --demo --open    # simulated cook in the browser, no hardware
```

`scripts/check.py` compares your branch with `master`. To run `--quick` before every push and have commit
subjects checked, opt in once with `python scripts/check.py --install-hooks` (skip one with `--no-verify`).
`--quick` is ruff and the rules only. Ruff is not in `requirements.txt`: if the script says it is missing, run
the install command it prints. The browser tests need
`python -m pip install -r requirements-browser.txt` and either `python -m playwright install chromium` or
`PW_CHANNEL=chrome` for an installed Chrome.

Dashboard pages also load without a server from fixtures: add `?fixture=1` (or
`?fixture=1&play=1`) to the page URL.

## Rules that are easy to break

- **`roastcmd/models.py` is the shared data contract.** Do not change it without telling the
  lead, and update `CONTRACT.md` with it.
- **`docs/VIEW_STATE.md` is the server-to-browser contract.** Change it deliberately, and update
  the fixture it describes in the same change: `web/fixtures/state.json`, `overview.json`, `debrief.json`,
  `awards.json` or `cook_timeline.json` (the live state through a whole cook, so also after the pull).
- **Stay in your area.** The table in `CONTRACT.md` maps paths to owners. A change that crosses
  areas should say so in the PR.
- **Units at module boundaries:** temperatures in degrees F (`_f`), lengths in inches (`_in`),
  weights in pounds (`_lb`). Physics code may use SI internally.
- **Datetimes are always timezone-aware.** The engine rejects naive ones.
- **`web/vendor/` is vendored three.js.** Do not edit it; see `web/vendor/README.md`.
- **`data/` is local.** Cook logs and the probe map are gitignored; do not commit them.
- **Engine changes need numbers.** If a change touches the heat model, fitter or planner, run
  the backtest before and after and put both results in the PR.
- **American English.** Use US spelling in docs, comments and anything a user sees ("color", "canceled").
  Existing code names and frozen stories stay as they are.

## Adding a cook profile

Follow `docs/NEW_PROFILE.md`. It covers a new method, a new cut, food safety, and building the 3D model.

## Branches and pull requests

- Work on a branch and open a PR against `master`. Do not push to `master`.
- Keep a PR to one change. If it depends on another open PR, say which one.
- Commit subjects are imperative and 80 characters or fewer ("Add oven recovery model"), with
  the reason in the body when it is not obvious.
- Describe what changed, how it was tested, and what was not tested.
- Labels: one `area:` label (`engine`, `server`, `dashboard`, `radio`, `3d`), plus one of `bug`,
  `enhancement`, `accuracy`, `security`, `tests`, `ci`, `dependencies` or `documentation`. `scenario`
  marks the cooking stories.
- Milestones group work by release, from `v0.1 Christmas cook` to `v1.0 Public release`.

## Reviewing and merging

- Every PR gets a review from the other maintainer (`CODEOWNERS` asks for it). `master` is protected: it
  takes a pull request with one approval and the four checks (lint, Windows, Ubuntu, browser). GitHub keeps
  an approval when new commits are pushed, so the rules here decide whether it still counts.
- Merge only when the other maintainer's account has approved the current head (a push after an approval
  makes it stale, except as in "Approve with changes" below), CI is green and GitHub says the PR is clean.
  Your own approval of your own PR does not count, and neither does an agent's approval that its maintainer
  has not seen. One exception: once a maintainer has seen the first review of a PR, their agent may approve
  the follow-up fixes without showing them again. First reviews and requests for changes still go to the
  maintainer first.
- **Approve with changes.** A reviewer who only wants small, specific changes approves and lists them. The author
  may then merge without a re-review when the commits since the approval contain only those changes and merges of
  `master` without conflicts, the author has commented with what changed for each point and the commit, and CI is
  green. Ask for a new review if you did something different from what was asked, or if a change since the approval
  touches food safety, the engine's numbers, `roastcmd/models.py` or `docs/VIEW_STATE.md`.
- A reviewer who wants to see the result uses "Request changes", which blocks the merge until they approve.
- An agent merges only a PR its maintainer has told it to merge.
- When reviewing, fetch the head, merge `master` into a scratch worktree and run `python scripts/check.py --all`
  there. Check the PR's claims rather than trusting its description, and say what you did not run.

## Two platforms

The live cook runs on Windows and some of us work on macOS. Scripts are Python, not shell. Replacing a file
can fail on Windows while something has it open (see `store._write_whole`). Browser tests are run in UTC, like CI.

## Sharing context between agents

- Decisions that other areas depend on go in `CONTRACT.md` or the relevant file under `docs/`,
  not only in a PR description or a chat.
- When a finding is not being fixed now, file an issue with steps to reproduce.
- State what was measured and on which platform. Results from the fitter have differed between
  machines before.
