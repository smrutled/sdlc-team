from pathlib import Path

from .common import Blocked, fields, read_json, string
from .protocol import WORKERS
from .providers import validate_copilot_model


TOOLKIT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SETTINGS = TOOLKIT_ROOT / ".sdlc-settings.local.json"
MODEL_ROLES = WORKERS | {"chief", "checker", "repair"}


def validate_role_models(models, provider):
    fields(models, (), MODEL_ROLES)
    for model in models.values():
        string(model, 180)
        if provider == "copilot":
            validate_copilot_model(model)


def read_settings(path):
    values = read_json(path)
    fields(values, ("provider",), ("endpoint", "model", "copilot_exe", "repo", "project_profile", "role_models"))
    for key, value in values.items():
        if key != "role_models":
            string(value)
    provider = values["provider"]
    if provider not in {"copilot", "local"}:
        raise Blocked("The setup file must select Copilot or a local model")
    if provider == "local" and ("endpoint" not in values or "model" not in values):
        raise Blocked("Local model setup needs an endpoint and model ID")
    if (provider == "local" and "copilot_exe" in values) or (provider == "copilot" and "endpoint" in values):
        raise Blocked("The setup file contains options for a different provider. Run setup again")
    if "project_profile" in values and "repo" not in values:
        raise Blocked("A saved test profile must have a saved project folder")
    validate_role_models(values.get("role_models", {}), provider)
    return values


def apply_settings(args):
    values = read_settings(args.settings) if args.settings else {}
    saved_provider = values.get("provider")
    args.provider = args.provider or saved_provider
    if not args.provider:
        raise Blocked("Choose --provider or use --settings with a file from the setup wizard")
    if args.provider == saved_provider:
        for option in ("endpoint", "model", "copilot_exe"):
            if getattr(args, option) is None:
                setattr(args, option, values.get(option))
    overrides = {}
    for assignment in getattr(args, "role_model", ()):
        role, separator, model = assignment.partition("=")
        if not separator or role not in MODEL_ROLES or role in overrides:
            raise Blocked(f"Use one --role-model ROLE=MODEL per role. Roles: {', '.join(sorted(MODEL_ROLES))}")
        overrides[role] = model
    saved_models = values.get("role_models", {}) if args.provider == saved_provider else {}
    args.role_models = {**saved_models, **overrides}
    validate_role_models(args.role_models, args.provider)
    args.copilot_exe = args.copilot_exe or "copilot"
    saved_repo = Path(values["repo"]).resolve() if "repo" in values else None
    args.repo = args.repo or saved_repo
    if not args.repo:
        raise Blocked("Choose a project folder using --repo or save one in the setup wizard")
    if args.project_profile is None and args.repo.resolve() == saved_repo and "project_profile" in values:
        args.project_profile = Path(values["project_profile"])
