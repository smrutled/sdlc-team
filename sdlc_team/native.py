"""Copilot CLI hooks. Never store prompts, transcripts or tool input."""

import json
import os
import re
import sys
from pathlib import Path

from .briefing import recovery_context
from .common import Blocked, repo_path
from .settings import TOOLKIT_ROOT, default_runs, read_settings


def check_investigation(event):
    names = {name for name in (event.get("agentName"), event.get("agentType")) if isinstance(name, str)}
    if not names.intersection({"sdlc-investigate", "sdlc-team:sdlc-investigate"}):
        return {}
    text = event.get("response", "")
    try:
        result = json.loads(text)
        if (isinstance(result, dict) and set(result) == {"findings", "limits"}
                and isinstance(result["limits"], str) and result["limits"].strip()
                and isinstance(result["findings"], list) and len(result["findings"]) <= 8
                and all(isinstance(row, dict) and set(row) == {"path", "line", "observation"}
                        and all(isinstance(row[k], str) and row[k].strip() for k in ("path", "observation"))
                        and repo_path(row["path"]) == row["path"]
                        and type(row["line"]) is int and row["line"] > 0 for row in result["findings"])):
            return {}
    except (Blocked, ValueError, TypeError):
        pass
    return {"modifiedResponse": "Investigation incomplete. Missing structured file and line evidence or limits. "
            "Do not rely on this response. Check the source directly."}


def guard_tool(event):
    tool = event.get("toolName")
    args = event.get("toolArgs", {})
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {}
    if not isinstance(args, dict):
        args = {}
    reason = None
    if tool in {"task", "agent", "runSubagent"}:
        from .providers import validate_copilot_model
        try:
            validate_copilot_model(args.get("model"))
        except Blocked:
            reason = "Use a pinned supported model for delegation, or investigate in the chief chat."
    elif tool in {"powershell", "bash", "shell"}:
        command = str(args.get("command", ""))
        launch = (r"(?im)(?:^|[;&|])\s*(?:python(?:3(?:\.\d+)?)?|py(?: -3)?|(?:\S*[\\/])?run-python\.cmd)"
                  r"\s+-m\s+sdlc_team\s+run\b[^\r\n;|&]*")
        for invocation in re.findall(launch, command):
            if not re.search(r"\s--(?:plan-only|use-plan|resume|help)(?:\s|=|$)", invocation):
                reason = "Plan first with --plan-only. Show the plan and wait for approval before execution."
    return {"permissionDecision": "deny", "permissionDecisionReason": reason} if reason else {}


def hook(kind, event):
    if kind == "guard":
        return guard_tool(event)
    if kind == "review":
        return check_investigation(event)
    if kind == "start":
        path = Path(os.environ["SDLC_TEAM_SETTINGS"])
        repo = read_settings(path).get("repo") if path.is_file() else None
        if repo:
            context = recovery_context(default_runs().resolve(), Path(repo))
            if context:
                return {"additionalContext": context}
    return {}


if __name__ == "__main__":
    result = {}
    if os.environ.get("SDLC_TEAM_CHIEF") and Path.cwd() == TOOLKIT_ROOT:
        try:
            result = hook(sys.argv[1], json.load(sys.stdin))
        except (Blocked, OSError, ValueError, TypeError, KeyError, AttributeError):
            if sys.argv[1] == "guard":
                result = {"permissionDecision": "deny", "permissionDecisionReason": "Could not read tool request"}
    print(json.dumps(result))
