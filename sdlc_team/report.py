"""Read-only run discovery and evidence checks for Copilot chat."""

from pathlib import Path

from . import qa
from .build_map import related_test_names
from .checks import log_excerpt
from .common import Blocked, read_json
from .delivery import delivery
from .evidence import check_ctest, digest
from .job import validate_checks, validate_limits
from .protocol import review
from .repository import Snapshot, diff, git, head
from .sessions import summaries


def check_plan_files(root, board):
    if not isinstance(board, dict):
        raise Blocked("Unreadable plan board")
    for field, filename in (("plan_sha256", "plan.json"), ("summary_sha256", "plan.md")):
        if field not in board:
            continue  # Older runs predate one or both fingerprints.
        path = root / filename
        if not path.is_file() or digest(path) != board[field]:
            raise Blocked(f"The saved {filename} no longer matches its board. Generate a fresh plan for approval")


def plan_overview(plan):
    # Include only reviewable scope, not documents, file contents or check arguments.
    job = plan["job"]
    checks = []
    for check in job["checks"]:
        tests = check.get("ctest", {})
        checks.append({"name": check["name"], "required_tests": tests.get("required", []),
                       "must_fail_before_changes": tests.get("baseline_failures", [])})
    return {"goal": job["goal"], "criteria": job["acceptance"], "checks": checks,
            **({"repository": plan["repository"]} if "repository" in plan else {}),
            "tasks": [{k: task[k] for k in ("id", "role", "title", "depends_on", "write", "covers",
                                           "test_value", "verification_gap") if k in task}
                      for task in plan["tasks"]]}


def _matching_runs(root, issue, source):
    # Older chats sometimes used a named child as their runs root. Only look
    # one level down, in local runner stores, and never load their input records here.
    files = [*root.glob("*/board.json"), *root.glob("*/*/board.json")]
    for index in root.glob("*/.inputs"):
        if (index.is_dir() and index.resolve() == index.absolute()
                and not (index.parent / ".git").exists()):
            files.extend(index.parent.glob("????????-??????-????????/*/board.json"))
    # A plan and its execution may start in the same second with unrelated random IDs.
    dated = []
    for path in files:
        try:
            dated.append((path.stat().st_mtime_ns, path))
        except OSError:
            continue
    for _, path in sorted(dated, reverse=True):
        try:
            board = read_json(path)
        except Blocked:
            continue
        if not isinstance(board, dict) or not {"status", "branch", "tickets"} <= board.keys():
            continue
        identifier = board.get("ticket_id")
        identities = board.get("issues") or [board]
        if not isinstance(identities, list) or not any(
            isinstance(ref, dict) and (not source or ref.get("ticket_source") == source)
            and (not issue or (isinstance(ref.get("ticket_id"), str)
                               and ref["ticket_id"].casefold() == issue.casefold())) for ref in identities
        ):
            continue
        yield path.parent, board


def _delivery_summary(folder, board):
    try:
        return delivery(folder, board)
    except (OSError, Blocked):
        return {"status": "invalid"}


def recent_runs(root, issue=None, source=None, *, commit=None, run_id=None):
    rows = []
    for folder, board in _matching_runs(root, issue, source):
        if ((commit is not None and board.get("candidate") != commit)
                or (run_id is not None and folder.name != run_id)):
            continue
        rows.append({"run": str(folder), "ticket_id": board.get("ticket_id"), "ticket_source": board.get("ticket_source"),
                     **{k: board[k] for k in ("batch", "issues", "plan_id", "combination") if k in board},
                     "sample": board.get("sample"), "project": board.get("project"), "goal": board.get("goal"),
                     "status": board["status"], "base": board.get("base"), "candidate": board.get("candidate"),
                     **_delivery_summary(folder, board)})
        if len(rows) == 15:
            break
    return rows


def _same_plan(folder, other):
    # Older batches have no parent ID. Object key order can differ after reloading the job.
    try:
        for path in (folder, other):
            board = read_json(path / "board.json")
            if not isinstance(board, dict) or not board.get("plan_sha256"):
                return False
            check_plan_files(path, board)
        return read_json(folder / "plan.json") == read_json(other / "plan.json")
    except (Blocked, OSError):
        return False


def saved_plans(root, issue=None, source=None, plan_id=None):
    """Group planning boards by run. Only explicit links count as execution history."""
    groups, latest, unlinked = {}, {}, {}
    for folder, board in _matching_runs(root, issue, source):
        batch = board.get("batch", {})
        if not isinstance(batch, dict):
            continue
        number = batch.get("number")
        if batch and type(number) is not int:
            continue
        status = _delivery_summary(folder, board).get("status", board["status"])
        if isinstance(board.get("plan_id"), str):
            latest.setdefault((board["plan_id"], number), {"run": str(folder), "status": status})
        elif batch.get("phase") == "execute" and isinstance(board.get("base"), str):
            unlinked.setdefault((board["base"], number), []).append((folder, status))
        if batch.get("phase") != "plan" and (batch or board["status"] != "planned"):
            continue
        directory = folder.parent if batch else folder
        if plan_id and directory.name != plan_id:
            continue
        if directory not in groups:
            store = directory.parent
            inputs = store / ".inputs" / (directory.name + ".local.json")
            groups[directory] = {
                "plan_id": directory.name, "directory": str(directory), "project": board.get("project"),
                "base": board.get("base"), "sample": board.get("sample"),
                "runs_root": str(store), "saved_inputs": inputs.is_file() and inputs.resolve() == inputs.absolute(),
                "items": [],
            }
        group = groups[directory]
        group["items"].append({"number": number, "run": str(folder), "status": board["status"],
                               "issues": board.get("issues", [{"ticket_id": board.get("ticket_id"),
                                          "ticket_source": board.get("ticket_source"), "title": board.get("goal")}]),
                               "overlaps": batch.get("overlaps", [])})
    # Fully blocked attempts remain available by ID without crowding out viable plans.
    def has_plan(group):
        return any(item["status"] == "planned" for item in group["items"])

    recent = sorted(groups.values(), key=lambda group: not has_plan(group))[:15]
    for group in recent:
        group["has_plan"] = has_plan(group)
        group["items"].sort(key=lambda item: item["number"] or 0)
        for item in group["items"]:
            item["latest_execution"] = latest.get((group["plan_id"], item["number"]))
            if item["latest_execution"] or group["saved_inputs"] or not isinstance(group["base"], str):
                continue
            for other, status in unlinked.get((group["base"], item["number"]), []):
                if _same_plan(Path(item["run"]), other):
                    item["matching_execution"] = {"run": str(other), "status": status}
                    break
    return recent


def _proof(root, number, record, commit, checks, previous, *, cases=None, mutant=False):
    directory = root / f"proof-{number}"
    proof = read_json(directory / "results.json")
    if (not commit or record["commit"] != commit or proof["commit"] != commit
            or proof["checks"] != record["checks"] or len(checks) != len(proof["checks"]) or not checks):
        raise Blocked("Board, commit and check results disagree")
    for i, (check, result) in enumerate(zip(checks, proof["checks"]), 1):
        log = directory / f"check-{i}.log"
        if (result["name"] != check["name"] or result["argv"] != check["argv"]
                or result["log"] != log.relative_to(root).as_posix() or not log.is_file()):
            raise Blocked("Check configuration or log does not match the plan")
        if "log_sha256" in result and digest(log) != result["log_sha256"]:
            raise Blocked(f"Check log changed for {check['name']}")
        config = check.get("ctest")
        if "qa" in check:
            observed = qa.score(cases, log)
            matched = all(case["matched"] for case in observed)
            if (observed != result["qa_results"] or type(result["exit_code"]) is not int or result["exit_code"] != 0
                    or result["status"] != ("pass" if matched else "fail") or not (matched or mutant)):
                raise Blocked("Independent QA output does not match recorded results")
            continue
        expected = number == 0 and bool(config and config.get("baseline_failures"))
        if (result["status"] != ("expected_failure" if expected else "pass")
                or type(result["exit_code"]) is not int or bool(result["exit_code"]) != expected):
            raise Blocked(f"Unexpected result for {check['name']}")
        if config:
            report = directory / "build" / config["report"]
            observed = {"exit_code": result["exit_code"]}
            check_ctest(report, config, observed, baseline=number == 0, previous=previous.get(check["name"], []))
            if (result["report"] != report.relative_to(root).as_posix()
                    or observed["report_sha256"] != result["report_sha256"] or observed["tests"] != result["tests"]):
                raise Blocked(f"CTest evidence changed for {check['name']}")
            if number == 0:
                previous[check["name"]] = observed["tests"]["passed"] + observed["tests"]["failed"]


def _mutations(root, attempt, record, snapshot, checks, cases):
    mutations = checks[-1]["qa"].get("mutations", [])
    items = record.get("mutations", [])
    if len(mutations) != len(items):
        raise Blocked("Missing mutation evidence")
    for index, (mutation, item) in enumerate(zip(mutations, items), 1):
        directory = root / f"mutation-{attempt}-{index}"
        source = directory / "source"
        path = mutation["path"]
        commit = item["commit"]
        proof_path = directory / "proof-1/results.json"
        if (item["name"] != mutation["name"] or item["status"] != "detected"
                or item["proof"] != proof_path.relative_to(root).as_posix()
                or head(source) != commit or digest(proof_path) != item["proof_sha256"]
                or git(source, "rev-parse", "HEAD^").decode().strip() != record["commit"]
                or git(source, "diff", "--name-only", "-z", "HEAD^", "HEAD") != path.encode() + b"\0"):
            raise Blocked("Mutation evidence does not match the candidate")
        actual = Snapshot(source, max_file=snapshot.max_file).read(path)
        if actual != qa.mutated_files(snapshot, mutation)[path]:
            raise Blocked("Mutated source differs from the approved change")
        proof = read_json(proof_path)
        _proof(directory, 1, proof, commit, qa.mutation_checks(checks), {}, cases=cases, mutant=True)
        caught = qa.detected_by(proof["checks"], mutation)
        if not caught or caught != item["detected_by"]:
            raise Blocked(f"Mutation detection unsupported for {mutation['name']}")


def check_ready_evidence(root, board, *, include_diff=False):
    check_plan_files(root, board)
    plan = read_json(root / "plan.json")
    job = plan["job"]
    if board.get("verification_gaps", []) != [t["verification_gap"] for t in plan["tasks"] if "verification_gap" in t]:
        raise Blocked("Verification gaps differ from the approved plan")
    handoff = read_json(root / "handoff.json")
    repo = root / "candidate"
    base, candidate = board["base"], board["candidate"]
    number = len(board["attempts"])
    last = board["attempts"][-1]
    if (base != plan["base"] or base != handoff["base_commit"] or candidate != head(repo)
            or candidate != handoff["verified_commit"] or last["checks"] != handoff["checks"]
            or handoff["source_branch"] != board["branch"] or last["verdict"] != "pass"
            or last["review"] != f"review-{number}.json" or handoff["review"] != last["review"]):
        raise Blocked("Candidate, plan, board or handoff disagree")
    for filename, expected in (("handoff.json", board.get("handoff_sha256")),
                               (last["review"], last.get("review_sha256"))):
        if expected is not None and digest(root / filename) != expected:
            raise Blocked(f"Saved evidence changed in {filename}")
    summary = "handoff.md" if "ticket_id" in board else "pull-request.md"
    if handoff["description"] != (root / summary).read_text(encoding="utf-8"):
        raise Blocked("Review summary and handoff disagree")
    if any(board.get(k) != job.get(k) or handoff.get(k) != job.get(k) for k in ("ticket_id", "ticket_source", "issues")):
        raise Blocked("Ticket identity differs between the plan, board and handoff")
    if handoff.get("target_branch") != job.get("target_branch"):
        raise Blocked("The handoff target branch differs from the approved plan")
    if handoff.get("combination") != board.get("combination"):
        raise Blocked("The combined branch sources differ from the handoff")
    refs = git(repo, "bundle", "list-heads", str((root / "candidate.bundle").resolve()))
    if refs.decode().splitlines() != [f"{candidate} refs/heads/{board['branch']}"]:
        raise Blocked("Bundle does not contain the verified candidate branch")
    patch = diff(repo, base, candidate)
    if not patch or patch != (root / "candidate.diff").read_bytes():
        raise Blocked("Saved diff does not match the candidate commit")
    checks = job["checks"]
    validate_checks(checks)
    baseline = max((i for i, check in enumerate(checks, 1) if check.get("ctest", {}).get("baseline_failures")), default=0)
    previous = {}
    if baseline:
        _proof(root, 0, board["baseline"], base, checks[:baseline], previous)
    cases = None
    if "qa" in checks[-1]:
        cases = qa.validate_cases({"cases": plan["qa_cases"]}, len(job["acceptance"]), checks[-1]["qa"])
    elif "qa_cases" in plan or "mutations" in last or any("qa_results" in c for c in last["checks"]):
        raise Blocked("Independent QA evidence without an approved probe")
    _proof(root, number, last, candidate, checks, previous, cases=cases)
    verdict = read_json(root / last["review"])
    if verdict["verdict"] != "pass":
        raise Blocked("Final review did not pass")
    limits = validate_limits(job.get("limits"))
    if len(patch) > limits["max_diff_bytes"]:
        raise Blocked("Saved diff exceeds the approved review limit")
    snapshot = Snapshot(repo, max_file=limits["max_file_bytes"])
    if cases:
        _mutations(root, number, last, snapshot, checks, cases)
    sources = {entry["source"][5:] for entry in verdict.get("coverage", []) if entry["source"].startswith("file:")}
    logs = [{**check, "output_tail": log_excerpt(root / check["log"], limit=limits["max_log_bytes"])}
            for check in last["checks"]]
    review(verdict, {"job": job, "diff": patch.decode("utf-8", "replace"), "proof": {"checks": logs},
                     "candidate_files": {name: snapshot.read(name) for name in sources}})
    changed = git(repo, "diff", "--name-only", "-z", base, candidate).decode("utf-8").split("\0")
    result = {"changed_files": [name for name in changed if name], "reviewer_assessments": verdict["coverage"],
              "criteria": job["acceptance"], "qa_cases": cases, "evidence_checked": True}
    if include_diff:
        # Use the exact bytes already compared to Git. Never reopen a path supplied by a client.
        result["diff"] = patch.decode("utf-8", "replace")
    related = related_test_names(plan.get("repository", {}).get("build_map", {}))
    if related:
        passed = {name for config, check in zip(checks, last["checks"]) if "ctest" in config
                  for name in check["tests"]["passed"]}
        result["declared_test_names"] = {"matched_in_passing_ctest": sorted(related & passed),
                                         "absent_from_ctest_reports": sorted(related - passed)}
    if cases:
        result["planned_mutations"] = [m["name"] for m in checks[-1]["qa"].get("mutations", [])]
    return result


def run_report(root, *, include_diff=False):
    board = read_json(root / "board.json")
    try:
        result = {key: board[key] for key in ("status", "base", "candidate", "tickets")}
        result["ticket_id"] = board.get("ticket_id")
        result["ticket_source"] = board.get("ticket_source")
        result["run"] = str(root)
        if board.get("copilot_sessions"):
            result["sessions"] = summaries(root, board)
        result["evidence_checked"] = False
        if board["status"] == "planned":
            if (board["attempts"] or board["candidate"] or "baseline" in board
                    or any(ticket["state"] != "todo" for ticket in board["tickets"].values())):
                raise Blocked("Plan-only status conflicts with recorded work or checks")
            result["outcome"] = ("Plan only. No implementation, baseline, build or tests ran in this run. "
                                 "Every listed test or fault is a requirement. No bug has been reproduced here.")
        for key in ("error", "questions", "baseline", "project", "goal", "sample", "batch", "issues", "plan_id",
                    "restored_repair", "combination", "verification_gaps",
                    "provider", "model", "role_models", "role_reasoning_effort"):
            if key in board:
                result[key] = board[key]
        if board["attempts"]:
            result["last_attempt"] = board["attempts"][-1]
        if "plan_sha256" in board and board["status"] != "ready_for_human_review":
            check_plan_files(root, board)
            plan = read_json(root / "plan.json")
            result["plan"] = plan_overview(plan)
            result["plan_summary_checked"] = "summary_sha256" in board
            if "qa_cases" in plan:
                result["qa_cases"] = plan["qa_cases"]
                result["planned_mutations"] = [m["name"] for m in plan["job"]["checks"][-1]["qa"].get("mutations", [])]
        if board["status"] == "ready_for_human_review":
            result.update(check_ready_evidence(root, board, include_diff=include_diff))
            result.update(delivery(root, board))
        return result
    except (KeyError, TypeError, AttributeError, IndexError, ValueError, OSError) as error:
        raise Blocked(f"Incomplete or unreadable run evidence. {error}") from error
