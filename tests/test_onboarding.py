import io
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from examples.create_demo import create_demo
from sdlc_team.__main__ import main
from sdlc_team.common import Blocked, read_json, write_json
from sdlc_team.doctor import doctor
from sdlc_team.repository import git
from sdlc_team.settings import default_runs, default_settings, read_settings
from sdlc_team.setup_wizard import setup_wizard, start_chat


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.getenv("SDLC_TEST_TMP"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        # Avoid clearing and restoring unrelated Windows process variables with empty values.
        self.enterContext(patch.object(os, "environ", {**os.environ,
            "SDLC_TEAM_DATA": str(self.root / "Per user"),
        }))
        self.settings = default_settings()
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch("sdlc_team.doctor.find_copilot", return_value="copilot.exe"))
        self.enterContext(patch("sdlc_team.doctor.discovered_tools", return_value={}))

    def project(self):
        self.repo = self.root / "Confidential Project"
        create_demo(self.repo)
        (self.repo / "App.csproj").touch()
        (self.repo / "native.cpp").touch()
        git(self.repo, "add", "App.csproj", "native.cpp")
        git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "Fixture")
        self.profile = self.repo / ".sdlc" / "project.json"
        self.profile.parent.mkdir()
        write_json(self.profile, {"checks": [{"name": "Private check", "argv": ["{python}", "never-run.py"],
                                             "env": {"PRIVATE": "do-not-print"}}]})

    def setup(self, *answers):
        with patch("builtins.input", side_effect=answers):
            return setup_wizard(self.settings)

    def test_first_enter_makes_no_changes_or_model_requests(self):
        with (patch("sdlc_team.setup_wizard.subprocess.run") as run,
              patch("sdlc_team.setup_wizard.copilot_models") as catalog):
            self.assertEqual(self.setup(""), 0)
            run.assert_not_called()
            catalog.assert_not_called()
        self.assertFalse(self.settings.parent.exists())
        self.assertIn("Help me get started", self.output.getvalue())

    def test_native_plan_review_helper_is_consistent_and_has_no_tools(self):
        root = Path(__file__).resolve().parents[1]
        filename = "agents/sdlc-plan-review.agent.md"
        profile = (root / "com.github.copilot" / filename).read_text(encoding="utf-8")
        self.assertEqual(profile, (root / ".github" / filename).read_text(encoding="utf-8"))
        header = profile.split("---")[1].splitlines()
        self.assertIn("tools: []", header)
        self.assertIn("user-invocable: false", header)
        self.assertIn("sdlc-plan-review", (root / "skills/sdlc-status/SKILL.md").read_text(encoding="utf-8"))

    def test_repo_agent_links_to_bundled_intake_and_skills(self):
        root = Path(__file__).resolve().parents[1]
        agent = root / ".github/agents/sdlc-team.agent.md"
        body = agent.read_text(encoding="utf-8")
        self.assertIn("name: SDLC Team", body)
        links = {(agent.parent / path).resolve() for path in re.findall(r"\]\(([^)]+)\)", body)}
        self.assertIn(root / "com.github.copilot/agents/sdlc-intake.agent.md", links)
        for name in ("sdlc-run", "sdlc-status", "sdlc-handoff"):
            self.assertIn(root / "skills" / name / "SKILL.md", links)
        self.assertTrue(all(link.is_file() for link in links))

    @unittest.skipUnless(os.name == "nt", "Windows command scripts")
    def test_windows_shortcuts_load_from_a_path_with_spaces_without_settings(self):
        source = Path(__file__).resolve().parents[1]
        repo = self.root / "R&D Team"
        shutil.copytree(source / "sdlc_team", repo / "sdlc_team", ignore=shutil.ignore_patterns("__pycache__"))
        (repo / "tools").mkdir()
        shutil.copy2(source / "tools/run-python.cmd", repo / "tools")
        for script, command in (("Start SDLC Team.cmd", "chat"), ("Setup SDLC Team.cmd", "setup"),
                                ("SDLC Dashboard.cmd", "dashboard")):
            shutil.copy2(source / script, repo)
            result = subprocess.run(["cmd.exe", "/d", "/c", "call", str(repo / script), "--help"], cwd=self.root,
                                    input="\n", text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(f" {command} ", result.stdout)
        self.assertFalse((repo / ".sdlc-settings.local.json").exists())
        self.assertFalse((repo / ".sdlc-runs").exists())

    def test_doctor_detects_native_and_managed_projects_without_disclosing_inputs(self):
        self.project()
        self.assertEqual(doctor(self.settings, self.repo), 0)
        message = self.output.getvalue()
        self.assertIn("C++, C#", message)
        self.assertIn("None were run", message)
        for private in (str(self.root), "Confidential", "Private check", "do-not-print", "never-run.py"):
            self.assertNotIn(private, message)
        self.assertFalse(default_runs().exists())

    def test_missing_tools_and_bad_profile_produce_actionable_codes(self):
        self.project()
        write_json(self.profile, {"checks": [{"name": "Build", "argv": ["{msbuild}"]}]})
        self.assertEqual(doctor(self.settings, self.repo), 2)
        self.assertIn("FIX TOOLS", self.output.getvalue())
        write_json(self.profile, {"checks": "private-format-error"})
        self.assertEqual(doctor(self.settings, self.repo), 2)
        self.assertIn("FIX PROFILE", self.output.getvalue())
        self.assertNotIn("private-format-error", self.output.getvalue())

    def test_unavailable_cli_or_settings_give_codes_without_private_details(self):
        self.settings.parent.mkdir()
        self.settings.write_text("not JSON", encoding="utf-8")
        with patch("sdlc_team.doctor.find_copilot", return_value=None):
            self.assertEqual(doctor(self.settings), 2)
        text = self.output.getvalue()
        self.assertIn("FIX CLI", text)
        self.assertIn("FIX SETTINGS", text)
        self.assertNotIn(str(self.root), text)
        self.assertNotIn("not JSON", text)

    def test_remember_preserves_models_and_does_not_assume_a_profile_is_approved(self):
        self.project()
        self.settings.parent.mkdir()
        write_json(self.settings, {"provider": "copilot", "model": "mai-code-2"})
        self.assertEqual(self.setup("2", f'"{self.repo}"', "", ""), 0)
        self.assertEqual(read_settings(self.settings), {
            "repo": str(self.repo), "provider": "copilot", "model": "mai-code-2",
        })

    def test_changed_saved_checks_block_cli_before_any_run_even_from_subdirectory(self):
        self.project()
        self.assertEqual(self.setup("2", str(self.repo), "y", ""), 0)
        saved = read_settings(self.settings)
        self.assertIn("project_profile_sha256", saved)
        profile = read_json(self.profile)
        profile["checks"][0]["env"]["PRIVATE"] = "changed"
        write_json(self.profile, profile)
        self.assertEqual(doctor(self.settings), 2)
        self.assertIn("FIX CHANGED", self.output.getvalue())
        with patch("sys.argv", ["sdlc_team", "run", "--settings", str(self.settings), "--plan-only",
                                "--repo", str(self.profile.parent), "--project-profile", str(self.profile),
                                "--ticket-md", "unused.md"]), redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(main(), 2)
        self.assertIn("profile changed", errors.getvalue())
        self.assertFalse(default_runs().exists())
        with self.assertRaisesRegex(Blocked, "Existing settings kept"):
            self.setup("2", "", "n")
        self.assertEqual(read_settings(self.settings), saved)
        self.assertEqual(self.setup("2", "", "y", ""), 0)
        self.assertNotEqual(read_settings(self.settings)["project_profile_sha256"], saved["project_profile_sha256"])

    def test_start_chat_uses_subscription_and_preserves_approval_prompts(self):
        with (patch.dict(os.environ, {"COPILOT_ALLOW_ALL": "true", "COPILOT_PROVIDER": "other",
                                     "COPILOT_SKILLS_DIRS": "approved-skills"}),
              patch("sdlc_team.setup_wizard.find_copilot", return_value="copilot.exe"),
              patch("sdlc_team.setup_wizard.subprocess.run") as run):
            run.return_value.returncode = 0
            self.assertEqual(start_chat(self.settings), 0)
            args = run.call_args.args[0]
            env = run.call_args.kwargs["env"]
            self.assertIn("sdlc-team:sdlc-intake", args)
            self.assertIn("--model=gpt-6-luna", args)
            self.assertIn("SDLC_TEAM_CHIEF", env)
            self.assertIn("--sync-session=off", args)
            self.assertNotIn("--add-dir", args)
            self.assertEqual(env["COPILOT_ALLOW_ALL"], "false")
            self.assertNotIn("COPILOT_PROVIDER", env)
            self.assertEqual(env["COPILOT_SKILLS_DIRS"], "approved-skills")
            self.assertEqual(env["SDLC_TEAM_SETTINGS"], str(self.settings))
            self.assertEqual(os.environ["COPILOT_ALLOW_ALL"], "true")

    def test_chat_grants_project_trust_only_for_explicit_saved_checkout(self):
        self.settings.parent.mkdir(exist_ok=True)
        write_json(self.settings, {"provider": "copilot", "repo": str(self.root)})
        with (patch("sdlc_team.setup_wizard.find_copilot", return_value="copilot.exe"),
              patch("sdlc_team.setup_wizard.project_root", return_value=self.root),
              patch("sdlc_team.setup_wizard.subprocess.run") as run):
            start_chat(self.settings)
            self.assertNotIn("--add-dir", run.call_args.args[0])
            start_chat(self.settings, trust_project=True)
            self.assertEqual(run.call_args.args[0][-2:], ["--add-dir", str(self.root)])
            self.assertNotIn("--allow-all", run.call_args.args[0])

    def test_data_root_is_per_user_and_shared_by_setup_run_and_recent(self):
        self.assertEqual(self.settings.parent, default_runs().parent)
        run = default_runs() / "example"
        run.mkdir(parents=True)
        write_json(run / "board.json", {"status": "planned", "branch": "test", "tickets": {}})
        with patch("sys.argv", ["sdlc_team", "recent"]):
            self.assertEqual(main(), 0)
        self.assertIn("planned", self.output.getvalue())
        os.environ["SDLC_TEAM_DATA"] = "relative"
        with self.assertRaisesRegex(Blocked, "absolute"):
            default_settings()
