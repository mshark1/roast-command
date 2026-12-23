"""Record a timed test of two ovens at once, guided from a phone. (Spike for #135.)

    python scripts/oven_run.py --out DATA_DIR/calibration [--input RAW.jsonl]

Shows the next step when it is due; one tap stamps it. Writes, for each oven, the log and events files that
``roastcmd.cooker_profile.load_run`` reads. The TP-08S has probe 1 in the top oven and probe 2 in the bottom one; the
TP-07S, if its probe is plugged in, sits beside probe 1 as a check and gets its own file. Close Roast Command first:
only one program can use the radio.
"""
from __future__ import annotations

import argparse
import html
import json
import secrets
import sys
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from roastcmd.ingest.rtl433 import ProbeAssignment, ProbeMap, Rtl433Source, setup_logging  # noqa: E402
from roastcmd.models import ProbeRole, Reading  # noqa: E402

PROBES = {"top": ("Thermopro-TP12", 1), "bottom": ("Thermopro-TP12", 2), "top-check": ("Thermopro-TP11", 1)}


def step(gap: float, oven: str, kind: str, sp: float | None = None) -> dict:
    text = {"setpoint": f"Set the {oven.upper()} oven to {sp:.0f} F" if sp else "", "door": f"Open the {oven.upper()} door",
            "close": f"Close the {oven.upper()} door", "off": f"Turn the {oven.upper()} oven OFF",
            "end": "Finished: you can stop"}[kind]
    return {"gap": gap, "oven": oven, "kind": kind, "setpoint_f": sp, "text": text}


# Minutes after the step before. The ovens never change together, so heat leaking from one shows in the other's readings.
STEPS = [step(0, "top", "setpoint", 225), step(10, "bottom", "setpoint", 225),
         step(20, "top", "setpoint", 350), step(10, "bottom", "setpoint", 350),
         step(20, "top", "setpoint", 325), step(10, "bottom", "setpoint", 325),
         step(10, "top", "setpoint", 375), step(10, "bottom", "setpoint", 375),
         step(15, "top", "door"), step(0.5, "top", "close"), step(5, "bottom", "door"), step(0.5, "bottom", "close"),
         step(10, "top", "off"), step(0, "bottom", "off"), step(20, "both", "end")]


class Recorder:
    def __init__(self, out: Path, stamp: str):
        self.out, self.stamp = out, stamp
        self.done: list[dict] = []                 # {"t": datetime, "step": index}
        self.last: dict[str, Reading] = {}
        self.lock = threading.Lock()
        out.mkdir(parents=True, exist_ok=True)

    def path(self, name: str, kind: str = "") -> Path:
        return self.out / f"oven-cal_{self.stamp}_{name}{kind}.jsonl"

    def reading(self, r: Reading) -> None:
        with self.lock:
            self.last[r.probe_id] = r
            row = {"t": r.t.isoformat(), "probe_id": r.probe_id, "role": "ambient", "temp_f": round(r.temp_f, 2),
                   "source": r.source}
            with open(self.path(r.probe_id), "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")

    def press(self, index: int, now: datetime) -> bool:
        """Stamp a step. False if it is not the next one (a double tap, or a stale page)."""
        with self.lock:
            if index != len(self.done) or index >= len(STEPS):
                return False
            self.done.append({"t": now, "step": index})
            self._save()
            return True

    def undo(self, count: int) -> bool:
        with self.lock:
            if not self.done or count != len(self.done):
                return False
            self.done.pop()
            self._save()
            return True

    def note(self, text: str, now: datetime) -> None:
        with self.lock, open(self.path("notes"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": now.isoformat(), "text": text[:500]}) + "\n")

    def due(self) -> datetime | None:
        if not self.done or len(self.done) >= len(STEPS):
            return None
        return self.done[-1]["t"] + timedelta(minutes=STEPS[len(self.done)]["gap"])

    def _save(self) -> None:
        for oven in ("top", "bottom"):
            rows = [{"t": d["t"].isoformat(), **{k: STEPS[d["step"]][k] for k in ("kind", "setpoint_f", "text")}}
                    for d in self.done if STEPS[d["step"]]["oven"] == oven]
            # with_suffix() in load_run looks for <log>.events.jsonl
            self.path(oven, ".events").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def page(rec: Recorder, key: str, now: datetime) -> str:
    with rec.lock:
        n, due, last = len(rec.done), rec.due(), dict(rec.last)
        done = [(d["t"], STEPS[d["step"]]["text"]) for d in rec.done]
    cards = ""
    for name in PROBES:
        r = last.get(name)
        age = None if r is None else (now - r.t).total_seconds()
        value = "no reading" if r is None else f"{r.temp_f:.0f} F"
        bad = age is None or age > 60
        cards += (f'<div class="card{" bad" if bad else ""}"><b>{name}</b><span>{value}</span>'
                  f'<small>{"" if age is None else f"{age:.0f} s ago"}</small></div>')
    if n < len(STEPS):
        wait = 0 if due is None else (due - now).total_seconds()
        when = "Press when you do it" if wait <= 0 else f"in {int(wait // 60)}:{int(wait % 60):02d}"
        main = (f'<p class="when">{when}</p><h1>{html.escape(STEPS[n]["text"])}</h1>'
                f'<form method="post" action="/press"><input type="hidden" name="n" value="{n}">'
                f'<input type="hidden" name="k" value="{key}"><button class="go{"" if wait <= 0 else " early"}">Done just now</button></form>')
    else:
        main = "<h1>All steps done. Thank you!</h1>"
    todo = "".join(f"<li>{html.escape(s['text'])} <small>+{s['gap']:g} min</small></li>" for s in STEPS[n + 1:])
    past = "".join(f"<li>{t:%H:%M:%S} {html.escape(x)}</li>" for t, x in reversed(done))
    undo = (f'<form method="post" action="/undo"><input type="hidden" name="n" value="{n}"><input type="hidden" name="k" '
            f'value="{key}"><button>Undo last step</button></form>') if n else ""
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Oven test</title><style>
body{{font:18px system-ui;max-width:34rem;margin:auto;padding:1rem;background:#161412;color:#f3ece4}}
.cards{{display:flex;gap:.5rem}}.card{{flex:1;background:#2a2521;border-radius:.6rem;padding:.6rem}}
.card span{{display:block;font-size:1.5rem}}.bad{{outline:2px solid #e07a4f}}small{{color:#c4b7aa}}
h1{{font-size:1.8rem;margin:.2rem 0 1rem}}.when{{margin:1.2rem 0 0;color:#ffc48a}}
button{{font:inherit;padding:.8rem 1rem;border:0;border-radius:.6rem;background:#4a423b;color:inherit}}
.go{{width:100%;font-size:1.4rem;padding:1.2rem;background:#c8501e;color:#fff}}.early{{background:#6b5a4d}}
input[type=text]{{font:inherit;padding:.7rem;width:60%;border-radius:.6rem;border:1px solid #6b5a4d;background:#221e1b;color:inherit}}
</style><div id="live"><div class="cards">{cards}</div>{main}</div>
<form method="post" action="/note"><input type="hidden" name="k" value="{key}">
<input type="text" name="text" aria-label="Note" placeholder="Note anything odd"> <button>Save note</button></form>
<h2>Done</h2>{undo}<ul>{past}</ul><h2>Later</h2><ul>{todo}</ul>
<script>let held=0;addEventListener("pointerdown",()=>held=1);
for(const e of ["pointerup","pointercancel"])addEventListener(e,()=>setTimeout(()=>held=0,500));
setInterval(async()=>{{if(held)return;try{{const r=await fetch(location.href);if(!r.ok)throw 0;
const d=new DOMParser().parseFromString(await r.text(),"text/html");if(held)return;
document.getElementById("live").replaceWith(d.getElementById("live"))}}catch(e){{
document.getElementById("live").style.opacity=.4}}}},2000)</script></html>"""


def handler(rec: Recorder, key: str):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlparse(self.path)
            if url.path != "/" or not secrets.compare_digest(parse_qs(url.query).get("k", [""])[0].encode(), key.encode()):
                return self.send_error(404)
            body = page(rec, key, datetime.now().astimezone()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            now = datetime.now().astimezone()
            size = min(int(self.headers.get("Content-Length") or 0), 4096)
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(size).decode("utf-8", "replace")).items()}
            if not secrets.compare_digest(form.get("k", "").encode(), key.encode()):
                return self.send_error(404)
            n = int(form["n"]) if form.get("n", "").isdigit() else -1
            if self.path == "/press":
                rec.press(n, now)
            elif self.path == "/undo":
                rec.undo(n)
            elif self.path == "/note" and form.get("text"):
                rec.note(form["text"], now)
            self.send_response(303)
            self.send_header("Location", f"/?k={key}")
            self.end_headers()

        def log_message(self, *args):
            pass
    return Handler


def main() -> None:
    from roastcmd.server.__main__ import lan_ip
    from roastcmd.server.launch import keep_awake

    ap = argparse.ArgumentParser(description="Record a guided test of two ovens at once (#135).")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--exe", default=r"C:\rtl_433\rtl_433.exe")
    ap.add_argument("--input", help="replay raw rtl_433 lines instead of using the radio")
    ap.add_argument("--port", type=int, default=8434)
    args = ap.parse_args()
    setup_logging()
    rec = Recorder(args.out, datetime.now().strftime("%Y-%m-%d_%H%M%S"))
    # Any device id: new batteries change it, and a wrong-id drop would lose the run.
    probes = ProbeMap(ProbeAssignment(model, None, n, name, ProbeRole.AMBIENT) for name, (model, n) in PROBES.items())
    source = Rtl433Source(probes, exe=args.exe, input_path=args.input, raw_log_path=rec.path("raw"))
    key = secrets.token_urlsafe(6)
    server = ThreadingHTTPServer(("0.0.0.0", args.port), handler(rec, key))
    source.start(rec.reading)
    print(f"Open on your phone: http://{lan_ip()}:{args.port}/?k={key}\nThis PC:            http://localhost:{args.port}/?k={key}"
          f"\nWriting {rec.path('*')}", flush=True)
    try:
        with keep_awake():
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        source.stop()


if __name__ == "__main__":
    main()
