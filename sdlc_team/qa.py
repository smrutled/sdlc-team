"""Data-only acceptance cases and operator-selected mutation checks."""

import re

from .common import Blocked, fields, repo_path, string
from .protocol import edits


def validate_config(config):
    fields(config, ("contract",), ("mutations", "input_chars", "expected_chars"))
    string(config["contract"], 6000)
    for key in ("input_chars", "expected_chars"):
        if key in config and not string(config[key], 500).isprintable():
            raise Blocked(f"Use printable characters in {key}")
    mutations = config.get("mutations", [])
    if not isinstance(mutations, list) or len(mutations) > 6:
        raise Blocked("Use up to six QA mutations")
    names = set()
    unique_edits = set()
    for mutation in mutations:
        fields(mutation, ("name", "criterion", "path", "old", "text"))
        name = string(mutation["name"], 100)
        repo_path(mutation["path"])
        old = string(mutation["old"], 1000)
        new = mutation["text"]
        if not isinstance(new, str) or len(new) > 1000 or "\0" in new or old == new:
            raise Blocked("A mutation needs a different replacement of at most 1000 characters")
        edit = (mutation["path"], old, new)
        if name in names or edit in unique_edits:
            raise Blocked("QA mutations need distinct names and edits")
        names.add(name)
        unique_edits.add(edit)
        if type(mutation["criterion"]) is not int or mutation["criterion"] < 1:
            raise Blocked("Mutation criterion must be a positive number")


def validate_cases(response, count, config=None):
    fields(response, ("cases",))
    cases = response["cases"]
    if not isinstance(cases, list) or not 1 <= len(cases) <= 32:
        raise Blocked("Return 1 to 32 QA cases")
    ids, inputs, covered = set(), set(), set()
    for case in cases:
        fields(case, ("id", "criterion", "input", "expected"))
        name = string(case["id"], 48)
        if not re.fullmatch("[a-z][a-z0-9-]*", name) or name in ids:
            raise Blocked("Use unique lowercase kebab-case QA IDs")
        number = case["criterion"]
        if type(number) is not int or not 1 <= number <= count:
            raise Blocked(f"Each QA criterion must be numbered 1 to {count}")
        for key in ("input", "expected"):
            if not string(case[key], 500).isprintable():
                raise Blocked("QA input and expected output must each be a single printable line")
            allowed = (config or {}).get(key + "_chars")
            if allowed is not None and not set(case[key]).issubset(allowed):
                raise Blocked(f"QA case {name} must use only these characters in {key}: {allowed!r}")
        if case["input"] in inputs:
            raise Blocked("Each QA case must use a different input")
        inputs.add(case["input"])
        ids.add(name)
        covered.add(number)
    missing = sorted(set(range(1, count + 1)) - covered)
    if missing:
        raise Blocked(f"Missing QA cases for criteria {missing}")
    return cases


def score(cases, log):
    # The probe reads only input lines. The runner retains all expected values.
    with log.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise Blocked("QA probe output exceeds 64 KiB")
    try:
        lines = raw.decode("utf-8").replace("\r\n", "\n").removesuffix("\n").split("\n")
    except UnicodeError as error:
        raise Blocked("QA probe did not emit UTF-8") from error
    if len(lines) != len(cases) or any(not line.strip() or not line.isprintable() or len(line) > 500 for line in lines):
        raise Blocked("QA probe must emit one nonempty printable line of at most 500 characters per input")
    return [{"id": case["id"], "criterion": case["criterion"], "actual": line,
             "matched": line == case["expected"]} for case, line in zip(cases, lines)]


def mutation_checks(checks):
    # Only repeat prerequisite builds and the independent probe, never use a
    # pre-existing failing CTest case as evidence that the QA cases caught it.
    return [check for check in checks if "ctest" not in check]


def mutated_files(snapshot, mutation):
    path = mutation["path"]
    original = {path: snapshot.read(path)}
    change = {"op": "replace", "path": path, "old": mutation["old"], "text": mutation["text"]}
    return edits({"summary": mutation["name"], "edits": [change]}, original, [path], max_file=snapshot.max_file)


def detected_by(results, mutation):
    if not results or any(c["status"] != "pass" or c["exit_code"] != 0 for c in results[:-1]):
        raise Blocked("Mutation build failed. A build error does not prove the tests caught the defect")
    probe = results[-1]
    if probe["exit_code"] != 0 or "qa_results" not in probe or probe["status"] == "error":
        raise Blocked("Mutation probe did not complete normally")
    return [case["id"] for case in probe["qa_results"]
            if not case["matched"] and case["criterion"] == mutation["criterion"]]
