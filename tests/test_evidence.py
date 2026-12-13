import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from examples.create_demo import create_demo
from sdlc_team.checks import verify
from sdlc_team.common import Blocked
from sdlc_team.evidence import check_ctest, parse_ctest
from sdlc_team.job import validate_checks
from sdlc_team.repository import head
from sdlc_team.workflow import Workflow


def report(*cases, failures=0):
    return (f'<testsuite tests="{len(cases)}" failures="{failures}">' + ''.join(cases) + '</testsuite>').encode()


PASS = '<testcase name="alpha" status="run"/>'
FAIL = '<testcase name="beta" status="fail"><failure message="Failed"/></testcase>'


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.getenv("SDLC_TEST_TMP"))
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.xml = self.root / "cases.xml"

    def test_malformed_empty_skipped_duplicate_or_conflicting_reports_are_blocked(self):
        for raw in (b"<", b"<!DOCTYPE t>" + report(PASS), report(), report(PASS, PASS),
                    report('<testcase name="disabled" status="disabled"/>'),
                    report('<testcase name="skipped" status="run"><skipped/></testcase>'),
                    report('<testcase name="error" status="run"><error/></testcase>'),
                    report(PASS, failures=1), report(FAIL), report(PASS).replace(b'tests="1"', b'tests="5"')):
            with self.subTest(raw=raw), self.assertRaises(Blocked):
                parse_ctest(raw)

    def test_baseline_uses_exact_named_failures_and_retains_other_tests(self):
        self.xml.write_bytes(report(PASS, FAIL, failures=1))
        result = {"exit_code": 8, "status": "fail"}
        config = {"baseline_failures": ["beta"]}
        check_ctest(self.xml, config, result, baseline=True, previous=[])
        self.assertEqual(result["status"], "expected_failure")
        self.assertEqual(result["tests"], {"passed": ["alpha"], "failed": ["beta"]})
        with self.assertRaisesRegex(Blocked, "Baseline expected"):
            check_ctest(self.xml, {"baseline_failures": ["alpha"]}, result, baseline=True, previous=[])
        with self.assertRaisesRegex(Blocked, "exit code"):
            check_ctest(self.xml, config, {"exit_code": 0}, baseline=False, previous=[])
        self.xml.write_bytes(report(PASS.replace('alpha', 'beta')))
        with self.assertRaisesRegex(Blocked, "alpha"):
            check_ctest(self.xml, config, {"exit_code": 0}, baseline=False, previous=["alpha", "beta"])

    def test_report_path_and_test_lists_must_be_unambiguous(self):
        argv = ["{ctest}", "--output-junit", "{build_dir}/cases.xml"]
        for config in ({"report": "../cases.xml"}, {"report": "elsewhere.xml"},
                       {"report": "cases.xml", "baseline_failures": []},
                       {"report": "cases.xml", "required": ["same", "same"]}):
            with self.subTest(config=config), self.assertRaises(Blocked):
                validate_checks([{"name": "Run", "argv": argv, "ctest": config}])

    def test_exit_zero_without_fresh_report_is_an_error(self):
        repo = self.root / "repo"
        create_demo(repo)
        check = {"name": "Fake success", "argv": ["{python}", "-c", "print('100% passed')",
                 "--output-junit", "{build_dir}/cases.xml"], "ctest": {"report": "cases.xml"}}
        validate_checks([check])
        result, = verify(repo, head(repo), self.root, 1, [check])
        self.assertEqual((result["exit_code"], result["status"]), (0, "error"))
        self.assertIn("fresh CTest report", result["detail"])

    @unittest.skipUnless(shutil.which("ctest"), "CTest unavailable")
    def test_plain_ctest_discovering_nothing_cannot_pass(self):
        repo = self.root / "repo"
        create_demo(repo)
        check = {"name": "Empty", "argv": ["{ctest}", "--test-dir", "{build_dir}"], "timeout": 15}
        result, = verify(repo, head(repo), self.root, 1, [check])
        self.assertNotEqual(result["status"], "pass")

    def test_already_green_baseline_prevents_model_calls(self):
        repo = self.root / "repo"
        create_demo(repo)
        argv = ["{python}", "-c", f"import sys,pathlib; pathlib.Path(sys.argv[-1]).write_bytes({report(PASS)!r})",
                "--output-junit", "{build_dir}/cases.xml"]
        checks = [{"name": "Sample", "argv": argv, "ctest": {"report": "cases.xml", "baseline_failures": ["alpha"]}}]
        validate_checks(checks)
        job = {"goal": "Fix alpha", "checks": checks, "acceptance": ["Alpha passes"], "focus": [], "write_paths": []}
        workflow = Workflow(repo, self.root, job, 1, 1, "test", "scripted")
        workflow.provider = Mock()
        workflow.plan = Mock(return_value=[{"id": "fix", "role": "bug-hunter", "title": "Fix alpha",
                                            "covers": [1], "write": ["text_tool.py"], "read": [],
                                            "depends_on": [], "acceptance": ["Alpha passes"]}])
        with self.assertRaisesRegex(Blocked, "Baseline expected"):
            workflow.execute()
        workflow.provider.complete.assert_not_called()
        self.assertFalse((self.root / "candidate.bundle").exists())
