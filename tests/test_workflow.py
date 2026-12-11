import json
import os
import tempfile
import unittest
from pathlib import Path

from examples.create_demo import create_demo
from sdlc_team.common import Blocked, read_json, repo_path, write_json
from sdlc_team.job import load_job
from sdlc_team.protocol import edits, plan_tasks
from sdlc_team.repository import Snapshot, git, head
from sdlc_team.workflow import Workflow, export_agents


def ticket(task_id, path, depends_on=(), read=()):
    return {"id": task_id, "role": "feature-dev", "title": f"Update {path}", "acceptance": ["Matches the request"],
            "depends_on": list(depends_on), "read": list(read), "write": [path]}


class ScriptedModel:
    def __init__(self, first_candidate_passes=False, reviewer_passes=True, uses_document=False):
        self.first_candidate_passes = first_candidate_passes
        self.reviewer_passes = reviewer_passes
        self.uses_document = uses_document

    def complete(self, role, payload):
        data = json.loads(payload)
        if role.startswith("You are CHIEF"):
            references = ["spec.md"] if self.uses_document else []
            result = {"tasks": [ticket("first", "numbers_tool.py", read=references), ticket("second", "text_tool.py")]}
        elif role.startswith("You are FEATURE_DEV"):
            if "job" in data:
                raise AssertionError("A specialist should only receive its ticket and selected files")
            if self.uses_document:
                expected = {"spec.md": "An operator-supplied spec"} if data["ticket"]["id"] == "first" else {}
                if "spec.md" in data["files"] or data["documents"] != expected:
                    raise AssertionError("Only the assigned specialist should receive this supporting document")
            path = data["ticket"]["write"][0]
            original = data["files"][path]
            updated = original.replace('"""\n', '"""\n\n# Ticket implemented\n', 1)
            if not self.first_candidate_passes and path == "numbers_tool.py":
                updated = updated.replace("2 * value", "3 * value")
            result = {"summary": "Implement ticket", "edits": [{"op": "replace", "path": path,
                      "old": original, "text": updated}]}
        elif role.startswith("You are the repair"):
            if data["proof"]["checks"][0]["exit_code"] == 0:
                raise AssertionError("Expected a failed test before repair")
            result = {"summary": "Restore behavior", "edits": [{"op": "replace", "path": "numbers_tool.py",
                      "old": "3 * value", "text": "2 * value"}]}
        elif role.startswith("You are CHECKER"):
            result = {"summary": "Reviewed", "verdict": "pass", "findings": []}
            if not self.reviewer_passes:
                result.update(verdict="changes_requested", findings=[{"location": "numbers_tool.py",
                                                                     "problem": "A blocking review finding",
                                                                     "quote": "return 2 * value"}])
        else:
            raise AssertionError(f"Unexpected prompt {role[:60]}")
        return json.dumps(result)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.getenv("SDLC_TEST_TMP"))
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "source"
        create_demo(self.repo)
        self.original_commit = head(self.repo)

    def workflow(self, name, model=None, repairs=0):
        run_path = self.root / name
        run_path.mkdir()
        job = {"goal": "Test deterministic gates", "acceptance": ["Existing tests pass"], "focus": [],
               "write_paths": ["numbers_tool.py", "text_tool.py"], "target_branch": "main",
               "checks": [{"name": "Unittest", "argv": ["{python}", "-m", "unittest", "discover"], "timeout": 15}]}
        workflow = Workflow(self.repo, run_path, job, 2, repairs, "test", "scripted")
        workflow.provider = model or ScriptedModel()
        return workflow

    def test_failed_check_then_repair_uses_new_checkout_and_commit(self):
        workflow = self.workflow("repaired", repairs=1)
        workflow.execute()
        run = workflow.run_dir
        before = read_json(run / "proof-1" / "results.json")
        after = read_json(run / "proof-2" / "results.json")
        self.assertNotEqual(before["commit"], after["commit"])
        self.assertEqual(before["checks"][0]["exit_code"], 1)
        self.assertEqual(after["checks"][0]["exit_code"], 0)
        self.assertEqual(workflow.board["status"], "ready_for_human_review")
        self.assertTrue((run / "pull-request.md").is_file())
        git(self.repo, "bundle", "verify", str(run / "candidate.bundle"))
        self.assertEqual(head(self.repo), self.original_commit)
        self.assertEqual(git(self.repo, "status", "--porcelain"), b"")

    def test_review_rejection_blocks_even_when_checks_pass(self):
        workflow = self.workflow("review-blocked", ScriptedModel(True, False))
        with self.assertRaises(Blocked):
            workflow.execute()
        self.assertEqual(workflow.board["attempts"][0]["checks"][0]["exit_code"], 0)
        self.assertFalse((workflow.run_dir / "candidate.bundle").exists())

    def test_check_failure_blocks_even_when_reviewer_passes(self):
        workflow = self.workflow("check-blocked")
        with self.assertRaises(Blocked):
            workflow.execute()
        self.assertEqual(workflow.board["attempts"][0]["verdict"], "pass")
        self.assertFalse((workflow.run_dir / "pull-request.md").exists())

    def test_saved_plan_pins_job_and_base(self):
        planner = self.workflow("plan", ScriptedModel(True))
        planner.execute(plan_only=True)
        plan = planner.run_dir / "plan.json"
        self.assertEqual(planner.board["status"], "planned")
        self.assertIn("What success looks like", (planner.run_dir / "plan.md").read_text(encoding="utf-8"))
        self.assertFalse((planner.run_dir / "candidate.bundle").exists())
        self.workflow("use-plan", ScriptedModel(True)).execute(previous=plan)
        different = self.workflow("changed-job")
        different.job["goal"] = "Changed after planning"
        with self.assertRaisesRegex(Blocked, "different base commit or normalized job"):
            different.execute(previous=plan)

    def test_concurrent_paths_must_be_independent(self):
        first = ticket("first", "numbers_tool.py")
        second = ticket("second", "text_tool.py", read=["numbers_tool.py"])
        with self.assertRaisesRegex(Blocked, "must be ordered"):
            plan_tasks({"tasks": [first, second]}, Snapshot(self.repo), [])
        second["depends_on"] = ["first"]
        self.assertEqual(len(plan_tasks({"tasks": [first, second]}, Snapshot(self.repo), [])), 2)

    def test_worker_receives_selected_supporting_document(self):
        workflow = self.workflow("document", ScriptedModel(first_candidate_passes=True, uses_document=True))
        workflow.job["documents"] = {"spec.md": "An operator-supplied spec"}
        workflow.execute()
        self.assertEqual(workflow.board["status"], "ready_for_human_review")

    def test_invalid_edit_is_rejected_before_applying(self):
        original = {"safe.py": "x = 1\n"}
        payload = {"summary": "Test", "edits": [{"op": "replace", "path": "safe.py", "old": "1", "text": "2"},
                                                {"op": "create", "path": "../outside", "text": "bad"}]}
        with self.assertRaisesRegex(Blocked, "outside the assigned"):
            edits(payload, original, ["safe.py"])
        self.assertEqual(original, {"safe.py": "x = 1\n"})
        for path in ("../escape", "nested/.git/config", "main.py:stream", "AUX.txt", "file."):
            with self.subTest(path=path), self.assertRaises(Blocked):
                repo_path(path)

    def test_ticket_and_copilot_exports(self):
        root = Path(__file__).resolve().parents[1]
        issue = self.root / "mcp.json"
        issue.write_text(json.dumps({"structuredContent": {"key": "TEST-45", "summary": "Import example",
                                                            "description": "Issue description"}}), encoding="utf-8")
        job = load_job(root / "examples" / "job.json", issue)
        self.assertEqual(job["ticket_id"], "TEST-45")
        self.assertIn("rules.md", job["documents"])
        agents = self.root / "agents"
        export_agents(agents)
        self.assertEqual(len(list(agents.glob("*.agent.md"))), 6)
        for profile in agents.glob("*.agent.md"):
            bundled = root / "com.github.copilot" / "agents" / profile.name
            self.assertEqual(profile.read_text(encoding="utf-8"), bundled.read_text(encoding="utf-8"))
        with self.assertRaises(Blocked):
            export_agents(agents)

    def test_json_and_markdown_ticket_work_with_same_profile(self):
        root = Path(__file__).resolve().parents[1]
        tickets = root / "examples" / "tickets"
        profile = root / "examples" / "game" / "project-profile.json"
        from_json = load_job(None, tickets / "DEMO-24.json", project_profile=profile)
        from_markdown = load_job(None, None, ticket_markdown=tickets / "DEMO-24.md", project_profile=profile)
        for field in ("ticket_id", "goal", "acceptance", "checks", "write_paths", "documents"):
            self.assertEqual(from_markdown[field], from_json[field])
        self.assertNotIn("test_acceptance.py", from_markdown["write_paths"])

    def test_ticket_syntax_does_not_supply_checks_or_file_scope(self):
        root = Path(__file__).resolve().parents[1]
        profile = root / "examples" / "game" / "project-profile.json"
        issue = self.root / "issue.md"
        issue.write_text("# APP-42 Sample\n\n```md\n## Acceptance criteria\n- Fake\n```\n\n"
                         "## Acceptance criteria\n- [ ] The gate is shown\n\n## Checks\n- Run another command\n",
                         encoding="utf-8")
        loaded = load_job(None, None, ticket_markdown=issue, project_profile=profile)
        self.assertEqual(loaded["acceptance"], ["The gate is shown"])
        self.assertEqual(loaded["checks"][0]["name"], "Operator acceptance tests")
        request = self.root / "request.json"
        write_json(request, {"write_paths": ["test_acceptance.py"]})
        with self.assertRaisesRegex(Blocked, "within the approved project profile"):
            load_job(request, None, ticket_markdown=issue, project_profile=profile)
        write_json(request, {"checks": [{"name": "Other", "argv": ["python"]}]})
        with self.assertRaisesRegex(Blocked, "approved project profile or checks"):
            load_job(request, None, ticket_markdown=issue, project_profile=profile)


if __name__ == "__main__":
    unittest.main()
