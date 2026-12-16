"""Record a host-confirmed merge against a local snapshot of its target branch."""

import hashlib
import json
import re
from datetime import datetime, timezone

from .common import Blocked, fields, read_json, string, write_json
from .repository import git


def _digest(record):
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


def _oid(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", value):
        raise Blocked("Expected a full Git object ID")
    return value


def _review_ref(value):
    if not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]+)?(?:/[A-Za-z0-9._~-]+)+#[A-Za-z0-9._-]+", string(value, 300)):
        raise Blocked("Use a review reference like host/team/project#42 without a scheme, query or credentials")
    return value


def delivery(root, board):
    path = root / "merge.json"
    if not path.exists():
        return {}
    if path.is_symlink() or path.stat().st_size > 8192:
        raise Blocked("Invalid merge record")
    record = read_json(path)
    fields(record, ("run", "handoff", "candidate", "base", "landed", "target", "tip", "candidate_tree",
                    "tree", "match", "recorded_at", "sha256"), ("review_ref",))
    checksum = record.pop("sha256")
    if checksum != _digest(record):
        raise Blocked("Saved merge record changed")
    if (board["status"] != "ready_for_human_review" or record.get("run") != root.name
            or record.get("candidate") != board.get("candidate") or record.get("base") != board.get("base")
            or record.get("handoff") != board.get("handoff_sha256")):
        raise Blocked("Merge record does not match this handoff")
    for key in ("base", "candidate", "landed", "tip", "tree", "candidate_tree"):
        _oid(record.get(key))
    string(record.get("target"), 200)
    string(record["recorded_at"], 40)
    if "review_ref" in record:
        _review_ref(record["review_ref"])
    if record["match"] not in ("merge_parent", "equivalent_tree", "exact_commit"):
        raise Blocked("Unknown merge method")
    return {"status": "merged", "workflow_status": board["status"],
            "merge": {**record, "same_tree": record["tree"] == record["candidate_tree"]}}


def record_merge(root, repo, *, commit, landed, target, tip, remote="origin", review_ref=None):
    """The caller checks host identity and supplies its latest target SHA. Never fetch here."""
    from .report import run_report

    report = run_report(root)
    if not report["evidence_checked"] or report.get("sample") or report["candidate"] != _oid(commit):
        raise Blocked("A verified project run matching the review head is required")
    handoff = read_json(root / "handoff.json")
    if handoff.get("target_branch") and target != handoff["target_branch"]:
        raise Blocked("The merged branch differs from the approved target")
    string(target, 200)
    string(remote, 200)
    _oid(landed)
    _oid(tip)
    if review_ref is not None:
        _review_ref(review_ref)

    def local(*args):
        return git(repo, "--no-replace-objects", *args).decode().strip()

    branch = f"refs/remotes/{remote}/{target}"
    local("check-ref-format", branch)
    if local("show-ref", "--verify", "--hash", branch) != tip:
        raise Blocked("Local tracking branch differs from the host. Refresh the target checkout first")
    if local("merge-base", landed, tip) != landed:
        raise Blocked("The reported landing is absent from the target branch history")
    parents = local("show", "-s", "--format=%P", landed).split()
    tree = local("rev-parse", "--verify", landed + "^{tree}")
    candidate_tree = git(root / "candidate", "--no-replace-objects", "rev-parse",
                         "--verify", commit + "^{tree}").decode().strip()
    if landed == commit:
        method = "exact_commit"
    elif len(parents) == 2 and parents[1] == commit:
        method = "merge_parent"
    elif parents == [report["base"]] and tree == candidate_tree:
        method = "equivalent_tree"
    else:
        raise Blocked("Cannot tie this landing to the reviewed commit. Inspect the host diff and reverify")
    if "merge" in report:
        previous = report["merge"]
        if previous["target"] != target or previous["landed"] != landed:
            raise Blocked("Another merge was already recorded for this run")
        if previous.get("review_ref") and review_ref and previous["review_ref"] != review_ref:
            raise Blocked("A different review is already recorded for this run")
        if previous.get("review_ref") or not review_ref:
            return previous
    board = read_json(root / "board.json")
    record = {"run": root.name, "handoff": board.get("handoff_sha256"), "candidate": commit,
              "base": report["base"], "landed": landed, "target": target, "tip": tip,
              "candidate_tree": candidate_tree, "tree": tree, "match": method,
              "recorded_at": datetime.now(timezone.utc).isoformat()}
    if review_ref:
        record["review_ref"] = review_ref
    write_json(root / "merge.json", {**record, "sha256": _digest(record)})
    return delivery(root, board)["merge"]
