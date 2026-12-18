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
from sdlc_team.report import recent_runs, run_report, saved_plans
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
        self.options = []
        self.barrier = self.fail = None

        def provider(args, directory):
            self.calls.append(directory)
            self.options.append(args)
            return Team(directory if directory.parent != self.runs else Path("combined-1"), self.barrier, self.fail)
        self.enterContext(patch("sdlc_team.__main__.CopilotModel", side_effect=provider))

    def test_worker_requires_opt_in_for_skills_and_keeps_shell_and_file_access_denied(self):
        args = Namespace(copilot_exe="copilot.exe", model=None, copilot_home=None, model_timeout=60)
        home = str(self.root / ".copilot")
        extra = str(self.root / "extra skills")
        with (patch.object(os, "environ", {**os.environ, "COPILOT_HOME": home, "COPILOT_SKILLS_DIRS": extra}),
              patch("sdlc_team.providers.find_copilot", return_value=args.copilot_exe)):
            provider = CopilotModel(args, self.root)
            self.assertIn("--deny-tool=skill", provider.command)
            self.assertNotIn("--available-tools=skill", provider.command)
            args.worker_skills = True
            extra_dir = self.root / "opt-in"
            extra_dir.mkdir()
            provider = CopilotModel(args, extra_dir)
        self.assertEqual(provider.env["COPILOT_HOME"], home)
        self.assertEqual(provider.env["COPILOT_SKILLS_DIRS"], extra)
        self.assertIn("--available-tools=skill", provider.command)
        for tool in ("read", "write", "shell", "url"):
            self.assertIn(f"--deny-tool={tool}", provider.command)

    def invoke(self, *flags, code=0):
        return self.command("run", "--repo", self.repo, "--project-profile", self.profile, *self.flags, *flags, code=code)

    def command(self, command, *flags, code=0):
        before = set(self.runs.glob("20*"))
        argv = ["sdlc_team", command, "--runs", self.runs, *flags]
        with patch("sys.argv", list(map(str, argv))), redirect_stdout(io.StringIO()) as out, redirect_stderr(out):
            self.assertEqual(main(), code, out.getvalue())
        self.output = out.getvalue()
        return next(iter(set(self.runs.glob("20*")) - before), None)

    def test_project_brief_reaches_parallel_plans_and_a_revision_requires_reapproval(self):
        path = self.root / "notes.md"
        def approve(notes):
            path.write_text(notes)
            self.command("knowledge", "--repo", self.repo, "--draft", path)
            review = json.loads(self.output)["review"]
            self.command("knowledge", "--repo", self.repo, "--draft", path, "--approve", review)
        approve("Private entry point")
        plan = self.invoke()
        for row in batch_status(plan):
            job = read_json(Path(row["run"]) / "plan.json")["job"]
            self.assertEqual(job["project_knowledge"]["notes"], "Private entry point")
        self.command("execute", plan.name, "--check")
        self.command("briefing", "--repo", self.repo, "--plan", plan.name)
        self.assertEqual(json.loads(self.output)["actions"], {"review_plan": 2})
        self.assertNotIn("Private entry point", self.output)
        approve("Updated entry point")
        self.command("execute", plan.name, "--check", code=2)
        self.assertIn("changed", self.output)
        self.assertEqual(len(self.calls), 2)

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
        self.assertIsNone(self.command("execute", directory.name, "--check", "--only", 2))
        self.assertIn("Item 2 · 2", self.output)
        self.assertIn("common.cpp", self.output)
        self.assertNotIn("Item 1", self.output)
        self.assertEqual(len(self.calls), 2)

    def test_recover_nested_plan_and_prefer_it_to_newer_blocked_attempt(self):
        root = self.runs
        self.runs = root / "project-runs"
        earlier = self.invoke("--worker-skills")
        self.runs = root
        self.fail = ("plan", 1)
        write_json(self.input, [issue(1)])
        blocked = self.invoke(code=2)
        write_json(self.input, [issue(1), issue(2)])
        viable, failed = saved_plans(root)
        self.assertEqual(viable["plan_id"], earlier.name)
        self.assertEqual(viable["runs_root"], str(earlier.parent))
        self.assertTrue(viable["saved_inputs"])
        self.assertFalse(failed["has_plan"])
        self.assertIsNone(self.command("execute", blocked.name, "--check", code=2))
        self.assertIn("Planning was blocked", self.output)
        self.runs = earlier.parent
        self.fail = None
        self.assertIsNone(self.command("execute", earlier.name, "--repairs", 7, code=2))
        self.command("execute", earlier.name, "--only", 1, "--repairs", 3)
        self.assertEqual(self.options[-1].repairs, 3)
        self.assertTrue(self.options[-1].worker_skills)

    def test_fresh_chat_restores_inputs_and_links_selected_results_to_original_plan(self):
        settings = self.root / "settings.json"
        write_json(settings, {"provider": "copilot", "repo": str(self.repo), "project_profile": str(self.profile),
                              "role_models": {"checker": "gpt-5"}})
        document = self.root / "design notes.md"
        document.write_text("Private design")
        job = self.root / "scope.json"
        write_json(job, {"focus": ["common.cpp"]})
        plan = self.command("run", "--settings", settings, "--batch", self.input, "--job", job, "--document", document,
                            "--teams", 3, "--builds", 2, "--role-model", "chief=gpt-5", "--repairs", 0)
        self.command("plans", "--issue", "1")
        group, = json.loads(self.output)
        self.assertTrue(group["saved_inputs"])
        self.assertEqual(group["plan_id"], plan.name)
        preview = snapshot(self.runs)["selected"]["plan"]
        self.assertEqual(preview, {"id": plan.name, "files": ["common.cpp"], "count": 1})
        self.assertNotIn("Private design", json.dumps(snapshot(self.runs)))
        self.assertIsNone(group["items"][0]["latest_execution"])
        self.assertIsNone(self.command("execute", plan.name, "--check"))
        self.assertIn("2 concurrent builds", self.output)
        self.assertEqual(len(self.calls), 2)
        result = self.command("execute", plan.name, "--only", 1)
        row, = batch_status(result)
        self.assertEqual(row["batch"]["overlaps"], ["common.cpp"])
        self.assertIn("common.cpp", (result / "batch.md").read_text(encoding="utf-8"))
        self.assertEqual(row["plan_id"], plan.name)
        self.assertEqual(self.options[-1].role_models, {"chief": "gpt-5", "checker": "gpt-5"})
        self.assertEqual((self.options[-1].teams, self.options[-1].repairs), (3, 0))
        first, second = saved_plans(self.runs)[0]["items"]
        self.assertEqual(first["latest_execution"], {"run": row["run"], "status": "ready_for_human_review"})
        self.assertIsNone(second["latest_execution"])
        self.assertTrue(run_report(Path(row["run"]))["evidence_checked"])
        monitor = snapshot(self.runs)
        run = monitor["selected"]
        events = [(entry["kind"], entry["state"]) for entry in run["activity"]]
        for event in (("stage", "implementing"), ("task", "working"), ("task", "drafted"),
                      ("check", "running"), ("check", "pass"), ("review", "pass"),
                      ("stage", "ready_for_human_review")):
            self.assertIn(event, events)
        planned = next(r for r in monitor["runs"] if r["status"] == "planned")
        completed, untouched = snapshot(self.runs, planned["id"])["selected"]["peers"]
        self.assertEqual(completed["execution"], run["id"])
        self.assertFalse(completed.get("selectable"))
        self.assertTrue(untouched["selectable"])
        document.write_text("Updated design")
        self.assertIsNone(self.command("execute", plan.name, code=2))
        self.assertIn("inputs", self.output)
        document.write_text("Private design")
        write_json(settings, {"provider": "copilot"})
        self.assertIsNone(self.command("execute", plan.name, code=2))
        self.assertIn("settings changed", self.output)
        self.assertEqual(len(self.calls), 3)

    def test_saved_input_record_is_private_and_changed_plans_stop_before_work(self):
        profile = read_json(self.profile)
        profile["checks"][0]["env"] = {"DEMO_VALUE": "private-check-value"}
        write_json(self.profile, profile)
        plan = self.invoke()
        record = self.runs / ".inputs" / (plan.name + ".local.json")
        original = record.read_text()
        for value in ("private-check-value", "Read candidate", "Select value", "copilot_exe"):
            self.assertNotIn(value, original)
        for flags in (["../" + plan.name], [plan.name, "--only", 1, 1], [plan.name, "--only", 3]):
            self.assertIsNone(self.command("execute", *flags, code=2))
        record.write_text(original.replace("issues.json", "other.json"))
        self.assertIsNone(self.command("execute", plan.name, code=2))
        self.assertIn("record changed", self.output)
        record.write_text(original)
        (plan / "batch.md").write_text("Changed")
        self.assertIsNone(self.command("execute", plan.name, code=2))
        self.assertIn("summary changed", self.output)
        record.unlink()
        self.assertIsNone(self.command("execute", plan.name, code=2))
        self.assertIn("original inputs", self.output)
        self.assertEqual(len(self.calls), 2)

    def test_single_ticket_can_be_reviewed_and_executed_from_a_new_chat(self):
        write_json(self.input, issue(1))
        with patch("sdlc_team.__main__.CopilotModel", side_effect=lambda *_: Team(Path("item-1"))) as provider:
            plan = self.command("run", "--repo", self.repo, "--project-profile", self.profile, "--ticket", self.input,
                                "--plan-only")
            self.assertIsNone(self.command("execute", plan.name, "--check"))
            self.assertIn("No work started", self.output)
            self.assertIsNone(self.command("execute", plan.name, "--only", 1, code=2))
            write_json(self.input, issue(2))
            self.assertIsNone(self.command("execute", plan.name, code=2))
            self.assertEqual(provider.call_count, 1)
            write_json(self.input, issue(1))
            result = self.command("execute", plan.name)
            self.assertTrue(run_report(result)["evidence_checked"])
            self.assertEqual(saved_plans(self.runs)[0]["items"][0]["latest_execution"]["run"], str(result))
            git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@localhost",
                "commit", "--allow-empty", "-m", "New base")
            self.assertIsNone(self.command("execute", plan.name, code=2))
            self.assertEqual(provider.call_count, 2)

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

    def test_legacy_match_is_a_hint_and_original_warnings_survive_selective_execution(self):
        plan = self.invoke()
        (self.runs / ".inputs" / (plan.name + ".local.json")).unlink()
        manifest = read_json(plan / "batch.json")
        for key in ("summaries", "overlaps"):
            del manifest[key]
        write_json(plan / "batch.json", manifest)
        result = self.invoke("--use-plan", plan / "batch.json", "--only", 2)
        row, = batch_status(result)
        self.assertEqual(row["batch"]["overlaps"], ["common.cpp"])
        folder = Path(row["run"])
        board = read_json(folder / "board.json")
        del board["plan_id"]
        write_json(folder / "board.json", board)
        self.command("plans", "--id", plan.name)
        first, second = json.loads(self.output)[0]["items"]
        self.assertNotIn("matching_execution", first)
        self.assertIsNone(second["latest_execution"])
        self.assertEqual(second["matching_execution"]["run"], str(folder))
        (folder / "plan.json").write_text("{}")
        self.assertNotIn("matching_execution", saved_plans(self.runs)[0]["items"][1])

    def test_provider_startup_failure_keeps_execution_link_and_cause(self):
        plan = self.invoke()
        with patch("sdlc_team.__main__.CopilotModel", side_effect=Blocked("Copilot unavailable")):
            result = self.command("execute", plan.name, code=2)
        self.assertEqual(read_json(result / "batch.json")["plan_id"], plan.name)
        for item in saved_plans(self.runs)[0]["items"]:
            self.assertEqual(item["latest_execution"]["status"], "blocked")
            self.assertEqual(run_report(Path(item["latest_execution"]["run"]))["error"], "Copilot unavailable")

    def test_blocked_team_does_not_cancel_peers_or_let_unplanned_items_run(self):
        self.fail = ("plan", 1)
        partial = self.invoke(code=2)
        self.assertEqual([row["status"] for row in batch_status(partial)], ["blocked", "planned"])
        self.assertIsNone(self.invoke("--use-plan", partial / "batch.json", code=2))
        self.assertIsNone(self.command("execute", partial.name, "--check", "--only", 2))
        self.assertIn("Item 2", self.output)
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
            result = self.command("execute", planned.name)
        rows = batch_status(result)
        self.assertEqual({r["batch"]["team"] for r in rows}, {1, 2})
        self.assertEqual(len({r["branch"] for r in rows}), 2)
        self.assertEqual(len({r["candidate"] for r in rows}), 2)
        monitor = snapshot(self.runs)
        for peer in monitor["selected"]["peers"]:
            review = snapshot(self.runs, peer["id"], changes=True)
            number = peer["batch"]["number"]
            self.assertTrue(review["verified"])
            self.assertEqual(review["commit"], rows[number-1]["candidate"])
            self.assertIn(f"return {number};", review["diff"])
            self.command("recent", "--commit", review["commit"], "--run-id", peer["run"])
            self.assertEqual([r["run"] for r in json.loads(self.output)], [rows[number-1]["run"]])
            other = Path(rows[2-number]["run"])
            self.assertFalse(recent_runs(self.runs, commit=review["commit"], run_id=other.name))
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
        (Path(monitor["selected"]["folder"]) / "candidate.diff").write_text("substituted")
        self.assertEqual(snapshot(self.runs, monitor["selected"]["id"], changes=True), {"verified": False})

    def test_combining_conflicting_items_preserves_sources_and_blocks_handoff(self):
        planned = self.invoke()
        result = self.command("execute", planned.name)
        flags = [planned.name, "--combine-from", result.name, "--only", 1, 2]
        self.assertIsNone(self.command("execute", *flags, "--check"))
        key = json.loads(self.output)["combine_key"]
        self.assertIsNone(self.command("execute", *flags, "--combine-key", "stale", code=2))
        failed = self.command("execute", *flags, "--combine-key", key, code=2)
        self.assertIn("conflict in common.cpp", self.output)
        self.assertFalse((failed / "handoff.json").exists())
        self.assertEqual(run_report(failed)["status"], "blocked")
        for row in batch_status(result):
            self.assertTrue(run_report(Path(row["run"]))["evidence_checked"])
        (Path(batch_status(result)[0]["run"]) / "candidate.diff").write_text("changed")
        self.assertIsNone(self.command("execute", *flags, "--check", code=2))
        self.assertIn("Saved diff", self.output)

    def test_selected_cpp_commits_get_one_fresh_review_and_combined_checks(self):
        self._selected_cpp(False)

    def test_separate_success_does_not_cover_a_combined_regression(self):
        self._selected_cpp(True)

    def _selected_cpp(self, fail_together):
        (self.repo / "common.cpp").write_text(
            ("\n" * 12).join(f"int f{n}() {{ return -{n}; }}" for n in (1, 2, 3)) +
            "\nint main() { return f1() == 1 || f3() == 3 ? 0 : 1; }\n")
        git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "-am", "Three functions")
        write_json(self.input, [issue(1), issue(2), issue(3)])
        checks = [{"name": "Check scope", "argv": ["{python}", "-c",
                   "s=open('common.cpp').read();assert 'return -2;' in s and ('return 1;' in s or 'return 3;' in s)"]}]
        if fail_together:
            checks[0]["argv"][-1] += ";assert not ('return 1;' in s and 'return 3;' in s)"
        elif os.name == "nt" and find_vs_installation():
            env = vs_dev_environment("x64")
            cl = shutil.which("cl", path=next(v for k,v in env.items() if k.upper()=="PATH"))
            if cl:
                checks.extend([{"name": "Compile", "argv": [cl, "/nologo", "common.cpp", "/Fe:check.exe"]},
                               {"name": "Run", "argv": ["{checkout}/check.exe"]}])
                write_json(self.profile, {"checks": checks, "vs_dev_env": "x64"})
        if len(checks) == 1:
            write_json(self.profile, {"checks": checks})
        original = Team.complete
        reviews = []

        def independent(team, prompt, payload, **options):
            response = json.loads(original(team, prompt, payload, **options))
            if "edits" in response:
                response["edits"][0]["old"] = f"return -{team.number};"
            if "coverage" in response and len(response["coverage"]) == 2:
                reviews.append(json.loads(payload)["candidate_files"]["common.cpp"])
                response["coverage"][1]["quote"] = "return 3;"
            return json.dumps(response)

        with patch.object(Team, "complete", independent):
            planned = self.invoke()
            result = self.command("execute", planned.name, "--only", 1, 3)
            flags = [planned.name, "--combine-from", result.name, "--only", 1, 3]
            self.assertIsNone(self.command("execute", *flags, "--check"))
            preview = json.loads(self.output)
            self.assertEqual([i["number"] for i in preview["items"]], [1, 3])
            if fail_together:
                combined = self.command("execute", *flags, "--combine-key", preview["combine_key"], code=2)
                self.assertFalse(reviews)
                self.assertIn("Required checks failed", self.output)
                self.assertFalse((combined / "handoff.json").exists())
                self.assertFalse(run_report(combined)["evidence_checked"])
                return
            combined = self.command("execute", *flags, "--combine-key", preview["combine_key"])
        report = run_report(combined)
        self.assertTrue(report["evidence_checked"])
        self.assertEqual([i["ticket_id"] for i in report["issues"]], ["1", "3"])
        self.assertEqual(len(reviews), 1)
        self.assertTrue(all(f"return {n};" in reviews[0] for n in (1, -2, 3)))
        self.assertEqual(len(report["last_attempt"]["checks"]), len(checks))
        self.assertEqual(snapshot(self.runs)["selected"]["combined_ids"], ["1", "3"])
        self.assertEqual(len(report["reviewer_assessments"]), 2)
        log = git(combined / "candidate", "log", "--format=%B", "-2").decode()
        for row in batch_status(result):
            self.assertIn(row["candidate"], log)
        git(self.repo, "bundle", "verify", str(combined / "candidate.bundle"))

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
        result = self.command("execute", plan.name, "--builds", 2)
        for row in batch_status(result):
            report = run_report(Path(row["run"]))
            self.assertTrue(report["evidence_checked"])
            self.assertEqual([c["exit_code"] for c in report["last_attempt"]["checks"]], [0, 0])
