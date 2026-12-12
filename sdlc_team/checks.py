import os
import subprocess
import sys
from pathlib import Path
from time import monotonic

from .common import write_json
from .repository import clone, git, head


def log_excerpt(log: Path, *, include_start=False):
    with log.open("rb") as stream:
        size = stream.seek(0, 2)
        limit = 3000
        if include_start and size > limit:
            marker = b"\n[log excerpt shortened]\n"
            start_size = (limit - len(marker)) // 2
            end_size = limit - len(marker) - start_size
            stream.seek(0)
            start = stream.read(start_size)
            stream.seek(size - end_size)
            return (start + marker + stream.read(end_size)).decode("utf-8", "replace")
        stream.seek(max(0, size - limit))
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
        started = monotonic()
        print(f"Checking {check['name']}", flush=True)
        with log.open("wb") as stream:
            try:
                process = subprocess.run(argv, cwd=checkout, env=env, stdin=subprocess.DEVNULL,
                                         stdout=stream, stderr=subprocess.STDOUT, timeout=check["timeout"], check=False)
                result.update(exit_code=process.returncode, status="pass" if process.returncode == 0 else "fail")
            except (OSError, subprocess.TimeoutExpired) as error:
                result["detail"] = str(error)
                stream.write(f"\nRunner error: {error}\n".encode("utf-8", "replace"))
        if head(checkout) != commit or git(checkout, "status", "--porcelain", "--untracked-files=no"):
            result.update(status="error", detail="Check changed the candidate HEAD or tracked files")
        result["seconds"] = round(monotonic() - started, 3)
        print(f"{result['status']}: {check['name']} ({result['seconds']:g}s)", flush=True)
        results.append(result)
        write_json(proof_dir / "results.json", {"commit": commit, "checks": results})
        if result["status"] == "error":
            break
    return results
