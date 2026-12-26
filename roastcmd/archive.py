"""Copy a cook to another machine: export one cook as a zip, import one from a zip.

    python -m roastcmd.archive export COOK_ID [-o FILE] [--raw]
    python -m roastcmd.archive import FILE

The raw radio log holds every nearby thermometer heard during the cook, not only yours, with their ids (docs/RADIO_SETUP.md), so it is only
exported on request. It is kept for every cook together in `data/radio/`, and the export takes the
lines from the cook's time span; a cook from before that keeps its own `rtl433_raw.jsonl`. A zip to import can come from anyone: it is read and checked completely, in
memory, before anything is written, and it never replaces a cook that is already there. Imported cooks are
marked by an `imported.json` in their folder, and "resume the latest cook" skips them.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import secrets
import shutil
import stat
import sys
import time
import zipfile
import zlib
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .limits import SETPOINT_F, check_cook, check_number
from .models import Status
from .notices import LEVELS, MAX_TEXT, NOTICES_FILE, read_bytes
from .profiles import check_cut
from .store import CookStore, event_from_dict, plan_from_dict, reading_from_dict, roast_from_dict

MB = 1024 * 1024
MANIFEST = "export.json"     # in the zip only: which cook it was and when it was exported
IMPORTED = "imported.json"   # in an imported cook's folder only
REQUIRED = ("roast.json", "plan.json")
LOGS = ("readings.jsonl", "events.jsonl", "predictions.jsonl")
ALERTS = NOTICES_FILE         # the kept alerts; a cook from before they were kept has no such file
RAW = "rtl433_raw.jsonl"
NOTES = "notes.txt"          # debrief.NOTES_FILE: the notes typed on the past cooks page, plain text
# Every name a zip may hold, with its largest uncompressed size. A long cook logs a few MB.
MAX_FILE = {MANIFEST: MB // 16, "roast.json": MB // 16, "plan.json": MB // 16,
            "readings.jsonl": 32 * MB, "events.jsonl": 4 * MB, "predictions.jsonl": 32 * MB, RAW: 64 * MB,
            ALERTS: 20 * MB,   # just over notices.COOK_MAX_BYTES, so alerts alone never stop an export
            NOTES: MB // 16}
MAX_TOTAL = 96 * MB
MAX_ZIP = 32 * MB

TEMP_F = (-60, 1000)         # wider than any probe reads; catches junk, not unusual cooks
YEARS = (2020, 2100)
MAX_AHEAD = timedelta(days=2)   # the demo's clock runs ahead, and another PC's may be wrong
MAX_SPAN = timedelta(days=7)    # the engine simulates every minute, so a wrong year would never finish
COOK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
WINDOWS_DEVICE = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)", re.IGNORECASE)


class ArchiveError(ValueError):
    """The cook can't be exported, or the zip can't be imported. The message is for the user."""


class TooLarge(ArchiveError):
    pass


@dataclass(frozen=True)
class Imported:
    cook_id: str
    original_id: str | None   # None when the zip does not say, e.g. one made by hand

    @property
    def message(self) -> str:
        if self.original_id in (None, self.cook_id):
            return f"imported cook {self.cook_id}"
        return f"imported as {self.cook_id}, because there is already a cook {self.original_id}"


def is_imported(store: CookStore, cid: str) -> bool:
    return (store.path(cid) / IMPORTED).exists()


def own_cooks(store: CookStore) -> list[str]:
    """The cooks recorded here, oldest first: the ones "resume the latest" may pick from."""
    return [c for c in store.list_cooks() if not is_imported(store, c)]


# ---------------------------------------------------------------------- strict JSON

def _refuse(text: str) -> Any:
    raise ValueError(f"{text[:20]} is not a usable number")


def _float(text: str) -> float:
    v = float(text)
    return v if abs(v) < float("inf") else _refuse(text)   # 1e999 parses as infinity


def _int(text: str) -> int:
    return int(text) if len(text) <= 18 else _refuse(text)


def _parse(text: str) -> dict[str, Any]:
    """A JSON object with only finite numbers. ValueError for anything else."""
    try:
        d = json.loads(text, parse_constant=_refuse, parse_float=_float, parse_int=_int)
    except json.JSONDecodeError as e:
        raise ValueError(f"not valid JSON ({e.msg})") from None
    except RecursionError:
        raise ValueError("nested too deeply") from None
    if not isinstance(d, dict):
        raise ValueError("expected a JSON object")
    return d


# ---------------------------------------------------------------------- export

def export_name(cid: str) -> str:
    return f"cook-{_portable_id(cid)}.zip"


def _portable_id(cid: str) -> str:
    """The id as another machine will accept it. Only differs for folders renamed by hand."""
    s = re.sub(r"[^A-Za-z0-9_-]+", "-", cid).strip("-_")[:64]
    return s if s and not WINDOWS_DEVICE.fullmatch(s) else "cook"


def _clean_log(name: str, data: bytes) -> bytes:
    """The usable lines. The last one may be half written, during a cook or after a crash; the
    store skips such lines when it loads a cook, so leaving them out loses nothing."""
    out = []
    for line in data.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            _parse(line)
        except ValueError:
            if name != "predictions.jsonl":
                continue
            try:  # a forecast with one NaN in it is still worth keeping
                line = json.dumps(json.loads(line, parse_constant=lambda _: None))
                _parse(line)
            except (ValueError, RecursionError):
                continue
        out.append(line + "\n")
    return "".join(out).encode("utf-8")


def _clean_alerts(data: bytes, now: datetime) -> bytes:
    """The alerts an import will take. One damaged line must not make the whole cook impossible to import, and the
    pages skip nearly all of these anyway (notices._read)."""
    out = []
    for line in data.split(b"\n"):
        try:
            _check_alert(_parse(line.decode("utf-8")), now)
        except (ValueError, KeyError, TypeError, OverflowError):
            continue
        out.append(line + b"\n")
    return b"".join(out)


def _read_object(path: Path) -> bytes:
    """roast.json or plan.json. A live cook in another process may be rewriting it, so try again."""
    for attempt in range(5):
        if attempt:
            time.sleep(0.05)
        try:
            data = path.read_bytes()
            _parse(data.decode("utf-8"))
            return data
        except FileNotFoundError:
            raise ArchiveError(f"this cook has no {path.name}") from None
        except (ValueError, PermissionError) as e:   # a save in another process may be swapping the file in
            problem = e
    raise ArchiveError(f"{path.name} can't be read: {problem}")


def export_cook(store: CookStore, cid: str, raw: bool = False, now: datetime | None = None,
                lock: AbstractContextManager | None = None) -> bytes:
    """The cook as a zip. `lock` is the session's when the cook is live, so no file is caught
    half rewritten; it is held only while the files are read."""
    if cid not in store.list_cooks():   # also keeps "../x" and absolute paths inside the store
        raise FileNotFoundError(f"no cook {cid!r}")
    d = store.path(cid)
    names = [n for n in LOGS + (ALERTS, NOTES) + ((RAW,) if raw else ()) if (d / n).exists()]
    size = sum((d / n).stat().st_size for n in names)
    for n in names:
        if (d / n).stat().st_size > MAX_FILE[n] or size > MAX_TOTAL:
            raise TooLarge("this cook is too big to export" + (" with the raw radio log" if raw else ""))
    with lock or nullcontext():
        files = {n: _read_object(d / n) for n in REQUIRED}
        files |= {n: (d / n).read_bytes() for n in names if n != ALERTS}
    if ALERTS in names:   # has a lock of its own, and is never rewritten: no need to hold up the session for it
        files[ALERTS] = read_bytes(d)
    if raw and RAW not in names:
        files[RAW] = _raw_from_radio_log(store, cid, limit=min(MAX_FILE[RAW], MAX_TOTAL - sum(map(len, files.values()))))
        if len(files[RAW]) > MAX_FILE[RAW] or sum(map(len, files.values())) > MAX_TOTAL:
            raise TooLarge("this cook is too big to export with the raw radio log")
        names.append(RAW)
    now = now or datetime.now().astimezone()
    for n in names:
        if n == NOTES:   # text, not a log; one edited by hand may not be UTF-8, which the import requires
            files[n] = files[n].decode("utf-8", errors="replace").encode("utf-8")
        else:
            files[n] = _clean_alerts(files[n], now) if n == ALERTS else _clean_log(n, files[n])
    files[MANIFEST] = json.dumps({"cook_id": _portable_id(cid), "exported_at": now.isoformat()}, indent=2).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in files.items():
            z.writestr(n, data)
    out = buf.getvalue()
    if len(out) > MAX_ZIP:
        raise TooLarge("this cook is too big to export")
    return out


def _raw_from_radio_log(store: CookStore, cid: str, margin: timedelta = timedelta(minutes=5),
                        limit: int = MAX_FILE[RAW]) -> bytes:
    """The lines of the shared raw radio log (data/radio/) from this cook's first to last record."""
    from .radio import radio_dir, raw_lines_between
    _, _, readings, events = store.load(cid)
    times = [r.t for r in readings] + [e.t for e in events]
    if not times:
        return b""
    out, size = [], 0
    for line in raw_lines_between(radio_dir(store), min(times) - margin, max(times) + margin):
        out.append(line)
        size += len(line)
        if size > limit:   # stop reading a huge shared log as soon as the answer is known
            raise TooLarge("this cook is too big to export with the raw radio log")
    return "".join(out).encode("utf-8")


# ---------------------------------------------------------------------- import

def _check_entries(infos: list[zipfile.ZipInfo]) -> None:
    seen = set()
    for i in infos:
        # zipfile tidies `filename` (cuts it at a NUL, turns \ into / on Windows); the original must match too
        name = i.orig_filename
        if name not in MAX_FILE or i.filename != name:
            raise ArchiveError(f"unexpected file {name[:80]!r}: the zip may only hold a cook's own files, "
                               "not inside a folder")
        if name in seen:
            raise ArchiveError(f"{name} is in the zip twice")
        seen.add(name)
        if i.flag_bits & 0x41:
            raise ArchiveError(f"{name} is encrypted")
        if stat.S_IFMT(i.external_attr >> 16) not in (0, stat.S_IFREG):
            raise ArchiveError(f"{name} is not a plain file")
        if i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ArchiveError(f"{name} uses an unsupported compression")
    for name in REQUIRED:
        if name not in seen:
            raise ArchiveError(f"not a cook: {name} is missing")


def _read_zip(data: bytes) -> dict[str, bytes]:
    if len(data) > MAX_ZIP:
        raise TooLarge(f"the zip is larger than {MAX_ZIP // MB} MB")
    if data.count(b"PK\x01\x02") > 1000:   # zipfile builds an object per entry before we can look
        raise ArchiveError("too many files in the zip")
    files, total = {}, 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            _check_entries(z.infolist())
            for i in z.infolist():
                # Count what really comes out: the sizes in the headers can lie.
                room = min(MAX_FILE[i.filename], MAX_TOTAL - total)
                with z.open(i) as f:
                    b = f.read(room + 1)
                if len(b) > room:
                    raise TooLarge(f"{i.filename} is too large")
                total += len(b)
                files[i.filename] = b
    except ArchiveError:
        raise
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, ValueError) as e:
        raise ArchiveError(f"not a usable zip file: {e}"[:200]) from None
    return files


def _check_time(name: str, t: datetime) -> datetime:
    if t.tzinfo is None:
        raise ValueError(f"{name} has no time zone")
    if not YEARS[0] <= t.year < YEARS[1]:
        raise ValueError(f"{name} has the year {t.year}")
    return t


def _check_past(name: str, t: datetime, now: datetime) -> datetime:
    if _check_time(name, t) > now + MAX_AHEAD:
        raise ValueError(f"{name} is in the future")
    return t


def _check_text(d: dict[str, Any], *names: str) -> None:
    for n in names:
        if n in d and not (isinstance(d[n], str) and len(d[n]) <= 1000):
            raise ValueError(f"{n} must be a short text")


def _check_roast_and_plan(roast_d: dict[str, Any], plan_d: dict[str, Any]) -> None:
    roast, plan = roast_from_dict(roast_d), plan_from_dict(plan_d)
    check_cut(roast.cut)
    check_cook(roast, replace(plan, cookers=()))   # check_cook takes only this computer's cookers; a saved cook may have others
    if plan.profile is not None:
        _check_text(plan_d, "profile")
    _check_text(plan_d.get("cookers") or {}, *(phase.value for phase, _ in plan.cookers))
    if plan.dinner_time is not None:
        _check_time("dinner_time", plan.dinner_time)


def _check_reading(d: dict[str, Any], now: datetime) -> datetime:
    r = reading_from_dict(d)
    check_number("temp_f", d["temp_f"], TEMP_F)
    _check_text(d, "probe_id", "source")
    return _check_past("t", r.t, now)


def _check_event(d: dict[str, Any], now: datetime) -> datetime:
    e = event_from_dict(d)
    if e.oven_setpoint_f is not None:
        check_number("oven_setpoint_f", e.oven_setpoint_f, SETPOINT_F)
    _check_text(d, "note")
    return _check_past("t", e.t, now)


def _check_prediction(d: dict[str, Any], now: datetime) -> datetime:
    Status(d["status"])
    for k in ("pull_time", "pull_time_lo", "pull_time_hi", "dinner_ready_time"):
        if d.get(k) is not None:
            _check_time(k, datetime.fromisoformat(d[k]))
    for k, kind in (("fitted_params", dict), ("notes", list), ("core_forecast", list), ("profile", list)):
        if not isinstance(d.get(k, kind()), kind):
            raise ValueError(f"{k} is not a {kind.__name__}")
    return _check_past("computed_at", datetime.fromisoformat(d["computed_at"]), now)


def _check_alert(d: dict[str, Any], now: datetime) -> datetime:
    """One kept alert, as notices.record writes it. Its `cook_id` may be any short text: readers go by the folder."""
    if d["level"] not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}")
    if not (isinstance(d["text"], str) and d["text"].strip() and len(d["text"]) <= MAX_TEXT):
        raise ValueError(f"text must be 1 to {MAX_TEXT} characters")
    _check_text(d, "id", "pull_alarm", *(k for k in ("cook_id", "cook_name") if d.get(k) is not None))
    return _check_past("t", datetime.fromisoformat(d["t"]), now)


CHECKS = {"readings.jsonl": _check_reading, "events.jsonl": _check_event, "predictions.jsonl": _check_prediction,
          ALERTS: _check_alert}
# Not part of the cook's time span: an old cook opened again predicts again, and can raise alerts again.
NOT_IN_SPAN = ("predictions.jsonl", ALERTS)


def _check_contents(files: dict[str, bytes], now: datetime) -> tuple[str | None, datetime]:
    """(original cook id, when the cook began). ArchiveError unless the store and the engine can use it all."""
    where = ""
    times: list[datetime] = []
    try:
        text = {}
        for where, b in files.items():
            text[where] = b.decode("utf-8")
        objects = {}
        for where in (MANIFEST, *REQUIRED):
            objects[where] = _parse(text[where]) if where in text else {}
        where = "roast.json and plan.json"
        _check_roast_and_plan(*(objects[n] for n in REQUIRED))
        where = MANIFEST
        original = objects[MANIFEST].get("cook_id")
        if original is not None and not (isinstance(original, str) and COOK_ID.fullmatch(original)
                                         and not WINDOWS_DEVICE.fullmatch(original)):
            raise ValueError("cook_id is not a cook id")
        for name in (*LOGS, ALERTS, RAW):
            first = last = None
            log = text.get(name, "")
            # split as the readers do: the store at any line break, notices only at \n (its text may hold a U+2028)
            for n, line in enumerate(log.split("\n") if name == ALERTS else log.splitlines(), 1):
                where = f"{name} line {n}"
                if not line.strip():
                    continue
                d = _parse(line)
                if name in CHECKS:
                    t = CHECKS[name](d, now)
                    first, last = min(first or t, t), max(last or t, t)
            if first and last and name not in NOT_IN_SPAN:
                times += [first, last]
        where = "readings.jsonl and events.jsonl"
        if times and max(times) - min(times) > MAX_SPAN:
            raise ValueError(f"the cook is longer than {MAX_SPAN.days} days")
    except KeyError as e:
        raise ArchiveError(f"{where}: {e} is missing"[:200]) from None
    except (ValueError, TypeError, AttributeError, OverflowError) as e:
        raise ArchiveError(f"{where}: {e}"[:200]) from None
    return original, min(times, default=now)


def _move_into_place(store: CookStore, src: Path, wanted: str) -> str:
    """Rename src to a free cook id. Renaming never replaces a cook, even one made a moment ago."""
    tries = 0
    while True:
        cid, i = wanted, 2
        while os.path.lexists(store.path(cid)):
            cid, i = f"{wanted}-{i}", i + 1
        try:
            os.rename(src, store.path(cid))
            return cid
        except OSError:   # the id was just taken, or a virus scanner has a file open
            tries += 1
            if tries == 10:
                raise
            time.sleep(0.1)


def import_cook(store: CookStore, data: bytes, now: datetime | None = None) -> Imported:
    """Add the cook in a zip to the store, under a new id if its own is taken."""
    now = now or datetime.now().astimezone()
    files = _read_zip(data)
    original, began = _check_contents(files, now)
    files.pop(MANIFEST, None)
    files[IMPORTED] = json.dumps({"original_id": original, "imported_at": now.isoformat()}, indent=2).encode()
    # list_cooks wants roast.json directly in a cook's folder, so it never sees this one.
    tmp = store.root / f".import-{secrets.token_hex(6)}"
    try:
        cook = tmp / "cook"
        cook.mkdir(parents=True)
        for name in (*REQUIRED, *LOGS, ALERTS, RAW, NOTES, IMPORTED):
            if name in files or name in LOGS:
                (cook / name).write_bytes(files.get(name, b""))
        return Imported(_move_into_place(store, cook, original or store.new_cook_id(began, "imported")), original)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------- command line

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m roastcmd.archive", description="Copy a cook to another machine")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export", help="write a cook to a zip")
    ex.add_argument("cook_id")
    ex.add_argument("-o", "--out", help="zip to write (default: cook-<COOK_ID>.zip here)")
    ex.add_argument("--raw", action="store_true",
                    help="include the raw radio log: every nearby thermometer heard during the cook, "
                         "not only yours, with their ids")
    im = sub.add_parser("import", help="add a cook from a zip")
    im.add_argument("file")
    for p in (ex, im):
        p.add_argument("--data", help="cooks directory (default: data/cooks)")
    a = ap.parse_args(argv)
    store = CookStore(a.data)
    try:
        if a.cmd == "export":
            data = export_cook(store, a.cook_id, raw=a.raw)
            out = Path(a.out or export_name(a.cook_id))
            with open(out, "xb") as f:   # never replaces a file
                f.write(data)
            print(f"wrote {out}")
        else:
            with open(a.file, "rb") as f:
                print(import_cook(store, f.read(MAX_ZIP + 1)).message)
    except (ArchiveError, OSError) as e:
        print(f"{a.cmd} failed: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
