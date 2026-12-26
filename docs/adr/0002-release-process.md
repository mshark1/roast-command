# 0002: How we release

Status: proposed. Nothing here is built yet, except where it says what exists. Part of the `v1.0 Public release` milestone.

## Why

The repo is public and we want people to find it, run it at home and contribute, including through a
listing on selfh.st. That needs a way to say "this is the version to use" that is separate from
whatever is on `master` today. A tag-triggered release workflow exists (#38, `CONTRIBUTING.md`), but
these questions are open: how early to release, whether to publish release candidates, how often, and
what has to be true before `1.0`.

## What exists

- Versions are `MAJOR.MINOR.PATCH`, set in `roastcmd/__init__.py`, and follow the milestones.
- Pushing a tag such as `v0.2.0` runs the tests and the backtest again and publishes a GitHub release
  with notes generated from the merged pull requests, grouped by label (`.github/release.yml`).
- `__version__` is `0.2.0`, but **no tag and no release exist yet**, and the `v0.2 Hardening` milestone
  still has open issues. The number is ahead of what has been shipped.
- `master` is protected (#40): it takes a reviewed pull request with green checks. Release tags are not protected.

## The facts that shape the choice

- It is a hobby project with two maintainers. Nobody is waiting on a fixed date.
- The thing that matters most is the forecast, and it is only validated by real cooks. So far there have
  been two (the top loin and the pork rib roast), and the engine changes after each one.
- A release a stranger installs must not be a surprise: a person starting a three-hour cook relies on it.
- Users run it from a clone or a download, on Windows 11 and macOS, with Python 3.14. There is no
  installer and no package yet.

## Proposal

### 1. Two channels, no long-lived branches

| Channel | What it is | Who it is for |
|---|---|---|
| `master` | The latest merged work. CI is green but nothing is promised. | The maintainers, and people who want to help test |
| a tag, `vX.Y.Z` | A version we have cooked on and stand behind | Everyone else |

No `release/*` branches until the first fix has to ship without the next minor's changes; then one
branch for that line, with the fix cherry-picked. (YAGNI until it happens.)

### 2. Numbers: `0.x` until the public release

- `0.MINOR.0` when a milestone is done: `0.2.0` hardening, `0.3.0` multiple cooks and cuts, `0.4.0`
  cook experience.
- `0.MINOR.PATCH` for fixes between them.
- `1.0.0` is the `v1.0 Public release` milestone and means the bar in section 5 is met. Before that,
  anything may change, including the cook folder format; the release notes say so.

### 3. Release candidates: yes for minors that change the forecast, no for the rest

- A minor that changes the engine, planner, a profile or the cook folder format gets an RC first,
  tagged `v0.3.0-rc.1`, and the release is marked pre-release. It is cooked on at least once, by a
  maintainer, before the final tag. Reason: the backtest is mostly synthetic, so the only real check is
  a real cook.
- A minor that is only pages, docs or tooling is tagged final directly.
- Patch releases never have RCs.
- The tag and `__version__` have to agree today. For RCs the version is `0.3.0rc1` and the tag
  `v0.3.0-rc.1`; the workflow needs a small change to compare them and to pass `--prerelease` when the
  tag has a hyphen. This is a change to `.github/workflows/release.yml`, so it needs a maintainer to review it with care, since a mistake there publishes or blocks releases.

### 4. Cadence: when the milestone is done, not on a date

Early and small beats late and big here, within what a stranger can trust:

- Tag `0.2.0` **now-ish**, once the six open hardening issues are closed or moved. It is the first
  version anyone can point to. It has no new features to wait for.
- After that, one release per milestone, plus patches when a fix matters to someone who already
  installed (a safety wording fix, a wrong forecast, a crash).
- No more than one RC in flight, and an RC that sits for more than two weeks without a cook is
  either finalized or dropped.

### 5. What has to be true for `1.0.0`

A short checklist, so the date comes from the work:

1. At least two cuts with a **validated** forecast from real cooks (#39), shown as validated in the app,
   and the rest labeled experimental.
2. The safety wording is in the README and on the setup page (#33, done) and says the forecast is
   advice, not a food safety guarantee.
3. It starts and runs from a fresh clone on Windows 11 and on macOS following only the README. A second
   person has done this, not just the author.
4. The demo mode (no hardware) works from the README alone; the raw radio log warning (#115) is public.
5. Master and tags are protected (#40).
6. A way to run it without installing Python 3.14 by hand: either a Docker image (the usual way a
   self-hosted tool is listed and tried) or a Windows download. One of them, not both, for `1.0`.

### 6. What a release contains

- The tag, and a GitHub release with generated notes grouped by label (exists). Label pull requests
  before merging them; the "Other changes" group should stay small.
- The source archive GitHub makes. No other artifact for `0.x`.
- For `1.0`, whichever of section 5 item 6 we pick, built by the same workflow from the same tag.
- A line in the notes for each release that says what was cooked on: "tested on a real cook:
  <cut, date>" or "not cooked on". This is the honest version of "stable".

### 7. Who does what

- Anyone can propose a release by opening the version pull request (exists).
- A maintainer other than the author reviews it, and tags only from an up-to-date `master`.
- The maintainer who cooked on an RC says so in the release pull request.

## Decisions for Mike and Brian

1. **Tag `0.2.0` now?** (Proposed: yes, after the six open issues are closed or moved.)
2. **RCs only for forecast-changing minors,** as in section 3? Or none at all until `1.0`?
3. **One release per milestone,** or also on a calendar (e.g. monthly)? (Proposed: per milestone.)
4. **Section 5 for `1.0`:** is the list right, and Docker or a Windows download for item 6?
5. **Who writes and reviews the workflow change for RCs** (`.github/workflows/release.yml`)?

## Not in scope

The landing page and the selfh.st listing, which use the first release as the thing to point at; the
content of each release; and signing artifacts.
