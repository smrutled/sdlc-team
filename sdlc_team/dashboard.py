"""Local, read-only view of runner progress. No directory or raw artifact server."""
import hashlib
import json
import math
import re
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .common import Blocked, read_json
from .report import check_plan_files, run_report
from .saved_plans import PLAN_ID


ASSETS = Path(__file__).with_name("dashboard_assets")
MIME = {"": "text/html", "dashboard.css": "text/css", "dashboard.js": "text/javascript"}
BAD_DATA = (Blocked, ValueError, OSError, KeyError, TypeError, AttributeError, IndexError, RecursionError, OverflowError)


def _text(value, limit=300):
    if not isinstance(value, str):
        return ""
    return value[:limit]


def _strings(items, limit=30):
    return [_text(s, 180) for s in items[:limit]] if isinstance(items, list) else []


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 8_000_000:
        raise Blocked("Unreadable progress data")
    data = read_json(path)
    if not isinstance(data, dict):
        raise Blocked("Invalid progress data")
    return data


def _check(check):
    tests = check.get("tests", {})
    cases = check.get("qa_results", [])
    log = _text(check.get("log"))
    seconds = check.get("seconds")
    return {
        "name": _text(check["name"]), "status": _text(check["status"]),
        "seconds": seconds if type(seconds) in (int, float) and math.isfinite(seconds) else None,
        "exit": check.get("exit_code") if type(check.get("exit_code")) is int else None,
        "detail": _text(check.get("detail"), 600),
        "log": log if re.fullmatch(r"proof-\d+/check-\d+\.log", log) else "",
        "passed": len(tests["passed"]) if tests else None,
        "failed": len(tests["failed"]) if tests else None,
        "failed_names": _strings(tests.get("failed")),
        "qa_total": len(cases), "qa_failed": [_text(c["id"]) for c in cases if c["matched"] is not True],
    }


def _round(record, number):
    return {"number": number, "commit": _text(record.get("commit"), 12),
            "checks": [_check(c) for c in record.get("checks", [])[:12]],
            "current": _text(record.get("current")), "interrupted": record.get("interrupted") is True,
            "review": _text(record.get("verdict")),
            "mutations": [{"name": _text(m["name"]), "status": _text(m["status"]),
                           "detected_by": _strings(m.get("detected_by"))}
                          for m in record.get("mutations", [])[:6]]}


def _batch(folder, board):
    batch = board.get("batch")
    if not batch:
        return None
    if (batch["id"] != folder.parent.name or type(batch["number"]) is not int
            or batch["phase"] not in ("plan", "execute") or not isinstance(board["issues"], list)):
        raise Blocked("Invalid batch record")
    return {"number": batch["number"], "phase": batch["phase"],
            "team": batch["team"] if type(batch["team"]) is int else None,
            "overlaps": _strings(batch["overlaps"]),
            "issues": [{k: _text(issue.get(k)) for k in ("ticket_id", "ticket_source", "title")}
                       for issue in board["issues"]]}


def _overview(folder, board, stamp, run_id):
    if not isinstance(board["status"], str) or not isinstance(board["tickets"], dict):
        raise Blocked("Invalid board")
    if board["status"] == "planned":
        if ("baseline" in board or "in_progress" in board or board.get("attempts") or board.get("candidate")
                or any(t["state"] != "todo" for t in board["tickets"].values())):
            raise Blocked("Conflicting plan and execution records")
    # Some older boards only stored the goal in the saved plan.
    if not board.get("goal") and (folder / "plan.json").exists():
        try:
            board["goal"] = _read(folder / "plan.json")["job"]["goal"]
        except BAD_DATA:
            pass
    return {"id": run_id,
            "updated": stamp // 1_000_000, "run": folder.name,
            "batch": _batch(folder, board),
            **{key: _text(board.get(key)) for key in
               ("project", "ticket_id", "ticket_source", "goal", "status", "sample")}}


def _plan_preview(root, folder, board):
    if board["status"] != "planned":
        return None
    batch = board.get("batch")
    directory = folder.parent if batch else folder
    try:
        plan = _read(folder / "plan.json")
        check_plan_files(folder, board)
        paths = list(dict.fromkeys(path for task in plan["tasks"] for path in task["write"]))
    except BAD_DATA:
        return None
    can_copy = (directory.parent == root and PLAN_ID.fullmatch(directory.name)
                and (root / ".inputs" / (directory.name + ".local.json")).is_file()
                and board.get("plan_sha256") and board.get("summary_sha256")
                and (not batch or (batch["phase"] == "plan" and batch["number"] > 0
                                   and folder.name == f"{directory.name}-{batch['number']:04d}")))
    return {"id": directory.name if can_copy else "", "files": _strings(paths, 10), "count": len(paths)}


def _details(folder, board):
    rounds = [_round(board["baseline"], 0)] if board.get("baseline") else []
    rounds.extend(_round(item, i) for i, item in enumerate(board.get("attempts", []), 1))
    if active := board.get("in_progress"):
        rounds.append(_round(active, int(active["attempt"])))
    tickets = []
    for key, t in board["tickets"].items():
        role = _text(t.get("role"))
        tickets.append({"id": _text(key), "title": _text(t.get("title")), "state": _text(t["state"]),
                        "role": role, "depends_on": _strings(t.get("depends_on")),
                        "commit": _text(t.get("commit"), 12), "reused": t.get("reused_draft") is True,
                        "model": _text(board.get("role_models", {}).get(role, board.get("model"))),
                        "error": _text(t.get("error"), 600)})
    return {"folder": str(folder), "rounds": rounds, "tickets": tickets,
            "branch": _text(board.get("branch")),
            "base": _text(board.get("base"), 12), "candidate": _text(board.get("candidate"), 12),
            "checks": _strings(board.get("planned_checks")), "error": _text(board.get("error"), 900),
            "questions": _strings(board.get("questions")), "blocked_during": _text(board.get("blocked_during")),
            "model": _text(board.get("model")), "provider": _text(board.get("provider"))}


def _folders(root):
    if not root.exists():
        return
    for folder in root.iterdir():
        if folder.is_symlink() or folder.is_junction() or not folder.is_dir():
            continue
        if (folder / "board.json").is_file():
            yield folder
        else:
            for child in folder.iterdir():
                if (not child.is_symlink() and not child.is_junction() and child.is_dir()
                        and (child / "board.json").is_file()):
                    yield child


def snapshot(root, selected="", *, recheck=False):
    """Only accept an opaque identifier obtained from the current runs directory."""
    records = []
    skipped = 0
    for folder in _folders(root):
        path = folder / "board.json"
        try:
            stamp = path.stat().st_mtime_ns
            records.append((stamp, folder))
        except OSError:
            skipped += 1
    rows = []
    detail = None
    batch_dir = None
    siblings = {}
    for stamp, folder in sorted(records, reverse=True):
        key = hashlib.sha256(str(folder).encode()).hexdigest()[:24]
        if recheck and key != selected:
            continue
        if len(rows) >= 30:
            if not selected or detail:
                break
            if key != selected:
                continue
        try:
            board = _read(folder / "board.json")
            row = _overview(folder, board, stamp, key)
            row["group"] = folder.parent.name if folder.parent != root else ""
            if key == selected or (not selected and not rows):
                if recheck:
                    if board["status"] != "ready_for_human_review":
                        raise Blocked("This run has no completed handoff")
                    report = run_report(folder)
                    return {"verified": report["evidence_checked"] is True, "candidate": report["candidate"][:12],
                            "unreported": _strings(report.get("declared_test_names", {}).get("absent_from_ctest_reports"))}
                detail = {**row, **_details(folder, board)}
                detail["plan"] = _plan_preview(root, folder, board)
                if row["batch"]:
                    batch_dir = folder.parent
            if row["batch"]:
                siblings[folder] = row
            rows.append(row)
        except BAD_DATA:
            if recheck:
                return {"verified": False}
            skipped += 1
    if recheck:
        return {"verified": False}
    if batch_dir:
        # An active batch may exceed the recent-history limit. Never follow paths supplied in a board.
        for stamp, folder in records:
            if folder.parent != batch_dir or folder in siblings:
                continue
            try:
                key = hashlib.sha256(str(folder).encode()).hexdigest()[:24]
                row = _overview(folder, _read(folder / "board.json"), stamp, key)
                if row["batch"]:
                    siblings[folder] = row
            except BAD_DATA:
                skipped += 1
        detail["peers"] = sorted((row for folder, row in siblings.items() if folder.parent == batch_dir),
                                 key=lambda row: row["batch"]["number"])
    return {"runs": rows, "selected": detail, "skipped": skipped}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Do not print the session URL on each poll.

    def respond(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "base-uri 'none'; object-src 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if (self.headers.get("Host") != self.server.host or not self.path.startswith(self.server.prefix)
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            return self.respond(404, "text/plain", b"Not found")
        route = self.path[len(self.server.prefix):]
        if route in MIME:
            return self.respond(200, MIME[route], self.server.assets[route])
        if re.fullmatch(r"state|(?:state|evidence)/[0-9a-f]{24}", route):
            try:
                data = snapshot(self.server.root, route.partition("/")[2], recheck=route.startswith("evidence/"))
                body = json.dumps(data, allow_nan=False).encode()
            except BAD_DATA:
                return self.respond(503, "text/plain", b"Cannot read run data")
            return self.respond(200, "application/json", body)
        self.respond(404, "text/plain", b"Not found")


class Dashboard(ThreadingHTTPServer):
    def __init__(self, root, port=0):
        self.root = root.resolve()
        self.assets = {name: (ASSETS / (name or "index.html")).read_bytes() for name in MIME}
        super().__init__(("127.0.0.1", port), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.prefix = f"/{secrets.token_urlsafe(24)}/"
        self.url = "http://" + self.host + self.prefix


def serve(root, port, open_browser):
    if not 0 <= port <= 65535:
        raise Blocked("Use a port between 0 and 65535")
    with Dashboard(root, port) as server:
        print(f"SDLC Team dashboard · {server.url}\nWatching {server.root}\nPress Ctrl+C to stop.", flush=True)
        if open_browser:
            webbrowser.open(server.url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
