import io
import os
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from sdlc_team.common import Blocked, read_json, write_json
from sdlc_team.settings import apply_settings, read_settings
from sdlc_team.setup_wizard import setup_wizard


class SetupWizardTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.getenv("SDLC_TEST_TMP"))
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.settings = self.root / "test.local.json"
        self.output = io.StringIO()
        self.enterContext(patch("sdlc_team.setup_wizard.discovered_tools", return_value={}))
        self.enterContext(patch("sdlc_team.setup_wizard.work_only", return_value=False))
        self.enterContext(patch("sdlc_team.settings.work_only", return_value=False))

    def run_wizard(self, answers):
        with patch("builtins.input", side_effect=answers), redirect_stdout(self.output):
            return setup_wizard(self.settings, advanced=True)

    def test_local_model_selection_saves_settings_and_offers_a_sample(self):
        with (patch("sdlc_team.setup_wizard.local_model_ids", return_value=["one", "two"]) as models,
              patch("sdlc_team.setup_wizard.sample_plan", return_value=0) as sample):
            self.assertEqual(self.run_wizard([
                "bad choice", "2", "http://model-host:8888/v1/", "2", "n", "2", "y", "y",
            ]), 0)
        self.assertEqual(read_settings(self.settings), {
            "provider": "local", "endpoint": "http://model-host:8888/v1", "model": "two",
        })
        models.assert_called_once_with("http://model-host:8888/v1")
        sample.assert_called_once_with(self.settings)
        self.assertIn("This computer", self.output.getvalue())

    def test_copilot_setup_accepts_explicit_executable_and_can_skip_sign_in(self):
        executable = self.root / "Tools Folder" / "copilot.exe"
        with (patch("sdlc_team.setup_wizard.find_copilot", side_effect=[None, None, str(executable)]),
              patch("sdlc_team.setup_wizard.subprocess.run") as run):
            self.assertEqual(self.run_wizard(["1", f'"{executable}"', "n", "1", "n", "1", "n", "y", "n"]), 0)
        self.assertEqual(read_settings(self.settings), {"provider": "copilot", "copilot_exe": str(executable)})
        run.assert_not_called()

    def test_copilot_setup_saves_the_chosen_role_preset(self):
        with patch("sdlc_team.setup_wizard.find_copilot", return_value="copilot.exe"):
            self.assertEqual(self.run_wizard(["1", "n", "2", "n", "1", "n", "y", "n"]), 0)
            models = read_settings(self.settings)["role_models"]
            self.assertEqual(models["chief"], "gpt-6-luna")
            self.assertEqual(models["feature-dev"], "mai-code-2-flash")
            self.assertEqual(models["checker"], "gpt-6-luna")
            self.assertEqual(self.run_wizard(["1", "n", "3", "n", "1", "n", "y", "n"]), 0)
            self.assertEqual(read_settings(self.settings)["role_models"]["checker"], "claude-haiku-5.5")
            self.assertEqual(self.run_wizard(["1", "n", "", "n", "1", "n", "y", "n"]), 0)
            self.assertEqual(read_settings(self.settings)["role_models"]["checker"], "claude-haiku-5.5")

    def test_copilot_setup_selects_any_catalog_model_or_the_team_default(self):
        available = {"mai-code-2": "MAI Code 2", "gemini-4-neon": "Gemini 4 Neon", "another-model": "Another Model"}
        with (patch("sdlc_team.setup_wizard.find_copilot", return_value="copilot.exe"),
              patch("sdlc_team.setup_wizard.copilot_models", return_value=available) as models):
            self.assertEqual(self.run_wizard([
                "1", "n", "4", "2", "", "4", "0", "0", "", "1", "4", "n", "1", "n", "y", "n",
            ]), 0)
        saved = read_settings(self.settings)
        self.assertEqual(saved["model"], "mai-code-2")
        self.assertEqual(saved["role_models"], {
            "chief": "mai-code-2", "feature-dev": "another-model", "checker": "gemini-4-neon", "repair": "auto",
            "qa": "another-model",
        })
        models.assert_called_once_with("copilot.exe")

    def test_no_provider_defaults_to_subscription(self):
        args = Namespace(settings=None, provider=None, endpoint=None, model=None, copilot_exe=None,
                         repo=self.root, project_profile=None)
        apply_settings(args)
        self.assertEqual((args.provider, args.copilot_exe, args.endpoints), ("copilot", "copilot", []))

    def test_keep_assignments_preserves_reasoning_efforts(self):
        saved = {"provider": "copilot", "model": "mai-code-2", "reasoning_effort": "medium",
                 "role_reasoning_effort": {"checker": "high"}}
        write_json(self.settings, saved)
        with patch("sdlc_team.setup_wizard.find_copilot", return_value="copilot.exe"):
            self.assertEqual(self.run_wizard(["1", "n", "", "n", "1", "n", "y", "n"]), 0)
        self.assertEqual(read_settings(self.settings), {**saved, "copilot_exe": "copilot.exe"})

    def test_unavailable_copilot_catalog_returns_to_model_menu(self):
        with (patch("sdlc_team.setup_wizard.find_copilot", return_value="copilot.exe"),
              patch("sdlc_team.setup_wizard.copilot_models", side_effect=Blocked("Check sign-in with /model."))):
            self.assertEqual(self.run_wizard(["1", "n", "4", "1", "n", "1", "n", "y", "n"]), 0)
        self.assertIn("Check sign-in with /model.", self.output.getvalue())
        self.assertNotIn("role_models", read_settings(self.settings))

    def test_copilot_setup_requires_explicit_opt_in_and_save_for_ui_plugins(self):
        results = [CompletedProcess([], 1, "", "Disabled by managed settings."), CompletedProcess([], 0, "", "")]
        with (patch("sdlc_team.setup_wizard.find_copilot", return_value="copilot.exe"),
              patch("sdlc_team.setup_wizard.subprocess.run", side_effect=results) as run):
            self.assertEqual(self.run_wizard(["1", "n", "1", "n", "3", "y", "n"]), 0)
            self.assertEqual(self.run_wizard(["1", "n", "1", "n", "3", "", "y", "n"]), 0)
            run.assert_not_called()
            self.assertEqual(self.run_wizard(["1", "n", "1", "n", "3", "y", "y", "n"]), 0)
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            ["copilot.exe", "plugin", "enable", "browser-use"],
            ["copilot.exe", "plugin", "enable", "computer-use"],
        ])
        self.assertIn("Disabled by managed settings.", self.output.getvalue())
        self.assertIn("Enabled computer-use.", self.output.getvalue())
        self.assertTrue(self.settings.is_file())

    def test_declining_save_keeps_previous_settings(self):
        original = {"provider": "copilot"}
        write_json(self.settings, original)
        with patch("sdlc_team.setup_wizard.find_copilot", return_value=None):
            self.assertEqual(self.run_wizard(["1", "", "1", "n", "1", "n"]), 0)
        self.assertEqual(read_json(self.settings), original)

    def test_provider_and_project_overrides_do_not_inherit_unrelated_defaults(self):
        project = self.root / "original"
        profile = project / ".sdlc" / "project.json"
        write_json(self.settings, {"provider": "local", "endpoint": "http://host/v1", "model": "local-id",
                                   "repo": str(project), "project_profile": str(profile)})
        defaults = Namespace(settings=self.settings, provider=None, endpoint=None, model=None, copilot_exe=None,
                             repo=None, project_profile=None)
        apply_settings(defaults)
        self.assertEqual((defaults.provider, defaults.model, defaults.repo, defaults.project_profile),
                         ("local", "local-id", project, profile))

        other = self.root / "different"
        explicit = Namespace(settings=self.settings, provider="copilot", endpoint=None, model=None, copilot_exe=None,
                             repo=other, project_profile=None)
        apply_settings(explicit)
        self.assertEqual((explicit.provider, explicit.endpoint, explicit.model, explicit.repo, explicit.project_profile),
                         ("copilot", None, None, other, None))

    def test_explicit_roles_override_saved_roles_and_stay_with_the_provider(self):
        write_json(self.settings, {"provider": "copilot", "role_models": {
            "chief": "gpt-6-luna", "checker": "claude-haiku-5.5",
        }})
        args = Namespace(settings=self.settings, provider=None, endpoint=None, model=None, copilot_exe=None,
                         repo=self.root, project_profile=None, role_model=["chief=mai-code-2-flash"])
        apply_settings(args)
        self.assertEqual(args.role_models, {"chief": "mai-code-2-flash", "checker": "claude-haiku-5.5"})
        args.provider = "local"
        args.role_model = []
        apply_settings(args)
        self.assertEqual(args.role_models, {})
        args.provider = "copilot"
        args.role_model = ["checker=custom/qwen"]
        with self.assertRaisesRegex(Blocked, "Copilot subscription model ID"):
            apply_settings(args)
