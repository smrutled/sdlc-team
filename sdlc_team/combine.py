"""Combine reviewed batch items locally. The normal workflow owns all checks and handoff."""

from dataclasses import dataclass

from . import protocol, qa
from .batch import _approved, _child, _groups, batch_jobs
from .common import Blocked, read_json
from .job import load_job
from .report import run_report
from .repository import checkout_changed, git, head
from .saved_plans import PLAN_ID
from .workflow import Workflow, fingerprint, job_for_plan


@dataclass
class Selection:
    job: dict
    tasks: list
    cases: list
    sources: dict

    @property
    def key(self):
        return fingerprint([self.sources, self.job, self.tasks, self.cases])

    def preview(self):
        return {**self.sources, "combine_key": self.key, "issues": self.job["issues"],
                "checks": [c["name"] for c in self.job["checks"]], "qa_cases": len(self.cases),
                "outcome": "Preview only. No combined checkout, checks or review yet."}

    def workflow(self, args, repo, directory):
        run = CombinedWorkflow(repo, directory, self.job, 1, 0, args.provider, args.model,
                               role_models=args.role_models, role_reasoning_effort=args.role_reasoning_efforts)
        run.selection = self
        run.board.update(issues=self.job["issues"], combination=self.sources)
        return run


def prepare(args, paths, repo, root, execution):
    if not PLAN_ID.fullmatch(execution) or checkout_changed(repo):
        raise Blocked("Use a batch execution ID and a clean checkout of the original base")
    directory = root / execution
    if directory.resolve() != directory:
        raise Blocked("Use the original batch directory")
    manifest = read_json(directory / "batch.json")
    base = head(repo)
    groups = list(_groups(args, paths))
    jobs = batch_jobs(args, paths, groups=groups)
    plans, _ = _approved(args.use_plan, jobs, base, args.only)
    if len(plans) > 12:
        raise Blocked("A combined review supports up to 12 items. Select a smaller set")
    plan_id = args.use_plan.parent.name
    if (not isinstance(manifest, dict) or manifest.get("phase") != "execute" or manifest.get("base") != base
            or manifest.get("plan_id") != plan_id or manifest.get("jobs") != [fingerprint(j) for j in jobs.values()]):
        raise Blocked("The selected execution does not match this batch plan and base")
    tickets = [ticket for number in plans for ticket in groups[number - 1]]
    job = load_job(args.job, batch_tickets=tickets, project_profile=args.project_profile,
                   attachments=args.document, profile_hash=args.profile_hash,
                   knowledge=getattr(args, "knowledge", None))
    config = job["checks"][-1].get("qa", {})
    if config.get("mutations"):
        raise Blocked("Per-item mutation criteria need a new combined QA plan. Keep separate reviews for now")
    sources = {"execution": execution, "plan": plan_id, "base": base, "items": []}
    tasks, cases = [], []
    offset = 0
    for number, path in plans.items():
        child = _child(directory, number)
        if child.resolve() != child:
            raise Blocked(f"Item {number} is not in its original batch directory")
        report = run_report(child)
        item = report.get("batch") or {}
        original = read_json(path)
        actual = read_json(child / "plan.json")
        if (report["status"] != "ready_for_human_review" or not report["evidence_checked"]
                or report["base"] != base or item.get("id") != execution or item.get("number") != number
                or item.get("phase") != "execute" or report.get("plan_id") != plan_id
                or actual["job"] != job_for_plan(jobs[number])
                or any(job.get(k) != jobs[number].get(k) for k in ("checks", "focus", "write_paths",
                       "vs_dev_env", "documents", "limits", "git_lfs", "target_branch", "source_input_tests"))
                or actual.get("job_hash") != fingerprint(jobs[number])
                or any(actual.get(k) != original.get(k) for k in ("tasks", "qa_cases"))):
            raise Blocked(f"Item {number} must be an unmerged, verified execution of its approved plan")
        scope = list(dict.fromkeys(p for t in actual["tasks"] for p in t["write"]))
        commits = _linear_history(child / "candidate", base, report["candidate"], scope)
        sources["items"].append({"number": number, "candidate": report["candidate"], "commits": commits,
                                 "files": report["changed_files"]})
        count = len(jobs[number]["acceptance"])
        reads = list(dict.fromkeys(p for t in actual["tasks"] for p in t["read"] if p not in scope))
        tasks.append({"id": f"item-{number}", "title": f"Integrate verified item {number}", "role": "misc",
                      "depends_on": [tasks[-1]["id"]] if tasks else [], "read": reads, "write": scope,
                      "acceptance": [f"Preserve the reviewed changes for item {number}"],
                      "covers": list(range(offset+1, offset+count+1))})
        if report.get("verification_gaps"):
            tasks[-1]["verification_gap"] = "\n".join(report["verification_gaps"])
        for case in actual.get("qa_cases", []):
            cases.append({**case, "id": f"item-{number}-{case['id']}", "criterion": case["criterion"] + offset})
        offset += count
    if job["issues"] != [i for n in plans for i in jobs[n]["issues"]] or offset != len(job["acceptance"]):
        raise Blocked("Ticket inputs changed during selection")
    if config:
        qa.validate_cases({"cases": cases}, offset, config)
    return Selection(job, tasks, cases, sources)


def _linear_history(repo, base, candidate, allowed):
    commits, parent = [], base
    history = git(repo, "rev-list", "--parents", "--reverse", f"{base}..{candidate}").decode().splitlines()
    for line in history:
        revision, *parents = line.split()
        if parents != [parent]:
            raise Blocked("Expected a linear series of reviewed commits from the batch base")
        changed = git(repo, "diff", "--no-renames", "--name-only", "-z", parent, revision).decode().split("\0")
        if any(p and p not in allowed for p in changed):
            raise Blocked("Source history includes files outside the approved item")
        commits.append(revision)
        parent = revision
    if not commits or parent != candidate:
        raise Blocked("Missing source commits")
    return commits


class CombinedWorkflow(Workflow):
    def plan(self, snapshot, previous, scan):
        if self.board["base"] != self.selection.sources["base"]:
            raise Blocked("The project base changed since selection")
        return protocol.plan_tasks({"tasks": self.selection.tasks}, snapshot, self.job["write_paths"],
                                   self.job["documents"], criteria_count=len(self.job["acceptance"]))

    def design_qa(self, config):
        return self.selection.cases

    def implement(self, tasks, resume):
        self.stage("implementing")
        repo = self.integration
        origin = self.run_dir.parent / self.selection.sources["execution"]
        for task, source in zip(tasks, self.selection.sources["items"], strict=True):
            number = source["number"]
            child = _child(origin, number)
            ticket = self.board["tickets"][task["id"]]
            ticket["state"] = "working"
            self.save()
            git(repo, "fetch", "--no-tags", "--", str(child / "candidate.bundle"), f"refs/heads/sdlc/{child.name}")
            if git(repo, "rev-parse", "FETCH_HEAD").decode().strip() != source["candidate"]:
                raise Blocked(f"Item {number} bundle changed after selection")
            for revision in source["commits"]:
                try:
                    git(repo, "-c", f"user.name={self.author[0]}", "-c", f"user.email={self.author[1]}",
                        "cherry-pick", "-x", revision)
                except Blocked as error:
                    paths = git(repo, "diff", "--name-only", "--diff-filter=U", "-z").decode().split("\0")
                    conflicts = ", ".join(p for p in paths if p)
                    detail = f"conflict in {conflicts}" if conflicts else str(error)
                    raise Blocked(f"Could not combine item {number} at {revision[:12]} · {detail}. "
                                  "Original branches are unchanged. No combined handoff.") from error
            self.board["candidate"] = head(repo)
            ticket.update(state="review", commit=self.board["candidate"])
            self.save()
