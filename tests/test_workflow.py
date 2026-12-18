import json
import os
import tempfile
import unittest
from pathlib import Path

from examples.create_demo import create_demo
from sdlc_team.checks import log_excerpt
from sdlc_team.common import Blocked, read_json, repo_path, write_json
from sdlc_team.dashboard import snapshot
from sdlc_team.delivery import record_merge
from sdlc_team.job import load_job
from sdlc_team.protocol import check_test_edits, edits, plan_tasks
from sdlc_team.providers import Completion, TruncatedReply
from sdlc_team.report import recent_runs, run_report
from sdlc_team.repository import Snapshot, git, head
from sdlc_team.workflow import Workflow, export_agents


def ticket(task_id, path, depends_on=(), read=()):
    return {"id": task_id, "role": "feature-dev", "title": f"Update {path}", "acceptance": ["Matches the request"],
            "covers": [1], "depends_on": list(depends_on), "read": list(read), "write": [path]}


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
            if "review" in data or "candidate_files" in data:
                raise AssertionError("Repair should get the check evidence and one copy of the editable files")
            if "AssertionError" not in data["proof"]["checks"][0]["output_excerpt"]:
                raise AssertionError("Repair should receive failure output")
            result = {"summary": "Restore behavior", "edits": [{"op": "replace", "path": "numbers_tool.py",
                      "old": "3 * value", "text": "2 * value"}]}
        elif role.startswith("You are CHECKER"):
            if any(check["exit_code"] != 0 for check in data["proof"]["checks"]):
                raise AssertionError("Independent review should receive a candidate with passing checks")
            result = {"summary": "Reviewed", "verdict": "pass", "findings": [], "coverage": [
                {"criterion": 1, "source": "check:Unittest", "quote": "OK",
                 "explanation": "The existing test suite completed successfully."}
            ]}
            if not self.reviewer_passes:
                del result["coverage"]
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

    def workflow(self, name, model=None, repairs=0, role_models=None, ticket_id=None):
        run_path = self.root / name
        run_path.mkdir()
        job = {"goal": "Test deterministic gates", "acceptance": ["Existing tests pass"], "focus": [],
               "write_paths": ["numbers_tool.py", "text_tool.py"], "target_branch": "main",
               "checks": [{"name": "Unittest", "argv": ["{python}", "-m", "unittest", "discover"], "timeout": 15}]}
        if ticket_id:
            job["ticket_id"] = ticket_id
        workflow = Workflow(self.repo, run_path, job, 2, repairs, "test", "scripted", role_models=role_models)
        workflow.provider = model or ScriptedModel()
        return workflow

    def test_failed_check_then_repair_uses_new_checkout_and_commit(self):
        workflow = self.workflow("repaired", repairs=1)
        workflow.workers = 1
        updates = []
        save = workflow.save

        def capture():
            with workflow._board_lock:
                save()
                updates.append(snapshot(self.root)["selected"])

        workflow.save = capture
        workflow.execute()
        states = [[t["state"] for t in u["tickets"]] for u in updates]
        self.assertIn(["working", "queued"], states)
        self.assertIn(["drafted", "queued"], states)
        self.assertEqual(states[-1], ["done", "done"])
        self.assertIn("reviewing", [u["status"] for u in updates])
        self.assertEqual([u["rounds"][-1]["number"] for u in updates
                          if u["rounds"] and u["rounds"][-1]["current"] == "Unittest"], [1, 2])
        self.assertEqual([r["checks"][0]["status"] for r in updates[-1]["rounds"]], ["fail", "pass"])
        self.assertEqual(updates[-1]["rounds"][-1]["review"], "pass")
        run = workflow.run_dir
        before = read_json(run / "proof-1" / "results.json")
        after = read_json(run / "proof-2" / "results.json")
        self.assertNotEqual(before["commit"], after["commit"])
        self.assertEqual(before["checks"][0]["exit_code"], 1)
        self.assertEqual(after["checks"][0]["exit_code"], 0)
        self.assertEqual(workflow.board["status"], "ready_for_human_review")
        self.assertFalse((run / "review-1.json").exists())
        self.assertEqual(read_json(run / "review-2.json")["verdict"], "pass")
        self.assertIn("review deferred until checks pass", (run / "run-summary.md").read_text(encoding="utf-8"))
        self.assertTrue((run / "handoff.md").is_file())
        git(self.repo, "bundle", "verify", str(run / "candidate.bundle"))
        # Exercise the same handoff with an ordinary bare remote and a nondefault name.
        remote = self.root / "reviews.git"
        git(self.root, "init", "--bare", str(remote))
        git(self.repo, "remote", "add", "reviews", str(remote))
        git(self.repo, "push", "reviews", "HEAD:refs/heads/base")
        handoff = read_json(run / "handoff.json")
        source = "refs/heads/" + handoff["source_branch"]
        git(self.repo, "fetch", str(run / "candidate.bundle"), f"{source}:{source}")
        git(self.repo, "push", "reviews", f"{source}:{source}")
        self.assertEqual(git(remote, "rev-parse", source).decode().strip(), handoff["verified_commit"])
        self.assertEqual(git(remote, "rev-parse", "refs/heads/base").decode().strip(), self.original_commit)
        self.assertEqual(head(self.repo), self.original_commit)
        self.assertEqual(git(self.repo, "status", "--porcelain"), b"")

    def test_recover_repaired_tree_rechecks_everything_and_ignores_working_files(self):
        initial = self.workflow("rejected", ScriptedModel(False, False), repairs=1)
        with self.assertRaisesRegex(Blocked, "review requested changes") as blocked:
            initial.execute()
        initial.block(blocked.exception)
        self.assertEqual(len(initial.board["attempts"]), 2)
        (initial.integration / "numbers_tool.py").write_text("not committed")
        (initial.integration / "untracked.txt").write_text("ignore")
        retry = self.workflow("recovered")
        retry.execute(resume=initial.run_dir, resume_repairs=True)
        self.assertTrue(run_report(retry.run_dir)["evidence_checked"])
        self.assertEqual(retry.board["restored_repair"], initial.board["candidate"])
        self.assertEqual(len(retry.board["attempts"]), 1)
        self.assertFalse((retry.integration / "untracked.txt").exists())
        self.assertEqual(retry._tree(), initial._tree())
        self.assertTrue((retry.run_dir / "review-1.json").exists())
        initial.board["repair_checkpoint"]["tree"] = "0"*40
        initial.save()
        mismatch = self.workflow("wrong-tree")
        with self.assertRaisesRegex(Blocked, "saved repair tree"):
            mismatch.execute(resume=initial.run_dir, resume_repairs=True)
        self.assertFalse((mismatch.run_dir / "candidate.bundle").exists())

    def test_review_rejection_blocks_even_when_checks_pass(self):
        workflow = self.workflow("review-blocked", ScriptedModel(True, False))
        with self.assertRaises(Blocked):
            workflow.execute()
        self.assertEqual(workflow.board["attempts"][0]["checks"][0]["exit_code"], 0)
        self.assertFalse((workflow.run_dir / "candidate.bundle").exists())

    def test_check_failure_blocks_without_spending_a_review_call(self):
        workflow = self.workflow("check-blocked")
        with self.assertRaisesRegex(Blocked, "Required checks failed.*Unittest"):
            workflow.execute()
        self.assertNotIn("verdict", workflow.board["attempts"][0])
        self.assertFalse((workflow.run_dir / "handoff.md").exists())

    def test_check_launch_error_links_evidence_and_skips_models(self):
        workflow = self.workflow("missing-executable", ScriptedModel(True), repairs=1)
        workflow.job["checks"][0]["argv"] = [str(self.root / "missing-executable")]
        with self.assertRaisesRegex(Blocked, "could not verify the candidate") as raised:
            workflow.execute()
        workflow.block(raised.exception)
        attempt = workflow.board["attempts"][0]
        log = attempt["checks"][0]["log"]
        self.assertEqual(attempt["checks"][0]["status"], "error")
        self.assertIn("Runner error", (workflow.run_dir / log).read_text(encoding="utf-8"))
        self.assertIn(f"[log]({log})", (workflow.run_dir / "run-summary.md").read_text(encoding="utf-8"))
        self.assertFalse((workflow.run_dir / "repair-1.json").exists())
        self.assertFalse((workflow.run_dir / "review-1.json").exists())

    def test_check_timeout_cannot_trigger_product_edits(self):
        workflow = self.workflow("timeout", ScriptedModel(True), repairs=1)
        workflow.job["checks"][0].update(argv=["{python}", "-c", "import time; time.sleep(10)"], timeout=1)
        with self.assertRaisesRegex(Blocked, "timed out"):
            workflow.execute()
        self.assertEqual(workflow.board["attempts"][0]["checks"][0]["status"], "error")
        self.assertFalse((workflow.run_dir / "repair-1.json").exists())

    def test_truncation_does_not_persist_private_reasoning(self):
        class Model:
            def complete(self, role, payload, **options):
                if not options:
                    raise TruncatedReply(None, reasoning="private trace")
                return '{"ok":true}'

        run = self.workflow("truncated", Model())
        run.board["provider"] = "local"
        self.assertTrue(run.ask("chief", "sample", {}, lambda value: value["ok"]))
        diagnostic = (run.run_dir / "invalid-sample-1.txt").read_text("utf-8")
        self.assertIn("exhausted budget", diagnostic)
        self.assertNotIn("private trace", diagnostic)

    def test_review_findings_can_still_trigger_a_repair(self):
        class ReviewRepairModel(ScriptedModel):
            def complete(self, role, payload):
                data = json.loads(payload)
                if role.startswith("You are CHECKER") and "# Ticket implemented" in data["candidate_files"]["numbers_tool.py"]:
                    return json.dumps({"summary": "Remove a misleading comment", "verdict": "changes_requested",
                                       "findings": [{"location": "numbers_tool.py", "quote": "# Ticket implemented",
                                                     "problem": "The comment describes the workflow instead of the code"}]})
                if role.startswith("You are the repair"):
                    self.received_verdict = data["review"]["verdict"]
                    return json.dumps({"summary": "Explain the helper", "edits": [{"op": "replace", "path": "numbers_tool.py",
                                       "old": "# Ticket implemented", "text": "# Integer operations"}]})
                return super().complete(role, payload)

        model = ReviewRepairModel(first_candidate_passes=True)
        workflow = self.workflow("review-repaired", model, repairs=1)
        workflow.execute()
        self.assertEqual(model.received_verdict, "changes_requested")
        self.assertEqual(workflow.board["status"], "ready_for_human_review")
        self.assertEqual([attempt["verdict"] for attempt in workflow.board["attempts"]], ["changes_requested", "pass"])

    def test_repair_can_report_an_external_blocker_without_further_calls(self):
        class ExternalCheckModel(ScriptedModel):
            repairs = 0

            def complete(self, role, payload):
                if role.startswith("You are the repair"):
                    self.repairs += 1
                    return json.dumps({"blocked": "The external test fixture uses obsolete values."})
                return super().complete(role, payload)

        model = ExternalCheckModel()
        workflow = self.workflow("external-blocker", model, repairs=3)
        with self.assertRaisesRegex(Blocked, "external test fixture") as raised:
            workflow.execute()
        workflow.block(raised.exception)
        self.assertEqual(workflow.board["status"], "blocked")
        self.assertEqual(model.repairs, 1)
        self.assertFalse((workflow.run_dir / "candidate.bundle").exists())

    def test_failed_log_excerpt_keeps_the_first_and_last_diagnostics(self):
        logfile = self.root / "check.log"
        logfile.write_text("First error\n" + "x" * 5000 + "\nLast error", encoding="utf-8")
        excerpt = log_excerpt(logfile, include_start=True)
        self.assertTrue(excerpt.startswith("First error"))
        self.assertTrue(excerpt.endswith("Last error"))
        self.assertLessEqual(len(excerpt), 3000)

    def test_saved_plan_pins_job_and_base(self):
        planner = self.workflow("plan", ScriptedModel(True))
        planner.execute(plan_only=True)
        plan = planner.run_dir / "plan.json"
        self.assertEqual(planner.board["status"], "planned")
        self.assertFalse(run_report(planner.run_dir)["evidence_checked"])
        self.assertIn("What success looks like", (planner.run_dir / "plan.md").read_text(encoding="utf-8"))
        self.assertFalse((planner.run_dir / "candidate.bundle").exists())
        self.workflow("use-plan", ScriptedModel(True)).execute(previous=plan)
        summary = planner.run_dir / "plan.md"
        original = summary.read_bytes()
        summary.write_text("Unrelated approval text", encoding="utf-8")
        with self.assertRaisesRegex(Blocked, "plan.md"):
            self.workflow("wrong-summary").execute(previous=plan)
        summary.write_bytes(original)
        different = self.workflow("changed-job")
        different.job["goal"] = "Changed after planning"
        with self.assertRaisesRegex(Blocked, "different base commit or normalized job"):
            different.execute(previous=plan)
        changed = read_json(plan)
        changed["tasks"][0]["title"] = "A different task after approval"
        write_json(plan, changed)
        with self.assertRaisesRegex(Blocked, "no longer matches its board"):
            self.workflow("substituted").execute(previous=plan)

    def test_chat_report_checks_actual_evidence_and_stays_read_only(self):
        run = self.workflow("chat", ScriptedModel(True), ticket_id="DEMO-78")
        run.execute()
        root = run.run_dir
        board = (root / "board.json").read_bytes()
        self.assertEqual(recent_runs(self.root, "demo-78")[0]["run"], str(root))
        self.assertEqual(recent_runs(self.root, "DEMO-7"), [])
        report = run_report(root)
        self.assertTrue(report["evidence_checked"])
        key = snapshot(self.root)["selected"]["id"]
        self.assertTrue(snapshot(self.root, key, recheck=True)["verified"])
        self.assertEqual(report["changed_files"], ["numbers_tool.py", "text_tool.py"])
        self.assertEqual((root / "board.json").read_bytes(), board)
        for path, replacement in [
            ("plan.md", b"Unrelated scope"),
            ("candidate.diff", b"other patch"),
            ("review-1.json", b'{"verdict":"pass","findings":[],"summary":"Trust me"}'),
            ("proof-1/results.json", b'{"commit":"other","checks":[]}'),
            ("proof-1/check-1.log", b"no matching quote"),
            ("handoff.md", b"Claim unsupported results"),
        ]:
            file = root / path
            original = file.read_bytes()
            file.write_bytes(replacement)
            with self.subTest(path=path), self.assertRaises(Blocked):
                run_report(root)
            if path == "proof-1/check-1.log":
                self.assertFalse(snapshot(self.root, key, recheck=True)["verified"])
            file.write_bytes(original)

    def test_merge_requires_matching_run_host_tip_and_git_history(self):
        run = self.workflow("merge", ScriptedModel(True), ticket_id="DEMO-78")
        run.execute()
        root = run.run_dir
        board = (root / "board.json").read_bytes()
        candidate = head(root / "candidate")
        checkout = self.root / "target"
        git(self.root, "clone", str(root / "candidate"), str(checkout))
        base = self.original_commit
        git(checkout, "update-ref", "refs/remotes/origin/main", candidate)
        args = dict(commit=candidate, landed=candidate, target="main", tip=candidate)
        for change in (dict(commit=base), dict(target="other"), dict(tip=base), dict(landed=base),
                       dict(landed="HEAD"), dict(landed="f" * 40), dict(review_ref="https://example.com/x?a=b")):
            with self.subTest(change=change), self.assertRaises(Blocked):
                record_merge(root, checkout, **{**args, **change})
        self.assertFalse((root / "merge.json").exists())
        result = record_merge(root, checkout, **args)
        self.assertEqual(result["match"], "exact_commit")
        self.assertTrue(result["same_tree"])
        self.assertEqual(record_merge(root, checkout, **args), result)
        args["review_ref"] = "example.org:3000/acme/engine#14"
        result = record_merge(root, checkout, **args)
        self.assertEqual(result["review_ref"], args["review_ref"])
        with self.assertRaises(Blocked):
            record_merge(root, checkout, **{**args, "review_ref": "example.org:3000/acme/engine#15"})
        self.assertEqual(run_report(root)["status"], "merged")
        self.assertEqual(recent_runs(self.root, "demo-78")[0]["merge"], result)
        selected = snapshot(self.root)["selected"]
        self.assertEqual(selected["status"], "merged")
        self.assertTrue(snapshot(self.root, selected["id"], changes=True)["merged"])
        self.assertEqual((root / "board.json").read_bytes(), board)
        write_json(root / "merge.json", {**read_json(root / "merge.json"), "target": "other"})
        with self.assertRaises(Blocked):
            run_report(root)
        self.assertEqual(snapshot(self.root)["selected"]["status"], "invalid")
        self.assertFalse(snapshot(self.root, selected["id"], recheck=True)["verified"])

    def test_merge_compares_trees_for_squash_and_conflict_resolution(self):
        run = self.workflow("merge", ScriptedModel(True))
        run.execute()
        root = run.run_dir
        repo = root / "candidate"
        candidate, base = head(repo), self.original_commit

        def commit_tree(tree, *parents):
            return git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                       "commit-tree", tree + "^{tree}", *parents, "-m", "Test merge").decode().strip()

        squash = commit_tree(candidate, "-p", base)
        changed = commit_tree(base, "-p", base, "-p", candidate)
        unrelated = commit_tree(base, "-p", base)
        for landed in (unrelated, squash, changed):
            git(repo, "update-ref", "refs/remotes/origin/main", landed)
            args = dict(commit=candidate, target="main", tip=landed, landed=landed)
            if landed == unrelated:
                with self.assertRaises(Blocked):
                    record_merge(root, repo, **args)
                continue
            result = record_merge(root, repo, **args)
            self.assertEqual(result["same_tree"], landed == squash)
            self.assertEqual(result["match"], "equivalent_tree" if landed == squash else "merge_parent")
            (root / "merge.json").unlink()

    def test_chat_plugin_exposes_status_skill_and_matching_marketplace_version(self):
        root = Path(__file__).resolve().parents[1]
        plugin = read_json(root / "plugin.json")
        listing, = read_json(root / ".github/plugin/marketplace.json")["plugins"]
        self.assertEqual((plugin["name"], plugin["version"]), (listing["name"], listing["version"]))
        agent = (root / "com.github.copilot/agents/sdlc-intake.agent.md").read_text(encoding="utf-8")
        for name in ("sdlc-run", "sdlc-status", "sdlc-handoff"):
            self.assertIn(name, agent)
            skill = (root / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
            self.assertTrue(skill.startswith(f"---\nname: {name}\n"))

    def test_concurrent_paths_must_be_independent(self):
        first = ticket("first", "numbers_tool.py")
        second = ticket("second", "text_tool.py", read=["numbers_tool.py"])
        with self.assertRaisesRegex(Blocked, "must be ordered"):
            plan_tasks({"tasks": [first, second]}, Snapshot(self.repo), [], criteria_count=1)
        second["depends_on"] = ["first"]
        self.assertEqual(len(plan_tasks({"tasks": [first, second]}, Snapshot(self.repo), [], criteria_count=1)), 2)

    def test_criteria_follow_tickets_and_reviews_need_matching_evidence(self):
        class TraceModel(ScriptedModel):
            def complete(self, role, payload):
                data = json.loads(payload)
                if "verification-only" in payload:
                    raise AssertionError("Check environment reached a model")
                result = json.loads(super().complete(role, payload))
                if "tasks" in result:
                    if "validation_error" in data:
                        result["tasks"][1]["covers"] = [2]
                elif "ticket" in data:
                    received[data["ticket"]["id"]] = data["requirements"]
                elif "verdict" in result:
                    result["coverage"].append({
                        "criterion": 2, "source": "file:text_tool.py",
                        "quote": "return text.strip()" if "validation_error" in data else "return 2 * value",
                        "explanation": "The existing strip_spaces helper still strips surrounding whitespace.",
                    })
                return json.dumps(result)

        received = {}
        run = self.workflow("trace", TraceModel(), repairs=1)
        run.job["acceptance"].append("Preserve whitespace trimming")
        run.job["checks"][0]["env"] = {"BUILD_LABEL": "verification-only"}
        run.execute()
        self.assertEqual(received, {
            "first": [{"criterion": 1, "text": "Existing tests pass"}],
            "second": [{"criterion": 2, "text": "Preserve whitespace trimming"}],
        })
        self.assertTrue((run.run_dir / "invalid-intake-1-1.txt").exists())
        self.assertTrue((run.run_dir / "invalid-review-2-1.txt").exists())
        self.assertIn("2. Preserve whitespace trimming · `second`", (run.run_dir / "plan.md").read_text("utf-8"))
        self.assertIn("file:text_tool.py", (run.run_dir / "handoff.md").read_text("utf-8"))
        plan = run.run_dir / "plan.json"
        self.assertNotIn("verification-only", plan.read_text("utf-8"))
        changed = self.workflow("changed-env")
        changed.job["acceptance"].append("Preserve whitespace trimming")
        changed.job["checks"][0]["env"] = {"BUILD_LABEL": "changed"}
        with self.assertRaisesRegex(Blocked, "normalized job"):
            changed.execute(previous=plan)

    def test_missing_review_coverage_cannot_produce_a_handoff(self):
        class GenericReview(ScriptedModel):
            def complete(self, role, payload):
                if role.startswith("You are CHECKER"):
                    return json.dumps({"verdict": "pass", "summary": "Looks good", "findings": []})
                return super().complete(role, payload)

        run = self.workflow("incomplete-review", GenericReview(True))
        with self.assertRaisesRegex(Blocked, "coverage array"):
            run.execute()
        self.assertFalse((run.run_dir / "candidate.bundle").exists())
        self.assertTrue((run.run_dir / "invalid-review-1-2.txt").exists())

    def test_legacy_plan_can_be_reused_but_new_plans_require_valid_coverage(self):
        run = self.workflow("plan-validation", ScriptedModel(True))
        task = ticket("first", "numbers_tool.py")
        snapshot = Snapshot(self.repo)
        for covers in ([], [0], [2], [1, 1], [True], ["1"], None):
            with self.subTest(covers=covers), self.assertRaisesRegex(Blocked, "covers"):
                plan_tasks({"tasks": [{**task, "covers": covers}]}, snapshot, [], criteria_count=1)
        del task["covers"]
        legacy = self.root / "old-plan.json"
        write_json(legacy, {"job": run.job, "base": self.original_commit, "tasks": [task]})
        run.execute(previous=legacy)
        self.assertEqual(run.board["status"], "ready_for_human_review")

    def test_worker_receives_selected_supporting_document(self):
        workflow = self.workflow("document", ScriptedModel(first_candidate_passes=True, uses_document=True))
        workflow.job["documents"] = {"spec.md": "An operator-supplied spec"}
        workflow.execute()
        self.assertEqual(workflow.board["status"], "ready_for_human_review")

    def test_test_edits_need_a_reason_in_fresh_plans_but_production_only_fixes_do_not(self):
        snapshot = Snapshot(self.repo)
        for path in ("tests/refresh.cpp", "RefreshTests.cs", "test_refresh.py", "refresh.spec.ts"):
            task = ticket("guard", path)
            response = {"tasks": [task]}
            with self.subTest(path=path), self.assertRaisesRegex(Blocked, "test_value"):
                plan_tasks(response, snapshot, [], criteria_count=1, new_plan=True)
            self.assertEqual(plan_tasks(response, snapshot, [], criteria_count=1), [task])
            task["test_value"] = {"exercise": "Refresh with a missing label", "failure": "Old title gets erased",
                                  "expected": "Existing title remains, as promised by the API contract"}
            self.assertEqual(plan_tasks(response, snapshot, [], criteria_count=1, new_plan=True), [task])
            task["test_value"]["failure"] = task["test_value"]["expected"]
            with self.assertRaisesRegex(Blocked, "distinct production behavior"):
                plan_tasks(response, snapshot, [], criteria_count=1, new_plan=True)
        task = ticket("guard", "src/refresh.cpp")
        self.assertEqual(plan_tasks({"tasks": [task]}, snapshot, [], criteria_count=1, new_plan=True), [task])

    def test_reject_new_source_search_tests_and_allow_real_fixture_reads(self):
        for path, text in (
            ("tests/label.cpp", 'std::ifstream in("../src/dll.cpp"); CHECK(src.find("if (label") != npos);'),
            ("LabelTests.cs", 'var s = File.ReadAllText("Format.cs"); Assert.Contains("if (x", s);'),
            ("test_label.py", 's = Path("Format.cpp").read_text()\nassert "if (x" in s'),
        ):
            with self.subTest(path=path), self.assertRaisesRegex(Blocked, "source text"):
                check_test_edits({}, {path: text})
            check_test_edits({path: text}, {path: text + "\n// unrelated edit"})
            check_test_edits({}, {path: text}, [path])
        check_test_edits({}, {"tests/read.cpp": 'std::ifstream in("small.bin"); CHECK(parse(in).contains(1));'})
        check_test_edits({}, {"tests/read.cpp": '#include "parser.hpp"\nCHECK(parse("x").contains(1));'})
        check_test_edits({}, {"src/index.cpp": 'std::ifstream in("input.cpp"); return src.find("char");'})

    def test_source_inspection_is_a_profile_decision_and_drafts_retry_before_commit(self):
        path = "tests/status.cpp"
        profile = self.root / "project.json"
        plan = self.workflow("source-scan")
        write_json(profile, {"checks": plan.job["checks"], "source_input_tests": [path]})
        request = self.root / "job.json"
        write_json(request, {"goal": "Verify parser", "acceptance": ["Accepts a C++ fixture"]})
        self.assertEqual(load_job(request, project_profile=profile)["source_input_tests"], [path])
        write_json(request, {**read_json(request), "source_input_tests": [path]})
        with self.assertRaises(Blocked):
            load_job(request, project_profile=profile)

        class SearchSource:
            def complete(self, role, payload):
                return json.dumps({"summary": "Test", "edits": [{"op": "create", "path": path,
                    "text": 'std::ifstream in("status.cpp"); CHECK(body.find("guard") != npos);'}]})

        plan.provider = SearchSource()
        with self.assertRaisesRegex(Blocked, "source text"):
            plan.draft(ticket("guard", path), {path: None}, {}, None)
        self.assertFalse((plan.run_dir / "work-guard.receipt.json").exists())

    def test_legacy_verification_gap_and_curated_notes_survive_review(self):
        gap = "No host fixture exercises a missing label. Verify the existing title in the host."
        notes = "Keep the existing interface. Use the host to check title changes."
        seen = []

        class LegacyModel(ScriptedModel):
            def complete(self, role, payload):
                data = json.loads(payload)
                reply = json.loads(super().complete(role, payload))
                if role.startswith("You are CHIEF"):
                    reply["tasks"][0]["verification_gap"] = gap
                if role.startswith("You are FEATURE_DEV"):
                    seen.append(data["project_notes"])
                return json.dumps(reply)

        plan = self.workflow("notes-plan", LegacyModel(True))
        plan.job["documents"] = {"SDLC-NOTES.md": notes}
        plan.execute(plan_only=True)
        self.assertIn(gap, (plan.run_dir / "plan.md").read_text(encoding="utf-8"))
        run = self.workflow("notes-run", LegacyModel(True))
        run.job["documents"] = {"SDLC-NOTES.md": notes}
        run.execute(previous=plan.run_dir / "plan.json")
        self.assertEqual(seen, [notes, notes])
        report = run_report(run.run_dir)
        self.assertTrue(report["evidence_checked"])
        self.assertEqual(report["verification_gaps"], [gap])
        self.assertIn(gap, (run.run_dir / "handoff.md").read_text(encoding="utf-8"))
        self.assertEqual(snapshot(self.root)["selected"]["verification_gaps"], [gap])
        self.assertNotIn(notes, json.dumps(snapshot(self.root)))
        run.board.pop("verification_gaps")
        run.save()
        with self.assertRaisesRegex(Blocked, "Verification gaps differ"):
            run_report(run.run_dir)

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
        self.assertEqual(len(list(agents.glob("*.agent.md"))), 7)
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

    def test_failed_parallel_ticket_preserves_other_work_and_reuses_it_on_retry(self):
        class ParallelModel(ScriptedModel):
            def __init__(self, fail):
                super().__init__(first_candidate_passes=True)
                self.fail = fail
                self.work = []

            def complete(self, role, payload):
                data = json.loads(payload)
                if role.startswith("You are CHIEF"):
                    return json.dumps({"tasks": [ticket("first", "numbers_tool.py"), ticket("second", "text_tool.py"),
                                                ticket("notes", "README.md", ["second"]),
                                                ticket("followup", "notes.txt", ["first"])]})
                if "ticket" in data:
                    task_id = data["ticket"]["id"]
                    self.work.append(task_id)
                    if self.fail and task_id == "first":
                        raise Blocked("Simulated unavailable provider")
                    if task_id in {"notes", "followup"}:
                        path = data["ticket"]["write"][0]
                        return json.dumps({"summary": "Write notes", "edits": [
                            {"op": "create", "path": path, "text": "Follow-up notes\n"}]})
                return super().complete(role, payload)

        first_model = ParallelModel(fail=True)
        initial = self.workflow("partial", first_model)
        initial.job["write_paths"] += ["README.md", "notes.txt"]
        with self.assertRaisesRegex(Blocked, "first, followup") as raised:
            initial.execute()
        initial.block(raised.exception)
        self.assertCountEqual(first_model.work, ["first", "second", "notes"])
        self.assertEqual(initial.board["tickets"]["second"]["state"], "review")
        self.assertEqual(initial.board["tickets"]["notes"]["state"], "review")
        self.assertIn("Waiting for first", initial.board["tickets"]["followup"]["error"])
        self.assertFalse((initial.run_dir / "candidate.bundle").exists())
        self.assertIn("Simulated unavailable provider", (initial.run_dir / "run-summary.md").read_text(encoding="utf-8"))

        second_model = ParallelModel(fail=False)
        retried = self.workflow("retry", second_model)
        retried.job["write_paths"] += ["README.md", "notes.txt"]
        retried.execute(resume=initial.run_dir)
        self.assertCountEqual(second_model.work, ["first", "followup"])
        self.assertTrue(retried.board["tickets"]["second"]["reused_draft"])
        self.assertTrue(retried.board["tickets"]["notes"]["reused_draft"])
        self.assertIn("reused draft", (retried.run_dir / "run-summary.md").read_text(encoding="utf-8"))
        self.assertEqual(retried.board["status"], "ready_for_human_review")
        self.assertEqual(read_json(initial.run_dir / "board.json")["status"], "blocked")

    def test_incomplete_worker_retries_before_commit_and_on_resume(self):
        class Incomplete(ScriptedModel):
            attempts = 0
            def complete(worker, role, payload):
                data = json.loads(payload)
                if role.startswith("You are CHIEF"):
                    first = ticket("lib", "value.h")
                    first["write"].append("value.cpp")
                    return json.dumps({"tasks": [first, ticket("bridge", "text_tool.py", ["lib"]),
                        ticket("user", "numbers_tool.py", ["bridge"], ["value.cpp"])]})
                if data.get("ticket", {}).get("id") == "lib":
                    worker.attempts += 1
                    self.assertEqual(data["required_outputs"], ["value.cpp"])
                    if worker.attempts > 1:
                        self.assertIn("value.cpp", data["validation_error"])
                    changes = [{"op": "create", "path": "value.h", "text": "#pragma once"}]
                    if worker.attempts == 2:
                        changes.append({"op": "create", "path": "value.cpp", "text": "  "})
                    if worker.attempts == 3:
                        changes.append({"op": "create", "path": "value.cpp", "text": "int value(){return 1;}"})
                    return json.dumps({"summary": "Implement library", "edits": changes})
                return super().complete(role, payload)

        model = Incomplete(True)
        first = self.workflow("new-library", model)
        first.job["write_paths"] += ["value.h", "value.cpp"]
        first.execute()
        self.assertEqual(model.attempts, 3)
        self.assertEqual(git(first.integration, "rev-list", "--count", "HEAD", "^"+self.original_commit).strip(), b"3")
        # Even a cached draft whose receipt matches must satisfy current output validation.
        from sdlc_team.workflow import fingerprint
        response = read_json(first.run_dir / "work-lib.json")
        response["edits"].pop()
        receipt = read_json(first.run_dir / "work-lib.receipt.json")
        write_json(first.run_dir / "work-lib.json", response)
        write_json(first.run_dir / "work-lib.receipt.json", dict(receipt, response=fingerprint(response)))
        model.attempts = 0
        second = self.workflow("resume-library", model)
        second.job["write_paths"] += ["value.h", "value.cpp"]
        second.execute(resume=first.run_dir)
        self.assertEqual(model.attempts, 3)
        self.assertFalse(second.board["tickets"]["lib"]["reused_draft"])

    def test_resume_checks_saved_response_fingerprint(self):
        initial = self.workflow("initial", ScriptedModel(first_candidate_passes=True))
        initial.execute()
        path = initial.run_dir / "work-first.json"
        changed = read_json(path)
        changed["summary"] = "Modified after validation"
        write_json(path, changed)
        retry = self.workflow("retry", ScriptedModel(first_candidate_passes=True))
        retry.execute(resume=initial.run_dir)
        self.assertFalse(retry.board["tickets"]["first"]["reused_draft"])
        self.assertTrue(retry.board["tickets"]["second"]["reused_draft"])

    def test_resume_matches_the_provider_default_reasoning_effort(self):
        task = ticket("first", "numbers_tool.py")
        files = {"numbers_tool.py": Snapshot(self.repo).read("numbers_tool.py")}
        initial = self.workflow("initial-effort")
        initial.provider.reasoning = "low"
        initial.draft(task, files, {}, None)

        unchanged = self.workflow("same-effort")
        unchanged.provider.reasoning = "low"
        self.assertTrue(unchanged.draft(task, files, {}, initial.run_dir)[1])

        different = self.workflow("different-effort")
        different.provider.reasoning = "high"
        self.assertFalse(different.draft(task, files, {}, initial.run_dir)[1])

    def test_roles_choose_models_and_resume_rechecks_changed_assignments(self):
        class RoutedModel(ScriptedModel):
            def complete(self, role, payload, *, model=None):
                return Completion(super().complete(role, payload), model)

        roles = {"chief": "gpt-6-luna", "feature-dev": "mai-code-2-flash", "checker": "claude-haiku-5.5"}
        model = RoutedModel(first_candidate_passes=True)
        run = self.workflow("routed", model, role_models=roles)
        run.execute()
        for name, expected in {"intake-1": "gpt-6-luna", "work-first": "mai-code-2-flash",
                               "review-1": "claude-haiku-5.5"}.items():
            evidence = read_json(run.run_dir / f"model-{name}-1.json")
            self.assertEqual(evidence["requested_model"], expected)
            self.assertEqual(evidence["reported_model"], expected)
        retry = self.workflow("rerouted", model, role_models={**roles, "feature-dev": "gpt-6-luna"})
        retry.execute(resume=run.run_dir)
        self.assertFalse(retry.board["tickets"]["first"]["reused_draft"])
        new_evidence = read_json(retry.run_dir / "model-work-first-1.json")
        self.assertEqual(new_evidence["reported_model"], "gpt-6-luna")

    def test_truncated_specialist_reply_is_retried_with_compact_edit_guidance(self):
        class TruncatingModel(ScriptedModel):
            def complete(self, role, payload):
                data = json.loads(payload)
                if data.get("ticket", {}).get("id") == "first":
                    if "retry_instruction" not in data:
                        raise TruncatedReply('{"summary":')
                    if "small unique replacement anchors" not in data["retry_instruction"]:
                        raise AssertionError("Missing retry guidance")
                return super().complete(role, payload)

        workflow = self.workflow("compact", TruncatingModel(first_candidate_passes=True))
        workflow.execute()
        self.assertEqual((workflow.run_dir / "invalid-work-first-1.txt").read_text(encoding="utf-8"), '{"summary":')
        self.assertEqual(workflow.board["status"], "ready_for_human_review")

    def test_source_cleanliness_uses_the_checkout_line_ending_rules(self):
        git(self.repo, "rm", ".gitattributes")
        git(self.repo, "-c", "user.name=SDLC Test", "-c", "user.email=test@localhost", "commit", "-m", "Remove attributes")
        git(self.repo, "config", "core.autocrlf", "true")
        source = self.repo / "numbers_tool.py"
        lf = source.read_text(encoding="utf-8").encode("utf-8")
        source.write_bytes(lf.replace(b"\n", b"\r\n"))
        self.assertTrue(git(self.repo, "status", "--porcelain"))
        self.workflow("line-endings").execute(plan_only=True)
        source.write_bytes(lf + b"# real change\n")
        with self.assertRaisesRegex(Blocked, "uncommitted changes"):
            self.workflow("dirty").execute(plan_only=True)


if __name__ == "__main__":
    unittest.main()
