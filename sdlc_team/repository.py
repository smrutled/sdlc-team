import os
import subprocess
from pathlib import Path

from .common import Blocked, repo_path


MAX_FILE = 24_000


def git(cwd, *args, allowed=(0,), timeout=180, checkout_settings=False):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    command = ["git", "--literal-pathspecs", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
               "-c", "protocol.file.allow=always", "-c", "protocol.allow=never", "-c", "commit.gpgsign=false"]
    if not checkout_settings:
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        command += ["-c", "core.autocrlf=false"]
    command.extend(args)
    try:
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, stdin=subprocess.DEVNULL,
                                timeout=timeout, check=False)
    except (subprocess.TimeoutExpired, OSError) as error:
        raise Blocked(f"Git {args[0]} could not run: {error}") from error
    if result.returncode not in allowed:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise Blocked(f"Git {args[0]} exited {result.returncode}: {detail}")
    return result.stdout


def head(repo):
    return git(repo, "rev-parse", "--verify", "HEAD").decode().strip()


def checkout_changed(repo):
    if not git(repo, "status", "--porcelain", checkout_settings=True):
        return False
    # A stale index stat entry can report a CRLF-only change even when the normalized diff is empty.
    diff_names = ("diff", "--name-only", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none")
    return any(git(repo, *args, checkout_settings=True) for args in (
        diff_names, (*diff_names, "--cached"), ("ls-files", "--others", "--exclude-standard"),
    ))


def clone(source, destination, commit, branch=None):
    git(destination.parent, "clone", "--no-local", "--no-checkout", "--origin", "source",
        "--", str(source), str(destination))
    git(destination, "config", "--remove-section", "remote.source")
    git(destination, "config", "core.autocrlf", "false")
    git(destination, "config", "core.hooksPath", os.devnull)
    git(destination, "checkout", "--detach", commit)
    if branch:
        git(destination, "switch", "-c", branch)


class Snapshot:
    def __init__(self, repo):
        self.repo = repo
        self.entries = {}
        for entry in git(repo, "ls-tree", "-r", "-z", "HEAD").split(b"\0"):
            if not entry:
                continue
            metadata, raw_path = entry.split(b"\t", 1)
            try:
                path = repo_path(raw_path.decode("utf-8"))
            except (Blocked, UnicodeError):
                continue
            mode, _, oid = metadata.decode().split()
            self.entries[path] = (mode, oid)
        self.canonical = {path.casefold(): path for path in self.entries}

    def read(self, path, missing=False):
        if path not in self.entries:
            existing = self.canonical.get(path.casefold())
            if existing:
                raise Blocked(f"Use the tracked spelling {existing!r} for {path!r}")
            if missing:
                return None
            raise Blocked(f"No tracked file at {path!r}")
        mode, oid = self.entries[path]
        if mode not in {"100644", "100755"}:
            raise Blocked(f"{path!r} is not a regular Git file")
        size = int(git(self.repo, "cat-file", "-s", oid))
        if size > MAX_FILE:
            raise Blocked(f"{path!r} exceeds the {MAX_FILE}-byte per-file context limit")
        data = git(self.repo, "cat-file", "blob", oid)
        try:
            if b"\0" in data:
                raise UnicodeError("binary file")
            return data.decode("utf-8")
        except UnicodeError as error:
            raise Blocked(f"{path!r} is not UTF-8 text") from error

    def context(self, requested, editable=()):
        contents = {path: self.read(path, missing=path in editable) for path in dict.fromkeys([*requested, *editable])}
        if sum(len(value or "") for value in contents.values()) > 100_000:
            raise Blocked("File context exceeds 100,000 characters. Narrow the job or ticket scope")
        return contents

    def inventory(self, focus):
        prefixes = {path.rpartition("/")[0] for path in focus if "/" in path}
        prioritized = sorted(self.entries, key=lambda path: (
            path not in focus and not any(path.startswith(parent + "/") for parent in prefixes),
            path.count("/"), path))
        selected = []
        remaining = 24_000
        for path in prioritized:
            remaining -= len(path) + 4
            if remaining < 0:
                break
            selected.append(path)
        return {"paths": selected, "total": len(prioritized)}


def diff(repo, base, commit):
    return git(repo, "diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index", base, commit)


def safe_destination(repo, path):
    target = repo / path
    for part in (target, *target.parents):
        if part == repo:
            break
        if part.is_symlink() or part.is_junction():
            raise Blocked(f"A link or junction blocks writes to {path!r}")
        if part != target and part.exists() and not part.is_dir():
            raise Blocked(f"A file blocks the parent directory of {path!r}")
    if target.exists() and not target.is_file():
        raise Blocked(f"Expected a file destination at {path!r}")
    return target


def commit_changes(repo, changes, message):
    names = sorted(changes)
    targets = {name: safe_destination(repo, name) for name in names}
    for name, value in changes.items():
        target = targets[name]
        if value is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(value.encode("utf-8"))
    git(repo, "add", "-A", "--", *names)
    staged = git(repo, "diff", "--cached", "--name-only", "-z").split(b"\0")
    actual = {name.decode("utf-8") for name in staged if name}
    if actual != set(names):
        raise Blocked(f"Staged files differ from the proposed changes: {sorted(actual)!r} vs {names!r}")
    git(repo, "-c", "user.name=SDLC Team", "-c", "user.email=sdlc-team@localhost", "commit", "-m", message)
    return head(repo)
