import json
import unittest
from subprocess import CompletedProcess, TimeoutExpired
from unittest.mock import patch

from sdlc_team.common import Blocked
from sdlc_team.providers import Completion, CopilotModel, copilot_catalog, copilot_completion, json_reply


def event(event_type, **data):
    return json.dumps({"type": event_type, "data": data})


class CopilotCatalogTests(unittest.TestCase):
    def test_grouped_catalog_filters_auto_and_restricted_or_custom_models(self):
        data = {"configOptions": [{"id": "model", "options": [{"group": "recommendations", "options": [
            {"value": "auto", "name": "Auto"},
            {"value": "claude-sonnet", "name": "Excluded"},
            {"value": "gpt-beta", "name": "Beta"},
            {"value": "mai-code-2", "name": "MAI Code 2", "_meta": {"copilotEnablement": "enabled"}},
            {"value": "blocked-model", "name": "Blocked", "_meta": {"copilotEnablement": "disabled"}},
            {"value": "local/model", "name": "Custom"},
        ]}, {"group": "all", "options": [{"value": "gpt-beta", "name": "Beta"}]}]}]}
        self.assertEqual(list(copilot_catalog(data).items()), [("gpt-beta", "Beta"), ("mai-code-2", "MAI Code 2")])

    def test_catalog_supports_cli_legacy_model_list(self):
        data = {"models": {"availableModels": [{"modelId": "gemini-4-neon", "name": "Gemini 4 Neon"}]}}
        self.assertEqual(copilot_catalog(data), {"gemini-4-neon": "Gemini 4 Neon"})


class CopilotModelEvidenceTests(unittest.TestCase):
    def test_skill_evidence_requires_a_matched_successful_invocation(self):
        output = "\n".join([
            event("session.skills_loaded", skills=["available"]),
            event("tool.execution_start", toolName="skill", toolCallId="a", arguments={"skill": "reader"}),
            event("tool.execution_start", toolName="skill", toolCallId="b", arguments={"skill": "failed"}),
            event("tool.execution_complete", toolCallId="b", success=False),
            event("tool.execution_complete", toolCallId="a", success=True),
            event("assistant.message", content="{}", model="gpt-6-luna"),
        ])
        self.assertEqual(copilot_completion(output, "gpt-6-luna").skills, ("reader",))

    def test_timeout_gives_an_actionable_message_without_cli_internals(self):
        model = CopilotModel.__new__(CopilotModel)
        model.model, model.command, model.timeout = "mai-code-2", ["copilot"], 180
        model.cwd = model.env = None
        with patch("sdlc_team.providers.subprocess.run", side_effect=TimeoutExpired(["private-path"], 180)):
            with self.assertRaisesRegex(Blocked, "timed out after 180s waiting for mai-code-2") as error:
                model.complete("Plan", "{}")
        self.assertNotIn("private-path", str(error.exception))

    def test_session_error_invalidates_an_earlier_message_even_on_successful_exit(self):
        output = "\n".join([event("assistant.message", content="{}", model="gpt-6-luna"), event("session.error", message="Quota limit")])
        with self.assertRaisesRegex(Blocked, "Quota limit"):
            copilot_completion(output, "gpt-6-luna")

    def test_explicit_final_answer_wins_over_unphased_messages(self):
        final = json.dumps({"type": "assistant.message", "data": {"phase": "final_answer",
                            "content": "one\u2028two", "model": "pinned"}}, ensure_ascii=False)
        output = final + "\n" + event("assistant.message", content="ignored")
        self.assertEqual(copilot_completion(output, "pinned"), Completion("one\u2028two", "pinned"))

    def test_conflicting_final_answer_model_cannot_pass_a_pinned_call(self):
        output = "\n".join([event("assistant.message", phase="final_answer", content="{}", model="other"),
                            event("model.call_final_result", model="pinned")])
        with self.assertRaisesRegex(Blocked, "final answer reported"):
            copilot_completion(output, "pinned")

    def test_ambiguous_json_answers_are_rejected(self):
        with self.assertRaisesRegex(Blocked, "Duplicate JSON field"):
            json_reply('{"edits":[{"path":"one","path":"two"}]}')
        with self.assertRaises(ValueError):
            json_reply('```json\n{"first":1}\n```\n```json\n{"second":2}\n```')
        self.assertEqual(json_reply('Answer follows.\n```json\n{"one":1}\n```'), {"one": 1})

    def test_returns_final_answer_and_the_completed_model(self):
        output = "\n".join([
            event("session.start", selectedModel="gpt-6-luna"),
            event("assistant.message", phase="commentary", content="I will investigate."),
            event("assistant.message", phase="final_answer", content="{}", model="gpt-6-luna"),
            event("model.call_final_result", model="gpt-6-luna", isByok=False),
        ])
        self.assertEqual(copilot_completion(output, "gpt-6-luna"), Completion("{}", "gpt-6-luna"))
        with self.assertRaises(Blocked):
            copilot_completion(event("model.call_final_result", model="other") + "\n" + output, "gpt-6-luna")

    def test_pinned_model_refuses_a_different_reported_model(self):
        output = "\n".join([
            event("assistant.message", phase="final_answer", content="{}", model="mai-code-2-flash"),
            event("model.call_final_result", model="gpt-6-luna", isByok=False),
        ])
        with self.assertRaisesRegex(Blocked, "requested 'mai-code-2-flash', but reported 'gpt-6-luna'"):
            copilot_completion(output, "mai-code-2-flash")

    def test_subscription_mode_rejects_byok(self):
        with self.assertRaisesRegex(Blocked, "custom provider"):
            copilot_completion(event("model.call_final_result", model="local/qwen", isByok=True), "gpt-6-luna")

    def test_unavailable_model_reports_the_cli_error(self):
        model = CopilotModel.__new__(CopilotModel)
        model.model = "gpt-6-luna"
        model.command = ["copilot"]
        model.cwd = model.env = None
        model.timeout = 5
        output = "\n".join([
            event("session.error", message='Model "mai-code-2" is not available.'),
            event("session.shutdown", other="Raw telemetry"),
        ])
        with patch("sdlc_team.providers.subprocess.run", return_value=CompletedProcess([], 1, output, "")) as run:
            with self.assertRaises(Blocked) as error:
                model.complete("Review", "{}", model="mai-code-2")
        self.assertEqual(str(error.exception), 'Copilot CLI exited 1. Model "mai-code-2" is not available.')
        self.assertEqual(run.call_args.args[0], ["copilot", "--model=mai-code-2"])
