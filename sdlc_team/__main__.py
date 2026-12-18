import argparse
import json
import os
import sys
import uuid
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

from .common import Blocked, read_json
from .coordination import reserve
from .job import load_job
from .providers import CopilotModel, LocalModel
from .repository import project_root
from .samples import SAMPLES, list_samples, prepare_sample
from .saved_plans import capture, check_single, remember, restore
from .settings import apply_settings, default_runs, default_settings
from .workflow import Workflow, export_agents


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Plan, implement, review, and verify a local Git change")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Start a new isolated run")
    run.add_argument("--repo", type=Path, help="Clean local checkout at the intended base commit")
    run.add_argument("--settings", type=Path, help="Local defaults saved by the setup wizard")
    run.add_argument("--job", type=Path, help="JSON goal and acceptance criteria. Optional if the ticket includes criteria")
    issue = run.add_mutually_exclusive_group()
    issue.add_argument("--ticket", type=Path, action="append", help="Ticket file (.json, .md or .markdown). Repeat for a batch")
    issue.add_argument("--ticket-json", type=Path, action="append", help="Saved ticket or equivalent MCP result")
    issue.add_argument("--ticket-md", type=Path, action="append", help="Local Markdown ticket with acceptance criteria")
    issue.add_argument("--batch", type=Path, action="append",
                       help="JSON list of issues or findings. Nest related tickets in an array to share a branch")
    run.add_argument("--teams", type=int, help="Concurrent teams per batch (1–16, default 2)")
    run.add_argument("--builds", type=int, help="Concurrent verification jobs per batch (1–16, default 1)")
    run.add_argument("--only", type=int, nargs="+", help="Execute only these approved batch item numbers with --use-plan")
    issue.add_argument("--sample", type=str.upper, choices=SAMPLES,
                       help="Plan a disposable sample. Only --use-plan or --resume can start its implementation")
    run.add_argument("--project-profile", type=Path, help="Reusable approved project checks and file scope")
    run.add_argument("--document", type=Path, action="append", default=[], help="Supporting Markdown or text file")
    run.add_argument("--runs", type=Path, help="Directory outside the target checkout")
    run.add_argument("--provider", choices=("local", "copilot"), help="Defaults to the saved provider or Copilot")
    run.add_argument("--endpoint", action="append", default=None,
                     help="Local OpenAI-compatible API base URL (include /v1; repeatable or comma-separated for load balancing)")
    run.add_argument("--model", help="Local server model ID or a Copilot subscription model ID (default: GPT-6 Luna)")
    run.add_argument("--role-model", action="append", default=[], metavar="ROLE=MODEL",
                     help="Override the model for a role (repeatable)")
    run.add_argument("--reasoning-effort", help="Optional reasoning effort level (Copilot CLI or local provider)")
    run.add_argument("--role-reasoning-effort", action="append", default=[], metavar="ROLE=LEVEL",
                     help="Override reasoning effort for a role (repeatable)")
    run.add_argument("--max-output-tokens", type=int, help="Local provider output budget (default: 12000)")
    run.add_argument("--model-timeout", type=int, default=180)
    run.add_argument("--copilot-exe", help="Copilot executable or absolute path to it (default: copilot)")
    run.add_argument("--copilot-home", help="Dedicated Copilot settings directory for scheduled runs")
    run.add_argument("--worker-skills", action="store_true",
                     help="Allow headless Copilot calls to load personal skills (off by default)")
    run.add_argument("--workers", type=int, default=2, help="Maximum concurrent specialist requests (1–8)")
    run.add_argument("--repairs", type=int, default=1, help="Maximum verification repair attempts (0–6)")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--plan-only", action="store_true", help="Write a task board without applying edits")
    mode.add_argument("--use-plan", type=Path, help="Execute a previously generated plan pinned to this job and HEAD")
    mode.add_argument("--resume", type=Path, help="Retry a run in a new directory, reusing matching validated worker drafts")
    run.add_argument("--resume-repairs", action="store_true",
                     help="With --resume, restore the last recorded repair and verify it again")
    plans = commands.add_parser("plans", help="List saved plans and the latest execution for each item")
    plans.add_argument("--runs", type=Path)
    plans.add_argument("--ticket-id", "--issue", dest="issue")
    plans.add_argument("--source")
    plans.add_argument("--id", help="Show one specific plan, including older entries")
    execute = commands.add_parser("execute", help="Start a reviewed Copilot plan by its local ID after approval")
    execute.add_argument("plan_id")
    execute.add_argument("--runs", type=Path, help="Original private runs folder")
    execute.add_argument("--check", action="store_true", help="Check inputs only, without models, edits or builds")
    execute.add_argument("--only", type=int, nargs="+", help="Approved batch item numbers")
    execute.add_argument("--combine-from", help="Cherry-pick selected verified items from this batch execution ID")
    execute.add_argument("--combine-key", help="Exact combination fingerprint returned by --check")
    execute.add_argument("--teams", type=int, help="Override the saved concurrent team limit")
    execute.add_argument("--builds", type=int, help="Override the saved concurrent build limit")
    execute.add_argument("--repairs", type=int, help="Override the saved repair budget (0–6)")
    setup = commands.add_parser("setup", help="Check this computer or remember a work project")
    setup.add_argument("--settings", type=Path, help="File for local defaults")
    setup.add_argument("--advanced", action="store_true", help="Configure models and optional integrations")
    doctor = commands.add_parser("doctor", help="Check local prerequisites without contacting Copilot or building")
    doctor.add_argument("--settings", type=Path)
    doctor.add_argument("--repo", type=Path, help="Check a specific local project instead of the saved project")
    commands.add_parser("samples", help="List practice projects and check for their build tools locally")
    dashboard = commands.add_parser("dashboard", help="Watch local assignments and verification in your browser")
    dashboard.add_argument("--runs", type=Path, help="Directory containing SDLC runs")
    dashboard.add_argument("--port", type=int, default=0, help="Loopback port (default: choose a free port)")
    dashboard.add_argument("--no-open", action="store_true", help="Print the private URL without opening a browser")
    notes = commands.add_parser("knowledge", help="Show, preview, approve or forget a local project brief")
    notes.add_argument("--runs", type=Path)
    notes.add_argument("--repo", type=Path)
    notes.add_argument("--settings", type=Path)
    action = notes.add_mutually_exclusive_group()
    action.add_argument("--draft", type=Path)
    action.add_argument("--forget", metavar="CURRENT_ID")
    notes.add_argument("--approve", metavar="REVIEW_HASH")
    inspect = commands.add_parser("inspect", help="Map committed project files and guidance locally without starting work")
    inspect.add_argument("--repo", type=Path, help="Git checkout (defaults to the saved project)")
    inspect.add_argument("--settings", type=Path)
    inspect.add_argument("--focus", action="append", default=[], help="Repo-relative file or glob, repeatable")
    inspect.add_argument("--goal", default="", help="Rank likely files and skills using the task description")
    chat = commands.add_parser("chat", help="Open Copilot CLI with the SDLC Team intake agent")
    chat.add_argument("--settings", type=Path, help="Saved executable path for Copilot CLI")
    chat.add_argument("--trust-saved-project", action="store_true",
                      help="Also trust the saved project directory and its local agent and skill definitions for this chat")
    status = commands.add_parser("status", help="Print a run's board as JSON")
    status.add_argument("run_dir", type=Path)
    batch_status = commands.add_parser("batch-status", help="List all issues and teams in one local batch")
    batch_status.add_argument("directory", type=Path)
    brief = commands.add_parser("briefing", help="Recover recent plan decisions and team checkpoints")
    brief.add_argument("--runs", type=Path)
    brief.add_argument("--repo", type=Path)
    brief.add_argument("--plan", help="Show only teams for this plan ID")
    recent = commands.add_parser("recent", help="Find recent local runs, optionally by ticket")
    recent.add_argument("--runs", type=Path)
    recent.add_argument("--ticket-id", "--issue", dest="issue")
    recent.add_argument("--source", help="Select the ticket source when different projects reuse an ID")
    recent.add_argument("--commit", help="Match an exact candidate commit from a review")
    recent.add_argument("--run-id", help="Match the exact run folder name, including batch item suffix")
    report = commands.add_parser("report", help="Check saved run evidence and summarize it for chat")
    report.add_argument("run_dir", type=Path)
    sessions = commands.add_parser("sessions", help="Match this run's workers to local Copilot sessions")
    sessions.add_argument("run_dir", type=Path)
    sessions.add_argument("--copilot-exe", default="copilot")
    merge = commands.add_parser("record-merge", help="Verify a reported merge against a fresh target checkout")
    merge.add_argument("run_dir", type=Path)
    merge.add_argument("--repo", required=True, type=Path, help="Checkout of the destination repository")
    merge.add_argument("--remote", default="origin")
    merge.add_argument("--review-ref", help="Confirmed host/team/project#42, without credentials")
    merge.add_argument("--target", required=True, help="Destination branch")
    merge.add_argument("--commit", required=True, help="Full reviewed source SHA from the host")
    merge.add_argument("--landed", required=True, help="Full merge or squash SHA from the host")
    merge.add_argument("--tip", required=True, help="Current destination SHA from the host")
    agents = commands.add_parser("export-agents", help="Write native Copilot custom agent profiles")
    agents.add_argument("destination", type=Path, help="For example, a repository's .github/agents directory")
    tools = commands.add_parser("mcp-tools", help="List an existing MCP server's tools and argument schemas")
    ticket = commands.add_parser("mcp-ticket", help="Export one issue through a configured ticket MCP read tool")
    for command in (tools, ticket):
        command.add_argument("--config", type=Path, required=True, help="MCP config JSON")
        command.add_argument("--server", required=True, help="Server name from the config")
    ticket.add_argument("--tool", required=True, help="Exact ticket read tool from mcp-tools")
    ticket.add_argument("--ticket-id", "--issue", required=True, dest="ticket_id")
    ticket.add_argument("--id-arg", default="id", help="Read tool argument for the ticket ID")
    ticket.add_argument("--id-type", choices=("string", "integer"), default="string")
    ticket.add_argument("--id-field", help="Response field to compare to the requested ID")
    ticket.add_argument("--source", help="Local tracker/project label for run history")
    ticket.add_argument("--arguments", type=Path, help="Optional JSON file with additional tool arguments")
    ticket.add_argument("--output", type=Path, required=True, help="Output JSON for run --ticket-json")
    return parser.parse_args(argv)


def main():
    args = parse_args()
    workflow = None
    reservations = ExitStack()
    try:
        if args.command == "dashboard":
            from .dashboard import serve

            serve(args.runs or default_runs(), args.port, not args.no_open)
            return 0
        if args.command in ("inspect", "knowledge"):
            from .common import path_patterns
            from .orientation import Orientation
            from .repository import Snapshot, head
            from .settings import read_settings

            repo = args.repo
            if not repo:
                settings = args.settings or default_settings()
                repo = read_settings(settings).get("repo") if settings.exists() else None
            if not repo:
                raise Blocked("Tell SDLC Team the project folder or specify --repo")
            root = project_root(Path(repo).resolve())
            if args.command == "knowledge":
                from .knowledge import knowledge
                result = knowledge((args.runs or default_runs()).resolve(), root, draft=args.draft,
                                   approve=args.approve, forget=args.forget)
                print(json.dumps(result, indent=2))
                return 0
            base = head(root)
            focus = path_patterns([item.replace("\\", "/") for item in args.focus])
            scan = Orientation(Snapshot(root, revision=base), focus, args.goal)
            print(json.dumps({"project": root.name, "committed_only": True, "base": base,
                              **scan.preview()}, indent=2))
            return 0
        if args.command == "samples":
            list_samples()
            return 0
        if args.command == "setup":
            from .setup_wizard import setup_wizard

            return setup_wizard(args.settings or default_settings(), advanced=args.advanced)
        if args.command == "doctor":
            from .doctor import doctor

            return doctor(args.settings or default_settings(), args.repo)
        if args.command == "chat":
            from .setup_wizard import start_chat

            return start_chat(args.settings or default_settings(), trust_project=args.trust_saved_project)
        if args.command == "batch-status":
            from .batch import batch_status

            print(json.dumps(batch_status(args.directory.resolve()), indent=2))
            return 0
        if args.command == "sessions":
            from .sessions import local_sessions

            print(json.dumps(local_sessions(args.run_dir.resolve(), executable=args.copilot_exe), indent=2))
            return 0
        if args.command == "record-merge":
            from .delivery import record_merge

            result = record_merge(args.run_dir.resolve(), args.repo.resolve(), commit=args.commit,
                                  landed=args.landed, target=args.target, tip=args.tip, remote=args.remote,
                                  review_ref=args.review_ref)
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "status":
            from .delivery import delivery

            folder = args.run_dir.resolve()
            board = read_json(folder / "board.json")
            print(json.dumps({**board, **delivery(folder, board)}, indent=2, ensure_ascii=True))
            return 0
        if args.command == "briefing":
            from .briefing import briefing
            result = briefing((args.runs or default_runs()).resolve(),
                              project_root(args.repo.resolve()) if args.repo else None, args.plan,
                              limit=100 if args.plan else 20)
            print(json.dumps(result, indent=2))
            return 0
        if args.command in ("recent", "plans", "report"):
            from .report import recent_runs, run_report, saved_plans

            if args.command == "report":
                result = run_report(args.run_dir.resolve())
            else:
                root = (args.runs or default_runs()).resolve()
                result = (saved_plans(root, args.issue, args.source, args.id) if args.command == "plans"
                          else recent_runs(root, args.issue, args.source, commit=args.commit, run_id=args.run_id))
            print(json.dumps(result, indent=2, ensure_ascii=True))
            return 0
        if args.command == "export-agents":
            export_agents(args.destination.resolve())
            return 0
        if args.command in ("mcp-tools", "mcp-ticket"):
            from .mcp_intake import mcp_command

            mcp_command(args)
            return 0
        saved = args.command == "execute"
        if not saved and os.environ.get("SDLC_TEAM_CHIEF") and not (args.plan_only or args.use_plan or args.resume):
            raise Blocked("Use --plan-only first. Review the saved plan before running it")
        check_only = saved and args.check
        combination = args.combine_from if saved else None
        key = args.combine_key if saved else None
        if key is not None and not combination:
            raise Blocked("Use --combine-key only with --combine-from")
        if combination is not None and (not combination or not args.only or len(args.only) < 2
                or any(v is not None for v in (args.teams, args.builds, args.repairs))):
            raise Blocked("To combine, select at least two items with --only and omit team, build and repair overrides")
        if saved:
            args = restore(args, parse_args(["run"]))
        tickets = args.ticket or args.ticket_json or args.ticket_md or []
        batch = bool(args.batch or len(tickets) > 1)
        if combination and not batch:
            raise Blocked("Only independent items in a saved batch can be combined")
        inputs = capture(args) if args.plan_only or batch else None
        if args.batch:
            if len(args.batch) != 1:
                raise Blocked("Supply one --batch file containing all issues")
            args.batch = args.batch[0]
        if not batch and any(value is not None for value in (args.teams, args.builds, args.only)):
            raise Blocked("Use batch options with --batch or repeated --ticket inputs")
        if batch and args.resume:
            raise Blocked("Retry batch items with the original --use-plan batch.json and --only item numbers")
        if args.resume_repairs and not args.resume:
            raise Blocked("--resume-repairs requires --resume and a blocked run with a saved repair")
        if not batch and tickets:
            args.ticket = args.ticket[0] if args.ticket else None
            args.ticket_json = args.ticket_json[0] if args.ticket_json else None
            args.ticket_md = args.ticket_md[0] if args.ticket_md else None
        if args.sample:
            prepare_sample(args)
        if args.ticket and not batch:
            suffix = args.ticket.suffix.casefold()
            if suffix == ".json":
                args.ticket_json = args.ticket
            elif suffix in {".md", ".markdown"}:
                args.ticket_md = args.ticket
            else:
                raise Blocked("Use --ticket for .json or .md files, or specify --ticket-json or --ticket-md")
        explicit_repo = args.repo is not None
        if explicit_repo:
            args.repo = project_root(args.repo.resolve())
        apply_settings(args)
        if args.provider != "copilot":
            inputs = None
        if not 1 <= args.workers <= 8 or not 0 <= args.repairs <= 6 or not 1 <= args.model_timeout <= 3600:
            raise Blocked("Use 1–8 workers, 0–6 repairs, and a model timeout of 1–3600 seconds")
        if args.provider == "copilot" and (args.endpoints or args.max_output_tokens is not None):
            raise Blocked("Endpoint and output-token budget are local-provider options")
        if args.max_output_tokens is not None and not 256 <= args.max_output_tokens <= 65536:
            raise Blocked("The local output-token budget must be between 256 and 65536")
        if not batch and not args.job and not args.ticket_md and not args.ticket_json:
            raise Blocked("Provide a job JSON file or a ticket")
        repo = args.repo if explicit_repo else project_root(args.repo)
        if saved and repo != args.saved_root:
            raise Blocked("The saved checkout now resolves to a different project. Review a fresh plan")
        if inputs is not None:
            inputs["root"] = str(repo)
        root = (args.runs or default_runs()).resolve()
        if root.is_relative_to(repo):
            raise Blocked("Place --runs outside the target repository")
        from .knowledge import for_run
        args.knowledge = None if args.sample else for_run(root, repo)
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
        run_dir = root / run_id
        if combination:
            from .combine import prepare

            spec = prepare(args, tickets, repo, root, combination)
            if check_only:
                print(json.dumps(spec.preview(), indent=2))
                return 0
            if key != spec.key:
                raise Blocked("Preview the exact selection with --check and pass its unchanged --combine-key")
            reservations.enter_context(reserve(args.use_plan, args.only))
            run_dir.mkdir(parents=True)
            print(f"Combined run directory: {run_dir}", flush=True)
            workflow = spec.workflow(args, repo, run_dir)
            workflow.provider = CopilotModel(args, run_dir)
            workflow.execute()
            return 0
        if batch:
            from .batch import run_batch

            result = run_batch(args, repo, run_dir, tickets, CopilotModel, LocalModel, check_only=check_only)
            if not args.use_plan:
                remember(run_dir, inputs, batch=True)
            return result
        job = load_job(args.job, args.ticket_json, ticket_markdown=args.ticket_md, project_profile=args.project_profile,
                       attachments=args.document, profile_hash=args.profile_hash, knowledge=args.knowledge)
        if saved:
            check_single(repo, job, args.use_plan)
        if check_only:
            print(f"Inputs match plan {args.use_plan.parent.name}. No work started or tests run.")
            return 0
        reservations.enter_context(reserve(args.use_plan, [0]))
        run_dir.mkdir(parents=True)
        print(f"Run directory: {run_dir}", flush=True)
        workflow = Workflow(repo, run_dir, job, args.workers, args.repairs, args.provider, args.model,
                            role_models=args.role_models, role_reasoning_effort=args.role_reasoning_efforts,
                            sample=args.sample, plan_id=args.use_plan.resolve().parent.name if args.use_plan else None)
        workflow.provider = LocalModel(args) if args.provider == "local" else CopilotModel(args, run_dir)
        workflow.execute(args.plan_only, args.use_plan, resume=args.resume, resume_repairs=args.resume_repairs)
        if args.plan_only:
            remember(run_dir, inputs, batch=False)
        return 0
    except (Blocked, OSError, UnicodeError, EOFError, KeyboardInterrupt) as error:
        message = str(error) or "Run interrupted"
        if workflow:
            workflow.block(message)
        print(message, file=sys.stderr)
        return 2
    finally:
        reservations.close()


if __name__ == "__main__":
    sys.exit(main())
