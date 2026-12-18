import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from examples.review_benchmark import CALL, assess
from sdlc_team.briefing import briefing, recovery_context
from sdlc_team.common import Blocked, write_json
from sdlc_team.coordination import reserve
from sdlc_team.knowledge import for_run, knowledge, project_key
from sdlc_team.native import hook
from sdlc_team.providers import (Completion, CopilotModel, check_cli_settings, copilot_subscription_env,
                                 validate_copilot_model, validate_local_model)
from sdlc_team.repository import git, head
from sdlc_team.workflow import Workflow


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / "project"
        self.repo.mkdir()
        self.runs = self.root / ".sdlc-runs"

    def test_preview_is_read_only_and_approval_pins_content_project_and_revision(self):
        git(self.repo, "init", "-b", "main")

        def commit(message):
            git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                "commit", "--allow-empty", "-m", message)

        commit("Initial")
        path = self.root / "notes.md"
        path.write_text("Use the supported entry point.")
        preview = knowledge(self.runs, self.repo, draft=path)
        self.assertFalse(self.runs.exists())
        self.assertIsNone(for_run(self.runs, self.repo))
        path.write_text("Different")
        with self.assertRaises(Blocked):
            knowledge(self.runs, self.repo, draft=path, approve=preview["review"])
        new = knowledge(self.runs, self.repo, draft=path)
        commit("Next")
        with self.assertRaises(Blocked):
            knowledge(self.runs, self.repo, draft=path, approve=new["review"])
        review = knowledge(self.runs, self.repo, draft=path)["review"]
        saved = knowledge(self.runs, self.repo, draft=path, approve=review)
        self.assertEqual(for_run(self.runs, self.repo)["base"], head(self.repo))
        self.assertIsNone(for_run(self.runs, self.root / "another"))
        with self.assertRaises(Blocked):
            knowledge(self.runs, self.repo, draft=path, approve=review)
        with self.assertRaises(Blocked):
            knowledge(self.runs, self.repo, forget=review)
        knowledge(self.runs, self.repo, forget=saved["saved"])
        self.assertIsNone(for_run(self.runs, self.repo))

    def test_no_hidden_changes_or_unrelated_history(self):
        git(self.repo, "init")
        def commit():
            git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                "commit", "--allow-empty", "-m", "Base " + head_label)
        head_label = "one"
        commit()
        path = self.root / "brief.md"
        path.write_text("Known limitation.")
        key = knowledge(self.runs, self.repo, draft=path)["review"]
        knowledge(self.runs, self.repo, draft=path, approve=key)
        git(self.repo, "checkout", "--orphan", "other")
        head_label = "two"
        commit()
        with self.assertRaisesRegex(Blocked, "history"):
            for_run(self.runs, self.repo)
        saved, = (self.runs / ".knowledge").glob("*.json")
        saved.write_text(saved.read_text().replace("Known", "Changed"))
        with self.assertRaisesRegex(Blocked, "outside review"):
            knowledge(self.runs, self.repo)

    def test_hook_only_exposes_generated_run_hints_for_this_checkout(self):
        plan = "20261220-020304-abcdef01"
        execution = "20261220-020305-abcdef02"

        def add(identifier, number, phase, status, **extra):
            folder = self.runs / identifier / f"{identifier}-{number:04d}"
            folder.mkdir(parents=True, exist_ok=True)
            write_json(folder / "board.json", {"tickets": {}, "branch": "private", "status": status,
                       "project_key": project_key(self.repo), "ticket_id": "private", "goal": "private",
                       "batch": {"number": number, "phase": phase}, **extra})

        add(execution, 1, "execute", "blocked", plan_id=plan)
        add(plan, 1, "plan", "planned")
        add(plan, 2, "plan", "planned")
        add("private", 3, "plan", "planned", project_key=project_key(self.root))
        data = briefing(self.runs, self.repo)
        self.assertEqual(data["actions"], {"resolve_blocker": 1, "review_plan": 1})
        self.assertEqual(briefing(self.runs, plan=plan, limit=1)["omitted"], 1)
        settings = self.root / "settings.json"
        write_json(settings, {"provider": "copilot", "repo": str(self.repo)})
        with patch.object(os, "environ", {**os.environ, "SDLC_TEAM_SETTINGS": str(settings),
                                            "SDLC_TEAM_DATA": str(self.root)}):
            context = hook("start", {})["additionalContext"]
        self.assertIn(execution + "-0001", context)
        self.assertNotIn(plan + "-0001", context)
        self.assertNotIn("private", context)
        self.assertNotIn(str(self.root), context)
        self.assertEqual(recovery_context(self.runs, self.root / "no-project"), "")

    def test_tool_guard_and_investigation_evidence(self):
        def check(command):
            return hook("guard", {"toolName": "powershell", "toolArgs": json.dumps({"command": command})})
        self.assertEqual(check("python -m sdlc_team run --ticket a.md")["permissionDecision"], "deny")
        self.assertEqual(check(r".\tools\run-python.cmd -m sdlc_team run --job file")["permissionDecision"], "deny")
        self.assertEqual(check("Write-Output 'python -m sdlc_team run'"), {})
        self.assertEqual(check("python -m sdlc_team run --plan-only --ticket a.md"), {})
        self.assertEqual(check("python -m sdlc_team execute PLAN --check"), {})
        self.assertEqual(hook("guard", {"toolName": "task", "toolArgs": {}})["permissionDecision"], "deny")
        self.assertEqual(hook("guard", {"toolName": "task", "toolArgs": {"model": "gpt-6-luna"}}), {})
        event = {"agentName": "sdlc-team:sdlc-investigate", "response": "No problems!"}
        self.assertIn("modifiedResponse", hook("review", event))
        self.assertEqual(hook("review", {**event, "agentName": "other"}), {})
        result = {"findings": [{"path": "a.cpp", "line": 1, "observation": "Calls f"}], "limits": "Build unknown"}
        event["response"] = json.dumps(result)
        self.assertEqual(hook("review", event), {})
        result["findings"][0]["path"] = "../unrelated.cpp"
        self.assertIn("modifiedResponse", hook("review", {**event, "response": json.dumps(result)}))
        result["findings"][0]["path"] = "a.cpp"
        result["findings"][0]["line"] = 0
        self.assertIn("modifiedResponse", hook("review", {**event, "response": json.dumps(result)}))

    def test_duplicate_team_stops_without_interfering_with_independent_items(self):
        path = self.root / "batch.json"
        with reserve(path, [1, 3]):
            with reserve(path, [2]):
                with self.assertRaisesRegex(Blocked, "item 3"):
                    with reserve(path, [3, 4]):
                        self.fail("Overlapping team started")
        with reserve(path, [1, 2, 3]):
            pass

    def test_review_benchmark_cannot_score_a_pass_on_a_surviving_regression(self):
        from unittest.mock import Mock

        model = Mock()
        model.complete.return_value = Completion(json.dumps({
            "verdict": "pass", "summary": "Looks correct", "findings": [],
            "coverage": [{"criterion": 1, "source": "file:decode.cpp", "quote": "return -2;",
                          "explanation": "Guard"},
                         {"criterion": 2, "source": "file:test.cpp", "quote": "decode(nullptr)",
                          "explanation": "Calls the function"}],
        }), "test")
        result = assess(model, CALL.replace("== -2", "< 0"), 0)
        self.assertFalse(result["matched"])
        self.assertEqual(result["observation"], "missed regression")
        self.assertNotIn("observed_exit_with_regression", model.complete.call_args.args[1])
        self.assertTrue(assess(model, CALL, 1)["matched"])

    def test_scoped_model_guard_and_effort(self):
        for model in ["auto", "fusion", "claude-3", "GPT-Claude", "anthropic", "gpt-opus", "mystery"]:
            with self.assertRaises(Blocked):
                validate_copilot_model(model)
        with self.assertRaises(Blocked):
            validate_local_model("local/Anthropic-Claude")
        with patch.object(os, "environ", {**os.environ, "SDLC_TEAM_CHIEF": "test"}):
            self.assertNotIn("SDLC_TEAM_CHIEF", copilot_subscription_env(self.root))
        write_json(self.root / "settings.json", {"continueOnAutoMode": True})
        with self.assertRaisesRegex(Blocked, "continueOnAutoMode"):
            check_cli_settings({"COPILOT_HOME": str(self.root)})
        model = CopilotModel.__new__(CopilotModel)
        model.model = "gpt-6-luna"
        flow = Workflow(self.repo, self.root, {"goal": "Minor change"}, 1, 0, "copilot", model.model)
        flow.provider = model
        self.assertEqual(flow.effort_for("misc", {"ticket": {"write": ["README.md"]}}), "low")
        self.assertEqual(flow.effort_for("feature-dev", {}), "medium")
        self.assertEqual(flow.effort_for("repair", {}), "high")
        self.assertEqual(flow.effort_for("bug-hunter", {"base_source_variants": {"shared.cpp": []}}), "high")
        flow.job["checks"] = [{"ctest": {"baseline_failures": ["a"]}}]
        self.assertEqual(flow.effort_for("chief", {}), "high")
        model.reasoning = "medium"
        self.assertEqual(flow.effort_for("chief", {}), "medium")
        flow.role_reasoning_effort["chief"] = "low"
        self.assertEqual(flow.effort_for("chief", {}), "low")
