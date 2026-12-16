import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from sdlc_team.common import write_json
from sdlc_team.dashboard import Dashboard, snapshot


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def board(self, name, stamp=100, **data):
        path = self.root / name / "board.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, {"status": "planning", "tickets": {}, **data})
        os.utime(path, (stamp, stamp))
        return path

    def test_live_default_follows_updates_and_pinned_run_survives_list_cutoff(self):
        self.assertEqual(snapshot(self.root)["runs"], [])
        path = self.board("sample/run1")
        write_json(path.with_name("plan.json"), {"job": {"goal": "Existing run"}})
        first = snapshot(self.root)["selected"]
        self.assertEqual((first["group"], first["goal"]), ("sample", "Existing run"))
        for i in range(31):
            self.board(f"run{i}", stamp=200+i)
        data = snapshot(self.root)
        self.assertEqual(len(data["runs"]), 30)
        self.assertEqual(data["selected"]["run"], "run30")
        self.assertEqual(snapshot(self.root, first["id"])["selected"], first)
        self.board("sample/run1", 500, status="implementing")
        self.assertEqual(snapshot(self.root)["selected"]["status"], "implementing")
        path.unlink()
        self.assertIsNone(snapshot(self.root, first["id"])["selected"])

    def test_damaged_and_conflicting_boards_do_not_report_a_false_plan(self):
        self.board("bad", stamp=900).write_text("{")
        self.board("conflict", stamp=800, status="planned", tickets={"x": {"state": "done"}})
        self.board("conflict2", stamp=700, status="planned", attempts=[{}])
        self.board("conflict3", stamp=50, status="planned", baseline={})
        self.board("group/subgroup/deep", stamp=950)
        self.board("legit", status="planned", planned_checks=["Build"])
        data = snapshot(self.root)
        self.assertEqual(data["skipped"], 4)
        self.assertEqual(data["selected"]["checks"], ["Build"])
        self.assertEqual(data["selected"]["rounds"], [])
        self.assertEqual(len(data["runs"]), 1)

    def test_batch_dashboard_includes_queued_items_beyond_recent_cutoff(self):
        for n in range(1, 38):
            self.board(f"batch/run{n}", stamp=500+n, status="queued",
                       issues=[{"title": f"Task {n}", "ticket_id": str(n), "description": "private"}],
                       batch={"id": "batch", "phase": "execute", "team": None, "number": n, "overlaps": []})
        data = snapshot(self.root)
        self.assertEqual(len(data["runs"]), 30)
        peers = data["selected"]["peers"]
        self.assertEqual([p["batch"]["number"] for p in peers], list(range(1, 38)))
        self.assertNotIn("private", json.dumps(peers))
        self.assertEqual(snapshot(self.root, peers[0]["id"])["selected"]["ticket_id"], "")
        self.assertEqual(snapshot(self.root, peers[0]["id"])["selected"]["batch"]["number"], 1)

    def test_activity_only_shares_display_fields_and_work_in_progress(self):
        self.board("run", status="implementing", started_at=12000,
                   tickets={"a": {"title": "Handle zero", "state": "working"}},
                   activity=[{"at": 12300, "kind": "task", "name": "a", "state": "working", "payload": "private"},
                             {"at": 12300, "kind": "other", "state": "private"}])
        data = snapshot(self.root)
        self.assertNotIn("private", json.dumps(data))
        run = data["selected"]
        self.assertEqual(run["current"], "Handle zero")
        self.assertEqual(run["started"], 12000)
        self.assertEqual(run["activity"], [{"at": 12300, "kind": "task", "name": "a", "state": "working"}])

    def test_transient_file_locks_do_not_interrupt_revision_scans(self):
        self.board("locked")
        with Dashboard(self.root) as server:
            with patch("sdlc_team.dashboard._folders", return_value=[self.root / "locked"]), \
                    patch.object(Path, "stat", side_effect=PermissionError("temporary lock")):
                self.assertEqual(server.revision(), {})
            server._next_scan = 0
            self.assertIn(self.root / "locked", server.revision())

    def test_local_event_stream_notifies_changes_without_sending_run_content(self):
        with Dashboard(self.root) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                connection = http.client.HTTPConnection(server.host, timeout=5)
                connection.request("GET", server.prefix+"events", headers={"Accept": "text/event-stream"})
                with connection.getresponse() as response:
                    self.assertEqual(response.getheader("Content-Type"), "text/event-stream")
                    for change in ("initial", "created", "updated", "deleted"):
                        if change == "created":
                            path = self.board("secret-project")
                        elif change == "updated":
                            self.board("secret-project", stamp=101, goal="private data")
                        elif change == "deleted":
                            path.unlink()
                        self.assertEqual(response.readline(), b"data: changed\n")
                        self.assertEqual(response.readline(), b"\n")
                    server.shutdown()
                    self.assertEqual(response.readline(), b"")
                connection.close()
            finally:
                server.shutdown()

    def test_only_project_selected_metadata_and_distinguish_baseline_and_retries(self):
        self.board("run", status="blocked", blocked_during="verifying", error="Could not build",
                   role_models={"feature-dev": "requested"}, tickets={
                       "f": {"role": "feature-dev", "state": "review", "depends_on": ["g"]}},
                   baseline={"checks": [{"name": "CTest", "status": "expected_failure",
                                          "tests": {"passed": ["first"], "failed": ["second"]}}]},
                   attempts=[{"checks": [{"name": "QA", "status": "fail", "argv": ["private"],
                                          "log": "../private", "output": "private",
                                          "qa_results": [{"id": "case1", "matched": False, "actual": "private"}]}],
                              "mutations": [{"name": "skip", "status": "survived", "source": "private"}]}],
                   in_progress={"attempt": 2, "checks": [{"name": "Build", "status": "pass", "exit_code": 0,
                                                          "log": "proof-2/check-1.log"}],
                                "current": "CTest", "interrupted": True})
        data = snapshot(self.root)
        self.assertNotIn("private", json.dumps(data))
        run = data["selected"]
        self.assertEqual(run["blocked_during"], "verifying")
        self.assertEqual(run["tickets"][0]["model"], "requested")
        baseline, previous, active = run["rounds"]
        self.assertEqual(baseline["checks"][0]["failed_names"], ["second"])
        self.assertEqual(previous["checks"][0]["qa_failed"], ["case1"])
        self.assertEqual(previous["mutations"][0]["status"], "survived")
        self.assertEqual(active["checks"][0]["log"], "proof-2/check-1.log")
        self.assertEqual(active["current"], "CTest")
        self.assertTrue(active["interrupted"])

    @patch("sdlc_team.dashboard.run_report")
    def test_loopback_only_no_raw_files_and_rechecks_only_on_request(self, report):
        board = self.board("run", status="verifying")
        server = Dashboard(self.root)
        self.addCleanup(server.server_close)
        self.assertEqual(server.server_address[0], "127.0.0.1")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        def request(route, expected=200, method="GET", headers=None):
            connection = http.client.HTTPConnection(server.host, timeout=5)
            try:
                connection.request(method, route, headers=headers or {})
                response = connection.getresponse()
                self.assertEqual(response.status, expected)
                if expected == 200:
                    self.assertEqual(response.getheader("Cache-Control"), "no-store")
                    self.assertIn("frame-ancestors 'none'", response.getheader("Content-Security-Policy"))
                    self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
                return response.read()
            finally:
                connection.close()

        prefix = server.prefix
        for asset in ("", "dashboard.css", "dashboard.js"):
            self.assertTrue(request(prefix + asset))
        for route in ("/", "/state", prefix+"../run/board.json", prefix+"board.json", prefix+"state/run"):
            request(route, 404)
        request(prefix+"state", 404, headers={"Host": "example.org"})
        request(prefix+"state", 404, headers={"Sec-Fetch-Site": "cross-site"})
        request(prefix+"events", 404, headers={"Accept": "text/event-stream", "Sec-Fetch-Site": "cross-site"})
        request(prefix+"events", 404)
        request(prefix+"state", 501, method="POST")
        key = json.loads(request(prefix+"state"))["selected"]["id"]
        verify = prefix+"evidence/"+key
        self.assertFalse(json.loads(request(verify))["verified"])
        self.board("run", status="ready_for_human_review", candidate="abc")
        self.assertEqual(json.loads(request(prefix+"state/"+key))["selected"]["candidate"], "abc")
        report.assert_not_called()
        report.return_value = {"candidate": "abc", "evidence_checked": True, "reviewer_assessments": ["private"]}
        response = request(verify)
        report.assert_called_once_with(board.parent)
        self.assertNotIn(b"private", response)
        self.assertTrue(json.loads(response)["verified"])
        self.assertNotIn(b'"diff"', response)
        changes = prefix+"changes/"+key
        request(changes, 404, headers={"Sec-Fetch-Site": "cross-site"})
        request(prefix+"changes/../candidate.diff", 404)
        report.return_value.update(diff="+new code", evidence_checked=False)
        self.assertEqual(json.loads(request(changes)), {"verified": False})
        report.return_value.update(evidence_checked=True, candidate="different")
        self.assertEqual(json.loads(request(changes)), {"verified": False})
        report.return_value.update(candidate="abc")
        change = json.loads(request(changes))
        self.assertEqual(change["diff"], "+new code")
        self.assertNotIn("reviewer_assessments", change)
        report.assert_called_with(board.parent, include_diff=True)
