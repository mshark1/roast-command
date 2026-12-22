"""Set up a clean folder for the agent that writes the cooks, and copy its work back.

    py -3.14 scenarios/prepare.py new 163 172        # prints the folder and the command to start the agent
    py -3.14 scenarios/prepare.py collect FOLDER     # copies the new cooks into this checkout

The folder is outside the repo and holds only files that do not mention the app. That is the point: see PROCESS.md.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = "mshark1/roast-command"
SHARED = ("BRIEF.md", "FORMAT.md", "NOTES.md", "simulate.py")
FOLDERS = ("stories", "scripts", "cooks", "tests")
LEAK = re.compile(r"roast.?command|roastcmd|run_app|\bthe app\b|\ban app\b", re.IGNORECASE)
COMMAND = ('claude -p "Read BRIEF.md and do what it says." --safe-mode --strict-mcp-config '
           '--tools "Read,Write,Edit,Glob,Grep,Bash" --permission-mode auto < /dev/null')


def text_files(folder: Path) -> dict[str, bytes]:
    """Every file but caches, with line endings made the same, by path from the folder."""
    return {p.relative_to(folder).as_posix(): p.read_bytes().replace(b"\r\n", b"\n")
            for p in sorted(folder.rglob("*")) if p.is_file() and not {"__pycache__", ".pytest_cache"} & set(p.parts)}


def leaks(folder: Path) -> list[str]:
    return [name for name, data in text_files(folder).items() if LEAK.search(data.decode("utf-8", "replace"))]


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.removeprefix("Scenario:").lower().replace("'", "")).strip("-")


def copy_shared(folder: Path) -> None:
    for name in SHARED:
        shutil.copy(HERE / name, folder / name)
    for name in FOLDERS:
        shutil.copytree(HERE / name, folder / name, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))


def new(issues: list[int]) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="cooks-"))
    copy_shared(folder)
    for n in issues:
        if list((folder / "stories").glob(f"{n}-*.md")):
            sys.exit(f"#{n} is already here")
        shown = subprocess.run(["gh", "issue", "view", str(n), "-R", REPO, "--json", "title,body"], check=True,
                               capture_output=True, encoding="utf-8")
        story = json.loads(shown.stdout)
        body = story["body"].replace("\r\n", "\n").strip()
        (folder / "stories" / f"{n}-{slug(story['title'])}.md").write_text(
            f"# {story['title']}\n\n{body}\n", encoding="utf-8", newline="\n")
    found = leaks(folder)
    if found:
        sys.exit(f"these files mention the app, so do not use {folder}: {', '.join(found)}")
    return folder


def collect(folder: Path, here: Path = HERE) -> list[str]:
    """Copy new and changed files here. Refuses if an existing story, script or cook changed, or was deleted."""
    ours, theirs = {}, {}
    for name in FOLDERS + SHARED:
        for side, root in ((ours, here), (theirs, folder)):
            if (root / name).is_file():
                side[name] = (root / name).read_bytes().replace(b"\r\n", b"\n")
            elif (root / name).is_dir():
                side.update({f"{name}/{k}": v for k, v in text_files(root / name).items()})
    fixed = [k for k in ours if k.startswith(("stories/", "scripts/", "cooks/")) or k in ("BRIEF.md", "FORMAT.md")]
    broken = [k for k in fixed if theirs.get(k) != ours[k]] + [k for k in ours if k not in theirs and k not in fixed]
    if broken:
        raise ValueError("changed or missing, and should not be: " + ", ".join(broken))
    changed = [k for k in theirs if theirs[k] != ours.get(k)]
    for k in changed:
        (here / k).parent.mkdir(parents=True, exist_ok=True)
        (here / k).write_bytes(theirs[k])
    return changed


def main() -> None:
    ap = argparse.ArgumentParser(description="Set up a clean folder for new cooks, and copy the result back.")
    sub = ap.add_subparsers(dest="what", required=True)
    sub.add_parser("new").add_argument("issues", type=int, nargs="+")
    sub.add_parser("collect").add_argument("folder", type=Path)
    args = ap.parse_args()
    if args.what == "new":
        folder = new(args.issues)
        print(f"{folder.as_posix()}\n\nStart the agent (Git Bash):\n\ncd {folder.as_posix()} && {COMMAND}")
        return
    try:
        changed = collect(args.folder)
    except ValueError as e:
        sys.exit(str(e))
    print("\n".join(changed) or "nothing new")


if __name__ == "__main__":
    main()
