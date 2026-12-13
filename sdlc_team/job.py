import json
import re
from hashlib import sha256
from pathlib import Path

from .common import (
    Blocked,
    fields,
    is_glob_pattern,
    match_path,
    path_patterns,
    repo_path,
    read_json,
    string,
    strings,
)
from .evidence import validate_ctest
from .qa import validate_config
from .repository import DEFAULT_MAX_CONTEXT, DEFAULT_MAX_FILE, DEFAULT_MAX_INVENTORY
from .toolchain import VS_ARCH_ALIASES


ISSUE_KEY = r"[A-Z][A-Z0-9_]*-[0-9]+"
JOB_FIELDS = (
    "goal", "ticket_id", "documents", "focus", "write_paths", "target_branch",
    "acceptance", "checks", "vs_dev_env", "limits", "git_lfs",
)
PROFILE_OPTIONAL = ("documents", "focus", "write_paths", "target_branch", "vs_dev_env", "limits", "git_lfs")
DEFAULT_LIMITS = {
    "max_file_bytes": DEFAULT_MAX_FILE,
    "max_context_chars": DEFAULT_MAX_CONTEXT,
    "max_diff_bytes": 250_000,
    "max_log_bytes": 12_000,
    "max_inventory_bytes": DEFAULT_MAX_INVENTORY,
}
LIMIT_BOUNDS = {
    "max_file_bytes": (4_000, 1_000_000),
    "max_context_chars": (10_000, 2_000_000),
    "max_diff_bytes": (10_000, 1_000_000),
    "max_log_bytes": (1_000, 64_000),
    "max_inventory_bytes": (4_000, 250_000),
}


def validate_vs_dev_env(value):
    if value is None:
        return False
    if type(value) is bool or (isinstance(value, str) and value in VS_ARCH_ALIASES):
        return value
    raise Blocked(f"vs_dev_env must be false, true, x64, x86, or arm64 (got {value!r})")


def validate_limits(raw, defaults=DEFAULT_LIMITS):
    resolved = dict(defaults)
    if raw is None:
        return resolved
    fields(raw, (), tuple(LIMIT_BOUNDS))
    for key, value in raw.items():
        low, high = LIMIT_BOUNDS[key]
        if type(value) is not int or not low <= value <= high:
            raise Blocked(f"Limit {key} must be an integer between {low} and {high}")
        resolved[key] = value
    return resolved


def _pattern_within_approved(pattern, approved):
    if pattern.startswith("!"):
        return True
    if not is_glob_pattern(pattern):
        return match_path(pattern, approved)
    allowlist = [item.casefold() for item in approved if not item.startswith("!")]
    pattern = pattern.casefold()
    if not allowlist or "**" in allowlist or pattern in allowlist:
        return True
    # A fixed directory prefix guarantees containment for every possible match.
    for item in allowlist:
        if item.endswith(("/", "/**")):
            prefix = item.removesuffix("/**").rstrip("/")
            if not is_glob_pattern(prefix) and pattern.startswith(prefix + "/"):
                suffix = pattern[len(prefix) + 1:]
                if item.endswith("/") and all(part == "**" for part in suffix.split("/")):
                    continue
                return True
    return False


def read_issue_json(path):
    issue = read_json(path)
    if isinstance(issue, dict) and isinstance(issue.get("structuredContent"), dict):
        issue = issue["structuredContent"]
    if not isinstance(issue, dict):
        raise Blocked("ticket JSON must be a nested issue object or a normalized MCP result")
    issue_fields = issue.get("fields", issue)
    if not isinstance(issue_fields, dict):
        raise Blocked("ticket JSON fields must be an object")
    description = issue_fields.get("description") or ""
    if not isinstance(description, str) or len(description) > 30_000:
        raise Blocked("Expected a plain-text description of at most 30,000 characters")
    return {"key": string(issue.get("key"), 80), "summary": string(issue_fields.get("summary"), 255),
            "description": description}, issue.get("acceptance", [])


def read_issue_markdown(path):
    content = path.read_text(encoding="utf-8-sig").strip()
    if len(content) > 30_000:
        raise Blocked("Markdown exceeds 30,000 characters")
    title, _, body = content.partition("\n")
    match = re.fullmatch(rf"#\s+({ISSUE_KEY})(?::|\s+[–—-])?\s+(.+)", title)
    if not match:
        raise Blocked("Start the ticket file with a heading like '# APP-123 Title of the change'")
    issue = {"key": string(match[1], 80), "summary": string(match[2], 255), "description": body.strip()}
    acceptance = []
    in_criteria = False
    fence = None
    for line in body.splitlines():
        marker = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if marker:
            if fence is None:
                fence = marker[1]
            elif marker[1].startswith(fence) and line.strip() == marker[1]:
                fence = None
            continue
        if fence:
            continue
        heading = re.match(r"^#{1,2}\s+(.+)$", line)
        if heading:
            in_criteria = heading[1].strip().casefold() == "acceptance criteria"
            continue
        bullet = re.match(r"^(\s*)(?:[-*+] |\d+[.)] )(?:\[[ xX]\]\s+)?(.+)$", line)
        if in_criteria and bullet:
            indent, text = len(bullet[1].expandtabs(2)), bullet[2].strip()
            if indent >= 2 and acceptance:
                acceptance[-1] = f"{acceptance[-1]} {text}"
            else:
                acceptance.append(text)
    return issue, acceptance


def profile_fingerprint(profile):
    return sha256(json.dumps(profile, sort_keys=True).encode("utf-8")).hexdigest()


def load_job(config_path, ticket_path, *, ticket_markdown=None, project_profile=None, attachments=(), profile_hash=None):
    job = read_json(config_path) if config_path else {}
    fields(job, (), JOB_FIELDS)
    profile = read_project_profile(project_profile) if project_profile else {}
    if profile_hash is not None and profile_fingerprint(profile) != profile_hash:
        raise Blocked("The saved test profile changed. Ask the project owner to confirm the checks, "
                      "then save the project again in Setup SDLC Team before planning.")
    if project_profile:
        if "checks" in job:
            raise Blocked("Use the approved project profile or checks in the job file")
        job["checks"] = profile["checks"]
        approved = path_patterns(profile.get("write_paths", []))
        if approved:
            requested = path_patterns(job.get("write_paths", []))
            if any(not _pattern_within_approved(pattern, approved) for pattern in requested):
                raise Blocked("Job write paths must be within the approved project profile")
            has_requested_allowlist = any(not item.startswith("!") for item in requested)
            inherited = [item for item in approved if not has_requested_allowlist or item.startswith("!")]
            job["write_paths"] = list({item.casefold(): item for item in [*inherited, *requested]}.values())
        if "focus" in profile:
            both = path_patterns(profile["focus"]) + path_patterns(job.get("focus", []))
            job["focus"] = list(dict.fromkeys(both))
        if "target_branch" in profile:
            if "target_branch" in job and job["target_branch"] != profile["target_branch"]:
                raise Blocked("Job target branch conflicts with the approved project profile")
            job["target_branch"] = profile["target_branch"]
        if "vs_dev_env" in profile and "vs_dev_env" not in job:
            job["vs_dev_env"] = profile["vs_dev_env"]
        if "git_lfs" in profile and "git_lfs" not in job:
            job["git_lfs"] = profile["git_lfs"]
        if "limits" in profile:
            job["limits"] = validate_limits(job.get("limits"), defaults=validate_limits(profile["limits"]))

    issue = None
    if ticket_path:
        issue, criteria = read_issue_json(ticket_path)
        job.setdefault("acceptance", criteria)
    if ticket_markdown:
        issue, criteria = read_issue_markdown(ticket_markdown)
        job.setdefault("acceptance", criteria)
    if issue:
        if "ticket_id" in job and job["ticket_id"] != issue["key"]:
            raise Blocked("Job and ticket refer to different issues")
        job["ticket_id"] = issue["key"]
        job["ticket"] = issue
        job.setdefault("goal", issue["summary"])
    string(job.get("goal"), 2000)
    if "ticket_id" in job and not re.fullmatch(ISSUE_KEY, string(job["ticket_id"], 80)):
        raise Blocked("Expected a ticket ID such as APP-123")
    if not strings(job.get("acceptance", []), 24, 2400, label="acceptance"):
        raise Blocked("Supply acceptance criteria in the job, the ticket JSON acceptance array, or the Markdown acceptance section")
    job["focus"] = path_patterns(job.get("focus", []))
    job["write_paths"] = path_patterns(job.get("write_paths", []))
    if "target_branch" in job:
        string(job["target_branch"], 200)
    if "vs_dev_env" in job:
        job["vs_dev_env"] = validate_vs_dev_env(job["vs_dev_env"])
    if "git_lfs" in job and type(job["git_lfs"]) is not bool:
        raise Blocked("git_lfs must be true or false")
    if "limits" in job:
        job["limits"] = validate_limits(job["limits"])
    document_paths = list(attachments)
    for config, source in ((job, config_path), (profile, project_profile)):
        if source:
            document_paths.extend(source.resolve().parent / name for name in strings(config.get("documents", []), 12, 1500))
    document_paths = list(dict.fromkeys(path.resolve() for path in document_paths))
    if len(document_paths) > 12:
        raise Blocked("Supply at most twelve supporting documents")
    documents = {}
    for path in document_paths:
        if path.name in documents:
            raise Blocked(f"Supporting documents must have unique filenames: {path.name}")
        if path.suffix.lower() not in {".txt", ".md"}:
            raise Blocked(f"Supporting document must be Markdown or plain text: {path}")
        try:
            if path.stat().st_size > 64_000:
                raise Blocked(f"Supporting document exceeds 64 KB: {path}")
            documents[path.name] = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as error:
            raise Blocked(f"Could not read supporting document {path}: {error}") from error
    if sum(len(text) for text in documents.values()) > 120_000:
        raise Blocked("Supporting documents exceed 120,000 characters combined")
    job["documents"] = documents

    validate_checks(job.get("checks"))
    for mutation in job["checks"][-1].get("qa", {}).get("mutations", []):
        if mutation["criterion"] > len(job["acceptance"]) or not match_path(mutation["path"], job["write_paths"]):
            raise Blocked("Each QA mutation must reference an approved write path and an existing criterion")
    return job


def read_project_profile(path):
    profile = read_json(path)
    fields(profile, ("checks",), PROFILE_OPTIONAL)
    return profile


def validate_checks(check_config):
    if not isinstance(check_config, list) or not 1 <= len(check_config) <= 12:
        raise Blocked("Provide one to twelve approved checks in the job or via --project-profile")
    names = set()
    reports = set()
    for check in check_config:
        fields(check, ("name", "argv"), ("timeout", "cwd", "env", "vs_dev_env", "continue_on_fail", "ctest", "qa"))
        name = string(check["name"], 60)
        if name in names or not strings(check["argv"], 40, 1500):
            raise Blocked("Each check needs a unique name and non-empty argv")
        names.add(name)
        if "qa" in check:
            if check is not check_config[-1] or "ctest" in check:
                raise Blocked("The independent QA probe must be the last check and separate from CTest")
            validate_config(check["qa"])
        if "ctest" in check:
            validate_ctest(check["ctest"], check["argv"])
            report = check["ctest"]["report"].casefold()
            if report in reports:
                raise Blocked("Each CTest check needs a distinct report filename")
            reports.add(report)
        timeout = check.setdefault("timeout", 300)
        if type(timeout) is not int or not 1 <= timeout <= 3600:
            raise Blocked("Check timeout must be between 1 and 3600 seconds")
        if "cwd" in check:
            repo_path(check["cwd"])
        if "env" in check:
            env = check["env"]
            if not isinstance(env, dict) or len(env) > 32:
                raise Blocked("Check env must be an object with up to 32 string pairs")
            for k, v in env.items():
                string(k, 128)
                if not isinstance(v, str) or len(v) > 2000 or "\0" in v:
                    raise Blocked(f"Check env value for {k!r} must be a string up to 2000 characters")
        if "vs_dev_env" in check:
            check["vs_dev_env"] = validate_vs_dev_env(check["vs_dev_env"])
        if "continue_on_fail" in check and type(check["continue_on_fail"]) is not bool:
            raise Blocked("Check continue_on_fail must be true or false")
