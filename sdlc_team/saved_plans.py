"""Private pointers to the original Copilot inputs. Never replay a shell command."""
import re
from pathlib import Path

from .common import Blocked, fields, read_json, string, write_json
from .evidence import digest
from .report import check_plan_files
from .repository import checkout_changed, head
from .settings import default_runs
from .workflow import fingerprint


PLAN_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{8}")
_PATHS = ("repo", "settings", "job", "project_profile")
_FILES = ("ticket", "ticket_json", "ticket_md", "batch", "document")
_LIMITS = ("teams", "builds", "workers", "repairs", "model_timeout")
_MODELS = ("model", "reasoning_effort", "role_model", "role_reasoning_effort")


def capture(args):
    # Capture the operator's options before applying settings or normalizing ticket paths.
    if (args.sample or args.use_plan or args.resume or args.copilot_home or args.copilot_exe
            or args.provider == "local"):
        return None
    inputs = {key: getattr(args, key) for key in (*_LIMITS, *_MODELS)}
    for key in _PATHS:
        value = getattr(args, key)
        inputs[key] = str(value.absolute()) if value else None
    for key in _FILES:
        inputs[key] = [str(path.absolute()) for path in getattr(args, key) or []]
    inputs["settings_hash"] = digest(args.settings) if args.settings else None
    inputs["worker_skills"] = args.worker_skills
    return inputs


def _index(root, plan_id):
    path = root / ".inputs" / (plan_id + ".local.json")
    if path.resolve() != path:
        raise Blocked("Use the private runs folder directly, without linked input records")
    return path


def remember(directory, inputs, batch):
    if inputs is None:
        return
    path = _index(directory.parent, directory.name)
    path.parent.mkdir(exist_ok=True)
    manifest = directory / ("batch.json" if batch else "plan.json")
    record = {"id": directory.name, "inputs": inputs, "batch": batch, "manifest": digest(manifest),
              "summary": digest(manifest.with_suffix(".md"))}
    write_json(path, {"record": record, "sha256": fingerprint(record)})
    print(f"Saved plan ID {directory.name}. Review the plan before approving execution.")


def restore(request, args):
    root = (request.runs or default_runs()).resolve()
    if not PLAN_ID.fullmatch(request.plan_id):
        raise Blocked("Use the saved plan ID from plans, without a folder or filename")
    path = _index(root, request.plan_id)
    if not path.is_file():
        raise Blocked("No saved inputs for this ID here. Check the runs folder. For older plans use the "
                      "original inputs with --use-plan or make a new plan. Never recreate inputs by guessing.")
    data = read_json(path)
    fields(data, ("record", "sha256"))
    record = data["record"]
    fields(record, ("id", "inputs", "batch", "manifest", "summary"))
    if (record["id"] != request.plan_id or fingerprint(record) != data["sha256"]
            or type(record["batch"]) is not bool):
        raise Blocked("Saved input record changed. Review a fresh plan")
    directory = root / request.plan_id
    manifest = directory / ("batch.json" if record["batch"] else "plan.json")
    if (manifest.resolve() != manifest or digest(manifest) != record["manifest"]
            or digest(manifest.with_suffix(".md")) != record["summary"]):
        raise Blocked("Saved plan or summary changed. Review a fresh plan")
    if record["batch"] and not read_json(manifest).get("plans"):
        raise Blocked("Planning was blocked for every item. Review the questions in batch.md and plan again")
    inputs = record["inputs"]
    fields(inputs, (*_PATHS, *_FILES, *_LIMITS, *_MODELS, "settings_hash", "root"), ("worker_skills",))
    args.worker_skills = inputs.get("worker_skills", False)
    if type(args.worker_skills) is not bool:
        raise Blocked("Invalid worker skill setting")

    def local_path(value):
        result = Path(string(value))
        if not result.is_absolute():
            raise Blocked("Expected absolute saved input paths")
        return result

    args.saved_root = local_path(inputs["root"])
    for key in _PATHS:
        if inputs[key] is not None:
            setattr(args, key, local_path(inputs[key]))
    for key in _FILES:
        if not isinstance(inputs[key], list):
            raise Blocked("Invalid saved files")
        if inputs[key]:
            setattr(args, key, [local_path(value) for value in inputs[key]])
    for key in _LIMITS:
        if inputs[key] is not None and type(inputs[key]) is not int:
            raise Blocked("Invalid saved execution limits")
        setattr(args, key, inputs[key])
    for key in _MODELS:
        value = inputs[key]
        if key.startswith("role_"):
            if not isinstance(value, list):
                raise Blocked("Invalid saved role settings")
            value = [string(v) for v in value]
        elif value is not None:
            value = string(value)
        setattr(args, key, value)
    if args.settings and digest(args.settings) != inputs["settings_hash"]:
        raise Blocked("Setup settings changed since planning. Review a fresh plan")
    args.provider = "copilot"
    args.runs, args.use_plan, args.only = root, manifest, request.only
    for key in ("teams", "builds", "repairs"):
        if getattr(request, key) is not None:
            setattr(args, key, getattr(request, key))
    return args


def check_single(repo, job, path):
    board = read_json(path.with_name("board.json"))
    check_plan_files(path.parent, board)
    plan = read_json(path)
    if (board.get("status") != "planned" or checkout_changed(repo) or plan["base"] != head(repo)
            or plan["job_hash"] != fingerprint(job)):
        raise Blocked("Plan, inputs or checkout changed. Review a fresh plan")
