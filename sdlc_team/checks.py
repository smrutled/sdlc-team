import os
import re
import subprocess
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryFile
from time import monotonic

from .common import Blocked, write_json
from .evidence import check_ctest, digest
from .qa import score
from .repository import clone, git, head
from .toolchain import expand_check_argv, vs_dev_environment


SECRET_ENV_KEY = re.compile(r"(?:^|_)(?:TOKEN|PASSWORD|SECRET|API_KEY|PRIVATE_KEY)$", re.IGNORECASE)
DIAGNOSTIC_LINE = re.compile(
    r"(?:\berror\s+(?:CS|C|LNK|MSB|NETSDK|NU|RC|MIDL)\d+\b"
    r"|\bfatal error\b"
    r"|\berror\s*:"
    r"|\bFAILED\b"
    r"|\bFailed!"
    r"|\bAssertionError\b"
    r"|\bAssert\."
    r"|\bUnhandled exception\b"
    r"|\bExpected:\s|\bActual:\s)",
    re.IGNORECASE,
)


def _scrub_env(base_env):
    env = {key: value for key, value in base_env.items()
           if not key.upper().startswith(("GIT_", "COPILOT_")) and not SECRET_ENV_KEY.search(key)}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return env


def _extract_diagnostics(text, budget):
    lines = text.splitlines()
    hit_indices = [i for i, line in enumerate(lines) if DIAGNOSTIC_LINE.search(line)]
    if not hit_indices:
        return ""
    selected = []
    seen = set()
    used = 0
    for idx in hit_indices:
        for neighbor in range(max(0, idx - 1), min(len(lines), idx + 2)):
            if neighbor in seen:
                continue
            line = lines[neighbor]
            if used + len(line) + 1 > budget:
                return "\n".join(selected)
            seen.add(neighbor)
            selected.append(line)
            used += len(line) + 1
    return "\n".join(selected)


def _decode_log(raw: bytes) -> str:
    return raw.decode("utf-8", "replace").replace("\x00", "\\x00")


def log_excerpt(log: Path, *, include_start=False, limit=3000):
    with log.open("rb") as stream:
        size = stream.seek(0, 2)
        if size <= limit:
            stream.seek(0)
            return _decode_log(stream.read(limit))
        if include_start:
            marker = "\n[log excerpt shortened]\n"
            # Read bounded slice to look for compiler/test diagnostic lines in the middle.
            stream.seek(0)
            full_text = _decode_log(stream.read(min(size, 512_000)))
            if size > 512_000:
                stream.seek(size - min(size, 64_000))
                tail_raw = _decode_log(stream.read(64_000))
            else:
                tail_raw = full_text
            start_budget = max(200, (limit - len(marker)) // 4)
            end_budget = max(200, (limit - len(marker)) // 3)
            middle_budget = limit - start_budget - end_budget - len(marker) * 2
            diagnostics = _extract_diagnostics(full_text[start_budget:-end_budget] if len(full_text) > start_budget + end_budget else "",
                                               max(0, middle_budget)) if middle_budget > 200 else ""
            if diagnostics:
                start = full_text[:start_budget]
                end = tail_raw[-end_budget:]
                combined = start + marker + diagnostics + marker + end
                if len(combined) <= limit:
                    return combined
            start_size = (limit - len(marker)) // 2
            end_size = limit - len(marker) - start_size
            return full_text[:start_size] + marker + tail_raw[-end_size:]
        stream.seek(max(0, size - limit))
        return _decode_log(stream.read(limit))


def verify(integration, commit, run_dir, attempt, checks, *, default_vs_dev_env=None, preserve_lfs=None,
           baseline_tests=None, qa_cases=None, on_progress=None):
    proof_dir = run_dir / f"proof-{attempt}"
    proof_dir.mkdir()
    checkout = proof_dir / "checkout"
    clone(integration, checkout, commit, preserve_lfs=preserve_lfs)
    build_dir = proof_dir / "build"
    build_dir.mkdir(exist_ok=True)
    cache_dir = (proof_dir if attempt == 0 else run_dir) / "cache"
    cache_dir.mkdir(exist_ok=True)
    base_env = _scrub_env(os.environ)
    results = []
    for number, check in enumerate(checks, 1):
        if on_progress:
            on_progress(attempt, commit, results, check["name"])
        log = proof_dir / f"check-{number}.log"
        result = {"name": check["name"], "argv": check["argv"], "log": log.relative_to(run_dir).as_posix(),
                  "exit_code": None, "status": "error"}
        started = monotonic()
        print(f"Checking {check['name']}", flush=True)
        with log.open("wb") as stream, ExitStack() as resources:
            try:
                argv = expand_check_argv(check["argv"], build_dir=build_dir, cache_dir=cache_dir, checkout=checkout)
                vs_env_spec = check.get("vs_dev_env", default_vs_dev_env)
                env = _scrub_env(vs_dev_environment(vs_env_spec)) if vs_env_spec else dict(base_env)
                if check.get("env"):
                    env.update(check["env"])
                check_cwd = checkout / check["cwd"] if check.get("cwd") else checkout
                if not check_cwd.is_dir():
                    raise Blocked(f"Check working directory does not exist: {check['cwd']!r}")
                if "ctest" in check:
                    report = build_dir / check["ctest"]["report"]
                    if report.exists() or report.is_symlink():
                        raise Blocked("CTest report already exists before the check")
                probe = "qa" in check
                stdin, stderr = subprocess.DEVNULL, subprocess.STDOUT
                if probe:
                    if not qa_cases:
                        raise Blocked("Missing approved QA cases")
                    # A regular file also keeps the timeout effective when a Windows
                    # probe never reads stdin and the inputs exceed the pipe buffer.
                    stdin = resources.enter_context(TemporaryFile())
                    stdin.write("".join(c["input"] + "\n" for c in qa_cases).encode("utf-8"))
                    stdin.seek(0)
                    stderr = resources.enter_context((proof_dir / f"check-{number}.stderr.log").open("wb"))
                process = subprocess.Popen(argv, cwd=check_cwd, env=env, stdin=stdin, stdout=stream, stderr=stderr)
                try:
                    returncode = process.wait(timeout=check["timeout"])
                except subprocess.TimeoutExpired:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, check=False)
                    process.kill()
                    process.wait()
                    detail = f"Check timed out after {check['timeout']}s"
                    result.update(status="error", detail=detail)
                    stream.write(f"\n{detail} (possible deadlock, infinite loop, or blocking I/O hang).\n".encode("utf-8", "replace"))
                else:
                    result.update(exit_code=returncode, status="pass" if returncode == 0 else "fail")
                    stream.flush()
                    if probe:
                        if returncode:
                            raise Blocked(f"QA probe exited {returncode}. No outcomes can be inferred")
                        result["qa_results"] = score(qa_cases, log)
                        if not all(case["matched"] for case in result["qa_results"]):
                            result.update(status="fail", detail="QA output disagrees with approved cases")
                    elif "ctest" in check:
                        result["report"] = report.relative_to(run_dir).as_posix()
                        check_ctest(report, check["ctest"], result, baseline=attempt == 0,
                                    previous=(baseline_tests or {}).get(check["name"], ()))
                    elif Path(argv[0]).stem.casefold() == "ctest" and not returncode:
                        if "No tests were found" in log_excerpt(log):
                            raise Blocked("CTest discovered no tests")
            except (Blocked, OSError) as error:
                result.update(status="error", detail=str(error))
                stream.write(f"\nRunner error: {error}\n".encode("utf-8", "replace"))
        if head(checkout) != commit or git(checkout, "status", "--porcelain", "--untracked-files=no"):
            result.update(status="error", detail="Check changed the candidate HEAD or tracked files")
        result["log_sha256"] = digest(log)
        result["seconds"] = round(monotonic() - started, 3)
        print(f"{result['status']}: {check['name']} ({result['seconds']:g}s)", flush=True)
        results.append(result)
        write_json(proof_dir / "results.json", {"commit": commit, "checks": results})
        if result["status"] == "error":
            break
        if result["status"] == "fail" and not check.get("continue_on_fail", False):
            break
    return results
