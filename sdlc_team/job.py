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
    paths,
    repo_path,
    read_json,
    string,
    strings,
)
from .evidence import validate_ctest
from .qa import validate_config
from .repository import DEFAULT_MAX_CONTEXT, DEFAULT_MAX_FILE, DEFAULT_MAX_INVENTORY
from .toolchain import VS_ARCH_ALIASES


JOB_FIELDS = (
    "goal", "ticket_id", "ticket_source", "documents", "focus", "write_paths", "target_branch",
    "acceptance", "checks", "vs_dev_env", "limits", "git_lfs",
)
PROFILE_OPTIONAL = ("documents", "focus", "write_paths", "target_branch", "vs_dev_env", "limits", "git_lfs",
                    "source_input_tests")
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


def ticket_id(value):
    """External identifiers are display data, never file names or Git refs."""
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or not value.isprintable() or not 1 <= len(value.strip()) <= 200:
        raise Blocked("Use an integer or a single line of up to 200 printable characters for the ticket ID")
    return value.strip()


def _document_text(node, depth=0):
    """Convert simple rich-text ticket descriptions, retaining lists and heading boundaries."""
    if not isinstance(node, dict) or depth > 24:
        raise Blocked("Invalid or deeply nested ticket description. Supply plain text or Markdown")
    kind = node.get("type")
    if kind == "text" and isinstance(node.get("text"), str):
        return node["text"]
    if kind == "hardBreak":
        return "\n"
    if kind not in ("doc", "paragraph", "heading", "bulletList", "orderedList", "listItem", "codeBlock"):
        raise Blocked("Unsupported rich text in ticket. Provide a reviewed Markdown export")
    children = node.get("content", [])
    if not isinstance(children, list):
        raise Blocked("Expected a list of ticket document nodes")
    text = "".join(_document_text(child, depth + 1) for child in children)
    if kind == "heading":
        return "## " + text.strip() + "\n"
    if kind == "listItem":
        return "- " + text.strip().replace("\n", "\n  ") + "\n"
    if kind == "codeBlock":
        fence = "~" * (1 + max([2, *(len(run) for run in re.findall(r"~+", text))]))
        return f"{fence}\n{text}\n{fence}\n"
    return text + "\n" if kind == "paragraph" else text


def normalize_ticket(value, *, id_field=None):
    """Keep only ticket content. Exports and connector results never supply execution settings."""
    if isinstance(value, dict) and isinstance(value.get("structuredContent"), dict):
        value = value["structuredContent"]
    if not isinstance(value, dict) or not isinstance(value.get("fields", {}), dict):
        raise Blocked("Expected a JSON ticket object with a title or summary")
    data = {**value.get("fields", {}), **value}
    keys = (id_field,) if id_field else ("ticket_id", "key", "number", "iid", "index", "id")
    identifier = next((ticket_id(data[k]) for k in keys if data.get(k) is not None), None)
    title = string(data.get("title") or data.get("summary"), 500)
    if len(title.splitlines()) != 1 or "\n" in title or "\r" in title:
        raise Blocked("Ticket title must be a single line")
    description = data.get("description") if data.get("description") is not None else data.get("body")
    if description is None and isinstance(data.get("content"), dict):
        description = data["content"].get("raw")
    if isinstance(description, dict) and description.get("type") == "doc":
        description = _document_text(description).strip()
    if description is None:
        description = ""
    if not isinstance(description, str) or len(description) > 30_000 or "\0" in description:
        raise Blocked("Expected a plain-text description of at most 30,000 characters")
    ticket = {"title": title, "description": description}
    if identifier is not None:
        ticket["ticket_id"] = identifier
    if data.get("ticket_source") is not None:
        ticket["ticket_source"] = ticket_id(data["ticket_source"])
    criteria = data.get("acceptance", data.get("acceptance_criteria"))
    if criteria is None:
        criteria = markdown_criteria(description)
    return ticket, strings(criteria, 24, 2400, label="acceptance")


def read_ticket_markdown(path):
    content = path.read_text(encoding="utf-8-sig").strip()
    if len(content) > 30_000:
        raise Blocked("Markdown exceeds 30,000 characters")
    title, _, body = content.partition("\n")
    match = re.fullmatch(r"#\s+(.+)", title)
    if not match:
        raise Blocked("Start the ticket with '# Title' or '# [ID] Title'")
    heading = match[1].strip()
    tagged = re.fullmatch(r"(?:\[([^\]]+)\]|(#\d+|[A-Za-z][\w.-]*-\d+))(?::|\s+[–—-])?\s+(.+)", heading)
    ticket = {"title": heading, "description": body.strip()}
    if tagged:
        ticket.update(ticket_id=tagged[1] or tagged[2], title=tagged[3])
    return normalize_ticket(ticket)


def markdown_criteria(body):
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
    return acceptance


def profile_fingerprint(profile):
    return sha256(json.dumps(profile, sort_keys=True).encode("utf-8")).hexdigest()


def load_job(config_path, ticket_path=None, *, ticket_markdown=None, project_profile=None, attachments=(), profile_hash=None,
             batch_tickets=None, knowledge=None):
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
        if "source_input_tests" in profile:
            job["source_input_tests"] = paths(profile["source_input_tests"])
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

    for field in ("ticket_id", "ticket_source"):
        if field in job:
            job[field] = ticket_id(job[field])
    if batch_tickets:
        if {"ticket_id", "ticket_source", "goal", "acceptance"} & job.keys():
            raise Blocked("Put each issue's identity, goal and acceptance criteria in its batch ticket")
        issues = []
        criteria = []
        for ticket, required in batch_tickets:
            if not required:
                raise Blocked(f"Missing acceptance criteria for {ticket['title']}")
            ref = ticket.get("ticket_id", ticket["title"])
            label = " / ".join(filter(None, (ticket.get("ticket_source"), ref)))
            issues.append({k: v for k, v in ticket.items() if k != "description"})
            criteria.extend(f"[{label}] {c}" if len(batch_tickets) > 1 else c for c in required)
        job["issues"] = issues
        job["acceptance"] = criteria
        if len(issues) == 1:
            job["ticket"] = batch_tickets[0][0]
            job.update({k: issues[0][k] for k in ("ticket_id", "ticket_source") if k in issues[0]})
            job["goal"] = issues[0]["title"]
        else:
            job["goal"] = " + ".join(issue["title"] for issue in issues)
            job["tickets"] = [ticket for ticket, _ in batch_tickets]
    if ticket_path and ticket_markdown:
        raise Blocked("Supply only one ticket file")
    if ticket_path or ticket_markdown:
        ticket, criteria = (read_ticket_markdown(ticket_markdown) if ticket_markdown
                            else normalize_ticket(read_json(ticket_path)))
        for field in ("ticket_id", "ticket_source"):
            if field in ticket and job.setdefault(field, ticket[field]) != ticket[field]:
                raise Blocked(f"Job and ticket disagree on {field}")
        job["ticket"] = ticket
        job.setdefault("goal", ticket["title"])
        job.setdefault("acceptance", criteria)
    string(job.get("goal"), 2000)
    if not strings(job.get("acceptance", []), 24, 2400, label="acceptance"):
        raise Blocked("Supply acceptance criteria in the job or ticket, or under '## Acceptance criteria' in Markdown")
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
    if knowledge:
        job["project_knowledge"] = knowledge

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
