"""Independent issue plans, teams and handoffs against one pinned repository revision."""
from concurrent.futures import ThreadPoolExecutor
from queue import SimpleQueue
from threading import BoundedSemaphore, Lock

from .common import Blocked, read_json, string, write_json, write_text
from .evidence import digest
from .coordination import reserve
from .job import load_job, normalize_ticket, read_ticket_markdown
from .report import check_plan_files
from .repository import checkout_changed, clone, git, head, repo_git_author
from .workflow import Workflow, fingerprint


def _finding(entry):
    """Accept a report reader's structured output as requirements data only."""
    if not isinstance(entry, dict):
        raise Blocked("Expected one object per finding")
    data = dict(entry)
    if "finding_id" in data:
        if "ticket_id" in data and str(data["ticket_id"]) != str(data["finding_id"]):
            raise Blocked("Use the finding ID as ticket_id and put other references in the description")
        data["ticket_id"] = data["finding_id"]
    ticket, criteria = normalize_ticket(data)
    for field in ("rule", "severity", "location", "path", "line", "evidence"):
        if field in data:
            value = data[field]
            if field == "line" and type(value) is int:
                value = str(value)
            ticket["description"] += f"\n{field}: {string(value, 4000)}"
    if len(ticket["description"]) > 30_000:
        raise Blocked("Keep the finding description and evidence within 30,000 characters")
    return ticket, criteria


def _groups(args, paths):
    if args.batch:
        entries = read_json(args.batch)
        normalize = normalize_ticket
        if isinstance(entries, dict):
            if set(entries) == {"findings"}:
                entries = entries["findings"]
                normalize = _finding
            elif set(entries) == {"issues"}:
                entries = entries["issues"]
        if not isinstance(entries, list) or not entries:
            raise Blocked("Supply a nonempty JSON array of tickets. Nest related tickets in an array to group them")
        for entry in entries:
            if entry == []:
                raise Blocked("A batch group cannot be empty")
            yield [normalize(t) for t in (entry if isinstance(entry, list) else [entry])]
    else:
        for path in paths:
            if args.ticket_json or (args.ticket and path.suffix.lower() == ".json"):
                yield [normalize_ticket(read_json(path))]
            elif args.ticket_md or path.suffix.lower() in {".md", ".markdown"}:
                yield [read_ticket_markdown(path)]
            else:
                raise Blocked("Use Markdown or JSON tickets in a batch")


def batch_jobs(args, paths, *, groups=None):
    jobs = {}
    seen = set()
    try:
        for number, group in enumerate(_groups(args, paths) if groups is None else groups, 1):
            for ticket, criteria in group:
                identity = (ticket.get("ticket_source"), ticket.get("ticket_id") or fingerprint([ticket, criteria]))
                if identity in seen:
                    raise Blocked(f"Duplicate issue {identity[1]}. Include ticket_source for different projects")
                seen.add(identity)
            jobs[number] = load_job(args.job, batch_tickets=group, project_profile=args.project_profile,
                                    attachments=args.document, profile_hash=args.profile_hash,
                                    knowledge=getattr(args, "knowledge", None))
    except (Blocked, OSError) as error:
        raise Blocked(f"Batch item {len(jobs) + 1}: {error}") from error
    return jobs


class BatchWorkspace:
    def __init__(self, repo, directory, builds):
        if checkout_changed(repo):
            raise Blocked("Choose a clean project checkout before starting a batch")
        self.base = head(repo)
        self.author = repo_git_author(repo)
        self.store = directory / "workspace"
        self.builds = BoundedSemaphore(builds)
        self.lock = Lock()

    def checkout(self, path, branch):
        # Only the disposable clone owns refs and linked-worktree registrations.
        with self.lock:
            git(self.store, "worktree", "add", "-b", branch, "--", str(path), self.base)
        if head(path) != self.base:
            raise Blocked("Team checkout differs from the batch base")


def _child(directory, number):
    return directory / f"{directory.name}-{number:04d}"


def _approved(path, jobs, base, only):
    path = path.resolve()
    if path.name != "batch.json":
        raise Blocked("For a batch supply the approved batch.json to --use-plan")
    saved = read_json(path)
    if (not isinstance(saved, dict) or saved.get("phase") != "plan" or saved.get("base") != base
            or saved.get("jobs") != [fingerprint(job) for job in jobs.values()]
            or saved.get("summary_sha256") != digest(path.with_suffix(".md"))):
        raise Blocked("Batch plan, inputs, order or base changed. Review a fresh plan before running")
    chosen = set(only or jobs)
    if not chosen <= jobs.keys() or (only and len(chosen) != len(only)):
        raise Blocked("Choose distinct item numbers listed in batch.md")
    plans, shared = {}, {}
    for number in sorted(chosen):
        child = _child(path.parent, number)
        board = read_json(child / "board.json")
        if not isinstance(board, dict) or board.get("status") != "planned":
            raise Blocked(f"Item {number} has no successful plan. Use --only with the approved item numbers")
        check_plan_files(child, board)
        if "summaries" in saved and (not isinstance(saved["summaries"], dict)
                                     or saved["summaries"].get(str(number)) != digest(child / "plan.md")):
            raise Blocked(f"Item {number} summary changed since batch planning")
        plan = read_json(child / "plan.json")
        if (not isinstance(saved.get("plans"), dict) or not isinstance(plan, dict)
                or saved["plans"].get(str(number)) != digest(child / "plan.json")
                or plan.get("job_hash") != fingerprint(jobs[number]) or plan.get("base") != base):
            raise Blocked(f"Item {number} no longer matches the approved plan")
        plans[number] = child / "plan.json"
        # Retain warnings about other branches even when only one item is approved.
        overlaps = saved.get("overlaps")
        item = board.get("batch")
        if not isinstance(item, dict) or item.get("number") != number or item.get("phase") != "plan":
            raise Blocked(f"Invalid planning board for item {number}")
        paths = overlaps.get(str(number)) if isinstance(overlaps, dict) else item.get("overlaps")
        if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
            raise Blocked(f"Invalid shared files for item {number}")
        shared[number] = paths
    return plans, shared


def _shared_files(plans):
    # A shared path is advisory, even if both teams plan to edit it.
    reads, writes = {}, {}
    for number, path in plans.items():
        for task in read_json(path)["tasks"]:
            for key, index in (("read", reads), ("write", writes)):
                for name in task[key]:
                    index.setdefault(name.casefold(), {})[number] = name
    shared = {n: set() for n in plans}
    for key, writers in writes.items():
        users = {**reads.get(key, {}), **writers}
        if len(users) > 1:
            for number, name in users.items():
                shared[number].add(name)
    return {n: sorted(paths) for n, paths in shared.items()}


def batch_status(directory):
    from .delivery import delivery

    rows = []
    for child in sorted(directory.glob("*/board.json")):
        if not child.parent.name.startswith(directory.name + "-"):
            continue
        board = read_json(child)
        if not isinstance(board, dict) or not isinstance(board.get("batch"), dict):
            raise Blocked(f"Invalid team board in {child.parent}")
        rows.append({"run": str(child.parent), **{k: board.get(k) for k in
                     ("batch", "plan_id", "issues", "status", "base", "candidate", "branch", "error")},
                     **delivery(child.parent, board)})
    if not rows:
        raise Blocked("No team boards found. Choose the directory containing the batch")
    return rows


def _summary(directory, phase, base, jobs, workflows, plan_id):
    lines = ["# Batch " + phase, "", f"Base commit {base}", "",
             "Each item has a separate review. Shared files are advisory. No combined result has been tested.", ""]
    approved, summaries, overlaps = {}, {}, {}
    if plan_id:
        lines.extend(["Original plan · " + plan_id, ""])
    for number, workflow in workflows.items():
        board = workflow.board
        child = workflow.run_dir
        if board["status"] == "planned":
            approved[str(number)] = board["plan_sha256"]
            summaries[str(number)] = board["summary_sha256"]
            overlaps[str(number)] = board["batch"]["overlaps"]
        filename = "plan.md" if board["status"] == "planned" else "run-summary.md"
        lines.extend([f"## Item {number} · {board['status']}", ""])
        for issue in board["issues"]:
            lines.append("- " + " / ".join(issue[k] for k in ("ticket_source", "ticket_id", "title") if k in issue))
        lines.extend(["", f"[Review item {number}]({child.name}/{filename})", ""])
        if board["batch"]["overlaps"]:
            lines.extend(["Shared files · " + ", ".join(board["batch"]["overlaps"]), ""])
    write_text(directory / "batch.md", "\n".join(lines))
    write_json(directory / "batch.json", {
        "phase": phase, "base": base, "jobs": [fingerprint(job) for job in jobs.values()],
        "plans": approved, "summary_sha256": digest(directory / "batch.md"),
        **({"plan_id": plan_id} if plan_id else {"summaries": summaries, "overlaps": overlaps}),
    })


def run_batch(args, repo, directory, paths, copilot, local, *, check_only=False):
    teams = 2 if args.teams is None else args.teams
    builds = 1 if args.builds is None else args.builds
    if not 1 <= teams <= 16 or not 1 <= builds <= 16:
        raise Blocked("Use 1–16 teams and 1–16 concurrent builds per batch")
    if args.only and not args.use_plan:
        raise Blocked("Select approved items with --use-plan batch.json --only 1 3")
    jobs = batch_jobs(args, paths)
    workspace = BatchWorkspace(repo, directory, builds)
    phase = "execute" if args.use_plan else "plan"
    plan_id = args.use_plan.resolve().parent.name if args.use_plan else None
    plans, shared = _approved(args.use_plan, jobs, workspace.base, args.only) if args.use_plan else ({}, {})
    if check_only:
        print(f"Inputs match batch {args.use_plan.parent.name} at {workspace.base}. "
              f"Up to {min(teams, len(plans))} concurrent teams and {builds} concurrent builds.")
        for number in plans:
            names = [issue.get("ticket_id", issue["title"]) for issue in jobs[number]["issues"]]
            print(f"Item {number} · {', '.join(names)} · shared files: {', '.join(shared[number]) or 'none'}")
        print("No work started or tests run.")
        return 0
    with reserve(args.use_plan, plans):
        return _dispatch(args, repo, directory, copilot, local, workspace, teams, jobs, plans, shared, phase, plan_id)


def _dispatch(args, repo, directory, copilot, local, workspace, teams, jobs, plans, shared, phase, plan_id):
    directory.mkdir(parents=True)
    print(f"Batch directory: {directory}", flush=True)
    workflows = {}
    for number in plans or jobs:
        child = _child(directory, number)
        child.mkdir()
        item = {"id": directory.name, "number": number, "phase": phase, "team": None,
                "overlaps": shared.get(number, [])}
        workflows[number] = Workflow(repo, child, jobs[number], args.workers, args.repairs, args.provider,
                                     args.model, role_models=args.role_models,
                                     role_reasoning_effort=args.role_reasoning_efforts, batch=workspace, item=item,
                                     plan_id=plan_id)
    slots = SimpleQueue()
    for index in range(1, teams + 1):
        slots.put(index)

    def process(number):
        workflow = workflows[number]
        slot = slots.get()
        try:
            workflow.board["batch"]["team"] = slot
            workflow.stage("starting")
            print(f"Team {slot} · item {number} · {workflow.run_dir}", flush=True)
            workflow.provider = local(args) if args.provider == "local" else copilot(args, workflow.run_dir)
            workflow.execute(plan_only=not plans, previous=plans.get(number))
        except (Blocked, OSError, UnicodeError, EOFError) as error:
            workflow.block(error)
            print(f"Item {number} blocked: {error}", flush=True)
        finally:
            slots.put(slot)

    try:
        if plans:
            clone(repo, workspace.store, workspace.base, preserve_lfs=jobs[1].get("git_lfs"), checkout=False)
        with ThreadPoolExecutor(max_workers=teams) as pool:
            futures = [pool.submit(process, n) for n in workflows]
            try:
                for future in futures:
                    future.result()
            except BaseException:
                for future in futures:
                    future.cancel()
                raise
    finally:
        if not plans:
            shared = _shared_files({n: w.run_dir / "plan.json" for n, w in workflows.items()
                                    if w.board["status"] == "planned"})
        for number, workflow in workflows.items():
            if workflow.board["status"] not in {"planned", "ready_for_human_review", "blocked"}:
                workflow.block("Batch interrupted before this item completed")
            if shared.get(number) and not plans:
                workflow.board["batch"]["overlaps"] = shared[number]
                workflow.save()
        _summary(directory, phase, workspace.base, jobs, workflows, plan_id)
    blocked = [n for n, w in workflows.items() if w.board["status"] == "blocked"]
    print(f"Batch {phase} · {len(workflows)} items · {len(blocked)} blocked · {directory / 'batch.md'}")
    return 2 if blocked else 0
