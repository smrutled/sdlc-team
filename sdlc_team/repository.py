import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from .common import Blocked, repo_path


DEFAULT_MAX_FILE = 128_000
DEFAULT_MAX_CONTEXT = 300_000
DEFAULT_MAX_INVENTORY = 60_000
MAX_FILE = DEFAULT_MAX_FILE
NOISY_DIRS = {"bin", "obj", "packages", "node_modules", ".vs", "testresults", "x64", "debug", "release"}
LFS_POINTER = b"version https://git-lfs.github.com/spec/v1"


def git(cwd, *args, allowed=(0,), timeout=180, checkout_settings=False, input_bytes=None):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    command = ["git", "--literal-pathspecs", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
               "-c", "protocol.file.allow=always", "-c", "protocol.allow=never", "-c", "commit.gpgsign=false"]
    if not checkout_settings:
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        command += ["-c", "core.autocrlf=false"]
    command.extend(args)
    try:
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, input=input_bytes,
                                stdin=subprocess.DEVNULL if input_bytes is None else None,
                                timeout=timeout, check=False)
    except (subprocess.TimeoutExpired, OSError) as error:
        raise Blocked(f"Git {args[0]} could not run: {error}") from error
    if result.returncode not in allowed:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise Blocked(f"Git {args[0]} exited {result.returncode}: {detail}")
    return result.stdout


def project_root(folder):
    root = git(folder, "rev-parse", "--show-toplevel", timeout=10, checkout_settings=True)
    return Path(root.decode("utf-8").strip()).resolve()


def head(repo):
    return git(repo, "rev-parse", "--verify", "HEAD").decode().strip()


def repo_git_author(repo):
    name = git(repo, "config", "--get", "user.name", allowed=(0, 1), checkout_settings=True).decode("utf-8", "replace").strip()
    email = git(repo, "config", "--get", "user.email", allowed=(0, 1), checkout_settings=True).decode("utf-8", "replace").strip()
    return name or "SDLC Team", email or "sdlc-team@localhost"


def uses_git_lfs(repo):
    attributes = Path(repo) / ".gitattributes"
    if not attributes.is_file():
        return False
    try:
        return "filter=lfs" in attributes.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


def restore_lfs_objects(source, destination, commit):
    try:
        entries = json.loads(git(destination, "lfs", "ls-files", "--json", commit))["files"]
        objects = {entry["oid"]: entry["name"] for entry in entries}
    except (ValueError, KeyError, TypeError) as error:
        raise Blocked("Git LFS returned an invalid object list") from error
    if not objects:
        return
    lfs_config = git(source, "lfs", "env", checkout_settings=True).decode("utf-8", "replace")
    media = next((line.removeprefix("LocalMediaDir=") for line in lfs_config.splitlines()
                  if line.startswith("LocalMediaDir=")), "")
    if not media or not Path(media).is_absolute():
        raise Blocked("Could not locate the source checkout's Git LFS cache")
    for oid, name in objects.items():
        if not isinstance(oid, str) or not re.fullmatch(r"[0-9a-f]{64}", oid):
            raise Blocked("Git LFS returned an invalid SHA-256 object ID")
        relative = Path(oid[:2]) / oid[2:4] / oid
        cached = Path(media) / relative
        if not cached.is_file():
            raise Blocked(f"Git LFS object for {name!r} is missing from the source cache. Hydrate the source checkout first.")
        target = destination / ".git" / "lfs" / "objects" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cached, target)


def checkout_changed(repo):
    if not git(repo, "status", "--porcelain", checkout_settings=True):
        return False
    # A stale index stat entry can report a CRLF-only change even when the normalized diff is empty.
    diff_names = ("diff", "--name-only", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none")
    return any(git(repo, *args, checkout_settings=True) for args in (
        diff_names, (*diff_names, "--cached"), ("ls-files", "--others", "--exclude-standard"),
    ))


def clone(source, destination, commit, branch=None, *, preserve_lfs=None, checkout=True):
    use_lfs = uses_git_lfs(source) if preserve_lfs is None else bool(preserve_lfs)
    if use_lfs and not shutil.which("git-lfs"):
        raise Blocked("Git LFS is required to hydrate the candidate checkout")
    # Cloning a linked candidate for proof should only expose its own branch.
    scope = ["--single-branch", "--no-tags"] if (source / ".git").is_file() and not branch else []
    git(destination.parent, "clone", "--no-local", "--no-checkout", *scope, "--origin", "source",
        "--", str(source), str(destination))
    git(destination, "config", "--remove-section", "remote.source")
    git(destination, "config", "core.autocrlf", "false")
    git(destination, "config", "core.hooksPath", os.devnull)
    if use_lfs:
        git(destination, "lfs", "install", "--local", "--skip-repo")
        git(destination, "config", "lfs.storage", str(destination / ".git" / "lfs"))
        git(destination, "config", "lfs.url", destination.resolve().as_uri())
        restore_lfs_objects(source, destination, commit)
    if not checkout:
        return
    git(destination, "checkout", "--detach", commit)
    if branch:
        git(destination, "switch", "-c", branch)


class Snapshot:
    def __init__(self, repo, *, max_file=DEFAULT_MAX_FILE, max_context=DEFAULT_MAX_CONTEXT,
                 max_inventory=DEFAULT_MAX_INVENTORY, revision="HEAD"):
        self.repo = repo
        self.max_file = max_file
        self.max_context = max_context
        self.max_inventory = max_inventory
        self.entries = {}
        self.file_formats = {}
        self._cache = {}
        self.skipped = 0
        for entry in git(repo, "ls-tree", "-r", "-z", revision).split(b"\0"):
            if not entry:
                continue
            metadata, raw_path = entry.split(b"\t", 1)
            try:
                path = repo_path(raw_path.decode("utf-8"))
            except (Blocked, UnicodeError):
                self.skipped += 1
                continue
            mode, _, oid = metadata.decode().split()
            self.entries[path] = (mode, oid)
        self.canonical = {path.casefold(): path for path in self.entries}

    def preload(self, names, *, optional_bytes=None):
        """Batch read committed text. Optional discovery skips unusable or over-budget files."""
        names = list(dict.fromkeys(p for p in names if p not in self._cache))
        if optional_bytes is not None:
            names = [p for p in names if self.entries[p][0] in {"100644", "100755"}]
        if not names:
            return
        if len(names) > 1024:
            raise Blocked("Over 1024 repository guidance files in one scan. Narrow the guidance set")
        for path in names:
            if self.entries[path][0] not in {"100644", "100755"}:
                raise Blocked(f"{path!r} is not a regular Git file")
        def request(paths):
            return "".join(self.entries[p][1] + "\n" for p in paths).encode("ascii")

        sizes = git(self.repo, "cat-file", "--batch-check=%(objectsize)", input_bytes=request(names)).splitlines()
        if len(sizes) != len(names) or not all(size.isdigit() for size in sizes):
            raise Blocked("Could not verify Git object sizes")
        if optional_bytes is not None:
            selected = {}
            for path, size in zip(names, sizes):
                if int(size) <= min(optional_bytes, self.max_file):
                    selected[path] = size
                    optional_bytes -= int(size)
            if not selected:
                return
            names, sizes = list(selected), list(selected.values())
        for path, size in zip(names, sizes):
            if int(size) > self.max_file:
                raise Blocked(f"{path!r} exceeds the {self.max_file}-byte per-file context limit")
        if sum(map(int, sizes)) > 8_000_000:
            raise Blocked("Repository guidance exceeds the 8 MB scan limit")
        batch = git(self.repo, "cat-file", "--batch", input_bytes=request(names))
        offset = 0
        for path, size in zip(names, sizes):
            header = self.entries[path][1].encode() + b" blob " + size + b"\n"
            if not batch.startswith(header, offset):
                raise Blocked(f"Could not verify Git object for {path!r}")
            offset += len(header)
            try:
                self._cache[path] = self._decode(path, batch[offset:offset + int(size)])
            except Blocked:
                if optional_bytes is None:
                    raise
            offset += int(size) + 1

    def sample_text(self, names, max_bytes):
        names = list(dict.fromkeys(names))
        self.preload(names, optional_bytes=max_bytes)
        result = {}
        for path in names:
            if path in self._cache:
                length = len(self._cache[path].encode("utf-8"))
                if length <= max_bytes:
                    result[path] = self._cache[path]
                    max_bytes -= length
        return result

    def read(self, path, missing=False):
        if path in self._cache:
            return self._cache[path]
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
        if size > self.max_file:
            raise Blocked(f"{path!r} exceeds the {self.max_file}-byte per-file context limit")
        return self._decode(path, git(self.repo, "cat-file", "blob", oid))

    def _decode(self, path, data):
        if data.startswith(LFS_POINTER + b"\n") or data.startswith(LFS_POINTER + b"\r\n"):
            raise Blocked(f"{path!r} is a Git LFS asset and cannot be used as editable text")
        try:
            if b"\0" in data:
                raise UnicodeError("binary file")
            has_bom = data.startswith(b"\xef\xbb\xbf")
            text = data.decode("utf-8-sig" if has_bom else "utf-8")
        except UnicodeError as error:
            raise Blocked(f"{path!r} is not UTF-8 text") from error
        newline = "\r\n" if "\r\n" in text else "\n"
        self.file_formats[path] = (has_bom, newline)
        return text.replace("\r\n", "\n")

    def context(self, requested, editable=(), *, optional_read=(), reserved=0, optional_limit=None):
        contents = {path: self.read(path, missing=path in editable) for path in dict.fromkeys([*requested, *editable])}
        total = reserved + sum(len(value or "") for value in contents.values())
        if total > self.max_context:
            raise Blocked(f"File context exceeds {self.max_context:,} characters. Narrow the job or ticket scope")
        limit = self.max_context if optional_limit is None else min(optional_limit, self.max_context)
        for path in list(dict.fromkeys(optional_read))[:32]:
            if total >= limit:
                break
            if path in contents or path not in self.entries:
                continue
            try:
                value = self.read(path)
            except Blocked:
                continue
            if total + len(value) > limit:
                continue
            contents[path] = value
            total += len(value)
        return contents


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


def _encode_with_format(value, fmt):
    has_bom, newline = fmt
    normalized = value.replace("\r\n", "\n")
    if newline == "\r\n":
        normalized = normalized.replace("\n", "\r\n")
    raw = normalized.encode("utf-8")
    return (b"\xef\xbb\xbf" + raw) if has_bom else raw


def commit_changes(repo, changes, message, *, file_formats=None, author=None):
    names = sorted(changes)
    targets = {name: safe_destination(repo, name) for name in names}
    formats = file_formats or {}
    for name, value in changes.items():
        target = targets[name]
        if value is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            fmt = formats.get(name, (False, "\n"))
            target.write_bytes(_encode_with_format(value, fmt))
    git(repo, "add", "-A", "--", *names)
    staged = git(repo, "diff", "--cached", "--name-only", "-z").split(b"\0")
    actual = {name.decode("utf-8") for name in staged if name}
    if actual != set(names):
        raise Blocked(f"Staged files differ from the proposed changes: {sorted(actual)!r} vs {names!r}")
    author_name, author_email = author or ("SDLC Team", "sdlc-team@localhost")
    git(repo, "-c", f"user.name={author_name}", "-c", f"user.email={author_email}", "commit", "-m", message)
    return head(repo)
