import io
import json
import os
import shutil
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from examples.create_demo import create_demo
from sdlc_team.checks import log_excerpt, verify
from sdlc_team.common import Blocked, expand_focus_patterns, match_path, write_json
from sdlc_team.job import load_job, validate_vs_dev_env
from sdlc_team.protocol import edits, plan_tasks
from sdlc_team.providers import CopilotModel, LocalModel, json_reply, local_base_url
from sdlc_team.repository import Snapshot, clone, commit_changes, git, head
from sdlc_team.settings import apply_settings
from sdlc_team.setup_wizard import setup_wizard
from sdlc_team.workflow import Workflow


class EnterpriseFeatureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.getenv("SDLC_TEST_TMP"))
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_glob_and_deny_write_patterns(self):
        patterns = ["src/**/*.cs", "native/", "!tests/Golden/**", "!**/*.sln"]
        self.assertTrue(match_path("src/SimCore/Pricer.cs", patterns))
        self.assertTrue(match_path("native/pricing_core.cpp", patterns))
        self.assertFalse(match_path("tests/Golden/expected.cs", patterns))
        self.assertFalse(match_path("Sim.sln", patterns))
        self.assertFalse(match_path("src/SimCore/readme.md", patterns))

        tracked = ["src/A.cs", "src/sub/B.cs", "src/sub/C.txt", "tests/Golden/D.cs"]
        expanded = expand_focus_patterns(["src/**/*.cs", "!src/sub/C.txt"], tracked)
        self.assertEqual(expanded, ["src/A.cs", "src/sub/B.cs"])

    def test_job_patterns_can_only_narrow_an_approved_write_scope(self):
        profile = self.root / "profile.json"
        job_path = self.root / "job.json"
        write_json(profile, {"write_paths": ["src/x/", "!src/x/protected.cs"],
                             "checks": [{"name": "check", "argv": ["{python}", "-V"]}]})
        job = {"goal": "Update a component", "acceptance": ["Checks pass"]}
        for pattern in ("src/*/**", "src/x/**"):
            with self.subTest(pattern=pattern):
                write_json(job_path, {**job, "write_paths": [pattern]})
                with self.assertRaisesRegex(Blocked, "within the approved project profile"):
                    load_job(job_path, None, project_profile=profile)
        write_json(job_path, {**job, "write_paths": ["!src/x/temp.cs", "!SRC/x/protected.cs"]})
        policy = load_job(job_path, None, project_profile=profile)["write_paths"]
        self.assertTrue(match_path("src/x/App.cs", policy))
        for forbidden in ("src/other/App.cs", "src/x/protected.cs", "src/x/temp.cs"):
            self.assertFalse(match_path(forbidden, policy))
        write_json(job_path, {**job, "write_paths": ["src/x/internal/**/*.cs"]})
        policy = load_job(job_path, None, project_profile=profile)["write_paths"]
        self.assertTrue(match_path("src/x/internal/App.cs", policy))
        self.assertFalse(match_path("src/x/App.cs", policy))

    def test_invalid_visual_studio_options_and_limits_report_validation_errors(self):
        for value in ([], {}, 1):
            with self.subTest(value=value), self.assertRaisesRegex(Blocked, "vs_dev_env must be"):
                validate_vs_dev_env(value)
        profile = self.root / "profile.json"
        job = self.root / "job.json"
        write_json(profile, {"limits": {"max_log_bytes": 6100},
                             "checks": [{"name": "check", "argv": ["{python}", "-V"]}]})
        write_json(job, {"goal": "Fix build", "acceptance": ["Build runs"], "limits": [10000]})
        with self.assertRaisesRegex(Blocked, "Expected object"):
            load_job(job, None, project_profile=profile)
        write_json(job, {"goal": "Fix build", "acceptance": ["Build runs"], "limits": {"max_file_bytes": 12000}})
        limits = load_job(job, None, project_profile=profile)["limits"]
        self.assertEqual(limits["max_log_bytes"], 6100)
        self.assertEqual(limits["max_file_bytes"], 12000)

    def test_model_text_and_endpoint_validation_preserve_expected_inputs(self):
        reply = '<think>model trace</think>\n{"text":"<think>preserve the markup</think>"}'
        self.assertEqual(json_reply(reply), {"text": "<think>preserve the markup</think>"})
        self.assertEqual(local_base_url("http://[::1]:8888/v1/"), "http://[::1]:8888/v1")
        for url in ("http://[::1", "http://localhost:invalid/v1"):
            with self.subTest(url=url), self.assertRaisesRegex(Blocked, "HTTP\\(S\\) model URL"):
                local_base_url(url)

    @unittest.skipUnless(shutil.which("git-lfs"), "Git LFS is optional")
    def test_lfs_assets_are_hydrated_through_both_isolated_clones(self):
        repo = self.root / "source"
        repo.mkdir()
        git(repo, "init", "-b", "main", "--quiet")
        git(repo, "lfs", "install", "--local", "--skip-smudge", "--skip-repo")
        git(repo, "config", "lfs.storage", str(self.root / "custom storage"))
        git(repo, "lfs", "track", "*.bin")
        asset = b"Test binary asset\0\x93"
        (repo / "asset.bin").write_bytes(asset)
        git(repo, "add", ".gitattributes", "asset.bin")
        git(repo, "-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "-m", "Add asset")
        commit = head(repo)
        candidate = self.root / "candidate"
        proof = self.root / "proof"
        clone(repo, candidate, commit, branch="candidate")
        clone(candidate, proof, commit)
        for checkout in (candidate, proof):
            self.assertEqual((checkout / "asset.bin").read_bytes(), asset)
            self.assertEqual(git(checkout, "status", "--porcelain"), b"")
        with self.assertRaisesRegex(Blocked, "Git LFS asset"):
            Snapshot(candidate).read("asset.bin")
        oid = json.loads(git(repo, "lfs", "ls-files", "--json", "HEAD"))["files"][0]["oid"]
        cached = self.root / "custom storage" / "objects" / oid[:2] / oid[2:4] / oid
        cached.unlink()
        with self.assertRaisesRegex(Blocked, "asset.bin.*missing from the source cache"):
            clone(repo, self.root / "missing", commit)

    def test_bom_and_crlf_preserved_across_read_and_commit(self):
        repo = self.root / "vs-repo"
        repo.mkdir()
        cs_file = repo / "Calculator.cs"
        original_bytes = b"\xef\xbb\xbfnamespace AppCore;\r\n\r\npublic class Calculator\r\n{\r\n    public decimal Value => 1.0m;\r\n}\r\n"
        cs_file.write_bytes(original_bytes)
        git(repo, "init", "-b", "main", "--quiet")
        git(repo, "add", "--all")
        git(repo, "-c", "user.name=Dev", "-c", "user.email=dev@company.local", "commit", "-m", "Init")

        snap = Snapshot(repo)
        text = snap.read("Calculator.cs")
        self.assertFalse(text.startswith("\ufeff"))
        self.assertNotIn("\r\n", text)

        changes = edits(
            {"summary": "Update constant", "edits": [
                {"op": "replace", "path": "Calculator.cs", "old": "public decimal Value => 1.0m;", "text": "public decimal Value => 2.5m;"}
            ]},
            {"Calculator.cs": text},
            ["Calculator.cs"],
        )
        commit_changes(repo, changes, "Update constant", file_formats=snap.file_formats)
        updated_bytes = cs_file.read_bytes()
        self.assertTrue(updated_bytes.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", updated_bytes)
        self.assertNotIn(b"\n\n", updated_bytes)
        self.assertIn(b"2.5m", updated_bytes)

    def test_compiler_aware_log_excerpt_keeps_msvc_and_cs_errors(self):
        logfile = self.root / "msbuild.log"
        noise = "1>Compiling unrelated_file.cpp...\n" * 300
        middle_error = "1>native\\metrics_core.cpp(42,10): error C2039: 'series_stddev': is not a member of 'MetricsApi'\n"
        logfile.write_text("MSBuild version 18.13\n" + noise + middle_error + noise + "Build FAILED.\n", encoding="utf-8")
        excerpt = log_excerpt(logfile, include_start=True, limit=4000)
        self.assertIn("error C2039", excerpt)
        self.assertIn("Build FAILED.", excerpt)
        self.assertLessEqual(len(excerpt), 4000)

    def test_verify_fail_fast_skips_downstream_checks_after_build_fail(self):
        repo = self.root / "failfast"
        create_demo(repo)
        commit = head(repo)
        run_dir = self.root / "run-ff"
        run_dir.mkdir()
        checks = [
            {"name": "Build step", "argv": ["{python}", "-c", "import sys; sys.exit(1)"], "timeout": 15},
            {"name": "Test step", "argv": ["{python}", "-c", "print('should not run')"], "timeout": 15},
        ]
        results = verify(repo, commit, run_dir, 1, checks)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "fail")

    def test_repair_and_checker_receive_readonly_context_and_repair_can_read(self):
        repo = self.root / "ctx-repo"
        create_demo(repo)
        (repo / "header_contract.txt").write_text("CONTRACT_FACTOR = 2\n", encoding="utf-8")
        git(repo, "add", "header_contract.txt")
        git(repo, "-c", "user.name=Dev", "-c", "user.email=dev@local", "commit", "-m", "Add contract")

        class ContextAwareModel:
            def __init__(self):
                self.repair_turns = 0
                self.checker_saw_context = False

            def complete(self, role, payload):
                data = json.loads(payload)
                if role.startswith("You are CHIEF"):
                    return json.dumps({"tasks": [{
                        "id": "fix-num", "role": "feature-dev", "title": "Adjust double",
                        "acceptance": ["Matches contract"], "covers": [1], "depends_on": [],
                        "read": ["test_numbers.py"], "write": ["numbers_tool.py"],
                    }]})
                if role.startswith("You are FEATURE_DEV"):
                    return json.dumps({"summary": "Break temporarily", "edits": [{
                        "op": "replace", "path": "numbers_tool.py", "old": "2 * value", "text": "3 * value",
                    }]})
                if role.startswith("You are the repair"):
                    self.repair_turns += 1
                    if "test_numbers.py" not in data["files"]:
                        raise AssertionError("Repair must receive read-only task files")
                    if self.repair_turns == 1:
                        return json.dumps({"read": ["header_contract.txt"]})
                    if "header_contract.txt" not in data["files"]:
                        raise AssertionError("Repair read request should load header_contract.txt")
                    return json.dumps({"summary": "Fix per contract", "edits": [{
                        "op": "replace", "path": "numbers_tool.py", "old": "3 * value", "text": "2 * value  # verified",
                    }]})
                if role.startswith("You are CHECKER"):
                    self.checker_saw_context = "test_numbers.py" in data.get("context_files", {})
                    return json.dumps({"verdict": "pass", "summary": "Verified against read-only tests", "findings": [],
                                       "coverage": [{"criterion": 1, "source": "check:Unittest", "quote": "OK",
                                                     "explanation": "The unit tests passed."}]})
                raise AssertionError(f"Unexpected role: {role[:40]}")

        run_dir = self.root / "ctx-run"
        run_dir.mkdir()
        job = {
            "goal": "Keep contract", "acceptance": ["Unit tests pass"],
            "focus": ["numbers_tool.py"], "write_paths": ["numbers_tool.py"],
            "checks": [{"name": "Unittest", "argv": ["{python}", "-m", "unittest", "test_numbers"], "timeout": 15}],
        }
        model = ContextAwareModel()
        wf = Workflow(repo, run_dir, job, 1, 1, "test", "scripted")
        wf.provider = model
        wf.execute()
        self.assertEqual(model.repair_turns, 2)
        self.assertTrue(model.checker_saw_context)
        self.assertEqual(wf.board["status"], "ready_for_human_review")

    def test_local_model_multi_endpoint_failover_and_think_stripping(self):
        parsed = json_reply('<think>Let me analyze this carefully.</think>\n```json\n{"ok": true}\n```')
        self.assertEqual(parsed, {"ok": True})

        args = Namespace(
            endpoints=["http://node1:8888/v1", "http://node2:8888/v1"],
            endpoint=None, model="Qwen4-35B-FP8", model_timeout=30,
            reasoning_effort=None, max_output_tokens=None,
        )
        local = LocalModel(args)
        called = []

        def fake_local_json(url, timeout, body=None):
            called.append(url)
            if "node1" in url:
                raise Blocked("Connection refused")
            return {"model": "Qwen4-35B-FP8", "choices": [{"finish_reason": "stop", "message": {"content": '{"ok": true}'}}]}

        with patch("sdlc_team.providers.local_json", side_effect=fake_local_json):
            reply = local.complete("sys", "{}")
        self.assertEqual(reply.text, '{"ok": true}')
        unexpected = {"model": "claude", "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]}
        with patch("sdlc_team.providers.local_json", return_value=unexpected), self.assertRaises(Blocked):
            local.complete("sys", "{}")
        self.assertEqual(called, ["http://node1:8888/v1/chat/completions", "http://node2:8888/v1/chat/completions"])

    def test_copilot_reasoning_effort_flag_and_settings(self):
        settings = self.root / "copilot.local.json"
        write_json(settings, {
            "provider": "copilot",
            "reasoning_effort": "medium",
            "role_reasoning_effort": {"chief": "high", "checker": "high"},
        })
        args = Namespace(
            settings=settings, provider=None, endpoint=None, model=None, copilot_exe=None,
            repo=self.root, project_profile=None, reasoning_effort=None,
            role_model=[], role_reasoning_effort=["repair=xhigh"],
        )
        apply_settings(args)
        self.assertEqual(args.reasoning_effort, "medium")
        self.assertEqual(args.role_reasoning_efforts, {"chief": "high", "checker": "high", "repair": "xhigh"})

        model = CopilotModel.__new__(CopilotModel)
        model.model = "gpt-6-luna"
        model.reasoning = "medium"
        model.command = ["copilot"]
        model.cwd = model.env = None
        model.timeout = 5
        output = json.dumps({"type": "assistant.message", "data": {"phase": "final_answer", "content": "{}", "model": "gpt-6-luna"}})
        with patch("sdlc_team.providers.subprocess.run", return_value=CompletedProcess([], 0, output, "")) as run:
            model.complete("Plan", "{}", model="gpt-6-luna", reasoning_effort="high")
        self.assertIn("--reasoning-effort=high", run.call_args.args[0])
        with patch("sdlc_team.providers.subprocess.run", return_value=CompletedProcess([], 0, output, "")) as run:
            with self.assertRaises(Blocked):
                model.complete("Plan", "{}", model="auto", reasoning_effort="high")
            run.assert_not_called()

    def test_desktop_demo_loads_and_enforces_acceptance_exclusion(self):
        root = Path(__file__).resolve().parents[1]
        demo_repo = self.root / "desktop-demo"
        create_demo(demo_repo, scenario="desktop")
        job = load_job(
            None, None,
            ticket_markdown=root / "examples" / "tickets" / "DEMO-30.md",
            project_profile=root / "examples" / "desktop" / "project-profile.json",
        )
        self.assertEqual(job["ticket_id"], "DEMO-30")
        self.assertEqual(job["vs_dev_env"], "x64")
        self.assertIn("spec.md", job["documents"])
        self.assertTrue(match_path("native/metrics_core.cpp", job["write_paths"]))
        self.assertTrue(match_path("src/AppCore/SeriesRangeStatsPlugin.cs", job["write_paths"]))
        self.assertFalse(match_path("tests/AppAcceptance/Program.cs", job["write_paths"]))

        bad_plan = {"tasks": [{
            "id": "cheat", "role": "feature-dev", "title": "Weaken test",
            "acceptance": ["Tests pass"], "depends_on": [], "read": [],
            "write": ["tests/AppAcceptance/Program.cs"],
        }]}
        with self.assertRaisesRegex(Blocked, "outside the job's write_paths"):
            plan_tasks(bad_plan, Snapshot(demo_repo), job["write_paths"], job["documents"])

    def test_setup_wizard_supports_visual_studio_2026_option(self):
        settings = self.root / "vs2026.local.json"
        output = io.StringIO()
        with (patch("sdlc_team.setup_wizard.find_copilot", return_value="copilot.exe"),
              patch("builtins.input", side_effect=["1", "n", "1", "n", "4", "n", "y", "n"]),
              redirect_stdout(output)):
            code = setup_wizard(settings, advanced=True)
        self.assertEqual(code, 0)
        self.assertIn("Visual Studio 2026", output.getvalue())
        self.assertIn("export-agents", output.getvalue())


if __name__ == "__main__":
    unittest.main()
