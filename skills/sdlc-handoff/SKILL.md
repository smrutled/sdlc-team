---
name: sdlc-handoff
description: Prepare a verified SDLC run for human review in a Git hosting service and use an existing Git host MCP tool to open its pull request after explicit authorization.
---

# Hand off a verified change

Use `sdlc-status` first. Require a successful `report` with `evidence_checked: true` before submission. If proof is missing, inconsistent or from an older run without review evidence, explain the gap and stop before publishing.

1. Read `board.json`, `handoff.json`, the final `review-N.json`, and `proof-N/results.json` from the operator-selected run. Require `ready_for_human_review`, a passing review, and every configured check at exit code zero. Confirm the board's candidate and the proof commit match `verified_commit`.
2. Identify the Git repository, the source branch from `handoff.json`, and the operator's target branch. The operator can import `candidate.bundle` into the target checkout and push the source branch. Confirm the pushed source head matches `verified_commit` using a the Git host read tool or `git ls-remote --heads origin refs/heads/<source>`. If it differs, stop and report the mismatch.
3. Show the intended repository, source, target, ticket ID, and pull request title. When the operator has explicitly asked to open the pull request for that verified branch, use the configured Git host MCP pull request creation tool with the title and description from the handoff. Use default reviewers unless the operator supplies names. Return the resulting pull request URL. Leave merge and any the tracker state changes for separate operator actions.
