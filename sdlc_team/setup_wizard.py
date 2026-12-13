import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from .common import Blocked, write_json
from .doctor import doctor, inspect_profile
from .providers import copilot_models, copilot_subscription_env, find_copilot, local_base_url, local_model_ids
from .repository import project_root
from .settings import TOOLKIT_ROOT, default_runs, default_settings, read_settings, work_only
from .toolchain import discovered_tools


COPILOT_ROLE_CHOICES = (
    ("chief", "Planner", ("mai-code-2",)),
    ("feature-dev", "Feature developer", ("mai-code-2-flash",)),
    ("bug-hunter", "Bug fixer", ("mai-code-2",)),
    ("misc", "Miscellaneous tasks", ("claude-haiku-5.5", "mai-code-2-flash")),
    ("checker", "Reviewer", ("gemini-4-neon", "mai-code-2")),
    ("repair", "Repair specialist", ("mai-code-2",)),
    ("qa", "Independent QA designer", ("gpt-6-luna", "mai-code-2")),
)


def prompt(label, default=""):
    suffix = f" [{default}]" if default else ""
    return input(f"{label}{suffix} > ").strip() or default


def choose(label, options, default=1):
    print(f"\n{label}")
    for number, option in enumerate(options, 1):
        print(f"  {number}. {option}")
    return choose_number("Choose a number", range(1, len(options) + 1), default)


def choose_number(label, numbers, default):
    allowed = {str(number) for number in numbers}
    while True:
        reply = prompt(label, str(default))
        if reply in allowed:
            return int(reply)
        print(f"Enter a number from {numbers.start} to {numbers[-1]}.")


def yes(label, default=False):
    while True:
        choice = prompt(f"{label} ({'Y/n' if default else 'y/N'})", "y" if default else "n").lower()
        if choice in {"y", "yes", "n", "no"}:
            return choice in {"y", "yes"}
        print("Enter yes or no.")


def pasted_path(value):
    return Path(value.strip('"')).expanduser().resolve()


def configure_local(previous):
    print("\nYour test server URL usually ends with /v1, for example http://your-model-host:8888/v1.")
    while True:
        try:
            endpoint = local_base_url(prompt("Model server URL", previous.get("endpoint", "")))
        except (Blocked, ValueError) as error:
            print(error)
            continue
        try:
            models = local_model_ids(endpoint)
        except Blocked as error:
            print(f"Could not list models. {error}")
            if not yes("Enter a model ID manually"):
                continue
            models = []
        if models:
            models = models[:12]
            prior_model = previous.get("model")
            default = models.index(prior_model) + 1 if prior_model in models else 1
            pick = choose("Select an available model", [*models, "Enter an ID manually"], default)
            if pick <= len(models):
                return {"provider": "local", "endpoint": endpoint, "model": models[pick - 1]}
        model = ""
        while not model:
            model = prompt("Model ID", previous.get("model", "") if previous.get("provider") == "local" else "")
            if not model:
                print("Enter the exact model ID used by your server.")
        return {"provider": "local", "endpoint": endpoint, "model": model}


def configure_copilot(previous):
    executable = find_copilot(previous.get("copilot_exe", "copilot")) or find_copilot()
    if not executable:
        print("\nCopilot CLI is not on PATH. If it is installed, paste its executable path.")
        print("On a managed computer, request GitHub Copilot CLI through IT.")
        while not executable:
            path = prompt("Copilot executable path (Enter to finish setup and install later)")
            if not path:
                return {"provider": "copilot"}, False
            executable = find_copilot(str(pasted_path(path)))
            if not executable:
                print("That path does not point to a usable Copilot executable.")
    print(f"Found Copilot CLI at {executable}")
    if yes("Open Copilot sign-in now"):
        result = subprocess.run([executable, "login"], cwd=TOOLKIT_ROOT, check=False)
        if result.returncode:
            print("Sign-in did not complete. You can run Copilot sign-in later.")
    return {"provider": "copilot", "copilot_exe": executable}, True


def enable_copilot_ui_plugins(executable):
    print("\nEnabling desktop (computer-use) and web (browser-use) testing plugins in this Copilot CLI profile.", flush=True)
    for name in ("browser-use", "computer-use"):
        try:
            result = subprocess.run([executable, "plugin", "enable", name], cwd=TOOLKIT_ROOT,
                                    stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                                    errors="replace", timeout=15, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            print(f"Could not enable {name}. {error}")
            continue
        if result.returncode:
            detail = (result.stderr.strip() or result.stdout.strip())[-800:]
            print(f"Could not enable {name}. {detail}".rstrip())
        else:
            print(f"Enabled {name}.")
    print("Use computer-use for WPF/MFC desktop smoke tests and browser-use for ASP.NET Core web UI checks. Run /mcp list in a new CLI session to verify.")


def configure_custom_copilot_models(executable, previous):
    if not executable:
        print("Install Copilot CLI to list the models available to your account.")
        return None
    print("Checking which models your Copilot CLI sign-in can use...", flush=True)
    try:
        catalog = copilot_models(executable)
    except Blocked as error:
        print(error)
        return None
    if not catalog:
        print("Copilot CLI did not list any models you can pin. Check your sign-in and model access with /model.")
        return None

    names = {"auto": "Copilot Auto", **catalog}
    models = [None, *names]
    model_numbers = {model: number for number, model in enumerate(models)}
    print("\nAvailable Copilot models")
    for number, model in enumerate(names, 1):
        print(f"  {number}. {names[model]}")
    previous_default = previous.get("model", "auto")
    number = choose_number("Team default model", range(1, len(models)), model_numbers.get(previous_default, 1))
    default = models[number]
    print(f"\nUse the same model numbers below. Choose 0 to use the team default ({names[default]}).")
    saved_roles = previous.get("role_models", {})
    assignments = {}
    for role, label, preferred in COPILOT_ROLE_CHOICES:
        # Suggest models for new setups and preserve explicit choices when editing a saved setup.
        suggestion = saved_roles.get(role)
        if "role_models" not in previous and "model" not in previous:
            suggestion = next((model for model in preferred if model in catalog), None)
        if suggestion and suggestion not in names:
            print(f"{label}'s saved model {suggestion} is unavailable. Choose an available model or use the team default.")
        number = choose_number(label, range(len(models)), model_numbers.get(suggestion, 0))
        if number:
            assignments[role] = models[number]
    return {"model": default, "role_models": assignments}


def choose_copilot_role_models(executable, previous):
    options = [
        "Let Copilot Auto choose for all roles",
        "Use Luna and MAI Code 2 Flash",
        "Try Luna, MAI Code 2 Flash, and Haiku 5.5 (requires Haiku in the CLI)",
        "Choose a model for each role from my Copilot account",
    ]
    saved_options = ("model", "role_models", "reasoning_effort", "role_reasoning_effort")
    if any(previous.get(key) for key in saved_options[1:]) or previous.get("model", "auto") != "auto":
        options.append("Keep my current model assignments")
    while True:
        selection = choose("Which models should the team use for each role?", options, default=5 if len(options) == 5 else 1)
        if selection != 4:
            break
        custom = configure_custom_copilot_models(executable, previous)
        if custom is not None:
            return custom
    if selection == 5:
        return {key: previous[key] for key in saved_options if key in previous}
    if selection == 1:
        return {}
    preset = read_settings(TOOLKIT_ROOT / "examples" / "copilot-role-models.json")
    models = preset["role_models"]
    if selection == 2:
        models.update(checker=models["chief"], misc=models["feature-dev"])
    return {"role_models": models}


def configure_project(previous, *, quick=False):
    if not quick and not yes("Save a work project folder for future tickets", default="repo" in previous):
        return {}
    while True:
        value = prompt("Paste your project folder (or type cancel)", previous.get("repo", ""))
        if value.casefold() == "cancel" or not value:
            raise Blocked("Setup cancelled. Your settings were left alone.")
        try:
            repo = project_root(pasted_path(value))
        except (Blocked, OSError, ValueError):
            print("Pick a folder inside a local Git checkout.")
            continue
        if not default_runs().resolve().is_relative_to(repo):
            break
        print("Choose a project separate from the run folder.")
    values = {"repo": str(repo)}
    print(f"Project folder: {repo}")
    default = repo / ".sdlc" / "project.json"
    if previous.get("repo") == str(repo) and "project_profile" in previous:
        default = Path(previous["project_profile"])
    while True:
        if quick:
            value = str(default) if default.is_file() else ""
        else:
            value = prompt("Approved test profile path (type skip to omit)",
                           str(default) if default.is_file() else "")
        if value.casefold() == "skip":
            value = ""
        if not value:
            if previous.get("repo") == str(repo) and "project_profile_sha256" in previous:
                raise Blocked("The saved profile is missing or was skipped. The existing settings were kept.")
            print("The chat agent can ask you which tests are approved when you start a work ticket.")
            return values
        profile = pasted_path(value)
        try:
            config, fingerprint = inspect_profile(profile)
        except Blocked as error:
            if quick or "project_profile_sha256" in previous:
                raise Blocked("Could not use this test profile. Ask the project owner to check it.") from error
            print("Could not use that profile. Check the path and format.")
            if yes("Continue without a test profile"):
                return values
        else:
            print(f"Test profile: {profile} ({len(config['checks'])} checks)")
            same_repo = previous.get("repo") == str(repo)
            prior = previous.get("project_profile_sha256") if same_repo else None
            if prior != fingerprint or previous.get("project_profile") != str(profile):
                if prior:
                    print("The saved test profile has changed.")
                print("These checks can run programs on your computer. If unsure, ask the project owner.")
                if not yes("Has the project owner approved this version of the test profile"):
                    if prior:
                        raise Blocked("Existing settings kept. Confirm the profile with the project owner.")
                    print("Only the project folder will be remembered. No checks were approved.")
                    return values
            values["project_profile"] = str(profile)
            values["project_profile_sha256"] = fingerprint
            return values


def sample_plan(settings_path):
    runs = settings_path.parent / ".sdlc-runs"
    checkout = runs / "setup-demos" / uuid.uuid4().hex[:10]
    examples = TOOLKIT_ROOT / "examples"
    create = subprocess.run([sys.executable, str(examples / "create_demo.py"), str(checkout)],
                            cwd=TOOLKIT_ROOT, check=False)
    if create.returncode:
        return create.returncode
    return subprocess.run([
        sys.executable, "-m", "sdlc_team", "run", "--settings", str(settings_path), "--repo", str(checkout),
        "--runs", str(runs), "--ticket-json", str(examples / "tickets" / "DEMO-12.json"),
        "--project-profile", str(examples / "utilities-project-profile.json"), "--plan-only",
    ], cwd=TOOLKIT_ROOT, check=False).returncode


def show_next_steps(client, settings_path):
    print(f"\nOpen the toolkit folder at {TOOLKIT_ROOT}.")
    if client == 1:
        print("VS Code: File > Open Folder, then open Copilot Chat. Use the Copilot harness.")
        print("Optional: Chat: Open Customizations > Plugins > Install from source to load the local plugin.")
    elif client == 2:
        print("Copilot app: Open local folder, then choose a session on This computer.")
        print("Optional: In Customize, add your team's published plugin marketplace and install sdlc-team.")
    elif client == 3:
        command = "double-click Start SDLC Team.cmd" if os.name == "nt" else "run python3 -m sdlc_team chat"
        print(f"For terminal chat, {command}. Use a signed-in Copilot CLI.")
    else:
        print("Visual Studio 2026: Run `Start SDLC Team.cmd` (or open Developer PowerShell) to run the Copilot CLI plugin alongside your solution.")
        print("Optional: run `python -m sdlc_team export-agents <solution-repo>\\.github\\agents` to make the specialist agents available inside Visual Studio Copilot Chat.")
    print("\nPaste this into chat:")
    settings = "with my saved settings" if settings_path == default_settings() else f"using `{settings_path}`"
    print(f"Use SDLC Team to plan sample ticket DEMO-12 {settings}. Show me the plan first.")


def start_chat(settings_path):
    values = read_settings(settings_path) if settings_path.is_file() else {}
    if work_only() and values.get("provider") == "local":
        raise Blocked("Work-only mode is on. Choose GitHub Copilot in advanced setup first.")
    if not shutil.which("git"):
        raise Blocked("Git was not found. Open Setup SDLC Team and share the FIX code with IT.")
    executable = find_copilot(os.getenv("COPILOT_EXE") or values.get("copilot_exe", "copilot"))
    if not executable:
        raise Blocked("[FIX CLI] GitHub Copilot CLI was not found. Ask IT for access or choose the approved path in advanced setup.")
    print("Opening SDLC Team. Try asking 'Help me get started' or describe a change.", flush=True)
    with TemporaryDirectory(prefix="sdlc-chat-") as temp:
        env = copilot_subscription_env(Path(temp))
        env.update(SDLC_TEAM_HOME=str(TOOLKIT_ROOT), SDLC_TEAM_SETTINGS=str(settings_path.resolve()))
        return subprocess.run([executable, "--plugin-dir", str(TOOLKIT_ROOT), "--agent", "sdlc-team:sdlc-intake",
                               "--no-auto-update", "--sync-session=off"], cwd=TOOLKIT_ROOT, env=env,
                              check=False).returncode


def setup_wizard(settings_path, *, advanced=False):
    if not advanced:
        status = doctor(settings_path)
        option = choose("What would you like to do?", [
            "Finish without changing settings",
            "Remember my work project for GitHub Copilot",
            "Advanced setup (sign-in, models and other options)",
        ])
        if option == 1:
            if not status:
                show_start()
            return status
        if option == 2:
            previous = read_settings(settings_path) if settings_path.is_file() else {}
            if previous.get("provider") == "local":
                raise Blocked("This setup uses a development model. Select GitHub Copilot in advanced setup first.")
            if not shutil.which("git"):
                raise Blocked("Ask IT to make Git available before selecting a project.")
            project = configure_project(previous, quick=True)
            saved = {key: value for key, value in previous.items()
                     if key not in ("repo", "project_profile", "project_profile_sha256")}
            if not yes("Remember this project for future chats", default=True):
                print("Settings left unchanged.")
                return 0
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            write_json(settings_path, {**saved, "provider": "copilot", **project})
            print("Project saved.")
            status = doctor(settings_path)
            if not status:
                show_start()
            return status
    return advanced_setup(settings_path)


def show_start():
    command = "Double-click Start SDLC Team.cmd" if os.name == "nt" else "Run python3 -m sdlc_team chat"
    print(f"\n{command} and sign in with your work account if asked.")
    print("Try asking 'Help me get started' or 'Plan a change for my project'.")
    print("You can review the plan before any build or implementation.")


def advanced_setup(settings_path):
    print("\nSDLC Team setup")
    if sys.version_info < (3, 12):
        raise Blocked("[FIX PYTHON] Ask IT for Python 3.12 or later and reopen setup.")
    if not shutil.which("git"):
        raise Blocked("Install Git and reopen setup. https://git-scm.com/downloads")
    print(f"Python {sys.version_info.major}.{sys.version_info.minor} and Git are available.")
    detected = [label for key, label in (("msbuild", "MSBuild"), ("dotnet", "dotnet"), ("cmake", "CMake"))
                if key in discovered_tools()]
    if detected:
        print("Detected build tools: " + ", ".join(detected) + ".")
    settings_path = settings_path.resolve()
    try:
        previous = read_settings(settings_path) if settings_path.is_file() else {}
    except Blocked as error:
        print(f"Existing settings could not be read. {error}")
        if not yes("Replace that settings file"):
            return 0
        previous = {}
    mode = 1
    if not work_only():
        mode = choose("Which model should the team use?", ["GitHub Copilot subscription (work)", "Local test model (development only)"])
    if mode == 1:
        values, can_demo = configure_copilot(previous)
        values.update(choose_copilot_role_models(values.get("copilot_exe"),
                                                  previous if previous.get("provider") == "copilot" else {}))
    else:
        values, can_demo = configure_local(previous), True
        if previous.get("provider") == "local" and "role_models" in previous:
            values["role_models"] = previous["role_models"]
    values.update(configure_project(previous))
    client = choose("Where will you start work?", [
        "VS Code",
        "GitHub Copilot app",
        "Copilot CLI in a terminal",
        "Visual Studio 2026 (with Copilot CLI / .github/agents)",
    ])
    executable = values.get("copilot_exe")
    enable_ui = bool(executable) and not work_only() and yes(
        "Enable desktop and browser control plugins in Copilot CLI only if approved by IT")
    if not yes("Save these settings", default=True):
        print("Setup ended. The settings file was left alone.")
        return 0
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(settings_path, values)
    print(f"\nSaved settings to {settings_path}")
    if enable_ui:
        enable_copilot_ui_plugins(executable)
    show_next_steps(client, settings_path)
    if not can_demo:
        print("Install and sign in to Copilot CLI before running a work ticket.")
    if can_demo and yes("Create a plan for the sample ticket now"):
        result = sample_plan(settings_path)
        if result:
            print("Settings are saved. The sample plan stopped. See the message above for details.")
        return result
    return 0
