import re
from collections import Counter

from .common import Blocked, fields, match_path, paths, string, strings
from .repository import MAX_FILE


WORKERS = {"feature-dev", "bug-hunter", "misc"}


def overlap(left, right):
    a, b = left.casefold(), right.casefold()
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def test_source(path):
    # Conventional test sources only. Don't classify build scripts, data or test applications by substring.
    parts = path.split("/")
    stem, _, suffix = parts[-1].rpartition(".")
    if suffix.lower() not in {"cpp", "cc", "cxx", "c", "cs", "py", "java", "js", "ts", "tsx", "go", "rs"}:
        return False
    return (any(part.lower() in ("tests", "test", "unittests", "unit_tests") for part in parts[:-1])
            or bool(re.search(r"(^|[._-])(tests?|spec)([._-]|$)", stem, re.I))
            or stem.endswith(("Test", "Tests", "Spec")) or bool(re.match(r"^Tests?[A-Z]", stem)))


# Require multiple signals. An include, a path in a diagnostic or a fixture read alone is normal.
_SOURCE = re.compile(r"""["'][^"'\r\n]*\.(?:c|cc|cpp|cxx|h|hh|hpp|hxx|cs|py|java|js|ts|tsx|go|rs)["']""", re.I)
_READ = re.compile(r"\b(?:w?i?fstream|fopen(?:_s)?|open|read_text|read_bytes|readFileSync|readFile|readString|"
                   r"ReadAll(?:Text|Lines|Bytes)(?:Async)?|ReadToEnd|StreamReader|ReadLines|Get-Content)\b", re.I)
_SEARCH = re.compile(r"\b(?:find|strstr|wcsstr|contains|indexof|regex(?:_search|_match)?|includes|"
                     r"matches|match|search|assertIn|assertNotIn|assert\b[^\n]{1,300}\bin|grep|Select-String)\b", re.I)


def check_test_edits(original, changes, source_input_tests=()):
    """Reject likely new source-text assertions without blocking unrelated edits in old suites."""
    for path, text in changes.items():
        if not text or not test_source(path) or path in source_input_tests:
            continue
        if not (_SOURCE.search(text) and _READ.search(text) and _SEARCH.search(text)):
            continue
        added = Counter(text.splitlines()) - Counter((original.get(path) or "").splitlines())
        if any(_SOURCE.search(line) or _READ.search(line) or _SEARCH.search(line) for line in added):
            raise Blocked(f"{path} appears to search implementation source text. Exercise the real behavior "
                          "and assert an observable result. If no meaningful test fits, report the gap.")


def plan_tasks(response, snapshot, authorized, documents=(), *, criteria_count=None, new_plan=False):
    fields(response, ("tasks",))
    tasks = response["tasks"]
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 12:
        raise Blocked("A plan needs between one and twelve tickets")
    prior = {}
    ancestors = {}
    covered = set()
    for task in tasks:
        fields(task, ("id", "role", "title", "acceptance", "depends_on", "read", "write"),
               ("covers", "test_value", "verification_gap") if criteria_count is not None else ())
        ticket = task["id"]
        if not isinstance(ticket, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,23}", ticket) or ticket in prior:
            raise Blocked(f"Ticket ID {str(ticket)[:60]!r} must be unique and use 1–24 lowercase letters, digits, "
                          "or hyphens, starting with a letter")
        if string(task["role"]) not in WORKERS:
            raise Blocked(f"Invalid specialist for {ticket}")
        string(task["title"], 120)
        criteria = strings(task["acceptance"], 16, 1000, label=f"{ticket}.acceptance")
        if criteria_count is not None:
            covers = task.get("covers")
            if (not isinstance(covers, list) or not covers
                    or any(type(n) is not int or not 1 <= n <= criteria_count for n in covers)
                    or len(set(covers)) != len(covers)):
                raise Blocked(f"{ticket}.covers needs unique job.acceptance numbers from 1 to {criteria_count}")
            covered.update(covers)
        deps = strings(task["depends_on"], 12, 24, label=f"{ticket}.depends_on")
        read, write = paths(task["read"]), paths(task["write"])
        if "test_value" in task:
            value = task["test_value"]
            fields(value, ("exercise", "failure", "expected"))
            if len({string(v, 500).strip().casefold() for v in value.values()}) != 3:
                raise Blocked("Describe distinct production behavior, failure and expected outcome")
        elif new_plan and any(test_source(p) for p in write):
            raise Blocked(f"{ticket} proposes a test edit. Explain test_value (exercise, failure, expected) "
                          "or remove unnecessary test edits and describe any verification_gap")
        if "verification_gap" in task:
            string(task["verification_gap"], 700 if new_plan else 8400)
        if not criteria or not write or len(deps) != len(set(deps)) or any(dep not in prior for dep in deps):
            raise Blocked(f"{ticket} needs criteria, edit paths, and unique dependencies listed earlier in the plan")
        if authorized and any(not match_path(path, authorized) for path in write):
            raise Blocked(f"{ticket} requests writes outside the job's write_paths")
        if any(overlap(a, b) for index, a in enumerate(write) for b in write[index + 1:]):
            raise Blocked(f"{ticket} lists conflicting output paths")
        lineage = set(deps)
        for dep in deps:
            lineage.update(ancestors[dep])
        inherited = {path for dep in lineage for path in prior[dep]["write"]}
        for path in read:
            if path not in inherited and (path not in documents or path in snapshot.entries):
                snapshot.read(path)
        for path in write:
            snapshot.read(path, missing=True)
        for earlier, other in prior.items():
            if earlier in lineage:
                continue
            shared = sorted({
                a for a in write for b in other["write"] + other["read"] if overlap(a, b)
            } | {
                a for a in read for b in other["write"] if overlap(a, b)
            })
            if shared:
                raise Blocked(f"{ticket} and {earlier} share paths ({', '.join(shared)}) and must be ordered "
                              f"by a dependency (add {earlier!r} to {ticket}.depends_on or avoid editing the same path in parallel)")
        prior[ticket] = task
        ancestors[ticket] = lineage
    if criteria_count is not None:
        missing = sorted(set(range(1, criteria_count + 1)) - covered)
        if missing:
            raise Blocked(f"Assign these job.acceptance numbers to tickets using covers: {missing}")
    return tasks


def edits(response, original, allowed, *, max_file=MAX_FILE):
    fields(response, ("summary", "edits"))
    string(response["summary"], 1000)
    operations = response["edits"]
    if not isinstance(operations, list) or not 1 <= len(operations) <= 40:
        raise Blocked("Expected 1 to 40 edits")
    updated = dict(original)
    for index, edit in enumerate(operations):
        fields(edit, ("op", "path"), ("old", "text"))
        op, path = edit["op"], edit["path"]
        if not isinstance(path, str) or path not in allowed:
            raise Blocked(f"edits[{index}]: edit path {path!r} is outside the assigned write paths. Use only {', '.join(allowed)}")
        current = updated[path]
        if op == "replace":
            fields(edit, ("op", "path", "old", "text"))
            old = string(edit["old"], max_file).replace("\r\n", "\n")
            preview = old[:100].replace("\n", "\\n") + ("..." if len(old) > 100 else "")
            if current is None:
                raise Blocked(f"edits[{index}] on {path}: replace requires an existing file, but {path} does not exist. Use op 'create'.")
            occurrences = current.count(old)
            if occurrences == 0:
                raise Blocked(f"edits[{index}] on {path}: replacement anchor {preview!r} was not found (0 matches). "
                              "Match exact text and whitespace from 'files', or use 'delete' then 'create' to rewrite it.")
            if occurrences > 1:
                raise Blocked(f"edits[{index}] on {path}: replacement anchor {preview!r} matched {occurrences} times; "
                              "include more surrounding lines so it occurs exactly once.")
            updated[path] = current.replace(old, edit_text(edit["text"]).replace("\r\n", "\n"), 1)
        elif op == "create":
            fields(edit, ("op", "path", "text"))
            if current is not None:
                raise Blocked(f"edits[{index}] on {path}: create requires a new path, but {path} already exists. "
                              "Use op 'replace' with a unique 'old' anchor, or emit 'delete' followed by 'create' to rewrite it.")
            updated[path] = edit_text(edit["text"]).replace("\r\n", "\n")
        elif op == "delete":
            fields(edit, ("op", "path"))
            if current is None:
                raise Blocked(f"edits[{index}] on {path}: delete requires an existing file.")
            updated[path] = None
        else:
            raise Blocked(f"edits[{index}]: the edit operation must be create, replace or delete")
        if updated[path] is not None and len(updated[path].encode("utf-8")) > max_file:
            raise Blocked(f"The result for {path} exceeds {max_file} bytes")
    changes = {path: value for path, value in updated.items() if value != original[path]}
    if not changes:
        raise Blocked("The edits produce no changes")
    return changes


def edit_text(value):
    if not isinstance(value, str) or "\0" in value:
        raise Blocked("Edit text must be a UTF-8 string without NUL characters")
    try:
        value.encode("utf-8")
    except UnicodeError as error:
        raise Blocked("Edit text contains invalid Unicode") from error
    return value


def validate_coverage(coverage, payload):
    count = len(payload["job"]["acceptance"])
    if not isinstance(coverage, list) or len(coverage) != count:
        raise Blocked(f"A passing review needs a coverage array with one entry per job.acceptance item (1 to {count})")
    sources = {"diff": payload["diff"]}
    for group in ("candidate_files", "context_files"):
        sources.update({f"file:{path}": text for path, text in payload.get(group, {}).items() if text})
    sources.update({f"check:{check['name']}": check.get("output_tail", "") for check in payload["proof"]["checks"]})
    seen = set()
    for item in coverage:
        fields(item, ("criterion", "source", "quote", "explanation"))
        number = item["criterion"]
        if type(number) is not int or not 1 <= number <= count or number in seen:
            raise Blocked(f"Use each criterion number from 1 to {count} exactly once in coverage")
        seen.add(number)
        string(item["explanation"], 1000)
        source = string(item["source"], 310)
        quote = string(item["quote"], 1000).replace("\r\n", "\n")
        if source not in sources:
            raise Blocked(f"Unknown coverage source {source!r}. Use file:<path>, check:<name> or diff")
        if quote not in sources[source].replace("\r\n", "\n"):
            raise Blocked(f"Coverage quote for criterion {number} did not occur in {source!r}")


def review(response, payload):
    fields(response, ("verdict", "findings", "summary"), ("coverage",))
    try:
        string(response["summary"], 4000)
    except Blocked as error:
        raise Blocked(f"Review field 'summary' is invalid: {error}") from error
    if response["verdict"] not in ("pass", "changes_requested"):
        raise Blocked("Review verdict must be pass or changes_requested")
    findings = response["findings"]
    if not isinstance(findings, list) or len(findings) > 12 or bool(findings) != (response["verdict"] == "changes_requested"):
        raise Blocked("A review needs findings if and only if it requests changes")
    if response["verdict"] == "pass":
        validate_coverage(response.get("coverage"), payload)
        return response
    if response.get("coverage", []) != []:
        raise Blocked("Omit coverage when requesting changes")
    evidence = [
        payload["diff"],
        *[item or "" for item in payload["candidate_files"].values()],
        *[item or "" for item in payload.get("context_files", {}).values()],
        *payload["job"]["acceptance"],
        *payload["job"].get("documents", {}).values(),
        *[check.get("output_tail", "") for check in payload["proof"]["checks"]],
    ]
    normalized_evidence = [source.replace("\r\n", "\n") for source in evidence]
    for finding in findings:
        fields(finding, ("location", "problem", "quote"))
        string(finding["location"], 300)
        string(finding["problem"], 2000)
        quote = string(finding["quote"], 1000).replace("\r\n", "\n")
        if not any(quote in source for source in normalized_evidence):
            raise Blocked(f"Review quote for {finding['location']!r} did not occur in the supplied evidence")
    return response
