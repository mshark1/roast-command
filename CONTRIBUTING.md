# Contributing

1. Read `CONTRACT.md` (who owns what, and the interfaces) and `AGENTS.md` (how to work here).
2. Set up: Python 3.14, then `python -m pip install -r requirements.txt`.
3. Make your change on a branch. Run `python -m pytest`.
4. Open a pull request against `master` and fill in the template. If the change is visible on a
   page (layout, colors, wording, a number on screen), add before and after screenshots to it, and
   one at phone width when the phone page changes.

No hardware is needed for most work: `python -m roastcmd.server --demo --open` plays a simulated
cook, and the dashboard pages load from fixtures with `?fixture=1`.

`python scripts/check.py` runs lint and the unit tests (it needs `ruff`, which `requirements.txt` does not
install). Add `--all` for the browser tests and the backtest that CI also runs.

Found a problem you are not fixing? Open an issue with the steps to reproduce it.

## Releasing

Versions are `MAJOR.MINOR.PATCH` and follow the milestones (`v0.2 Hardening` is released as
`0.2.0`). The number lives in `roastcmd/__init__.py`.

1. Open a pull request that sets `__version__` to the new number, and merge it.
2. Tag that commit on `master` and push the tag:

   ```
   git switch master && git pull
   git tag -a v0.2.0 -m "v0.2.0"
   git push origin v0.2.0
   ```

   Nothing checks that the tagged commit is on `master`, so always start from an up-to-date
   `master`. A signed tag (`git tag -s`) is welcome but not required.
3. The Release workflow runs the tests and the backtest again, then publishes a GitHub release.
   Its notes are generated from the merged pull requests, grouped by label, so label pull
   requests before merging them.

If the tag and `__version__` disagree, or a check fails, nothing is published. Delete the tag,
fix the problem and tag again.
