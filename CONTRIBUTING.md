# Contributing

1. Read `CONTRACT.md` (who owns what, and the interfaces) and `AGENTS.md` (how to work here).
2. Set up: Python 3.14, then `python -m pip install -r requirements.txt`.
3. Make your change on a branch. Run `python -m pytest`.
4. Open a pull request against `master` and fill in the template.

No hardware is needed for most work: `python -m roastcmd.server --demo --open` plays a simulated
cook, and the dashboard pages load from fixtures with `?fixture=1`.

Found a problem you are not fixing? Open an issue with the steps to reproduce it.
