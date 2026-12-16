---
name: sdlc-handoff
description: Prepare a verified SDLC run for local review or publish it through the operator's chosen Git or code review workflow after explicit authorization.
---

# Hand off a verified change

Use `sdlc-status` first. Require a successful `report` with `evidence_checked: true` before submission. If proof is missing, inconsistent or from an older run without review evidence, explain the gap and stop before publishing.

Use the review routing in `sdlc-status` for exact run IDs and commits. “I reviewed it, open a draft PR” authorizes submission when the destination is unambiguous. A readiness statement alone is a status update. Verify the intended Git project separately from the issue tracker, even when both use the same host. Never use the disposable candidate clone's local origin as the publication destination. Check the host for an existing review of this branch and commit before creating another. Return the matching link or report a mismatch. Prefer a draft when supported. If the requested review mode is unavailable, explain the limitation before changing visibility.

For a batch submission, follow these steps independently for each authorized item. Use one review per verified branch and include all grouped issue identities. Keep blocked or unverified items unpublished. Check the PR host for conflicts when requested. Shared paths alone do not establish a conflict. Do not merge, rebase or resolve conflicts without explicit authorization. A changed commit needs fresh verification.

1. Read `board.json`, `handoff.json`, the final `review-N.json`, and `proof-N/results.json` from the operator-selected run. Require `ready_for_human_review`, a passing review, and every configured check at exit code zero. Confirm the board's candidate and the proof commit match `verified_commit`.
2. For local review, present `handoff.md`, `candidate.diff`, `candidate.bundle`, the verified commit, and any verification gaps. A local handoff needs no remote, ticket ID, connector or hosting account. Stop here unless the operator requested another action.
3. For an authorized branch push, use the operator's intended checkout and remote. Resolve ambiguous destinations first. Never assume a remote name, default branch, host or account. Verify the bundle in a checkout containing the base commit, import its exact source branch into an unused local branch and compare its commit to `verified_commit`. Push only the requested ref. Confirm the destination head with a read tool or `git ls-remote --heads <remote> refs/heads/<source>`. If it differs, report the mismatch and stop.
4. For an explicitly requested review submission, confirm the repository, verified source commit and destination. Use the selected system's workflow, such as a pull request, merge request or review ref. Use the handoff title and description. Verify the submitted revision and return its link or identifier. If the integration is unavailable, provide the local handoff and state what remains unpublished. Do not infer authorization to merge, deploy or update a ticket.
