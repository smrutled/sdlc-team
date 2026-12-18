"""One explicitly reviewed, local project brief per checkout and runs store."""

import json
import os
import re
from hashlib import sha256

from .common import Blocked, read_json, write_json
from .repository import git, head


def project_key(repo):
    return sha256(os.fsencode(os.path.normcase(str(repo.resolve())))).hexdigest()


def _digest(data):
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _validate(text):
    if (not isinstance(text, str) or not text.strip() or len(text) > 6000
            or any(not c.isprintable() and c not in "\n\t" for c in text)):
        raise Blocked("Use a short plain-text project brief (1 to 6,000 characters)")


def knowledge(root, repo, *, draft=None, approve=None, forget=None):
    key = project_key(repo)
    path = root / ".knowledge" / (key + ".local.json")
    if path.resolve() != path or root.is_relative_to(repo):
        raise Blocked("Keep project knowledge in a private runs folder outside the project, without links")
    current = None
    if path.exists():
        saved = read_json(path)
        if (not isinstance(saved, dict) or set(saved) != {"project", "base", "notes", "id"}
                or saved["project"] != key or not isinstance(saved["base"], str)
                or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", saved["base"])
                or saved["id"] != _digest({k: saved[k] for k in ("project", "base", "notes")})):
            raise Blocked("Project knowledge changed outside review. Check the private knowledge file")
        _validate(saved["notes"])
        current = saved
    if forget is not None:
        if not current or current["id"] != forget:
            raise Blocked("Review the current project brief before forgetting it")
        path.unlink()
        return {"forgotten": forget}
    if draft is None:
        if approve is not None:
            raise Blocked("Approval needs the same draft that was previewed")
        return current
    if draft.stat().st_size > 24000 or draft.suffix.lower() not in {".md", ".txt"}:
        raise Blocked("Choose a short Markdown or text draft")
    text = draft.read_text(encoding="utf-8-sig")
    _validate(text)
    data = {"project": key, "base": head(repo), "notes": text}
    record = {**data, "id": _digest(data)}
    review = _digest([current and current["id"], record["id"]])
    if approve is None:
        return {"current": current, "proposed": record, "review": review}
    if approve != review:
        raise Blocked("Project, revision or notes changed. Review the current proposal again")
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, record)
    return {"saved": record["id"]}


def for_run(root, repo):
    record = knowledge(root, repo)
    if record:
        # A different repository at the same path must never inherit the old notes.
        try:
            git(repo, "merge-base", "--is-ancestor", record["base"], "HEAD")
        except Blocked as error:
            raise Blocked("Cannot confirm the reviewed project's history. Review or forget its notes") from error
    return record
