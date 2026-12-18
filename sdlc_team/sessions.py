"""Resolve recorded workers against Copilot's local list without reading any transcripts."""

import json
import re
import subprocess
from pathlib import Path

from .common import Blocked, read_json
from .providers import find_copilot


def session_name(run, call, attempt):
    if (re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{8}(?:-\d{4,})?", run)
            and re.fullmatch(r"intake-\d+|qa-design|work-[a-z][a-z0-9-]{0,23}|repair-\d+(?:-edits)?|review-\d+", call)
            and type(attempt) is int and 1 <= attempt <= 3):
        return f"SDLC {run} {call} #{attempt}"
    return None


def summaries(root, board):
    """Only expose routing labels in the dashboard and ordinary reports."""
    rows = []
    for entry in board.get("copilot_sessions", []):
        name = session_name(root.name, entry["call"], entry["attempt"])
        if (not name or type(entry["accepted"]) is not bool
                or entry["role"] not in ("chief", "checker", "repair", "qa", "feature-dev", "bug-hunter", "misc")):
            raise Blocked("Unrecognized Copilot session record")
        rows.append({k: entry[k] for k in ("call", "role", "attempt", "accepted")})
    return rows


def local_sessions(root, *, executable="copilot"):
    board = read_json(root / "board.json")
    try:
        rows = summaries(root, board)
    except (KeyError, TypeError, AttributeError) as error:
        raise Blocked("Incomplete Copilot session records") from error
    if not rows:
        return []
    cwd = root / "copilot"
    if not cwd.is_dir() or cwd.resolve() != cwd:
        raise Blocked("Missing or redirected Copilot working directory")
    cli = find_copilot(executable)
    if not cli:
        raise Blocked("Copilot CLI is unavailable. Use the saved report instead")
    try:
        result = subprocess.run([cli, "sessions", "list", "--local", "--json", "--limit", "100", "--cwd", str(cwd)],
                                timeout=15, stdin=subprocess.DEVNULL, capture_output=True, check=True)
        entries = json.loads(result.stdout)["sessions"]
        if not isinstance(entries, list):
            raise ValueError()
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as error:
        raise Blocked("Cannot list local Copilot sessions. Use the saved report instead") from error
    for row, saved in zip(rows, board["copilot_sessions"]):
        call, attempt = row["call"], row["attempt"]
        model = read_json(root / f"model-{call}-{attempt}.json")
        sid = saved.get("session_id")
        if (not isinstance(sid, str) or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", sid)
                or not isinstance(model, dict)
                or any(model.get(k) != saved[k] for k in ("call", "role", "attempt", "session_id"))):
            raise Blocked("Session and model records disagree")
        name = session_name(root.name, call, attempt)
        matches = [e for e in entries if isinstance(e, dict) and e.get("source") == "local"
                   and e.get("resumeId") == sid and e.get("name") == name
                   and isinstance(e.get("cwd"), str) and Path(e["cwd"]) == cwd]
        row["available"] = len(matches) == 1
        if row["available"]:
            row.update(session_id=sid, name=name)
    return rows
