"""Local onboarding checks. Keep paths, project data and command output out of diagnostics."""

import os
import shutil
import sys
from pathlib import Path

from .common import Blocked, path_patterns
from .job import profile_fingerprint, read_project_profile, validate_checks, validate_vs_dev_env
from .providers import check_cli_settings, find_copilot
from .repository import git, project_root
from .settings import TOOLKIT_ROOT, default_runs, read_settings
from .toolchain import discovered_tools


def inspect_profile(path):
    profile = read_project_profile(path)
    fingerprint = profile_fingerprint(profile)
    validate_checks(profile["checks"])
    validate_vs_dev_env(profile.get("vs_dev_env"))
    for key in ("focus", "write_paths"):
        path_patterns(profile.get(key, []))
    return profile, fingerprint


def missing_tools(profile):
    tools = discovered_tools()
    needed = set()
    for check in profile["checks"]:
        argv = check["argv"]
        for name in ("cmake", "ctest", "ninja", "dotnet", "msbuild", "vstest", "vs_install"):
            if any("{" + name + "}" in arg for arg in argv):
                needed.add(name)
        if "Ninja" in argv:
            needed.add("ninja")
        if check.get("vs_dev_env", profile.get("vs_dev_env")):
            needed.add("vs_install")
    return sorted(needed - tools.keys())


def check_project(folder, values):
    try:
        repo = project_root(folder)
        files = git(repo, "ls-tree", "-r", "--name-only", "-z", "HEAD", timeout=15).lower().split(b"\0")
    except (Blocked, OSError, UnicodeError):
        print("[FIX PROJECT] Choose a Git checkout with at least one commit that your account can read.")
        return False
    if default_runs().resolve().is_relative_to(repo):
        print("[FIX LOCATION] Keep the run folder outside the project. Ask IT for a separate data folder.")
        return False
    labels = [label for label, suffixes in (
        ("C++", (b".cpp", b".cxx", b".vcxproj")), ("C#", (b".cs", b".csproj")),
        ("CMake", (b"cmakelists.txt",)), ("Visual Studio", (b".sln", b".slnx")),
    ) if any(path.endswith(suffixes) for path in files)]
    print("[OK] Git project with a commit." + (" Detected " + ", ".join(labels) + "." if labels else ""))
    saved = "repo" in values and Path(values["repo"]).resolve() == repo and "project_profile" in values
    path = Path(values["project_profile"]) if saved else repo / ".sdlc" / "project.json"
    if not path.is_file():
        if saved:
            print("[FIX PROFILE] The saved profile is missing. Ask the project owner for its current location.")
            return False
        print("[NOTE] No test profile found. Ask the project owner which build and test commands are approved.")
        return True
    try:
        profile, fingerprint = inspect_profile(path)
    except (Blocked, OSError, ValueError):
        print("[FIX PROFILE] Ask the project owner to check the test profile format and file permissions.")
        return False
    if saved and values.get("project_profile_sha256", fingerprint) != fingerprint:
        print("[FIX CHANGED] Saved checks changed. Confirm them with the project owner before saving again.")
        return False
    print(f"[OK] Found {len(profile['checks'])} configured checks. None were run.")
    if not saved or "project_profile_sha256" not in values:
        print("[NOTE] Confirm this profile with the project owner before using it. Setup can remember it.")
    missing = missing_tools(profile)
    if missing:
        names = ", ".join("Visual Studio" if name == "vs_install" else name for name in missing)
        print(f"[FIX TOOLS] Ask IT for the missing build tools ({names}).")
        return False
    return True


def doctor(settings_path, repo=None):
    print("SDLC Team | Local setup check")
    ok = True
    if sys.version_info < (3, 12):
        print("[FIX PYTHON] Ask IT for Python 3.12 or later.")
        ok = False
    else:
        print(f"[OK] Python {sys.version_info.major}.{sys.version_info.minor}")
    git_found = bool(shutil.which("git"))
    if git_found:
        print("[OK] Git found")
    else:
        print("[FIX GIT] Ask IT to make Git available on PATH.")
        ok = False
    try:
        values = read_settings(settings_path) if settings_path.is_file() else {}
    except (Blocked, OSError, ValueError):
        print("[FIX SETTINGS] Could not read your settings. Review them in advanced setup.")
        values, ok = {}, False
    if values.get("provider") == "local":
        print("[NOTE] Saved development model selected. Use GitHub Copilot for work projects.")
    if find_copilot(os.getenv("COPILOT_EXE") or values.get("copilot_exe", "copilot")):
        print("[OK] GitHub Copilot CLI found")
        try:
            check_cli_settings(os.environ, chat=True)
        except Blocked as error:
            print(f"[FIX CLI SETTINGS] {error}")
            ok = False
    else:
        print("[FIX CLI] Ask IT for GitHub Copilot CLI or choose its approved location in advanced setup.")
        ok = False
    if not all((TOOLKIT_ROOT / name).is_file() for name in (
            "plugin.json", "com.github.copilot/agents/sdlc-intake.agent.md",
            "com.github.copilot/agents/sdlc-investigate.agent.md", "com.github.copilot/hooks/hooks.json",
            "skills/sdlc-run/SKILL.md", "skills/sdlc-status/SKILL.md")):
        print("[FIX PLUGIN] Ask IT for the complete SDLC Team folder.")
        ok = False
    target = default_runs().resolve()
    while not target.exists() and target != target.parent:
        target = target.parent
    if not target.is_dir() or not os.access(target, os.W_OK):
        print("[FIX STORAGE] Ask IT for a writable per-user SDLC_TEAM_DATA folder.")
        ok = False
    if repo is None and "repo" in values:
        repo = Path(values["repo"])
    if repo is not None and git_found:
        ok = check_project(repo, values) and ok
    elif repo is None:
        print("[NOTE] No project selected. You can give the folder to the team in chat.")
    print("Sign-in, organization permissions and builds were not tested.")
    print("Local checks passed." if ok else "Review the FIX lines above. Share only the codes with IT.")
    return 0 if ok else 2
