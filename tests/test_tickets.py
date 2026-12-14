import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from sdlc_team.__main__ import main
from sdlc_team.checks import _scrub_env
from sdlc_team.common import Blocked, read_json, write_json
from sdlc_team.job import load_job, normalize_ticket, read_ticket_markdown
from sdlc_team.report import recent_runs


class TicketTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=os.getenv("SDLC_TEST_TMP"))
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_flat_numbered_issue_and_raw_content_export(self):
        body = "## Acceptance criteria\n- Save the draft"
        for item in ({"id": 9000, "number": 42, "title": "Save", "body": body},
                     {"id": 42, "title": "Save", "content": {"raw": body}},
                     {"index": 42, "title": "Save", "body": body},
                     {"iid": 42, "title": "Save", "description": body}):
            ticket, criteria = normalize_ticket({**item, "checks": ["untrusted"], "write_paths": ["**"]})
            self.assertEqual(ticket, {"ticket_id": "42", "title": "Save", "description": body})
            self.assertEqual(criteria, ["Save the draft"])

    def test_nested_rich_text_uses_the_external_key_and_keeps_code_out_of_criteria(self):
        def text(value):
            return {"type": "text", "text": value}
        document = {"type": "doc", "version": 1, "content": [
            {"type": "heading", "content": [text("Acceptance criteria")]},
            {"type": "bulletList", "content": [{"type": "listItem", "content": [
                {"type": "paragraph", "content": [text("A draft "), text("survives restart")]}]}]},
            {"type": "codeBlock", "content": [text("- Never a criterion")]},
        ]}
        data = {"key": "work-9", "id": "10007", "fields": {"summary": "Save", "description": document}}
        ticket, criteria = normalize_ticket(data)
        self.assertEqual(ticket["ticket_id"], "work-9")
        self.assertEqual(criteria, ["A draft survives restart"])
        document["content"].append({"type": "unknown"})
        with self.assertRaisesRegex(Blocked, "Markdown"):
            normalize_ticket(data)

    def test_markdown_id_optional_and_never_used_to_select_checks(self):
        path = self.root / "draft.md"
        for heading, expected in [("Save drafts", None), ("[team/app#42] Save drafts", "team/app#42"),
                                  ("#42 Save drafts", "#42"), ("[Case 2: Old] Save drafts", "Case 2: Old")]:
            path.write_text(f"# {heading}\n## Acceptance criteria\n- Test it", encoding="utf-8")
            ticket, criteria = read_ticket_markdown(path)
            self.assertEqual(ticket.get("ticket_id"), expected)
            self.assertEqual(ticket["title"], "Save drafts")
            self.assertEqual(criteria, ["Test it"])
        job = self.root / "job.json"
        write_json(job, {"ticket_id": "different"})
        with self.assertRaisesRegex(Blocked, "disagree"):
            load_job(job, ticket_markdown=path)
        for bad in ("bad\nid", True, 4.5, {}):
            with self.assertRaises(Blocked):
                normalize_ticket({"id": bad, "title": "Title"})

    def test_source_separates_repeated_ticket_numbers(self):
        for source in ("internal/app", "external/app"):
            folder = self.root / source.split("/")[0]
            folder.mkdir()
            write_json(folder / "board.json", {"branch": "work", "status": "planned", "tickets": {},
                                               "ticket_source": source, "ticket_id": "42"})
        self.assertEqual(len(recent_runs(self.root, "42")), 2)
        row, = recent_runs(self.root, "42", "internal/app")
        self.assertEqual(row["ticket_source"], "internal/app")

    def test_mcp_integer_read_validates_identity_and_discards_unrelated_fields(self):
        config, args, result = (self.root / name for name in ("config.json", "args.json", "out.json"))
        write_json(config, {"mcpServers": {"test": {"command": "unused"}}})
        write_json(args, {"owner": "team", "repo": "app", "method": "get"})
        data = {"number": 42, "id": 101, "title": "Search", "body": "## Acceptance criteria\n- Find",
                "user": "private", "target_branch": "untrusted"}
        response = SimpleNamespace(isError=False, structuredContent=None,
                                   content=[SimpleNamespace(type="text", text=json.dumps(data))])
        read = AsyncMock(return_value=response)
        argv = ["sdlc_team", "mcp-ticket", "--config", str(config), "--server", "test",
                "--tool", "issue_read", "--arguments", str(args), "--id-arg", "issue_number",
                "--id-type", "integer", "--output", str(result), "--ticket-id"]
        with patch("sdlc_team.mcp_intake.access_mcp", read):
            with patch("sys.argv", argv + ["43"]), redirect_stderr(io.StringIO()):
                self.assertEqual(main(), 2)
            self.assertFalse(result.exists())
            with patch("sys.argv", argv + ["42"]):
                self.assertEqual(main(), 0)
        self.assertEqual(read.await_args.args[2]["issue_number"], 42)
        self.assertEqual(read_json(result), {"ticket_source": "test/team/app", "ticket_id": "42", "title": "Search",
                                             "description": data["body"], "acceptance": ["Find"]})
        self.assertNotIn("untrusted", result.read_text())

    def test_ticket_file_cli_without_a_tracker(self):
        from examples.create_demo import create_demo
        from sdlc_team.repository import git
        repo = self.root / "source"
        create_demo(repo, git=git)
        settings = self.root / "settings.json"
        write_json(settings, {"provider": "copilot"})
        profile = self.root / "profile.json"
        write_json(profile, {"checks": [{"name": "Unit", "argv": ["{python}", "-m", "unittest"]}]})
        runs = self.root / "runs"
        task = {"id": "change", "role": "feature-dev", "title": "Change", "acceptance": ["Pass"],
                "read": [], "write": ["numbers_tool.py"], "depends_on": [], "covers": [1]}
        for filename in ("request.md", "request.json"):
            path = self.root / filename
            if path.suffix == ".md":
                path.write_text("# Change\n## Acceptance criteria\n- Pass")
            else:
                write_json(path, {"ticket_id": "company/app#23", "title": "Change", "acceptance": ["Pass"]})
            argv = ["sdlc_team", "run", "--settings", str(settings), "--ticket", str(path), "--repo", str(repo),
                    "--project-profile", str(profile), "--runs", str(runs), "--plan-only"]
            with patch("sys.argv", argv), patch("sdlc_team.__main__.CopilotModel") as model, redirect_stdout(io.StringIO()):
                model.return_value.complete.return_value = json.dumps({"tasks": [task]})
                self.assertEqual(main(), 0)
        rows = recent_runs(runs)
        self.assertEqual({r["ticket_id"] for r in rows}, {None, "company/app#23"})
        for row in rows:
            board = read_json(Path(row["run"]) / "board.json")
            self.assertEqual(board["status"], "planned")
            self.assertNotIn("company", board["branch"])

    def test_inherited_tracker_secrets_do_not_reach_builds(self):
        env = _scrub_env({"EXAMPLE_ACCESS_TOKEN": "test", "another_api_key": "test",
                          "TRACKER_PASSWORD": "test", "BUILD_NAME": "CI"})
        self.assertNotIn("test", env.values())
        self.assertEqual(env["BUILD_NAME"], "CI")
