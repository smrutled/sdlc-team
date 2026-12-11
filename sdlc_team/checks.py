import os
import subprocess
import sys
from pathlib import Path

from .common import Blocked, write_json
from .repository import clone, git, head


def log_tail(log: Path, limit=3000):
    with log.open("rb") as stream:
        stream.seek(max(0, log.stat().st_size - limit))
        return stream.read(limit).decode("utf-8", "replace")


def verify(integration, commit, run_dir, attempt, checks):
    proof_dir = run_dir / f"proof-{attempt}"
    proof_dir.mkdir()
    checkout = proof_dir / "checkout"
    clone(integration, checkout, commit)
    env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "COPILOT_"))
           and key not in {"GH_TOKEN", "GITHUB_TOKEN", "TRACKER_TOKEN", "REPOSITORY_TOKEN", "SDLC_LOCAL_API_KEY"}}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    results = []
    for number, check in enumerate(checks, 1):
        log = proof_dir / f"check-{number}.log"
        argv = [sys.executable if argument == "{python}" else argument for argument in check["argv"]]
        result = {"name": check["name"], "argv": check["argv"], "log": log.relative_to(run_dir).as_posix(),
                  "exit_code": None, "status": "error"}
        with log.open("wb") as stream:
            try:
                process = subprocess.run(argv, cwd=checkout, env=env, stdin=subprocess.DEVNULL,
                                         stdout=stream, stderr=subprocess.STDOUT, timeout=check["timeout"], check=False)
                result.update(exit_code=process.returncode, status="pass" if process.returncode == 0 else "fail")
            except (OSError, subprocess.TimeoutExpired) as error:
                stream.write(f"\nRunner error: {error}\n".encode("utf-8", "replace"))
        if head(checkout) != commit or git(checkout, "status", "--porcelain", "--untracked-files=no"):
            result.update(status="error", detail="Check changed the candidate HEAD or tracked files")
        results.append(result)
        write_json(proof_dir / "results.json", {"commit": commit, "checks": results})
        if result["status"] == "error":
            raise Blocked(f"Check {check['name']!r} could not verify the candidate. See {result['log']}")
    return results
