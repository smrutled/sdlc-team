import re
from pathlib import Path

from .common import Blocked, fields, paths, read_json, string, strings


ISSUE_KEY = r"[A-Z][A-Z0-9_]*-[0-9]+"
JOB_FIELDS = ("goal", "ticket_id", "documents", "focus", "write_paths", "target_branch", "acceptance", "checks")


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
        bullet = re.match(r"^\s*(?:[-*+] |\d+[.)] )(?:\[[ xX]\]\s+)?(.+)$", line)
        if in_criteria and bullet:
            acceptance.append(bullet[1].strip())
    return issue, acceptance


def load_job(config_path, ticket_path, *, ticket_markdown=None, project_profile=None, attachments=()):
    job = read_json(config_path) if config_path else {}
    fields(job, (), JOB_FIELDS)
    profile = read_project_profile(project_profile) if project_profile else {}
    if project_profile:
        if "checks" in job:
            raise Blocked("Use the approved project profile or checks in the job file")
        job["checks"] = profile["checks"]
        approved = paths(profile.get("write_paths", []))
        if approved:
            requested = paths(job.get("write_paths", []))
            if any(path not in approved for path in requested):
                raise Blocked("Job write paths must be within the approved project profile")
            job["write_paths"] = requested or approved
        if "focus" in profile:
            both = paths(profile["focus"]) + paths(job.get("focus", []))
            job["focus"] = list(dict.fromkeys(both))
        if "target_branch" in profile:
            if "target_branch" in job and job["target_branch"] != profile["target_branch"]:
                raise Blocked("Job target branch conflicts with the approved project profile")
            job["target_branch"] = profile["target_branch"]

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
    if not strings(job.get("acceptance", []), 24, 1000):
        raise Blocked("Supply acceptance criteria in the job, the ticket JSON acceptance array, or the Markdown acceptance section")
    job["focus"] = paths(job.get("focus", []))
    job["write_paths"] = paths(job.get("write_paths", []))
    if "target_branch" in job:
        string(job["target_branch"], 200)
    document_paths = list(attachments)
    for config, source in ((job, config_path), (profile, project_profile)):
        if source:
            document_paths.extend(source.resolve().parent / name for name in strings(config.get("documents", []), 8, 1500))
    document_paths = list(dict.fromkeys(path.resolve() for path in document_paths))
    if len(document_paths) > 8:
        raise Blocked("Supply at most eight supporting documents")
    documents = {}
    for path in document_paths:
        if path.name in documents:
            raise Blocked(f"Supporting documents must have unique filenames: {path.name}")
        if path.suffix.lower() not in {".txt", ".md"}:
            raise Blocked(f"Supporting document must be Markdown or plain text: {path}")
        try:
            if path.stat().st_size > 36_000:
                raise Blocked(f"Supporting document exceeds 36 KB: {path}")
            documents[path.name] = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as error:
            raise Blocked(f"Could not read supporting document {path}: {error}") from error
    if sum(len(text) for text in documents.values()) > 60_000:
        raise Blocked("Supporting documents exceed 60,000 characters combined")
    job["documents"] = documents

    validate_checks(job.get("checks"))
    return job


def read_project_profile(path):
    profile = read_json(path)
    fields(profile, ("checks",), ("documents", "focus", "write_paths", "target_branch"))
    return profile


def validate_checks(check_config):
    if not isinstance(check_config, list) or not 1 <= len(check_config) <= 12:
        raise Blocked("Provide one to twelve approved checks in the job or via --project-profile")
    names = set()
    for check in check_config:
        fields(check, ("name", "argv"), ("timeout",))
        name = string(check["name"], 60)
        if name in names or not strings(check["argv"], 40, 1500):
            raise Blocked("Each check needs a unique name and non-empty argv")
        names.add(name)
        timeout = check.setdefault("timeout", 300)
        if type(timeout) is not int or not 1 <= timeout <= 3600:
            raise Blocked("Check timeout must be between 1 and 3600 seconds")
