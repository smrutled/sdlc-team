"""Verify CTest's per-test JUnit evidence independently of model output."""

from hashlib import file_digest, sha256
from xml.etree import ElementTree

from .common import Blocked, fields, repo_path, strings


MAX_REPORT_BYTES = 8_000_000


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def validate_ctest(config, argv):
    fields(config, ("report",), ("required", "baseline_failures"))
    report = repo_path(config["report"])
    if "/" in report or not report.endswith(".xml"):
        raise Blocked("ctest.report must be an XML filename under {build_dir}")
    outputs = [value for option, value in zip(argv, argv[1:]) if option == "--output-junit"]
    if outputs != ["{build_dir}/" + report] or argv[-1] == "--output-junit":
        raise Blocked("Supply --output-junit followed by {build_dir}/" + report)
    for field in ("required", "baseline_failures"):
        names = strings(config.get(field, []), 1000, 500)
        if field in config and (not names or len(names) != len(set(names))):
            raise Blocked(f"ctest.{field} needs a nonempty list of distinct test names")


def parse_ctest(raw):
    if len(raw) > MAX_REPORT_BYTES or b"<!DOCTYPE" in raw or b"\0" in raw:
        raise Blocked("Expected a UTF-8 CTest report of at most 8 MB without a DTD")
    try:
        root = ElementTree.fromstring(raw.decode("utf-8-sig"))
    except (ValueError, ElementTree.ParseError) as error:
        raise Blocked(f"Invalid CTest XML: {error}") from error
    cases = root.findall("testcase")
    if root.tag != "testsuite" or not cases or root.get("tests") != str(len(cases)):
        raise Blocked("Expected a nonempty CTest suite with a matching test count")
    tests = {}
    for case in cases:
        name = case.get("name", "")
        if not name.strip() or name in tests or len(name) > 500:
            raise Blocked("CTest report contains an unnamed, oversized or duplicate test")
        status = case.get("status")
        if status not in ("run", "fail") or case.find("skipped") is not None or case.find("error") is not None:
            raise Blocked(f"CTest did not execute {name!r} normally (status {status!r})")
        if (status == "fail") != (case.find("failure") is not None):
            raise Blocked(f"Inconsistent failure evidence for {name!r}")
        tests[name] = status == "run"
    failed = sorted(name for name, passed in tests.items() if not passed)
    if (root.get("failures") != str(len(failed))
            or any(root.get(key, "0") != "0" for key in ("errors", "disabled", "skipped"))):
        raise Blocked("CTest totals disagree with the recorded results or include unexecuted tests")
    return {"passed": sorted(name for name, passed in tests.items() if passed), "failed": failed}


def check_ctest(report, config, result, *, baseline, previous):
    if report.is_symlink() or not report.is_file():
        raise Blocked("Expected a fresh CTest report in the build directory")
    with report.open("rb") as stream:
        raw = stream.read(MAX_REPORT_BYTES + 1)
    cases = parse_ctest(raw)
    result["tests"] = cases
    result["report_sha256"] = sha256(raw).hexdigest()
    missing = (set(config.get("required", [])) | set(previous)) - set(cases["passed"]) - set(cases["failed"])
    if missing:
        raise Blocked(f"Missing required CTest cases: {sorted(missing)}")
    failed = cases["failed"]
    if bool(failed) != bool(result["exit_code"]):
        raise Blocked("CTest exit code disagrees with the test report")
    if baseline:
        expected = sorted(config.get("baseline_failures", []))
        if failed != expected:
            raise Blocked(f"Baseline expected failures {expected}, observed {failed}")
        if failed:
            result["status"] = "expected_failure"
