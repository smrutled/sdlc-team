"""Resolve a built-in ticket to its disposable project, never a saved work checkout."""

import re
import uuid

from .common import Blocked, read_json
from .doctor import inspect_profile, missing_tools
from .report import check_plan_files
from .repository import git, project_root
from .settings import TOOLKIT_ROOT, default_runs


EXAMPLES = TOOLKIT_ROOT / "examples"
SAMPLES = {
    "DEMO-12": ("utilities", "Python utilities", "utilities-project-profile.json"),
    "DEMO-24": ("game", "Python terminal puzzle", "game/project-profile.json"),
    "DEMO-30": ("desktop", "C# plugin and C++ DLL", "desktop/project-profile.json"),
    "DEMO-41": ("tideglass", "C++ sailing game with independent QA", "tideglass/project-profile.json"),
}


def list_samples():
    print("Practice projects | Local tool discovery only. No planning or builds.")
    for key, (_, description, filename) in SAMPLES.items():
        profile, _ = inspect_profile(EXAMPLES / filename)
        missing = ["Visual Studio" if name == "vs_install" else name for name in missing_tools(profile)]
        status = "missing " + ", ".join(missing) if missing else "profile tools detected"
        print(f"{key}  {description} ({status})")


def prepare_sample(args):
    if args.repo or args.project_profile or args.job or args.document:
        raise Blocked("A sample supplies its own checkout, profile and ticket. Omit project and document options.")
    key = args.sample
    scenario, _, filename = SAMPLES[key]
    root = (args.runs or default_runs()).resolve()
    if args.use_plan or args.resume:
        plan = (args.use_plan or args.resume / "plan.json").resolve()
        run = plan.parent
        group = run.parent
        if (plan.name != "plan.json" or group.parent != root
                or not re.fullmatch(f"{key}-[a-f0-9]{{8}}", group.name)):
            raise Blocked(f"Choose the exact saved {key} sample plan under the selected run folder.")
        board = read_json(run / "board.json")
        expected = "planned" if args.use_plan else "blocked"
        if (not isinstance(board, dict) or board.get("sample") != key or board.get("ticket_id") != key
                or board.get("status") != expected or not board.get("plan_sha256") or not board.get("summary_sha256")):
            raise Blocked(f"Expected a {expected} {key} sample with a saved plan.")
        check_plan_files(run, board)
        source = group / "source"
        if not source.is_dir() or source.resolve() != source or project_root(source) != source:
            raise Blocked("The original sample checkout is missing or moved. Plan a new sample.")
    else:
        from examples.create_demo import create_demo

        args.plan_only = True
        group = root / f"{key}-{uuid.uuid4().hex[:8]}"
        group.mkdir(parents=True)
        source = group / "source"
        create_demo(source, scenario, git=git)
    args.repo = source
    args.runs = group
    args.project_profile = EXAMPLES / filename
    ticket = EXAMPLES / "tickets" / key
    if key == "DEMO-12":
        args.ticket_json = ticket.with_suffix(".json")
    else:
        args.ticket_md = ticket.with_suffix(".md")
    args.provider = args.provider or "copilot"
