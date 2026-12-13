import fnmatch
import json
import os
import re
import threading
import time
from pathlib import Path, PureWindowsPath


class Blocked(Exception):
    """The workflow cannot produce a verified candidate."""


def write_text(path: Path, value: str):
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    temporary.write_text(value, encoding="utf-8", newline="\n")
    for attempt in range(4):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            if attempt == 3:
                temporary.unlink(missing_ok=True)
                raise
            time.sleep(0.05 * (attempt + 1))


def write_json(path: Path, value):
    write_text(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError) as error:
        raise Blocked(f"Could not read JSON from {path}: {error}") from error


def fields(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() <= set(required) | set(optional):
        raise Blocked(f"Expected object with required fields {', '.join(required)}"
                      f" and optional fields {', '.join(optional) or '(none)' }")


def string(value, maximum=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or "\0" in value:
        raise Blocked(f"Expected a non-empty string up to {maximum} characters")
    return value


def strings(value, maximum=32, width=4000, *, label=None):
    prefix = f"{label}: " if label else ""
    if not isinstance(value, list):
        raise Blocked(f"{prefix}Expected an array of up to {maximum} strings")
    if len(value) > maximum:
        raise Blocked(f"{prefix}Expected at most {maximum} items (got {len(value)})")
    result = []
    for index, item in enumerate(value):
        try:
            result.append(string(item, width))
        except Blocked as error:
            raise Blocked(f"{prefix}item {index} is invalid: {error}") from error
    return result


def repo_path(value):
    value = string(value, 300)
    for part in value.split("/"):
        if (not part or part in {".", ".."} or part.casefold() in {".git", ".gitmodules"}
                or re.fullmatch(r"git~\d+", part, flags=re.IGNORECASE)
                or part.endswith((" ", ".")) or any(c in '<>:"\\|?*' or ord(c) < 32 for c in part)
                or PureWindowsPath(part).is_reserved()):
            raise Blocked(f"Expected a portable repo-relative file path, got {value!r}")
    return value


def paths(value, maximum=128):
    values = [repo_path(item) for item in strings(value, maximum, 300)]
    if len(set(item.casefold() for item in values)) != len(values):
        raise Blocked("File lists must contain unique paths, including case-insensitive matches")
    return values


def is_glob_pattern(value):
    return value.startswith("!") or value.endswith("/") or any(c in "*?" for c in value)


def path_pattern(value):
    value = string(value, 300)
    body = value[1:] if value.startswith("!") else value
    if not body or body.startswith("/"):
        raise Blocked(f"Expected a repo-relative path or glob pattern, got {value!r}")
    trimmed = body[:-1] if body.endswith("/") else body
    if not trimmed:
        raise Blocked(f"Expected a repo-relative path or glob pattern, got {value!r}")
    for part in trimmed.split("/"):
        if (not part or part in {".", ".."} or part.casefold() in {".git", ".gitmodules"}
                or re.fullmatch(r"git~\d+", part, flags=re.IGNORECASE)
                or any(c in '<>:"\\|' or ord(c) < 32 for c in part)):
            raise Blocked(f"Expected a portable repo-relative path or pattern, got {value!r}")
        if not any(c in "*?" for c in part):
            if part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved():
                raise Blocked(f"Expected a portable repo-relative path or pattern, got {value!r}")
    return value


def path_patterns(value, maximum=128):
    values = [path_pattern(item) for item in strings(value, maximum, 300)]
    if len(set(item.casefold() for item in values)) != len(values):
        raise Blocked("Path pattern lists must contain unique entries")
    return values


def _glob_parts_match(path_parts, pat_parts):
    if not pat_parts:
        return not path_parts
    head = pat_parts[0]
    if head == "**":
        if _glob_parts_match(path_parts, pat_parts[1:]):
            return True
        return bool(path_parts) and _glob_parts_match(path_parts[1:], pat_parts)
    if not path_parts:
        return False
    return fnmatch.fnmatchcase(path_parts[0], head) and _glob_parts_match(path_parts[1:], pat_parts[1:])


def _single_pattern_match(path, pattern):
    path_cf = path.casefold()
    pat_cf = pattern.casefold()
    if pat_cf.endswith("/"):
        return path_cf.startswith(pat_cf)
    if "*" not in pat_cf and "?" not in pat_cf:
        return path_cf == pat_cf
    return _glob_parts_match(path_cf.split("/"), pat_cf.split("/"))


def match_path(path, patterns):
    if not patterns:
        return True
    positives = [p for p in patterns if not p.startswith("!")]
    negatives = [p[1:] for p in patterns if p.startswith("!")]
    if any(_single_pattern_match(path, pat) for pat in negatives):
        return False
    if not positives:
        return True
    return any(_single_pattern_match(path, pat) for pat in positives)


def expand_focus_patterns(patterns, tracked_paths):
    if not patterns:
        return []
    selected = []
    exact = []
    positives = [p for p in patterns if not p.startswith("!")]
    negatives = [p[1:] for p in patterns if p.startswith("!")]
    for pat in positives:
        if not is_glob_pattern(pat):
            if not any(_single_pattern_match(pat, neg) for neg in negatives):
                exact.append(pat)
        else:
            for candidate in tracked_paths:
                if _single_pattern_match(candidate, pat) and not any(
                    _single_pattern_match(candidate, neg) for neg in negatives
                ):
                    selected.append(candidate)
    return list(dict.fromkeys([*exact, *selected]))
