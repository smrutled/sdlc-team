import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from examples.create_demo import create_demo
from sdlc_team import qa
from sdlc_team.common import Blocked, read_json
from sdlc_team.job import validate_checks
from sdlc_team.report import run_report
from sdlc_team.repository import head
from sdlc_team.toolchain import discovered_tools, vs_dev_environment
from sdlc_team.workflow import Workflow


CASE = {"id": "double-even", "criterion": 1, "input": "4", "expected": "8"}
MUTATION = {"name": "Triple instead", "criterion": 1, "path": "numbers_tool.py",
            "old": "2 * value", "text": "3 * value"}


class Script:
    def __init__(self, case):
        self.case = case
        self.roles = []

    def complete(self, role, payload, **options):
        data = json.loads(payload)
        if "Triple instead" in payload or "3 * value" in payload:
            raise AssertionError("Mutation leaked to model")
        name = role.split()[2].rstrip(".,")
        self.roles.append(name)
        if name == "CHIEF":
            return json.dumps({"tasks": [{"id": "doc", "title": "Document double", "role": "misc",
                                          "depends_on": [], "read": [], "write": ["numbers_tool.py"],
                                          "covers": [1], "acceptance": ["Preserve behavior"]}]})
        if name == "QA":
            if set(data) != {"contract", "acceptance", "goal"} or options != {"model": "qa-model"}:
                raise AssertionError("Unexpected QA inputs or model")
            return json.dumps({"cases": [self.case]})
        if name == "MISC":
            if self.case["id"] in payload:
                raise AssertionError("Worker saw the QA cases")
            return json.dumps({"summary": "Clarify module documentation", "edits": [
                {"op": "replace", "path": "numbers_tool.py", "old": "Integer helpers.", "text": "Double integers."}]})
        if name == "CHECKER":
            return json.dumps({"verdict": "pass", "summary": "The results match.", "findings": [],
                               "coverage": [{"criterion": 1, "source": "file:numbers_tool.py",
                                             "quote": "2 * value", "explanation": "Multiplies by two."}]})
        raise AssertionError(f"Unexpected call to {name}")


class QATests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.getenv("SDLC_TEST_TMP"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def workflow(self, name, case=CASE):
        repo = self.root / "base"
        if not repo.exists():
            create_demo(repo)
        run = self.root / name
        run.mkdir()
        job = {"goal": "Document double", "acceptance": ["Double integers"], "write_paths": ["numbers_tool.py"],
               "focus": [], "checks": [{"name": "Double", "timeout": 10, "argv": [
                   "{python}", "-c", "import sys,numbers_tool as n\nprint('diagnostic', file=sys.stderr)\n"
                   "for line in sys.stdin: print(n.double(int(line)))"],
                   "qa": {"contract": "Read an integer, print its double", "mutations": [MUTATION]}}]}
        validate_checks(job["checks"])
        workflow = Workflow(repo, run, job, 1, 1, "test", "scripted", role_models={"qa": "qa-model"})
        workflow.provider = Script(case)
        return workflow

    def test_approved_cases_are_frozen_and_mutations_run_in_isolation(self):
        planner = self.workflow("plan")
        planner.execute(plan_only=True)
        self.assertEqual(planner.provider.roles, ["CHIEF", "QA"])
        self.assertEqual(run_report(planner.run_dir)["planned_mutations"], ["Triple instead"])
        self.assertFalse((planner.run_dir / "proof-1").exists())
        run = self.workflow("execute")
        run.execute(previous=planner.run_dir / "plan.json")
        self.assertEqual(run.provider.roles, ["MISC", "CHECKER"])
        report = run_report(run.run_dir)
        self.assertEqual(report["qa_cases"], [CASE])
        self.assertTrue(report["evidence_checked"])
        self.assertEqual(report["last_attempt"]["mutations"][0]["detected_by"], ["double-even"])
        self.assertEqual(head(run.integration), report["candidate"])
        self.assertIn("2 * value", (run.integration / "numbers_tool.py").read_text())
        log = run.run_dir / "mutation-1-1/proof-1/check-1.log"
        self.assertEqual(log.read_text().strip(), "12")
        self.assertEqual(log.with_suffix(".stderr.log").read_text().strip(), "diagnostic")
        log.write_text("8\n")
        with self.assertRaisesRegex(Blocked, "log changed"):
            run_report(run.run_dir)

    def test_a_surviving_mutation_blocks_review_and_handoff(self):
        run = self.workflow("survived", {**CASE, "input": "0", "expected": "0"})
        with self.assertRaisesRegex(Blocked, "survived"):
            run.execute()
        self.assertEqual(run.provider.roles, ["CHIEF", "QA", "MISC"])
        self.assertFalse((run.run_dir / "candidate.bundle").exists())

    def test_an_incorrect_expected_value_cannot_drive_a_repair(self):
        run = self.workflow("wrong", {**CASE, "expected": "100"})
        with self.assertRaisesRegex(Blocked, "QA mismatch"):
            run.execute()
        self.assertEqual(run.provider.roles, ["CHIEF", "QA", "MISC"])
        self.assertFalse((run.run_dir / "candidate.bundle").exists())

    def test_contract_character_limits_reject_invalid_probe_cases_before_approval(self):
        cfg = {"contract": "Channel", "input_chars": "adwur", "expected_chars": "0123456789,"}
        qa.validate_config(cfg)
        valid = dict(CASE, input="dadru", expected="1,2,0")
        self.assertEqual(qa.validate_cases({"cases": [valid]}, 1, cfg), [valid])
        for bad in (dict(valid, input="dadr u"), dict(valid, expected="blocked")):
            with self.assertRaisesRegex(Blocked, "only these characters"):
                qa.validate_cases({"cases": [bad]}, 1, cfg)

    def test_bad_inputs_and_uncovered_criteria_are_rejected(self):
        for cases in ([], [CASE, CASE], [{**CASE, "criterion": True}], [{**CASE, "input": "x\ny"}],
                      [{**CASE, "argv": ["run"]}], [{**CASE, "expected": ""}]):
            with self.subTest(cases=cases), self.assertRaises(Blocked):
                qa.validate_cases({"cases": cases}, 1)
        with self.assertRaisesRegex(Blocked, "Missing QA"):
            qa.validate_cases({"cases": [CASE]}, 2)
        for mutation in ({**MUTATION, "path": "../outside"}, {**MUTATION, "text": MUTATION["old"]}):
            with self.assertRaises(Blocked):
                qa.validate_config({"contract": "Test", "mutations": [mutation]})

    def test_bad_build_or_crash_never_counts_as_detection(self):
        for status in ("error", "fail"):
            bad = {"status": status, "exit_code": 1}
            with self.assertRaises(Blocked):
                qa.detected_by([bad], MUTATION)
            with self.assertRaises(Blocked):
                qa.detected_by([bad, bad], MUTATION)
        result = {"status": "fail", "exit_code": 0, "qa_results": [
            {"criterion": 2, "id": "unrelated", "matched": False}]}
        self.assertEqual(qa.detected_by([result], MUTATION), [])

    def test_missing_mutation_anchor_is_inconclusive(self):
        run = self.workflow("inconclusive")
        config = run.job["checks"][-1]["qa"]
        config["mutations"] = [{**MUTATION, "old": "no such anchor"}]
        with self.assertRaisesRegex(Blocked, "Cannot apply QA mutation"):
            run.execute()
        run.write_run_summary()
        item = run.board["attempts"][-1]["mutations"][0]
        self.assertEqual(item["status"], "inconclusive")
        self.assertNotIn("proof", item)
        self.assertNotIn("review pending", (run.run_dir / "run-summary.md").read_text(encoding="utf-8"))
        self.assertNotIn("CHECKER", run.provider.roles)

    def test_probe_accepts_crlf_and_refuses_malformed_output(self):
        log = self.root / "probe.log"
        for raw in (b"", b"\n", b"8\nextra\n", b"\xff", b"8" * 501, b"8" * 65537):
            log.write_bytes(raw)
            with self.assertRaises(Blocked):
                qa.score([CASE], log)
        log.write_bytes(b"8\r\n")
        self.assertTrue(qa.score([CASE], log)[0]["matched"])

    def test_tideglass_undo_scenarios_distinguish_a_blocked_move_mutation(self):
        tools = discovered_tools()
        if not {"cmake", "ninja"} <= tools.keys():
            self.skipTest("CMake and Ninja required for native regression test")
        if os.name == "nt" and "vs_install" not in tools:
            self.skipTest("Visual Studio required on Windows")
        env = vs_dev_environment("x64") if os.name == "nt" else os.environ
        path = next((value for key, value in env.items() if key.upper() == "PATH"), None)
        if not any(shutil.which(exe, path=path) for exe in ("cl", "c++", "clang++", "g++")):
            self.skipTest("No C++ compiler")
        example = Path(__file__).resolve().parents[1] / "examples/tideglass"
        src = self.root / "game"
        shutil.copytree(example / "game", src, ignore=shutil.ignore_patterns("build"))
        mutations = read_json(example / "project-profile.json")["checks"][-1]["qa"]["mutations"]
        fault = next(m for m in mutations if m["name"] == "Record blocked moves in history")

        def run(*args, data=None):
            return subprocess.run(args, env=env, input=data, text=True, stdout=subprocess.PIPE,
                                  check=True, timeout=90).stdout

        for variant in ("original", "faulty"):
            build = self.root / variant
            if variant == "faulty":
                target = src / fault["path"]
                source = target.read_text(encoding="utf-8")
                self.assertEqual(source.count(fault["old"]), 1)
                target.write_text(source.replace(fault["old"], fault["text"]), encoding="utf-8")
            run(tools["cmake"], "-S", src, "-B", build, "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release",
                "-DCMAKE_MAKE_PROGRAM=" + Path(tools["ninja"]).as_posix())
            run(tools["cmake"], "--build", build, "--target", "qa_probe")
            exe = build / ("qa_probe.exe" if os.name == "nt" else "qa_probe")
            weak, strong = run(exe, data="adu\nddu\n").splitlines()
            self.assertEqual(weak, "1,2,0")
            self.assertEqual(strong, "9,0,1" if variant == "faulty" else "1,2,0")
