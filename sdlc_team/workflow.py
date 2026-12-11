import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import protocol
from .checks import log_tail, verify
from .common import Blocked, fields, paths, read_json, strings, write_json, write_text
from .providers import json_reply
from .repository import Snapshot, clone, commit_changes, diff, git, head


ROLE_DIR = Path(__file__).with_name("roles")


def role_prompt(role, editor=False):
    instructions = (ROLE_DIR / f"{role}.md").read_text(encoding="utf-8")
    if editor:
        instructions += "\n" + (ROLE_DIR / "edits.md").read_text(encoding="utf-8")
    return instructions


def export_agents(destination):
    descriptions = {
        "chief": "Turns a scoped issue into dependency-ordered tickets",
        "feature-dev": "Proposes scoped feature and regression test edits",
        "bug-hunter": "Proposes a focused defect fix and regression tests",
        "misc": "Proposes documentation, configuration, and tooling edits",
        "checker": "Independently reviews a candidate diff and verification evidence",
        "repair": "Proposes scoped repairs after checks or review find issues",
    }
    existing = [name for name in descriptions if (destination / f"sdlc-{name}.agent.md").exists()]
    if existing:
        raise Blocked(f"Copilot profiles already exist for {', '.join(existing)} in {destination}")
    destination.mkdir(parents=True, exist_ok=True)
    for role, description in descriptions.items():
        frontmatter = f"---\nname: sdlc-{role}\ndescription: {description}\ntools: []\nstrict-tools-list: true\n---\n\n"
        write_text(destination / f"sdlc-{role}.agent.md",
                   frontmatter + role_prompt(role, editor=role in {*protocol.WORKERS, "repair"}))


class Workflow:
    def __init__(self, repo, run_dir, job, workers, repairs, provider_name, model_name):
        self.repo = repo
        self.run_dir = run_dir
        self.integration = run_dir / "candidate"
        self.job = job
        self.workers = workers
        self.repairs = repairs
        self.provider = None
        key = job.get("ticket_id")
        self.branch = f"sdlc/{key + '-' if key else ''}{run_dir.name}"
        self.board = {"status": "starting", "provider": provider_name, "model": model_name,
                      "ticket_id": key, "branch": self.branch, "base": None, "candidate": None,
                      "tickets": {}, "attempts": []}
        self.save()

    def save(self):
        write_json(self.run_dir / "board.json", self.board)

    def stage(self, status):
        self.board["status"] = status
        self.save()
        print(status, flush=True)

    def ask(self, role, name, payload, validate, editor=False):
        instructions = role_prompt(role, editor)
        for number in (1, 2):
            raw = self.provider.complete(instructions, json.dumps(payload, ensure_ascii=False))
            try:
                response = json_reply(raw)
                result = validate(response)
            except (ValueError, Blocked) as error:
                write_text(self.run_dir / f"invalid-{name}-{number}.txt", raw)
                if number == 2:
                    raise Blocked(f"{name} did not produce a valid response: {error}") from error
                payload = {**payload, "validation_error": str(error), "instruction": "Return a corrected complete JSON response."}
            else:
                write_json(self.run_dir / f"{name}.json", response)
                return result

    def plan(self, snapshot, previous):
        self.stage("planning")
        documents = self.job.get("documents", {})
        if previous:
            saved = read_json(previous)
            fields(saved, ("base", "job", "tasks"))
            if saved["base"] != self.board["base"] or saved["job"] != self.job:
                raise Blocked("The saved plan is tied to a different base commit or normalized job")
            return protocol.plan_tasks({"tasks": saved["tasks"]}, snapshot, self.job["write_paths"], documents)
        initial = self.job["focus"]
        payload = {"job": self.job, "inventory": snapshot.inventory(initial), "files": snapshot.context(initial)}
        for turn in (1, 2):
            def validate(response):
                if "questions" in response:
                    fields(response, ("questions",))
                    if not strings(response["questions"], 5, 500):
                        raise Blocked("A questions response needs at least one question")
                    return response
                if "read" in response and turn == 1:
                    fields(response, ("read",))
                    requested = paths(response["read"])
                    if not 1 <= len(requested) <= 8:
                        raise Blocked("Planner context requests need one to eight paths")
                    tracked = [path for path in requested if path not in documents or path in snapshot.entries]
                    snapshot.context(list(dict.fromkeys(initial + tracked)))
                    return response
                return {"tasks": protocol.plan_tasks(response, snapshot, self.job["write_paths"], documents)}

            result = self.ask("chief", f"intake-{turn}", payload, validate)
            if "questions" in result:
                self.board["questions"] = result["questions"]
                raise Blocked("CHIEF needs clarification. " + " | ".join(result["questions"]))
            if "tasks" in result:
                return result["tasks"]
            requested = [path for path in result["read"] if path not in documents or path in snapshot.entries]
            payload["files"] = snapshot.context(list(dict.fromkeys(initial + requested)))
            payload["instruction"] = "The requested context is included. Return tasks or clarification questions now."
        raise Blocked("CHIEF did not produce a plan")

    def draft(self, task, files, documents):
        return self.ask(task["role"], f"work-{task['id']}", {"ticket": task, "files": files, "documents": documents},
                        lambda response: protocol.edits(response, files, task["write"]), editor=True)

    def implement(self, tasks):
        self.stage("implementing")
        tickets = self.board["tickets"]
        by_id = {task["id"]: task for task in tasks}
        documents = self.job.get("documents", {})
        pending = list(tasks)
        while pending:
            ready = [task for task in pending if all(tickets[dep]["state"] == "review" for dep in task["depends_on"])]
            snapshot = Snapshot(self.integration)
            print("Dispatching " + ", ".join(f"{task['id']} ({task['role']})" for task in ready), flush=True)
            for task in ready:
                tickets[task["id"]]["state"] = "working"
            self.save()
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                futures = []
                for task in ready:
                    dependency_files = [path for dep in task["depends_on"] for path in by_id[dep]["write"]
                                        if path in snapshot.entries]
                    references = {path: documents[path] for path in task["read"]
                                  if path in documents and path not in snapshot.entries and path not in task["write"]}
                    read = [path for path in task["read"] if path not in references]
                    files = snapshot.context(read + dependency_files, task["write"])
                    futures.append((task, pool.submit(self.draft, task, files, references)))
                updates = [(task, future.result()) for task, future in futures]
            for task, changes in updates:
                commit = commit_changes(self.integration, changes, f"{task['id']}: {task['title']}")
                tickets[task["id"]].update(state="review", commit=commit)
                self.board["candidate"] = commit
                self.save()
                pending.remove(task)

    def execute(self, plan_only=False, previous=None):
        base = head(self.repo)
        self.board["base"] = base
        if self.job.get("target_branch"):
            git(self.repo, "check-ref-format", f"refs/heads/{self.job['target_branch']}")
        if git(self.repo, "status", "--porcelain"):
            raise Blocked("The target repo has uncommitted changes. Use a clean checkout of the intended base")
        clone(self.repo, self.integration, base, self.branch)
        tasks = self.plan(Snapshot(self.integration), previous)
        write_json(self.run_dir / "plan.json", {"base": base, "job": self.job, "tasks": tasks})
        self.write_plan_summary(tasks)
        self.board["tickets"] = {task["id"]: {"state": "todo", "role": task["role"], "title": task["title"]}
                                 for task in tasks}
        if plan_only:
            self.stage("planned")
            return
        self.implement(tasks)
        all_writes = list(dict.fromkeys(path for task in tasks for path in task["write"]))
        for attempt in range(1, self.repairs + 2):
            self.stage("verifying")
            commit = head(self.integration)
            patch = diff(self.integration, base, commit)
            (self.run_dir / "candidate.diff").write_bytes(patch)
            if not patch:
                raise Blocked("The integrated candidate has no changes")
            if len(patch) > 100_000:
                raise Blocked("Candidate diff exceeds the independent review limit of 100 KB. Split the job")
            results = verify(self.integration, commit, self.run_dir, attempt, self.job["checks"])
            record = {"commit": commit, "proof": f"proof-{attempt}/results.json", "checks": results}
            self.board["attempts"].append(record)
            self.save()
            evidence = {**record, "checks": [{**check, "output_tail": log_tail(self.run_dir / check["log"])}
                                              for check in results]}
            snapshot = Snapshot(self.integration)
            files = snapshot.context([], all_writes)
            payload = {"job": self.job, "proof": evidence, "candidate_files": files,
                       "diff": patch.decode("utf-8", "replace"), "plan": tasks}
            verdict = self.ask("checker", f"review-{attempt}", payload,
                               lambda response: protocol.review(response, payload))
            record.update(review=f"review-{attempt}.json", verdict=verdict["verdict"])
            self.save()
            if all(check["status"] == "pass" for check in results) and verdict["verdict"] == "pass":
                self.handoff(tasks, record, verdict)
                for ticket in self.board["tickets"].values():
                    ticket["state"] = "done"
                self.stage("ready_for_human_review")
                return
            if attempt <= self.repairs:
                self.stage("repairing")
                changes = self.ask("repair", f"repair-{attempt}", {**payload, "review": verdict,
                                   "write_paths": all_writes, "files": files},
                                   lambda response: protocol.edits(response, files, all_writes), editor=True)
                self.board["candidate"] = commit_changes(self.integration, changes, f"Address verification findings ({attempt})")
                self.save()
        raise Blocked("Checks or independent review requested changes after the repair budget was exhausted")

    def write_plan_summary(self, tasks):
        key = self.job.get("ticket_id")
        title = f"{key} {self.job['goal']}" if key else self.job["goal"]
        lines = [f"# {title}", "", "## What success looks like", ""]
        lines.extend(f"- {item}" for item in self.job["acceptance"])
        lines.extend(["", "## Proposed work", ""])
        for task in tasks:
            lines.append(f"- `{task['id']}` {task['title']} ({task['role']})")
            if task["depends_on"]:
                dependencies = ", ".join(f"`{item}`" for item in task["depends_on"])
                lines.append(f"  - Starts after {dependencies}.")
            lines.append("  - Proposed edit paths " + ", ".join(f"`{path}`" for path in task["write"]))
        lines.extend(["", "## Checks", ""])
        lines.extend(f"- {check['name']}" for check in self.job["checks"])
        lines.extend(["", f"Base commit `{self.board['base']}`.", ""])
        write_text(self.run_dir / "plan.md", "\n".join(lines))

    def handoff(self, tasks, record, verdict):
        base, commit = self.board["base"], record["commit"]
        target = self.job.get("target_branch", "Select the target branch in the Git host")
        title = (f"{self.job['ticket_id']} " if self.job.get("ticket_id") else "") + self.job["goal"].splitlines()[0]
        git(self.integration, "bundle", "create", str(self.run_dir / "candidate.bundle"), self.branch, f"^{base}")
        lines = [f"# {title}", "", "## Changes", ""]
        lines.extend(f"- {task['title']}" for task in tasks)
        lines.extend(["", "## Acceptance criteria", ""])
        lines.extend(f"- {item}" for item in self.job["acceptance"])
        lines.extend(["", "## Verification", "", f"- Candidate commit `{commit}`", f"- Base commit `{base}`",
                      f"- Independent review passed. {verdict['summary']}"])
        for check in record["checks"]:
            lines.append(f"- {check['name']} passed with exit code `{check['exit_code']}`. Local log `{check['log']}`")
        lines.extend(["", "## change request", "", f"- Source branch `{self.branch}`", f"- Target branch {target}"])
        document = "\n".join(lines) + "\n"
        write_text(self.run_dir / "pull-request.md", document)
        write_json(self.run_dir / "handoff.json", {
            "title": title, "description": document, "ticket_id": self.job.get("ticket_id"),
            "source_branch": self.branch, "target_branch": self.job.get("target_branch"),
            "base_commit": base, "verified_commit": commit, "checks": record["checks"],
            "review": record["review"],
        })

    def block(self, message):
        self.board["error"] = str(message)
        for ticket in self.board["tickets"].values():
            if ticket["state"] in {"working", "review"}:
                ticket["state"] = "blocked"
        self.stage("blocked")
