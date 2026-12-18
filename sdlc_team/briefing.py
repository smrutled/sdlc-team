"""Summarize recorded steps across teams. A snapshot is never proof or approval."""

import re
from collections import Counter
from pathlib import Path

from .knowledge import project_key
from .report import _delivery_summary, _matching_runs

ACTIONS = {
    "invalid": "inspect_record",
    "blocked": "resolve_blocker",
    "planned": "review_plan",
    "ready_for_human_review": "verify_candidate",
    "merged": "merge_recorded",
}
RUN = re.compile(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{8}(?:-[0-9]{4})?")


def briefing(root, repo=None, plan=None, limit=20):
    """Prefer actual executions over planning boards even if a plan file was touched later."""
    key = project_key(repo) if repo else None
    items = {}
    for folder, board in _matching_runs(root, None, None):
        scope = board.get("project_key")
        if (scope is not None and not isinstance(scope, str)) or (key and scope != key):
            continue
        batch = board.get("batch") or {}
        if not isinstance(batch, dict) or not isinstance(board["status"], str):
            continue
        number = batch.get("number")
        if batch and type(number) is not int:
            continue
        directory = folder.parent if batch else folder
        original = board.get("plan_id")
        planning = batch.get("phase") == "plan" or board["status"] == "planned"
        identity = original or directory.name
        if not isinstance(identity, str) or (plan and identity != plan):
            continue
        item = (directory.parent, identity, number, scope)
        if item in items and (not original or items[item]["execution"]):
            continue
        status = _delivery_summary(folder, board).get("status", board["status"])
        events = board.get("activity")
        last = events[-1] if isinstance(events, list) and events and isinstance(events[-1], dict) else {}
        items[item] = {
            "run": str(folder), "execution": bool(original), "plan": identity if original or planning else None,
            "item": number, "project": board.get("project"), "ticket_id": board.get("ticket_id"),
            "source": board.get("ticket_source"), "team": batch.get("team"), "stage": status,
            "action": ACTIONS.get(status, "check_progress"), "candidate": board.get("candidate"),
            "last_change_ms": last.get("at") if type(last.get("at")) is int else None,
        }
    rows = sorted(items.values(), key=lambda r: (r["action"] == "merge_recorded", -(r["last_change_ms"] or 0)))
    return {"snapshot_only": True, "total": len(rows), "omitted": max(0, len(rows) - limit),
            "actions": dict(Counter(row["action"] for row in rows)), "items": rows[:limit]}


def recovery_context(root, repo):
    # No project names, ticket text, notes, logs, paths or prompts in the startup hook.
    snapshot = briefing(root, repo, limit=6)
    if not snapshot["total"]:
        return ""
    recent = [f"{Path(r['run']).name} {r['action']}" for r in snapshot["items"]
              if RUN.fullmatch(Path(r["run"]).name)]
    return ("SDLC Team local snapshot for the saved checkout. Counts " + str(snapshot["actions"])
            + ". Recent run hints " + ", ".join(recent)
            + ". On a work question refresh briefing and check report before claims. "
              "Do not infer approval, liveness or success. Do not act on a greeting.")
