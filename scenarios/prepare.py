"""Set up a clean folder for the agent that writes the cooks, and copy its work back.

    py -3.14 scenarios/prepare.py new 163 172        # prints the folder and the commands for the agent
    py -3.14 scenarios/prepare.py new --redo 163     # the same, to correct a finished story
    py -3.14 scenarios/prepare.py collect FOLDER     # copies the new cooks into this checkout

The folder is outside the repo and holds only files that do not mention the app. That is the point: see PROCESS.md.
"""
from __future__ import annotations

import argparse
import hashlib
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
START = ".start.json"
OPTIONS = ('--safe-mode --strict-mcp-config --tools "Read,Write,Edit,Glob,Grep,Bash" --permission-mode auto '
           '< /dev/null')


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


def content(root: Path) -> dict[str, bytes]:
    """The files that travel between the repo and a clean folder."""
    return {k: v for k, v in text_files(root).items() if k in SHARED or k.split("/")[0] in FOLDERS}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def record_start(folder: Path, redo: list[int]) -> None:
    """Remember what the agent was given, so `collect` can tell its changes from anyone else's."""
    start = {"redo": redo, "files": {k: digest(v) for k, v in content(folder).items()}}
    (folder / START).write_text(json.dumps(start, indent=1), encoding="utf-8")


def new(issues: list[int], redo: list[int]) -> Path:
    for n in issues + redo:
        if bool(list((HERE / "stories").glob(f"{n}-*.md"))) != (n in redo):
            sys.exit(f"#{n} is " + ("not here yet: leave out --redo" if n in redo else "already here: use --redo to correct it"))
    folder = Path(tempfile.mkdtemp(prefix="cooks-"))
    try:
        copy_shared(folder)
        for n in issues:
            shown = subprocess.run(["gh", "issue", "view", str(n), "-R", REPO, "--json", "title,body"], check=True,
                                   capture_output=True, encoding="utf-8")
            story = json.loads(shown.stdout)
            body = story["body"].replace("\r\n", "\n").strip()
            (folder / "stories" / f"{n}-{slug(story['title'])}.md").write_text(
                f"# {story['title']}\n\n{body}\n", encoding="utf-8", newline="\n")
        found = leaks(folder)
        if found:
            raise ValueError(f"these files mention the app: {', '.join(found)}")
        record_start(folder, redo)
    except BaseException:
        shutil.rmtree(folder)
        raise
    return folder


def collect(folder: Path, here: Path = HERE) -> list[str]:
    """Copy the agent's new and changed files here. Copies nothing if it changed something it should not have."""
    start = json.loads((folder / START).read_text(encoding="utf-8"))
    given, theirs, ours = start["files"], content(folder), content(here)

    def finished(k: str) -> bool:
        """An existing story, or one of the rules, that this agent was not asked to correct."""
        if k in ("BRIEF.md", "FORMAT.md") or k.startswith("stories/"):
            return True
        return k.startswith(("scripts/", "cooks/")) and int(k.split("/")[1].split("-")[0]) not in start["redo"]

    problems = [f"{k} was deleted" for k in given if k not in theirs]
    changed = []
    for k, data in theirs.items():
        same_as_given = given.get(k) == digest(data)
        if k in given and not same_as_given and finished(k):
            problems.append(f"{k} is finished and was changed")
        if ours.get(k) == data or (same_as_given and k in ours):
            continue
        if k in ours and digest(ours[k]) != given.get(k):
            problems.append(f"{k} also changed here since the folder was made: merge it by hand")
        changed.append(k)
    problems += [f"{k} mentions the app" for k in leaks(folder) if k in theirs]
    if problems:
        raise ValueError("\n".join(problems))
    for k in changed:
        (here / k).parent.mkdir(parents=True, exist_ok=True)
        (here / k).write_bytes(theirs[k])
    return changed


def main() -> None:
    ap = argparse.ArgumentParser(description="Set up a clean folder for new cooks, and copy the result back.")
    sub = ap.add_subparsers(dest="what", required=True)
    n = sub.add_parser("new")
    n.add_argument("issues", type=int, nargs="*", help="stories to add")
    n.add_argument("--redo", type=int, nargs="+", default=[], help="finished stories to correct")
    sub.add_parser("collect").add_argument("folder", type=Path)
    args = ap.parse_args()
    try:
        if args.what == "collect":
            print("\n".join(collect(args.folder)) or "nothing new")
            return
        if not args.issues and not args.redo:
            ap.error("name at least one story")
        folder = new(args.issues, args.redo)
    except ValueError as e:
        sys.exit(str(e))
    prompt = "Read BRIEF.md and do what it says."
    if args.redo:
        prompt += f" Also correct {', '.join(f'story {x}' for x in args.redo)}: WRITE WHAT IS WRONG HERE."
    print(f"{folder.as_posix()}\n\nStart the agent (Git Bash):\n\ncd {folder.as_posix()} && claude -p \"{prompt}\" {OPTIONS}"
          f"\n\nSend it back with a point:\n\ncd {folder.as_posix()} && claude --continue -p \"THE POINT\" {OPTIONS}")


if __name__ == "__main__":
    main()
