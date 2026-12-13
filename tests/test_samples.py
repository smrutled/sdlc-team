import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from sdlc_team.__main__ import main
from sdlc_team.common import Blocked, read_json, write_json
from sdlc_team.report import recent_runs, run_report
from sdlc_team.repository import head
from sdlc_team.toolchain import discovered_tools, vs_dev_environment


def task(name, path, covers):
    return {"id": name, "role": "bug-hunter", "title": name, "acceptance": ["Exercise the assigned criteria"],
            "covers": covers, "depends_on": [], "read": [], "write": [path]}


class SampleModel:
    """Deterministic responses for the real sample runner. No Copilot requests."""

    def __init__(self):
        self.calls = []
        self.interrupt = False

    def complete(self, role, payload, **options):
        name = role.split()[2].rstrip(".,")
        self.calls.append(name)
        data = json.loads(payload)
        if name == "CHIEF":
            job = data["job"]
            if job["ticket_id"] == "DEMO-41":
                tasks = [task("sail", "src/sail.cpp", [1]), task("undo", "src/history.cpp", [2])]
            else:
                path = {"DEMO-12": "numbers_tool.py", "DEMO-24": "game.py",
                        "DEMO-30": "native/metrics_core.cpp"}[job["ticket_id"]]
                tasks = [task("update", path, list(range(1, len(job["acceptance"]) + 1)))]
            return json.dumps({"tasks": tasks})
        if name == "QA":
            return json.dumps({"cases": [
                {"id": route, "criterion": n, "input": route, "expected": state}
                for route, n, state in [("d", 1, "9,0,1"), ("da", 1, "1,0,2"),
                                        ("ddu", 2, "1,2,0"), ("daru", 2, "1,2,0")]
            ]})
        if name == "BUG_HUNTER":
            if self.interrupt:
                raise Blocked("Scripted worker interruption")
            path = data["ticket"]["write"][0]
            old, new = {
                "src/sail.cpp": ("if (water[y][x] == '*' && water[y + dy][x + dx] == '#')", "if (water[y][x] == '*')"),
                "src/history.cpp": ("history.push_back(current);", "history.push_back(before);"),
            }[path]
            return json.dumps({"summary": "Restore the game rule", "edits": [
                {"op": "replace", "path": path, "old": old, "text": new}]})
        if name == "CHECKER":
            return json.dumps({"verdict": "pass", "summary": "Checked the game rules", "findings": [],
                               "coverage": [
                {"criterion": 1, "source": "file:src/sail.cpp", "quote": "if (water[y][x] == '*')",
                 "explanation": "Collects lights during traversal."},
                {"criterion": 2, "source": "file:src/history.cpp", "quote": "history.push_back(before);",
                 "explanation": "Stores the state before the glide."}
            ]})
        raise AssertionError(name)


class SampleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.getenv("SDLC_TEST_TMP"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.model = SampleModel()
        self.enterContext(patch("sdlc_team.__main__.CopilotModel", return_value=self.model))
        self.enterContext(patch("sdlc_team.__main__.LocalModel", side_effect=AssertionError("Unexpected local provider")))

    def cli(self, *args, code=0):
        with (patch("sys.argv", ["sdlc_team", *map(str, args)]),
              redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err):
            self.assertEqual(main(), code, out.getvalue() + err.getvalue())
        return out.getvalue() + err.getvalue()

    def sample(self, key, *options, code=0):
        return self.cli("run", "--runs", self.root, "--sample", key, *options, code=code)

    def test_catalog_only_inspects_local_tools(self):
        with patch("sdlc_team.doctor.discovered_tools", return_value={}):
            text = self.cli("samples")
        self.assertIn("DEMO-41", text)
        self.assertIn("dotnet", text)
        self.assertIn("cmake", text)
        self.assertEqual(self.model.calls, [])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_all_samples_plan_in_isolation_and_ignore_saved_product_and_local_endpoint(self):
        settings = self.root / "setup.json"
        write_json(settings, {"provider": "local", "endpoint": "http://localhost/v1", "model": "unused",
                              "repo": str(self.root / "private"), "project_profile": str(self.root / "private.json")})
        for key, source in (("DEMO-12", "numbers_tool.py"), ("DEMO-24", "test_acceptance.py"),
                            ("DEMO-30", "native/metrics_core.cpp"), ("DEMO-41", "src/sail.cpp")):
            with self.subTest(key=key):
                self.sample(key.lower(), "--settings", settings)
                row, = recent_runs(self.root, key)
                self.assertEqual(row["sample"], key)
                self.assertEqual(row["status"], "planned")
                run = Path(row["run"])
                self.assertTrue((run.parent / "source" / source).is_file())
                self.assertFalse((run / "proof-1").exists())
                report = run_report(run)
                self.assertTrue(report["plan_summary_checked"])
                self.assertFalse(report["evidence_checked"])
                self.assertIn("No implementation, baseline, build or tests", report["outcome"])
                self.assertNotIn("baseline", report)
                self.assertNotIn("last_attempt", report)
                self.assertEqual(report["goal"], row["goal"])
                self.assertNotIn("documents", report["plan"])
                self.assertNotIn("argv", report["plan"]["checks"][0])
        self.assertEqual(self.model.calls, ["CHIEF"] * 4 + ["QA"])
        self.assertEqual(len(report["qa_cases"]), 4)
        self.assertEqual(report["plan"]["tasks"][0]["write"], ["src/sail.cpp"])
        self.assertIn("undo", report["plan"]["checks"][2]["must_fail_before_changes"])
        self.assertFalse((self.root / "private").exists())

    def test_wrong_ticket_or_changed_human_plan_never_starts_workers(self):
        self.sample("DEMO-12", "--repo", self.root, code=2)
        self.assertFalse(recent_runs(self.root))
        self.sample("DEMO-12")
        run = Path(recent_runs(self.root)[0]["run"])
        plan = run / "plan.json"
        self.sample("DEMO-30", "--use-plan", plan, code=2)
        self.sample("DEMO-12", "--resume", run, code=2)
        (run / "plan.md").write_text("Different scope")
        with self.assertRaisesRegex(Blocked, "plan.md"):
            run_report(run)
        self.assertIn("plan.md", self.sample("DEMO-12", "--use-plan", plan, code=2))
        self.assertEqual(self.model.calls, ["CHIEF"])
        self.assertEqual(len(recent_runs(self.root)), 1)

    def test_plan_status_cannot_hide_recorded_execution(self):
        self.sample("DEMO-12")
        run = Path(recent_runs(self.root)[0]["run"])
        board = read_json(run / "board.json")
        for extra in ({"baseline": {}}, {"attempts": [{}]}, {"candidate": "unexpected"}):
            with self.subTest(extra=extra), self.assertRaisesRegex(Blocked, "conflicts"):
                write_json(run / "board.json", {**board, **extra})
                run_report(run)

    @unittest.skipUnless(os.name == "nt", "The bundled Tideglass profile targets Windows")
    def test_tideglass_approval_and_retry_use_the_same_source_and_cases(self):
        if not {"cmake", "ctest", "ninja", "vs_install"} <= discovered_tools().keys():
            self.skipTest("Visual Studio, CMake and Ninja are required")
        env = vs_dev_environment("x64")
        if not shutil.which("cl", path=next(v for k, v in env.items() if k.upper() == "PATH")):
            self.skipTest("No Visual C++ compiler")
        self.sample("DEMO-41")
        run = Path(recent_runs(self.root)[0]["run"])
        original = head(run.parent / "source")
        self.model.interrupt = True
        self.assertIn("interruption", self.sample("DEMO-41", "--use-plan", run / "plan.json", code=2))
        blocked, = [row for row in recent_runs(self.root) if row["status"] == "blocked"]
        self.model.interrupt = False
        self.sample("DEMO-41", "--resume", blocked["run"])
        ready, = [row for row in recent_runs(self.root) if row["status"] == "ready_for_human_review"]
        report = run_report(Path(ready["run"]))
        self.assertTrue(report["evidence_checked"])
        self.assertEqual(report["base"], original)
        self.assertEqual(original, head(run.parent / "source"))
        self.assertEqual(report["qa_cases"], run_report(run)["qa_cases"])
        self.assertEqual(len(report["last_attempt"]["checks"][2]["tests"]["passed"]), 7)
        self.assertEqual([m["status"] for m in report["last_attempt"]["mutations"]], ["detected"] * 3)
        self.assertEqual(self.model.calls.count("CHIEF"), 1)
        self.assertEqual(self.model.calls.count("QA"), 1)
