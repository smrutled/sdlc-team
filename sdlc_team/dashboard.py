"""Local, read-only view of runner progress. No directory or raw artifact server."""
import hashlib
import json
import math
import re
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Lock
from time import monotonic

from .common import Blocked, read_json
from .delivery import delivery
from .report import check_plan_files, run_report
from .saved_plans import PLAN_ID
from .sessions import summaries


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
    active = board.get("in_progress") or {}
    working = [_text(t.get("title") or name, 120) for name, t in board["tickets"].items()
               if t.get("state") == "working"]
    try:
        outcome = delivery(folder, board)
    except BAD_DATA:
        outcome = {"status": "invalid"}
    return {"id": run_id, "plan_id": _text(board.get("plan_id")),
            "combined_ids": [_text(i.get("ticket_id"), 70) for i in board.get("issues", [])
                             if board.get("combination") and isinstance(i, dict)],
            "current": _text(active.get("current"), 120) or " · ".join(working[:2]),
            "updated": stamp // 1_000_000, "run": folder.name,
            "batch": _batch(folder, board),
            **{key: _text(board.get(key)) for key in
               ("project", "ticket_id", "ticket_source", "goal", "status", "sample")}, **outcome}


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
    combined = board.get("combination")
    sources = []
    if combined and PLAN_ID.fullmatch(combined["execution"]):
        sources = [{"number": s["number"], "candidate": _text(s.get("candidate"), 12)}
                   for s in combined["items"] if type(s["number"]) is int]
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
    events = [{"at": event["at"], "kind": event["kind"], "name": _text(event.get("name"), 180),
               "state": _text(event.get("state"), 60)}
              for event in board.get("activity", [])[-80:] if isinstance(event, dict)
              and event.get("kind") in ("stage", "task", "check", "review")
              and type(event.get("at")) is int and 0 < event["at"] < 10**14]
    return {"folder": str(folder), "rounds": rounds, "tickets": tickets, "activity": events,
            "sessions": summaries(folder, board),
            "verification_gaps": [_text(gap, 8400) for gap in board.get("verification_gaps", [])[:12]],
            "combined": sources,
            "started": board.get("started_at") if type(board.get("started_at")) is int else None,
            "branch": _text(board.get("branch")),
            "review_head": _text(board.get("candidate"), 65) if board.get("status") == "ready_for_human_review" else "",
            "base": _text(board.get("base"), 12), "candidate": _text(board.get("candidate"), 12),
            "checks": _strings(board.get("planned_checks")), "error": _text(board.get("error"), 900),
            "questions": _strings(board.get("questions")), "blocked_during": _text(board.get("blocked_during")),
            "model": _text(board.get("model")), "provider": _text(board.get("provider"))}


def _folders(root):
    if not root.exists():
        return
    for folder in root.iterdir():
        try:
            if folder.name == ".inputs" or folder.is_symlink() or folder.is_junction() or not folder.is_dir():
                continue
            if (folder / "board.json").is_file():
                yield folder
            else:
                for child in folder.iterdir():
                    if (not child.is_symlink() and not child.is_junction() and child.is_dir()
                            and (child / "board.json").is_file()):
                        yield child
        except OSError:
            # A concurrent board replacement can briefly deny access on Windows.
            continue


def snapshot(root, selected="", *, recheck=False, changes=False):
    """Only accept an opaque identifier obtained from the current runs directory."""
    recheck = recheck or changes
    records = []
    skipped = 0
    for folder in _folders(root):
        path = folder / "board.json"
        try:
            stamp = path.stat().st_mtime_ns
            if (folder / "merge.json").exists():
                stamp = max(stamp, (folder / "merge.json").stat().st_mtime_ns)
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
                    report = run_report(folder, include_diff=True) if changes else run_report(folder)
                    if report["evidence_checked"] is not True or report["candidate"] != board["candidate"]:
                        return {"verified": False}
                    result = {"verified": True, "candidate": report["candidate"][:12], "commit": report["candidate"],
                              "merged": "merge" in report,
                              "unreported": _strings(report.get("declared_test_names", {}).get("absent_from_ctest_reports"))}
                    if changes:
                        result["diff"] = report["diff"]
                    return result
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
        if detail["batch"]["phase"] == "plan" and PLAN_ID.fullmatch(batch_dir.name):
            # Follow explicit links even when the execution has scrolled out of recent runs.
            linked = {}
            for _, folder in sorted(records, reverse=True):
                if folder.parent in (root, batch_dir) or not folder.name.startswith(folder.parent.name + "-"):
                    continue
                try:
                    board = _read(folder / "board.json")
                    batch = board.get("batch")
                    if (board.get("plan_id") == batch_dir.name and isinstance(batch, dict)
                            and batch.get("phase") == "execute" and type(batch.get("number")) is int):
                        linked.setdefault(batch["number"], hashlib.sha256(str(folder).encode()).hexdigest()[:24])
                except BAD_DATA:
                    continue
            for folder, peer in siblings.items():
                if folder.parent != batch_dir:
                    continue
                peer["execution"] = linked.get(peer["batch"]["number"])
                if peer["status"] == "planned" and not peer["execution"]:
                    try:
                        preview = _plan_preview(root, folder, _read(folder / "board.json"))
                        if preview and preview["id"]:
                            peer["selectable"] = True
                            detail["approval_id"] = preview["id"]
                    except BAD_DATA:
                        continue
        if (detail["batch"]["phase"] == "execute" and PLAN_ID.fullmatch(batch_dir.name)
                and PLAN_ID.fullmatch(detail["plan_id"]) and batch_dir.parent == root
                and (root / ".inputs" / (detail["plan_id"] + ".local.json")).is_file()):
            for peer in detail["peers"]:
                number = peer["batch"]["number"]
                if (peer["status"] == "ready_for_human_review" and peer["plan_id"] == detail["plan_id"]
                        and number > 0 and peer["run"] == f"{batch_dir.name}-{number:04d}"):
                    peer["selectable"] = True
                    detail["combine_from"] = batch_dir.name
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

    def events(self):
        # Notify only. The existing state endpoint still applies all field and selection checks.
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        previous = None
        heartbeat = 0
        try:
            while not self.server.closed.is_set():
                version = self.server.revision()
                if version != previous or monotonic() >= heartbeat:
                    self.wfile.write(b"data: changed\n\n" if version != previous else b": live\n\n")
                    self.wfile.flush()
                    previous = version
                    heartbeat = monotonic() + 10
                self.server.closed.wait(0.75)
        except OSError:
            return  # Tab closed or watch directory temporarily unavailable.

    def do_GET(self):
        if (self.headers.get("Host") != self.server.host or not self.path.startswith(self.server.prefix)
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            return self.respond(404, "text/plain", b"Not found")
        route = self.path[len(self.server.prefix):]
        if route in MIME:
            return self.respond(200, MIME[route], self.server.assets[route])
        if route == "events" and self.headers.get("Accept") == "text/event-stream":
            return self.events()
        if re.fullmatch(r"state|(?:state|evidence|changes)/[0-9a-f]{24}", route):
            try:
                endpoint, _, key = route.partition("/")
                data = snapshot(self.server.root, key, recheck=endpoint == "evidence", changes=endpoint == "changes")
                body = json.dumps(data, allow_nan=False).encode()
            except BAD_DATA:
                return self.respond(503, "text/plain", b"Cannot read run data")
            return self.respond(200, "application/json", body)
        self.respond(404, "text/plain", b"Not found")


class Dashboard(ThreadingHTTPServer):
    def __init__(self, root, port=0):
        self.root = root.resolve()
        self.closed = Event()
        self._lock = Lock()
        self._next_scan = 0
        self._revision = None
        self.assets = {name: (ASSETS / (name or "index.html")).read_bytes() for name in MIME}
        super().__init__(("127.0.0.1", port), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.prefix = f"/{secrets.token_urlsafe(24)}/"
        self.url = "http://" + self.host + self.prefix

    def revision(self):
        # Coalesce filesystem scans across tabs. Skip reading JSON until a board changes.
        with self._lock:
            if monotonic() >= self._next_scan:
                stamps = {}
                for folder in _folders(self.root):
                    try:
                        state = (folder / "board.json").stat()
                        stamps[folder] = (state.st_mtime_ns, state.st_size, state.st_ino)
                        merge = folder / "merge.json"
                        if merge.exists():
                            stamps[merge] = merge.stat().st_mtime_ns
                    except OSError:
                        continue
                inputs = self.root / ".inputs"
                try:
                    stamps[inputs] = inputs.stat().st_mtime_ns
                except OSError:
                    pass
                self._revision = stamps
                self._next_scan = monotonic() + 0.5
            return self._revision

    def shutdown(self):
        self.closed.set()
        super().shutdown()

    def server_close(self):
        self.closed.set()
        super().server_close()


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
