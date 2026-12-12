from pathlib import Path

from .common import Blocked, fields, read_json, string
from .protocol import WORKERS
from .providers import local_endpoints, validate_copilot_model, validate_copilot_reasoning_effort


TOOLKIT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SETTINGS = TOOLKIT_ROOT / ".sdlc-settings.local.json"
MODEL_ROLES = WORKERS | {"chief", "checker", "repair"}


def validate_role_models(models, provider):
    fields(models, (), MODEL_ROLES)
    for model in models.values():
        string(model, 180)
        if provider == "copilot":
            validate_copilot_model(model)


def validate_role_reasoning_effort(levels, provider):
    fields(levels, (), MODEL_ROLES)
    for level in levels.values():
        string(level, 40)
        if provider == "copilot":
            validate_copilot_reasoning_effort(level)


def read_settings(path):
    values = read_json(path)
    fields(values, ("provider",), (
        "endpoint", "endpoints", "model", "copilot_exe", "repo", "project_profile",
        "role_models", "reasoning_effort", "role_reasoning_effort",
    ))
    for key, value in values.items():
        if key not in {"role_models", "role_reasoning_effort", "endpoints"}:
            string(value)
    provider = values["provider"]
    if provider not in {"copilot", "local"}:
        raise Blocked("The setup file must select Copilot or a local model")
    if "endpoints" in values:
        if not isinstance(values["endpoints"], list) or not local_endpoints(values["endpoints"]):
            raise Blocked("Local endpoints must be a non-empty list of HTTP(S) URLs")
    if provider == "local" and (("endpoint" not in values and "endpoints" not in values) or "model" not in values):
        raise Blocked("Local model setup needs an endpoint and model ID")
    if (provider == "local" and "copilot_exe" in values) or (
        provider == "copilot" and ("endpoint" in values or "endpoints" in values)
    ):
        raise Blocked("The setup file contains options for a different provider. Run setup again")
    if "project_profile" in values and "repo" not in values:
        raise Blocked("A saved test profile must have a saved project folder")
    if "reasoning_effort" in values and provider == "copilot":
        validate_copilot_reasoning_effort(values["reasoning_effort"])
    validate_role_models(values.get("role_models", {}), provider)
    validate_role_reasoning_effort(values.get("role_reasoning_effort", {}), provider)
    return values


def apply_settings(args):
    values = read_settings(args.settings) if args.settings else {}
    saved_provider = values.get("provider")
    args.provider = args.provider or saved_provider
    if not args.provider:
        raise Blocked("Choose --provider or use --settings with a file from the setup wizard")
    if args.provider == saved_provider:
        for option in ("model", "copilot_exe", "reasoning_effort"):
            if getattr(args, option, None) is None and option in values:
                setattr(args, option, values.get(option))
    explicit_endpoints = local_endpoints(getattr(args, "endpoint", None))
    if explicit_endpoints:
        args.endpoints = explicit_endpoints
    elif args.provider == saved_provider:
        saved_endpoints = values.get("endpoints") or ([values["endpoint"]] if "endpoint" in values else [])
        args.endpoints = local_endpoints(saved_endpoints)
    else:
        args.endpoints = []
    args.endpoint = args.endpoints[0] if args.endpoints else None
    overrides = {}
    for assignment in getattr(args, "role_model", ()):
        role, separator, model = assignment.partition("=")
        if not separator or role not in MODEL_ROLES or role in overrides:
            raise Blocked(f"Use one --role-model ROLE=MODEL per role. Roles: {', '.join(sorted(MODEL_ROLES))}")
        overrides[role] = model
    saved_models = values.get("role_models", {}) if args.provider == saved_provider else {}
    args.role_models = {**saved_models, **overrides}
    validate_role_models(args.role_models, args.provider)

    effort_overrides = {}
    for assignment in getattr(args, "role_reasoning_effort", ()):
        role, separator, level = assignment.partition("=")
        if not separator or role not in MODEL_ROLES or role in effort_overrides:
            raise Blocked(f"Use one --role-reasoning-effort ROLE=LEVEL per role. Roles: {', '.join(sorted(MODEL_ROLES))}")
        effort_overrides[role] = level
    saved_efforts = values.get("role_reasoning_effort", {}) if args.provider == saved_provider else {}
    args.role_reasoning_efforts = {**saved_efforts, **effort_overrides}
    validate_role_reasoning_effort(args.role_reasoning_efforts, args.provider)
    if getattr(args, "reasoning_effort", None) and args.provider == "copilot":
        validate_copilot_reasoning_effort(args.reasoning_effort)

    args.copilot_exe = args.copilot_exe or "copilot"
    saved_repo = Path(values["repo"]).resolve() if "repo" in values else None
    args.repo = args.repo or saved_repo
    if not args.repo:
        raise Blocked("Choose a project folder using --repo or save one in the setup wizard")
    if args.project_profile is None and args.repo.resolve() == saved_repo and "project_profile" in values:
        args.project_profile = Path(values["project_profile"])
