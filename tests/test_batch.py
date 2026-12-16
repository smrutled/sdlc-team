import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from sdlc_team.__main__ import main
from sdlc_team.batch import batch_status
from sdlc_team.checks import verify
from sdlc_team.common import Blocked, read_json, write_json
from sdlc_team.dashboard import snapshot
from sdlc_team.providers import CopilotModel
from sdlc_team.report import recent_runs, run_report
from sdlc_team.repository import git, head
from sdlc_team.toolchain import find_vs_installation, vs_dev_environment


def issue(number, source="team/common"):
    return {"ticket_id": str(number), "ticket_source": source, "title": f"Select value {number}",
            "acceptance": [f"Return value {number}"]}


class Team:
    def __init__(self, directory, barrier=None, fail=None):
        self.number = int(directory.name.split("-")[-1])
        self.barrier = barrier
        self.fail = fail

    def complete(self, prompt, payload, **options):
        data = json.loads(payload)
        role = prompt.split()[2].strip(".,")
        if role == "CHIEF":
            if self.fail == ("plan", self.number):
                return json.dumps({"questions": ["Which version?"]})
            requirements = data["job"]["acceptance"]
            return json.dumps({"tasks": [{"role": "feature-dev", "id": "change", "title": "Change value",
                                "acceptance": requirements, "covers": list(range(1, len(requirements)+1)),
                                "depends_on": [], "read": [], "write": ["common.cpp"]}]})
        if role == "FEATURE_DEV":
            if self.barrier:
                self.barrier.wait(timeout=25)
            if self.fail == ("edit", self.number):
                raise Blocked("One interrupted team")
            return json.dumps({"summary": "Change value", "edits": [
                {"op": "replace", "path": "common.cpp", "old": "return 0;", "text": f"return {self.number};"}]})
        if role == "CHECKER":
            return json.dumps({"summary": "Reviewed", "verdict": "pass", "findings": [], "coverage": [
                {"criterion": n, "source": "file:common.cpp", "quote": f"return {self.number};",
                 "explanation": "Checked the reported value."} for n, _ in enumerate(data["job"]["acceptance"], 1)]})
        raise AssertionError(role)


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=os.getenv("SDLC_TEST_TMP"))
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "large project"
        self.repo.mkdir()
        git(self.repo, "init", "-b", "main")
        (self.repo / "common.cpp").write_text("int value() { return 0; }\n"
                                              "int main() { return value() == 1 || value() == 2 ? 0 : 1; }\n")
        git(self.repo, "add", "common.cpp")
        git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "-m", "Base")
        self.original = head(self.repo)
        self.runs = self.root / "runs"
        self.profile = self.root / "profile.json"
        write_json(self.profile, {"checks": [{"name": "Read candidate", "argv": [
            "{python}", "-c", "assert 'return 0;' not in open('common.cpp').read()"]}]})
        self.input = self.root / "issues.json"
        write_json(self.input, [issue(1), issue(2)])
        self.flags = ["--batch", self.input]
        self.calls = []
        self.barrier = self.fail = None

        def provider(args, directory):
            self.calls.append(directory)
            return Team(directory, self.barrier, self.fail)
        self.enterContext(patch("sdlc_team.__main__.CopilotModel", side_effect=provider))

    def test_worker_keeps_personal_skills_without_granting_shell_or_file_access(self):
        args = Namespace(copilot_exe="copilot.exe", model="auto", copilot_home=None, model_timeout=60)
        home = str(self.root / ".copilot")
        extra = str(self.root / "extra skills")
        with (patch.object(os, "environ", {**os.environ, "COPILOT_HOME": home, "COPILOT_SKILLS_DIRS": extra}),
              patch("sdlc_team.providers.find_copilot", return_value=args.copilot_exe)):
            provider = CopilotModel(args, self.root)
        self.assertEqual(provider.env["COPILOT_HOME"], home)
        self.assertEqual(provider.env["COPILOT_SKILLS_DIRS"], extra)
        self.assertIn("--available-tools=skill", provider.command)
        for tool in ("read", "write", "shell", "url"):
            self.assertIn(f"--deny-tool={tool}", provider.command)

    def invoke(self, *flags, code=0):
        before = set(self.runs.glob("*"))
        argv = ["sdlc_team", "run", "--runs", self.runs, "--repo", self.repo, "--project-profile", self.profile,
                *self.flags, *flags]
        with patch("sys.argv", list(map(str, argv))), redirect_stdout(io.StringIO()) as out, redirect_stderr(out):
            self.assertEqual(main(), code, out.getvalue())
        self.output = out.getvalue()
        return next(iter(set(self.runs.glob("*")) - before), None)

    def test_repeated_tickets_plan_separately_and_do_not_silently_replace_each_other(self):
        path = self.root / "one.md"
        path.write_text("# [1] First\n## Acceptance criteria\n- One")
        write_json(self.input, issue(2))
        self.flags = ["--ticket", path, "--ticket", self.input]
        directory = self.invoke()
        rows = batch_status(directory)
        self.assertEqual([r["issues"][0]["ticket_id"] for r in rows], ["1", "2"])
        self.assertTrue(all(r["status"] == "planned" for r in rows))
        self.assertTrue(all(r["batch"]["overlaps"] == ["common.cpp"] for r in rows))
        self.assertFalse((directory / "workspace").exists())
        self.assertTrue(all(not (Path(r["run"]) / "candidate").exists() for r in rows))

    def test_grouped_skill_output_keeps_identity_and_ignores_untrusted_commands(self):
        finding = dict(issue(1), path="common.cpp", line=1, evidence="Observed value", checks=["unapproved"])
        finding["finding_id"] = finding.pop("ticket_id")
        write_json(self.input, {"findings": [[finding, issue(1, "other")], issue(2)]})
        directory = self.invoke("--plan-only")
        rows = batch_status(directory)
        self.assertEqual([len(row["issues"]) for row in rows], [2, 1])
        peers = snapshot(self.runs)["selected"]["peers"]
        self.assertEqual([len(p["batch"]["issues"]) for p in peers], [2, 1])
        self.assertNotIn("Observed value", json.dumps(peers))
        first = Path(rows[0]["run"])
        job = read_json(first / "plan.json")["job"]
        self.assertIn("Observed value", job["tickets"][0]["description"])
        self.assertNotIn("unapproved", json.dumps(job))
        self.assertEqual(job["acceptance"], ["[team/common / 1] Return value 1", "[other / 1] Return value 1"])
        self.assertEqual(recent_runs(self.runs, "1", "other")[0]["run"], str(first))
        self.assertFalse(recent_runs(self.runs, "2", "other"))
        done = self.invoke("--use-plan", directory / "batch.json", "--only", 1)
        row, = batch_status(done)
        self.assertTrue(run_report(Path(row["run"]))["evidence_checked"])
        self.assertEqual(len(read_json(Path(row["run"]) / "handoff.json")["issues"]), 2)

    def test_invalid_batch_and_changed_approval_stop_before_workers(self):
        write_json(self.input, [issue(1), issue(1)])
        self.assertIsNone(self.invoke(code=2))
        self.assertIn("Duplicate issue", self.output)
        self.assertFalse(self.calls)
        write_json(self.input, [issue(1), issue(2)])
        plan = self.invoke()
        write_json(self.input, [issue(2), issue(1)])
        self.assertIsNone(self.invoke("--use-plan", plan / "batch.json", code=2))
        write_json(self.input, [issue(1), issue(2)])
        (Path(batch_status(plan)[1]["run"]) / "plan.md").write_text("Changed")
        self.assertIsNone(self.invoke("--use-plan", plan / "batch.json", code=2))
        self.assertEqual(len(self.calls), 2)

    def test_blocked_team_does_not_cancel_peers_or_let_unplanned_items_run(self):
        self.fail = ("plan", 1)
        partial = self.invoke(code=2)
        self.assertEqual([row["status"] for row in batch_status(partial)], ["blocked", "planned"])
        self.assertIsNone(self.invoke("--use-plan", partial / "batch.json", code=2))
        self.fail = None
        planned = self.invoke()
        self.fail = ("edit", 1)
        result = self.invoke("--use-plan", planned / "batch.json", "--teams", 1, code=2)
        failed, ready = batch_status(result)
        self.assertEqual(failed["status"], "blocked")
        self.assertEqual(ready["status"], "ready_for_human_review")
        self.assertTrue(run_report(Path(ready["run"]))["evidence_checked"])

    def test_parallel_teams_can_change_the_same_file_without_sharing_edits(self):
        planned = self.invoke()
        self.barrier = threading.Barrier(2)
        build = threading.Lock()

        def single_build(*args, **options):
            self.assertTrue(build.acquire(blocking=False), "Default batch ran two builds concurrently")
            try:
                return verify(*args, **options)
            finally:
                build.release()

        with patch("sdlc_team.workflow.verify", side_effect=single_build):
            result = self.invoke("--use-plan", planned / "batch.json", "--teams", 2)
        rows = batch_status(result)
        self.assertEqual({r["batch"]["team"] for r in rows}, {1, 2})
        self.assertEqual(len({r["branch"] for r in rows}), 2)
        self.assertEqual(len({r["candidate"] for r in rows}), 2)
        for number, row in enumerate(rows, 1):
            run = Path(row["run"])
            self.assertTrue((run / "candidate/.git").is_file())
            self.assertEqual(head(run / "candidate"), row["candidate"])
            self.assertEqual(git(run / "candidate", "rev-parse", "HEAD^").decode().strip(), self.original)
            self.assertIn(f"return {number};", (run / "candidate/common.cpp").read_text())
            self.assertTrue(run_report(run)["evidence_checked"])
            git(self.repo, "bundle", "verify", str(run / "candidate.bundle"))
        self.assertEqual(head(self.repo), self.original)
        self.assertEqual(git(self.repo, "status", "--porcelain"), b"")
        self.assertEqual(git(self.repo, "worktree", "list", "--porcelain").count(b"worktree "), 1)

    def test_input_guards_do_not_execute_or_drop_records(self):
        for opts in (["--teams", 0], ["--builds", 17], ["--only", 1], ["--batch", self.input]):
            self.assertIsNone(self.invoke(*opts, code=2))
        for malformed in ([], [[]], [issue(1), {"title": "Missing criteria"}],
                          {"findings": [{"finding_id": 2, **issue(1)}]}):
            write_json(self.input, malformed)
            self.assertIsNone(self.invoke(code=2))
        self.assertFalse(self.calls)

    @unittest.skipUnless(os.name == "nt", "Windows C++ build")
    def test_parallel_cpp_candidates_compile_and_run_from_private_proof_clones(self):
        paths = vs_dev_environment("x64") if find_vs_installation() else {}
        compiler = shutil.which("cl", path=next((v for k, v in paths.items() if k.upper() == "PATH"), ""))
        if not compiler:
            self.skipTest("Visual C++ tools unavailable")
        write_json(self.profile, {"vs_dev_env": "x64", "checks": [
            {"name": "Compile", "argv": [compiler, "/nologo", "common.cpp", "/Fe:check.exe"]},
            {"name": "Run", "argv": ["{checkout}/check.exe"]}]})
        plan = self.invoke()
        result = self.invoke("--use-plan", plan / "batch.json", "--builds", 2)
        for row in batch_status(result):
            report = run_report(Path(row["run"]))
            self.assertTrue(report["evidence_checked"])
            self.assertEqual([c["exit_code"] for c in report["last_attempt"]["checks"]], [0, 0])
