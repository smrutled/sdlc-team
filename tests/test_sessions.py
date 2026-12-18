import json
import subprocess
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from sdlc_team.common import Blocked, read_json, write_json
from sdlc_team.dashboard import snapshot
from sdlc_team.providers import CopilotModel, copilot_completion
from sdlc_team.report import run_report
from sdlc_team.sessions import local_sessions
from sdlc_team.workflow import Workflow


def event(kind, **data):
    return json.dumps({"type": kind, "data": data})


class SessionTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp).resolve()
        self.run = self.root / "20261201-121314-abc01234-0002"
        self.run.mkdir()
        self.flow = Workflow(self.root, self.run, {"goal": "Private goal"}, 2, 0, "copilot", "gpt-6-luna")
        self.enterContext(patch("sdlc_team.providers.find_copilot", return_value="copilot.exe"))
        self.enterContext(patch("sdlc_team.sessions.find_copilot", return_value="copilot.exe"))
        args = Namespace(model="gpt-6-luna", copilot_exe="copilot.exe", model_timeout=20, copilot_home=None)
        self.flow.provider = CopilotModel(args, self.run)
        self.calls = self.enterContext(patch("subprocess.run", side_effect=self.reply))
        self.entries = []

    def reply(self, cmd, **kwargs):
        if cmd[1] == "sessions":
            self.assertIn("--local", cmd)
            self.assertEqual(cmd[cmd.index("--cwd")+1], str(self.run / "copilot"))
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"sessions": self.entries}))
        self.assertFalse(any(s.startswith(("--session-id", "--resume", "--continue")) for s in cmd))
        sid = str(uuid4())
        name = next(s[7:] for s in cmd if s.startswith("--name="))
        self.entries.append({"name": name, "cwd": str(kwargs["cwd"]), "source": "local", "resumeId": sid})
        output = "\n".join([event("session.start", sessionId=sid),
                            event("assistant.message", model="gpt-6-luna", content="invalid" if len(self.entries)==1 else "{}")])
        return subprocess.CompletedProcess(cmd, 0, output, "")

    def test_distinct_retries_are_matched_locally_without_exposing_history(self):
        self.flow.ask("checker", "review-1", {"text": "private request"}, lambda x: x)
        self.assertEqual(len(self.entries), 2)
        self.assertNotEqual(self.entries[0]["name"], self.entries[1]["name"])
        rows = local_sessions(self.run)
        self.assertEqual([row["accepted"] for row in rows], [False, True])
        self.assertEqual([row["session_id"] for row in rows], [e["resumeId"] for e in self.entries])
        self.assertNotIn("private", json.dumps(rows))
        for result in (snapshot(self.root)["selected"], run_report(self.run)):
            self.assertEqual(len(result["sessions"]), 2)
            self.assertNotIn("session_id", json.dumps(result))
        self.entries[0]["cwd"] = str(self.root)
        self.entries[1]["source"] = "remote"
        self.assertTrue(all(not r["available"] and "session_id" not in r for r in local_sessions(self.run)))
        path = self.run / "model-review-1-2.json"
        write_json(path, {**read_json(path), "session_id": str(uuid4())})
        with self.assertRaisesRegex(Blocked, "disagree"):
            local_sessions(self.run)

    def test_older_runs_do_not_search_session_history(self):
        self.assertEqual(local_sessions(self.run), [])
        self.calls.assert_not_called()

    def test_reject_reused_or_ambiguous_session_events(self):
        start = event("session.start", sessionId=str(uuid4()))
        for invalid in [start, event("session.resume"), event("session.start", sessionId="invalid")]:
            with self.assertRaises(Blocked):
                copilot_completion("\n".join([start, invalid, event("assistant.message", content="{}")]), "gpt-6-luna")
