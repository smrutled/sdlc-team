import json
import re
from pathlib import Path, PureWindowsPath


class Blocked(Exception):
    """The workflow cannot produce a verified candidate."""


def write_text(path: Path, value: str):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(value, encoding="utf-8", newline="\n")
    temporary.replace(path)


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


def strings(value, maximum=32, width=4000):
    if not isinstance(value, list) or len(value) > maximum:
        raise Blocked(f"Expected an array of up to {maximum} strings")
    return [string(item, width) for item in value]


def repo_path(value):
    value = string(value, 300)
    for part in value.split("/"):
        if (not part or part in {".", ".."} or part.casefold() in {".git", ".gitmodules"}
                or re.fullmatch(r"git~\d+", part, flags=re.IGNORECASE)
                or part.endswith((" ", ".")) or any(c in '<>:"\\|?*' or ord(c) < 32 for c in part)
                or PureWindowsPath(part).is_reserved()):
            raise Blocked(f"Expected a portable repo-relative file path, got {value!r}")
    return value


def paths(value):
    values = [repo_path(item) for item in strings(value, 40, 300)]
    if len(set(item.casefold() for item in values)) != len(values):
        raise Blocked("File lists must contain unique paths, including case-insensitive matches")
    return values
