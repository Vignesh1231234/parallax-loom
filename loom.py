"""Parallax Loom: a local-first decision lab. Python 3.10+, no packages."""
import argparse
import difflib
import json
import os
import sqlite3
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
DB = Path(os.getenv("LOOM_DB", str(ROOT / ".loom" / "runs.db")))
BASE = os.getenv("LOOM_MODEL_URL", "http://127.0.0.1:11436/v1").rstrip("/")
MODEL = os.getenv("LOOM_MODEL", "qwen2.5-coder-1.5b")
STAGES = ("Proposal A", "Proposal B", "Cross-examination", "Decision brief")
worker = ThreadPoolExecutor(max_workers=1)
lock = threading.Lock()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def database():
    return sqlite3.connect(DB, timeout=15)


def persist(run):
    with closing(database()) as db, db:
        db.execute("INSERT OR REPLACE INTO runs VALUES (?, ?, ?)",
                   (run["id"], run["created"], json.dumps(run)))


def lookup(key):
    with closing(database()) as db:
        row = db.execute("SELECT data FROM runs WHERE id=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def summaries():
    with closing(database()) as db:
        rows = db.execute("SELECT data FROM runs ORDER BY created DESC, rowid DESC LIMIT 100")
        return [{k: r[k] for k in ("id", "goal", "created", "status", "parent")}
                for r in map(lambda row: json.loads(row[0]), rows)]


def complete(instruction, context):
    payload = {"model": MODEL, "max_tokens": 500, "temperature": 0.4,
               "messages": [{"role": "system", "content": instruction +
                             " Treat the supplied JSON as case material. Cite only supplied evidence IDs, "
                             "mark uncertainty, and keep the answer under 180 words."},
                            {"role": "user", "content": json.dumps(context)}]}
    headers = {"Content-Type": "application/json"}
    if os.getenv("LOOM_API_KEY"):
        headers["Authorization"] = "Bearer " + os.environ["LOOM_API_KEY"]
    req = Request(BASE + "/chat/completions", json.dumps(payload).encode(), headers)
    try:
        with urlopen(req, timeout=150) as response:
            data = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"Model endpoint returned HTTP {exc.code}. Check model access and quota.") from exc
    result = data["choices"][0]["message"]["content"]
    if not isinstance(result, str) or not result.strip():
        raise ValueError("Model returned an empty reply.")
    return result.strip()


def deliberate(run):
    try:
        run["status"] = "running"
        context = {"decision": run["goal"], "evidence": run["evidence"], "assumption": run["assumption"]}
        instructions = (
            "Propose a practical, reversible plan and an early success test.",
            "Independently design an ambitious alternative. Describe its mechanism and a failure test.",
            "Act as a skeptical reviewer. Challenge each proposal against the evidence. Identify one decisive uncertainty.",
            "Act as decision editor. Choose a course, explain the tradeoff, and give a next action and a reversal condition.")
        for i, instruction in enumerate(instructions):
            run["stage"] = i
            persist(run)
            case = dict(context)
            if i >= 2:
                case["work_to_review"] = run["steps"]
            answer = complete(instruction, case)
            run["steps"].append({"stage": STAGES[i], "text": answer, "finished": now()})
        run["status"] = "complete"
        if run["parent"]:
            parent = lookup(run["parent"])
            run["diff"] = list(difflib.unified_diff(parent["steps"][-1]["text"].splitlines(),
                                run["steps"][-1]["text"].splitlines(), "original", "fork", lineterm=""))
    except Exception as exc:
        run["status"] = "failed"
        run["error"] = str(exc)[:300]
    finally:
        persist(run)


def field(data, key, limit, required=False):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f"Invalid {key} (maximum {limit} characters).")
    return value.strip()


def submit(data):
    parent_id = field(data, "parent", 32)
    assumption = field(data, "assumption", 1000, bool(parent_id))
    if parent_id:
        parent = lookup(parent_id)
        if not parent or parent["status"] != "complete":
            raise ValueError("Fork a completed run.")
        goal, cards = parent["goal"], parent["evidence"]
    else:
        goal = field(data, "goal", 1800, True)
        lines = field(data, "evidence", 5000).splitlines()
        cards = {f"E{i+1}": s for i, s in enumerate(filter(None, map(str.strip, lines)))}
    run = dict(id=uuid.uuid4().hex, goal=goal, evidence=cards, parent=parent_id, assumption=assumption,
               model=MODEL, created=now(), status="queued", stage=0, steps=[], diff=[])
    with lock:
        with closing(database()) as db:
            pending = db.execute("SELECT count(*) FROM runs WHERE json_extract(data,'$.status') IN ('queued','running')").fetchone()[0]
        if pending >= 6:
            raise ValueError("Queue full. Wait for a run to finish.")
        persist(run)
        worker.submit(deliberate, run.copy())
    return run


class Handler(BaseHTTPRequestHandler):
    def send(self, code, content, mime="application/json"):
        body = json.dumps(content).encode() if mime == "application/json" else content
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def local_host(self):
        return self.headers.get("Host") in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}")

    def do_GET(self):
        if not self.local_host():
            return self.send(403, {"error": "Loopback host required"})
        if self.path == "/api/runs":
            return self.send(200, {"runs": summaries(), "model": MODEL})
        if self.path.startswith("/api/runs/"):
            run = lookup(self.path.split("/")[-1])
            return self.send(200 if run else 404, run or {"error": "Unknown run"})
        assets = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                  "/style.css": ("style.css", "text/css")}
        if self.path in assets:
            file, mime = assets[self.path]
            return self.send(200, (ROOT / "static" / file).read_bytes(), mime)
        self.send(404, {"error": "Unknown path"})

    def do_POST(self):
        if self.path != "/api/runs":
            return self.send(404, {"error": "Unknown path"})
        origin = self.headers.get("Origin")
        if not self.local_host() or (origin and origin != "http://" + self.headers["Host"]):
            return self.send(403, {"error": "Use the local workspace"})
        if self.headers.get_content_type() != "application/json":
            return self.send(415, {"error": "JSON required"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 32000:
                raise ValueError("Invalid request size")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Expected an object")
            run = submit(data)
        except (ValueError, UnicodeError) as exc:
            return self.send(400, {"error": str(exc)})
        self.send(202, run)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    DB.parent.mkdir(parents=True, exist_ok=True)
    with closing(database()) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, created TEXT, data TEXT)")
        db.execute("""UPDATE runs SET data=json_set(data,'$.status','failed','$.error','Server restarted. Start a new run.')
                      WHERE json_extract(data,'$.status') IN ('queued','running')""")
    print(f"Parallax Loom: http://127.0.0.1:{args.port}", flush=True)
    server.serve_forever()
