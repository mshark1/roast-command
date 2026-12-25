"""Run the checks CI runs, and the repo rules that are easy to forget (AGENTS.md).

    python scripts/check.py              ruff, repo rules, unit tests
    python scripts/check.py --quick      ruff and repo rules only (a few seconds)
    python scripts/check.py --browser    also the browser tests (needs requirements-browser.txt)
    python scripts/check.py --backtest   also the backtest, as CI runs it
    python scripts/check.py --all        everything
    python scripts/check.py --install-hooks    run --quick before each push, and check commit subjects
    python scripts/check.py --uninstall-hooks  undo that

It compares your branch with `origin/master` (or `master`; `--base` to choose). Exit code 0 means
nothing failed. It is plain Python so it works the same on Windows, macOS and Linux.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUFF_VERSION = "0.17.8"          # keep equal to .github/workflows/lint.yml (a test checks)
MAX_SUBJECT = 80
UNCHECKED_SUBJECTS = ("Merge ", "Revert ")   # git writes these; the commit-msg hook skips them too

# AGENTS.md: "Engine changes need numbers" (the heat model, fitter and planner).
ENGINE_FILES = ("roastcmd/physics.py", "roastcmd/fit.py", "roastcmd/planner.py", "roastcmd/engine.py")


@dataclass
class Finding:
    level: str   # "error" fails the check, "note" does not
    text: str


def rules(files: set[str], untracked: set[str] = frozenset()) -> list[Finding]:
    """The AGENTS.md rules a list of changed paths (repo-relative, with /) can break.

    `files` are committed, staged or modified tracked files. `untracked` are files git does not track: they
    can complete a pair (a new fixture) but are never "committed", so the data/ rule ignores them.
    """
    out: list[Finding] = []
    files = set(files)
    local = sorted(f for f in files if f.startswith("data/") and f != "data/cooks/.gitkeep")
    files |= set(untracked)
    if "roastcmd/models.py" in files and "CONTRACT.md" not in files:
        out.append(Finding("error", "roastcmd/models.py changed but CONTRACT.md did not. "
                                    "models.py is the shared contract; update both."))
    fixtures = ("web/fixtures/state.json", "web/fixtures/overview.json", "web/fixtures/debrief.json",
                "web/fixtures/awards.json", "web/fixtures/cook_timeline.json")
    if "docs/VIEW_STATE.md" in files and not any(f in files for f in fixtures):
        out.append(Finding("error", "docs/VIEW_STATE.md changed but no fixture did (state.json, overview.json, "
                                    "debrief.json, awards.json or cook_timeline.json, whichever the change "
                                    "describes). Update it in the same change."))
    vendored = sorted(f for f in files if f.startswith("web/vendor/") and f != "web/vendor/README.md")
    if vendored:
        out.append(Finding("error", "web/vendor/ is vendored three.js and is not edited: " + ", ".join(vendored)))
    if local:
        out.append(Finding("error", "data/ is local and is never committed: " + ", ".join(local)))
    hit = [f for f in ENGINE_FILES if f in files]
    if hit:
        out.append(Finding("note", "The heat model, fitter or planner changed (" + ", ".join(hit) + "). Run "
                                   "`python -m roastcmd.backtest` on master and on this branch and put both "
                                   "results in the PR."))
    if any(f.startswith(".github/workflows/") for f in files):
        out.append(Finding("note", "A workflow changed. Pushing it needs a token with the `workflow` scope."))
    return out


def subjects(lines: list[str]) -> list[Finding]:
    """Commit subjects over the limit. (Imperative mood is for the reviewer.)"""
    return [Finding("error", f"commit subject is {len(s)} characters, the limit is {MAX_SUBJECT}: {s}")
            for s in lines if len(s) > MAX_SUBJECT and not s.startswith(UNCHECKED_SUBJECTS)]


def git(*args: str) -> str:
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def find_base(wanted: str | None) -> str | None:
    for ref in ([wanted] if wanted else ["origin/master", "master"]):
        try:
            git("rev-parse", "--verify", "--quiet", ref)
            return ref
        except RuntimeError:
            continue
    return None


def changed_files(base: str) -> tuple[set[str], set[str]]:
    """(tracked, untracked): paths changed since the branch left `base`, and new files git does not track."""
    fork = git("merge-base", base, "HEAD").strip()
    tracked = git("diff", "--name-only", fork).splitlines()
    untracked = git("ls-files", "--others", "--exclude-standard").splitlines()
    return {n.strip() for n in tracked if n.strip()}, {n.strip() for n in untracked if n.strip()}


def run(title: str, cmd: list[str], env: dict[str, str] | None = None) -> bool:
    print(f"\n== {title}\n   $ {' '.join(cmd)}", flush=True)
    r = subprocess.run(cmd, cwd=ROOT, env={**os.environ, **(env or {})})
    return r.returncode == 0


def ruff_cmd() -> list[str] | None:
    if importlib.util.find_spec("ruff"):
        return [sys.executable, "-m", "ruff"]
    if shutil.which("ruff"):
        return ["ruff"]
    if shutil.which("uvx"):
        return ["uvx", f"ruff@{RUFF_VERSION}"]
    return None


HOOKS = "scripts/hooks"


def hooks(install: bool) -> int:
    """Point git at scripts/hooks (or back). It is a setting of this clone, shared by its worktrees."""
    try:
        current = git("config", "--get", "core.hooksPath").strip()
    except RuntimeError:   # not set
        current = ""
    if install:
        if current and current != HOOKS:
            print(f"core.hooksPath is already {current!r}. Not changing it; call scripts/hooks/* from your hooks.")
            return 1
        git("config", "core.hooksPath", HOOKS)
        print("Hooks on: pre-push runs `check.py --quick`, commit-msg checks the subject. "
              "Skip once with --no-verify.")
    elif current == HOOKS:
        git("config", "--unset", "core.hooksPath")
        print("Hooks off.")
    else:
        print("Hooks were not on.")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true", help="ruff and repo rules only")
    ap.add_argument("--browser", action="store_true", help="also run tests/browser")
    ap.add_argument("--backtest", action="store_true", help="also run the backtest")
    ap.add_argument("--all", action="store_true", help="everything")
    ap.add_argument("--install-hooks", action="store_true", help="run --quick before every push (opt in)")
    ap.add_argument("--uninstall-hooks", action="store_true", help="undo --install-hooks")
    ap.add_argument("--base", help="branch to compare with (default origin/master, then master)")
    a = ap.parse_args(argv)
    if a.install_hooks or a.uninstall_hooks:
        return hooks(a.install_hooks)
    failed: list[str] = []

    base = find_base(a.base)
    if base is None:
        print("No origin/master or master to compare with: skipping the repo rules.")
    else:
        print(f"== Repo rules (changes since {base})")
        findings = rules(*changed_files(base)) + subjects(git("log", "--format=%s", f"{base}..HEAD").splitlines())
        for f in findings:
            print(f"   {f.level.upper()}: {f.text}")
        if not findings:
            print("   ok")
        if any(f.level == "error" for f in findings):
            failed.append("repo rules")

    ruff = ruff_cmd()
    if ruff is None:
        print(f"\n== ruff\n   not installed: python -m pip install ruff=={RUFF_VERSION}")
        failed.append("ruff (not installed)")
    elif not run("ruff (the F rules in ruff.toml)", [*ruff, "check"]):
        failed.append("ruff")

    if not a.quick:
        if not run("unit tests", [sys.executable, "-m", "pytest", "-q", "--ignore=tests/browser"]):
            failed.append("unit tests")
    if a.browser or a.all:
        if not importlib.util.find_spec("playwright"):
            print("\n== browser tests\n   playwright is not installed: python -m pip install -r requirements-browser.txt "
                  "&& python -m playwright install chromium (or set PW_CHANNEL=chrome)")
            failed.append("browser tests (playwright not installed)")
        # CI runs in UTC and some tests read the machine's zone, so pin it (ignored on Windows).
        elif not run("browser tests", [sys.executable, "-m", "pytest", "-q", "tests/browser"], env={"TZ": "UTC"}):
            failed.append("browser tests")
    if a.backtest or a.all:
        r = subprocess.run([sys.executable, "-m", "roastcmd.backtest"], cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8")
        print("\n== backtest\n" + r.stdout[-1500:])
        if r.returncode or "-> MET" not in r.stdout:
            failed.append("backtest")

    print("\n" + ("FAILED: " + ", ".join(failed) if failed else "All checks passed."))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
