# SDLC Team maintainer guide

Run a development task through planning, implementation, independent review, and executable checks. The runner works on a disposable clone of a local Git repository and prepares a local bundle and review summary. Use GitHub Copilot subscription models on the work machine and an OpenAI-compatible endpoint for local testing.

For chat setup, start with [the quick start](../README.md). Run commands in this guide from the repository root.

`python -m sdlc_team doctor` checks local prerequisites. Add `--repo <folder>` to inspect a specific project's tracked filenames and test profile. `python -m sdlc_team setup` offers a no-change exit, a saved project or advanced options. `python -m sdlc_team setup --advanced` opens model and integration settings directly. See [project setup](rollout.md) for optional per-user storage. Pass `--settings <saved-file>` to a `run` invocation to use saved options. A changed or substituted pinned test profile requires a fresh review in setup. A saved test profile applies only to its saved project checkout. Output, review, and approval rules are the same with or without a settings file.

## Native Copilot sessions

Each headless planning, QA, editing, repair and review call runs in a fresh Copilot CLI process with a name derived from the run, call and retry number. The runner uses the session ID reported by Copilot. It never resumes a model conversation to retry a reply. Team branches live in runner-managed worktrees. Workers receive scoped inputs in a separate directory and the runner applies validated edits to the worktrees. The chief can use native subagents for independent plan critiques without granting write access.

`python -m sdlc_team sessions <run-directory>` matches the run and model records against `copilot sessions list --local --cwd <run-copilot-directory> --json --limit 100` in the current profile. Only an exact UUID, name and directory match returns a session ID. This command reads metadata only. Session syncing is disabled for runner calls. Copilot itself may retain prompts and replies locally. Use approved data only. Renamed sessions, another profile, older versions or a missing local index may prevent lookup. The chief's [session instructions](../skills/sdlc-status/SKILL.md#worker-sessions) limit history requests to one original assistant response and exclude raw user prompts.

## Parallel teams

Use a clean checkout and the same approved project profile for the whole batch. A batch plans by default. From the toolkit folder, for example,

```powershell
.\tools\run-python.cmd -m sdlc_team run --settings .sdlc-settings.local.json --ticket .sdlc-runs\a.md --ticket .sdlc-runs\b.json --teams 2 --plan-only
```

For a longer list, replace the ticket options with `--batch .sdlc-runs\issues.json`. Each top-level entry is one item. This example gives three issues to two teams. The last two issues share a branch.

```json
[
  {"ticket_id":"101", "title":"Restore the summary", "acceptance":["The summary lists every active project."]},
  [
    {"ticket_id":"102", "title":"Sort names", "acceptance":["Sort the detail list alphabetically."]},
    {"ticket_id":"103", "title":"Handle ties", "acceptance":["Keep the original order for equal names."]}
  ]
]
```

Add `ticket_source` to distinguish repeated IDs across trackers or projects. Ticket fields cannot set commands or write paths. A shared `--job` may supply approved checks, focus and scope. Keep identity, goals and criteria in the tickets. Each item can have up to 24 acceptance criteria across all its members. Intake rejects invalid inputs and duplicate identities before dispatch.

1. Open the printed batch directory. Review `batch.md` and the linked child plans, including planned checks and any shared files. Planning reads the same committed revision for every item without creating working copies.
2. After approval use `python -m sdlc_team execute <plan-id>` with the ID from planning. Use `--only 1 3` for a subset of approved item numbers. If any planner blocked, explicitly select the successful items. Changed inputs or a new base require fresh plans. [See saved plans](#saved-plans) for validation and older runs.
3. Each execution creates a new batch folder. A private clone there holds Git objects and registrations for the candidate worktrees. Keep the folder intact for evidence checks. The original project has no new branches or worktree registrations. Verification uses fresh checkouts and separate build directories. Allow disk space for each candidate and verification attempt.
4. Use `python -m sdlc_team batch-status <execution-directory>` for all teams. Inspect each child with `report <run-directory>`. A blocked team leaves its peers running. Exit code 2 flags a blocked batch or item. To retry selected items against the same base, use the original batch plan and `--only` for a fresh execution.

`--teams` limits concurrent items (default 2). `--workers` limits parallel developers within each item (default 2). `--builds` limits concurrent verification jobs across this batch (default 1). Both team and build limits accept 1–16. A team slot takes the next queued item when free. Keep builds serial for profiles that use shared external output paths. Independent branches may change the same file. The shared-file notice compares planned read and write paths and does not predict merge conflicts. No automatic PR, merge or combined test occurs.

### Saved plans

`python -m sdlc_team plans` lists up to 15 recent plan groups. Use `--issue 42` and optionally `--source team/app` to filter items or `--id <plan-id>` for one whole plan. Each item's `latest_execution` links to the newest execution explicitly associated with it. For older batches, `matching_execution` means an execution contains the same plan data. Confirm status and evidence with `report` on the execution directory. Missing links are inconclusive.

For a new Copilot plan with `saved_inputs` set, check the intended scope first. Replace the ID with the one printed by the runner. This command reads the original inputs and checks plan fingerprints and the clean checkout. It makes no model calls, edits or builds.

```powershell
.\tools\run-python.cmd -m sdlc_team execute 20260101-120000-1234abcd --only 1 3 --check
```

After human approval, remove `--check` to start. For a single ticket or a fully approved batch omit `--only`. One invocation schedules all selected items at the original concurrency limits. Override `--teams` or `--builds` for the machine when needed. Running the command again creates a new execution. Check for earlier work before retrying. Selecting one item retains warnings about files shared with the rest of the plan.

Use a fresh filename in the private runs root's `inputs/` folder for every revision. Keep the same root throughout a conversation. Discovery also recognizes older nested batch stores one level down with a local `.inputs` index. Check the returned `runs_root` before using `--runs` for those plans. Fully blocked attempts are listed last with `has_plan: false`.

Keep the original inputs in place. The private `.inputs` folder under the runs root stores absolute paths, model selections, scheduling options and fingerprints. It omits check environment values, ticket text, executable overrides and endpoint arguments. Keep the entire runs root private to the operator. Fingerprints detect accidental changes and cannot authenticate files supplied by others. Only use your own trusted runs root with `--runs`. A modified setup file requires a new plan.

For older runs, local models and explicit `--copilot-exe` or `--copilot-home` overrides, repeat the original command with the same files and order, replacing `--plan-only` with `--use-plan <plan-directory>/batch.json` or `--use-plan <plan-directory>/plan.json`. Samples use their own `--sample` flow.

### Native plan reviewers

On request the intake agent can delegate one proposed item per [Copilot CLI subagent](https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/speed-up-task-completion) or [VS Code subagent](https://code.visualstudio.com/docs/agents/run/subagents). The bundled `sdlc-plan-review` profile receives a bounded plan summary and has [all tools disabled](https://docs.github.com/en/copilot/reference/custom-agents-configuration). Look for actual delegation responses in the chat client. Availability depends on the host and organization settings. These suggestions are separate from the required candidate review. Use the Python runner for implementation so each item still gets its own worktree, checks and evidence.

### Using a personal report reader

Call the existing skill in interactive Copilot chat first, especially when it needs file access or a script. Use the same Windows account and Copilot home where it is installed. Check `/skills` in that session. Automated Copilot calls deny the skill tool by default so personal workflows cannot take over planning, editing and review. Repository guidance still comes from the committed project. To allow trusted personal skills in automated calls, use `run --worker-skills` when planning. This enables the entire skill tool. The saved plan retains the choice. Direct file reads, writes, shell and URL tools remain denied. A model record lists successful skill calls reported by the CLI. This alone cannot establish a scan result.

The chat agent can transform output into the array above or pass a JSON object with one `issues` or `findings` array to `--batch`. In the findings format, use `finding_id` for the issue ID. Optional `rule`, `severity`, `location`, `path`, `line` and `evidence` are plain text, with integers also allowed for line numbers. Include a title and agreed acceptance criteria for every finding. Group related entries with nested arrays. Keep raw reports private. Use an approved rescan before claiming that a scanner finding has cleared.

## Local dashboard

Run `python -m sdlc_team dashboard` in a second terminal. It watches `.sdlc-runs` under the working directory or under `SDLC_TEAM_DATA` when set. For a custom run location, pass the same `--runs <folder>` as the runner. Use the parent folder containing runs or groups of runs. Older runs may lack assignment details or live check updates.

The standard library server binds to `127.0.0.1` on an available port. Use `--port 8765` to choose one or `--no-open` to print the address without launching a browser. Keep the random session URL private. The dashboard can show project names, ticket text, local paths and errors. It serves bundled assets and selected run fields only. Use a trusted local runs folder. Close the terminal or press Ctrl+C to shut down the server.

While visible, the page listens for local server-sent events. The server checks board metadata roughly every 750 ms and signals the browser to fetch fresh state on changes. If the stream drops, the page retries and polls every three seconds. Pausing or hiding the page closes its stream. **Live** describes the dashboard connection. It cannot tell whether an individual worker process is alive. Unfinished work with five minutes of silence gets a warning. Long model calls and builds can also cause this.

The sidebar lists up to 30 recent runs plus any pinned run. Selecting a batch shows all its items, including those outside the recent list. Use the batch search for more than six items. The monitor preserves selected item numbers across filters. Check the selection before pasting a message into Copilot. Explicitly linked executions have a **View run** shortcut. New boards retain up to 80 recent stage, assignment, check and reviewer events. The activity list records state changes, omitting raw prompts and logs. It is a progress aid. Use the saved evidence for verification.

The check counts come from the selected verification attempt. Only parsed test reports supply test counts. **Recheck evidence** calls the same local checks as `report` for a completed handoff, including Git and the saved proof files. The result is valid at the displayed time. Repeat it after any changes. Ask Copilot for the status report to investigate failures. The dashboard cannot approve, run or publish changes.

**Review changes** requests the verified diff only when clicked. The browser renders 250 lines per page. Internal line references count the saved unified diff from one, including headers. Feedback stays in memory for that tab and candidate. Resolve it with `recent --run-id <name> --commit <full-sha>`, then check the exact run with `report`. Verify the destination and look for an existing PR before publishing. Keep the dashboard URL private because it grants access to reviewed source changes.

## Combine completed items

Use [the chief's combined review workflow](../skills/sdlc-handoff/SKILL.md#combined-review) with 2–12 verified items from one saved execution. `execute PLAN --combine-from EXECUTION --only 1 3 --check` validates the original plans, clean base checkout, selected evidence, approved paths and linear commit histories. Its fingerprint pins the exact selection. Replace `--check` with `--combine-key KEY` after approval. This local operation imports each verified bundle and cherry-picks the commits in original item order. The runner keeps source commit IDs, reruns the approved checks and requests fresh independent review with no automated repairs. Publication is separate.

The normal acceptance, QA and review size limits still apply. A changed base, incompatible QA inputs or item-specific mutation criteria require a new combined plan or separate submissions. A conflict leaves its disposable checkout for diagnosis. No original branch is changed. A local receipt cannot detect a remote merge that has not yet been reported.

## Repository scan

Planning scans the base commit automatically. For a local preview from the toolkit folder, run

```powershell
.\tools\run-python.cmd -m sdlc_team inspect --repo C:\Projects\my-app --focus src/codec/decode.cpp --goal "decode a partial message"
```

Omit `--repo` to use a saved project. Repeat `--focus` for multiple files. Use forward slashes inside the repository. The command reads committed Git objects, ignores local edits, and requires no model, build, approved profile or persistent index. When used from chat, the chat client sees the output, including paths and short skill descriptions.

The scan ranks filenames using exact paths, focus patterns and words from the goal. It reports likely build, documentation and test locations. File names alone cannot establish dependencies or test coverage. The planner receives a bounded inventory and can request specific files. Optional focus reads sample up to 32 paths and use at most half the planning context including required files and guidance. Exact files can use the full budget. Use a specific file when a broad preview misses your module.

| Committed file | What the runner does |
| --- | --- |
| `.github/copilot-instructions.md` | Supplies repository-wide guidance. |
| `AGENTS.md` | Includes the root and each parent directory of an edit, even for a new file. File discovery and path matching ignore case. |
| `*.instructions.md` | Matches root-relative `applyTo` patterns in Markdown front matter. Without `applyTo`, the file is listed as manual. |
| `skills/<name>/SKILL.md` | Discovers files under skills folders, including `.github/skills`, `.agents/skills` and `.claude/skills`. Shows up to 20 ranked descriptions to the planner. It can select a skill for a ticket by including the path in its `read` list. Skills with `disable-model-invocation: true` stay manual. |

Use a quoted glob such as `applyTo: "**/*.cpp,**/*.h"`, a simple inline or block list, or one brace group such as `"src/**/*.{cpp,h}"`. The runner supports `*`, `?`, recursive `**` and leading `!` exclusions. It uses a limited front matter reader, without full YAML, include expansion, personal skills or script execution. A malformed or unsupported pattern can block planning. Split complex rules into simple patterns. Modular instruction and skill discovery is limited to 1,024 files and 8 MB per batch, with the project's per-file limit. Oversized applicable guidance blocks the run.

The isolated Copilot calls have automatic custom instructions disabled. The runner sends the applicable text as project context. When proposed edits uncover new guidance, the planner sees it before finalizing the plan. Workers get their ticket's guidance. Review and repair receive the combined selection. Independent QA receives only the goal, criteria and approved probe contract. Repository guidance cannot authorize commands, widen edit scope or provide proof of passing tests.

Check `plan.md` for the paths assigned to each ticket. The saved plan records the selection against the base commit. If an older plan omits applicable guidance or the selection changes, create and approve a fresh plan. A listed file shows intended context, not proof the model followed it. Use approved checks for mandatory conventions.

### Build and test discovery

The scan looks for committed build declarations without executing build tools. An exact `--focus` works with either slash style in the preview. The runner recomputes the map for the actual proposed edits. Unsupported build systems keep the standard file inventory, instruction discovery and approved checks.

- CMake discovery reads simple literal source lists, link and dependency declarations, and named tests. It associates direct consumers within the same `CMakeLists.txt`. It does not evaluate conditions, variables or generated test names. For C# projects the scan reads explicit compile items and project references. Implicit SDK source inclusion requires separate confirmation.
- For Visual C++ the scan looks across projects for shared files. It distinguishes compile items, listed headers and possible use via include directories. The nearest ancestor `Directory.Build.props` is a candidate for inheritance. The scan follows a bounded set of tracked property imports, including explicit parent imports. It can resolve simple path properties and treats the nearest ancestor solution directory as a hint for `SolutionDir`. It never runs MSBuild, reads environment variables from the project or opens paths outside the Git tree.
- For focused C++ files it compares preprocessor guard names with declared definitions. Project details include definition origins, simple configuration labels and possible build exclusions. The map omits definition values. A definition set to zero can still match by name. Conditions, overrides, compiler options and generated headers can alter effective settings. Confirm selected configurations and dependent applications with approved checks.

The preview samples up to 24 non-native-project manifests (1 MB total), 1,024 Visual C++ projects (16 MB), 256 property or shared item files (2 MB), and eight focused C++ files (512 KB). Per-file limits still apply. It shows up to 12 targets and up to 24 project details per focused file within a shared display budget. Counts can exceed the displayed lists. Check `limited`, `skipped` and `unresolved_declarations` before interpreting gaps.

The plan flags related test names absent from `ctest.required` without changing the approved checks. A verified run's `report` compares those base declarations and other related names with passing candidate CTest results. A name match cannot establish code coverage. An absent name means the checked reports did not record that name. Another harness might have exercised the same behavior.

## How the team works

| Role | Responsibility |
| --- | --- |
| CHIEF | Reads the issue and supporting documents, then creates dependency-ordered tickets with acceptance criteria and specific file paths. |
| QA | Designs acceptance cases from the goal, criteria and an approved test contract when a QA probe is configured. |
| FEATURE_DEV, BUG_HUNTER, MISC | Propose scoped changes as separate model calls with their own ticket and file context. Independent tickets can run in parallel. Dependents also receive their prerequisites' resulting files. |
| CHECKER | Reviews the committed candidate against the issue, current source, diff, and check evidence in a fresh model call. |
| Repair specialist | Addresses concrete check failures or review findings within the plan's allowed paths, subject to a retry budget. |
| Runner | Owns the board, validates proposals, commits in the isolated clone, runs operator-configured commands, and prepares the handoff. |

The model never supplies the commands the runner executes. The runner verifies the candidate commit in a fresh clone. It can send ordinary test failures to the repair specialist within budget. Inconclusive checks, independent QA mismatches and surviving mutations block the run for investigation. All required checks must pass before independent review. A review finding can also trigger a repair. Each repair creates a new commit and starts a fresh verification round. A task's `done` state means checks and independent review passed and the change is awaiting human review.

### Trace requirements through a run

1. `plan.md` lists each acceptance criterion with its assigned tickets. New plans use `version: 2` in `plan.json`. Each task's `covers` list references the original acceptance criteria by number, starting at 1. The runner rejects gaps and invalid numbers. A criterion may span several tickets.
2. Workers see the exact text of their assigned criteria alongside their ticket and selected context. Older plans without mappings remain usable. Workers on those plans receive all criteria as context. A change to the worker prompt or inputs causes the runner to regenerate the draft on resume.
3. A passing `review-N.json` must have one `coverage` entry per criterion, with its number, an explanation, a source and a verbatim quote. The runner checks the quote against that specific file, the diff or the named check's output excerpt. It retries invalid responses within a fixed budget and blocks the handoff if validation still fails. The review summary summarizes the explanations and sources. A person still needs to judge whether each quote supports the conclusion.

The runner omits check `env` mappings from model inputs and newly saved plans. A fingerprint of the full normalized job still detects changes to the check environment when reusing a plan. Keep credentials out of command arguments, documents and check output, which may appear in prompts and artifacts.

## Check a reviewer with real C++ tests

Run `python -m examples.review_benchmark` from the toolkit for four Copilot checker calls. For an explicitly selected OpenAI-compatible development server use `python -m examples.review_benchmark --endpoint http://your-model-host:8888/v1`. Add `--model <id>` if the server offers multiple models. This leaves the default setup unchanged. It requires Visual C++ on Windows or `c++` on other platforms.

Each case uses a temporary synthetic decoder. Three tests pass with the correct null result of `-2`. The benchmark recompiles with a deliberately wrong return value of `-3` to measure which tests catch it. It withholds the second binary's result from the reviewer. A fourth case asks for a legacy guard with only compilation available and no test requirement. The benchmark reports that runtime gap independently.

The benchmark compares each validated verdict with its expected result and exits nonzero for a mismatch or invalid response. Inspect the reasons as well. A correct verdict can still omit a risk or cite the wrong reason. Only the synthetic cases go to the selected model. It never reads a product checkout or runs generated code.

## Try it locally (development testing)

Requires Python 3.12+ and Git 2.28+ on Windows, macOS, or Linux. The core runner uses Python's standard library. Run commands from the root of this repository. For enterprise work repos, use `--provider copilot` with your GitHub Copilot subscription. For local toolkit testing, you can pass one or more OpenAI-compatible `--endpoint` URLs (repeatable or comma-separated for concurrent load balancing).

```sh
python -m sdlc_team samples
python -m sdlc_team run --sample DEMO-30 --plan-only
python -m sdlc_team recent --ticket-id DEMO-30
```

`samples` looks for tools named by the bundled profiles. It does not check sign-in, compiler workloads, SDK versions or whether a build will succeed. A fresh `run --sample` selects the matching ticket and profile, creates an isolated source checkout and stops at a plan. It defaults to Copilot even with saved local development settings. Omit project and ticket paths. Use DEMO-12 for a fast Python example.

Inspect `report <run-directory>` and `plan.md`. The report shows the proposed file scope, dependencies, checks and expected failures. New runs fingerprint both `plan.md` and `plan.json`. A changed or missing file blocks approval reuse and a verified report. These checks detect inconsistent files and cannot authenticate approval.

After approval, use `run --sample DEMO-30 --use-plan <run-directory>/plan.json`. Retry an interrupted implementation recorded as blocked with `run --sample DEMO-30 --resume <blocked-run-directory>`. Keep the same run root, settings and model options. The runner reuses the sample's source checkout and checks the base commit and normalized job against the plan. Keep the entire sample folder, including `source`. Older manually created demos still need their original inputs.

For local endpoint testing, use the server's advertised model ID from `/v1/models` and pass `--provider local --endpoint http://host:8888/v1 --model MODEL_ID`. Set `SDLC_LOCAL_API_KEY` in the process environment if your local endpoint requires a bearer token. The local output budget defaults to 12,000 tokens and can be set with `--max-output-tokens` (up to 65,536). A reply the local server reports as truncated is retried once with instructions to stay within that budget. Start with `--workers 2` (or higher with multiple endpoints) and adjust for endpoint capacity.

## Use GitHub Copilot on the work machine

Install or update the [GitHub Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli). Sign in with the organization-enabled Copilot account using `copilot login`. The runner calls the installed CLI in programmatic mode and selects `gpt-6-luna` by default, auto-discovering `copilot.exe` on `PATH` or in `%LOCALAPPDATA%\GitHubCopilotCLI\`. To pin a model, pass a subscription model ID shown by `/model`. You can also pass `--reasoning-effort` or repeatable `--role-reasoning-effort ROLE=LEVEL` (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`) for complex C#/C++ planning, review, or bug-fixing tickets. The runner clears custom provider settings for child calls and supplies an empty provider registry. It uses the existing Copilot login or standard Copilot authentication environment. Use `--copilot-exe` if `copilot.exe` is installed outside standard locations.

```sh
python -m sdlc_team run --repo ../app --job ../inputs/job.json --ticket ../inputs/ticket.json --runs ../sdlc-runs --provider copilot
```

For a service account, sign in as the identity that will actually run the job and configure approved Copilot authentication for that identity. You can set `COPILOT_HOME` during sign-in and pass the same settings directory with `--copilot-home` for the run. A dedicated Copilot home without interactive MCPs or plugins is suitable for unattended inference. Keep the interactive plugin and company connectors in the regular Copilot profile. See [Copilot CLI authentication](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli) and [programmatic use](https://docs.github.com/en/copilot/how-tos/copilot-cli/automate-copilot-cli/run-cli-programmatically).

### Native Copilot workflow

The Windows launcher and `python -m sdlc_team chat` load the [plugin hooks](../com.github.copilot/hooks/hooks.json) from the checkout. They run only with the launcher's chief marker. Runner children clear that marker. No Copilot SDK service or global hook installation is required. Folder trust and managed policy affect hook loading. In a CLI test, a copied plugin inside an untrusted workspace loaded its agent without enforcing its response hook. The same test in a trusted disposable folder replaced the invalid reply. Keep the chief’s own evidence checks in every client. Use the [Copilot hook reference](https://docs.github.com/en/copilot/reference/hooks-reference) and the CLI's `/env` to check availability.

- **Project knowledge** lives under `<runs>/.knowledge/` keyed to the resolved checkout path, outside the product. Use `knowledge --repo <project>` to view it. Add `--draft <notes.md>` to preview. Only after approval repeat with `--approve <review-hash>`. The hash binds the replacement, previous brief, checkout and current commit. Use `--forget <current-id>` to remove the active copy. The runner checks Git ancestry before reuse. This check cannot detect outdated advice on descendants. Recheck facts against current code. Notes are plain text shared with model calls and retained in plan evidence. Checksums detect changes and do not authenticate the approver. Keep the runs store private.
- **Recovery** uses the `sessionStart` hook to send counts and up to six recent run hints for the saved checkout. No transcript search, product text or issue titles are included. `briefing --repo <project>` refreshes the index. Add `--plan <id>` to narrow it or `--runs <folder>` for a custom store. Older boards lack checkout keys and appear only in unfiltered or ticket-specific history. A checkpoint can outlive its process. Verify a candidate with `report`.
- **Effort** defaults to low for documentation paths, medium for ordinary changes and high for repairs, grouped issues, four or more criteria, QA probes, expected baseline failures or shared source variants supplied to a worker. Explicit role and run settings win. Adaptive requests apply to GPT-6 Luna. Model receipts record requested effort. Copilot may ignore an unsupported effort level.
- **Investigation** uses two native read-only `sdlc-investigate` agents. One follows callers and build variants. The other checks test reachability. The `subagentStop` hook substitutes an incomplete-result warning for a malformed response on supported clients. The chief checks citations. The structure check cannot establish that the findings are true.
- **Planning** uses a `preToolUse` hook to intercept common shell invocations that skip planning and delegations without a permitted model. It is a guardrail for common commands. The launcher also checks for a planning or replay mode inside the runner. Human approval stays in chat. Never treat a hook, plan ID or preflight as approval.
- **Background work** uses the host's asynchronous terminal for one approved `execute` invocation. Inspect its shell result, then each team's board and evidence. The runner reserves selected items with OS file locks in the original plan directory, allowing other items to proceed. Closing the run releases locks even on interruption. Empty lock files can remain. The locks cannot prevent a later repeat after a run finishes. Check for prior results first.

The launcher pins a subscription model and checks local Copilot user settings for automatic fallback, plan and subagent overrides. The runner rejects conflicting model reports. Old Auto or Claude presets need a supported preset in advanced setup. The plugin cannot control an independently opened chat, a manual model switch, managed routing or the actual backend behind a local alias. Use your organization's model policy for account-wide restrictions.

### Choose a model for each role

In advanced setup, choose a Copilot preset or **Choose a model for each role from my Copilot account**. The picker queries the signed-in CLI for its current model catalog without sending a model prompt. The picker filters the available catalog to fixed GPT, o-series, Gemini and MAI Code IDs. Sign in to the work account before configuring a work profile. [GitHub's guide to Copilot Business model access](https://docs.github.com/en/copilot/how-tos/copilot-on-github/set-up-copilot/configure-access-to-ai-models)

Choose a default model and give individual roles their own assignments as needed. For a shared configuration, use the `role_models` map in [the example settings file](../examples/copilot-role-models.json). Roles omitted from the map use the run's default model. The runner applies these settings to its own planning, implementation, and review calls, including runs started from chat with the `sdlc-run` skill.

```sh
python -m sdlc_team run --repo ../app --job ../inputs/job.json --settings examples/copilot-role-models.json
```

Open `/model` in the standalone Copilot CLI to check availability for the CLI sign-in. The runner blocks a pinned call if Copilot rejects its model or reports a different one. Use `--role-model ROLE=MODEL` for an explicit override. Each `run-summary.md` lists the configured selections and links to the CLI-reported models for completed calls. A resumed worker draft is regenerated if its role's model selection changes.

### Interactive plugin and individual agents

Open the Git checkout in VS Code and select the repository agent **SDLC Team** from [`.github/agents`](../.github/agents/sdlc-team.agent.md). On Windows the launcher loads the plugin using `--plugin-dir` for one session and selects `sdlc-team:sdlc-intake`. Both use the same skills. Windows chat commands can use `.\tools\run-python.cmd` in place of `python` for discovery of Python 3.12 or later.

If the operator trusts the saved checkout and its custom agents and skills, `"Start SDLC Team.cmd" --trust-saved-project` in Command Prompt adds that directory to the interactive session via `--add-dir`. This is optional because the CLI can load project agents and skills as trusted configuration. Ordinary launches preserve path prompts and do not grant blanket tool permissions.

For optional use across VS Code workspaces, choose **Chat: Install Plugin from Source** in the command palette if permitted and select the clone. Point chat at the original checkout for saved preferences and run history. If a client caches a copy, refresh it after updates. [VS Code plugin instructions](https://code.visualstudio.com/docs/agent-customization/agent-plugins#_install-a-plugin-from-source) · [Copilot CLI local plugins](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/plugins-creating)

- Choose `sdlc-intake` or ask Copilot to use `sdlc-run`. Either path uses the runner to create a plan and can use your existing ticket connector for intake. The chat workflow pauses before implementation until the operator approves the plan.
- Ask Copilot to use `sdlc-pdf-intake` when starting from a PDF ticket or specification; install `python -m pip install -r requirements-pdf.txt` (Microsoft MarkItDown + `pypdf`) for full PDF-to-Markdown conversion.
- Ask Copilot to use `sdlc-handoff` to verify and present a completed candidate or, when explicitly authorized, submit it through your chosen Git or code review workflow.
- Use `/agent` or ask the main Copilot agent to delegate a scoped task to `sdlc-chief`, `sdlc-qa`, `sdlc-feature-dev`, `sdlc-bug-hunter`, `sdlc-misc`, `sdlc-checker`, or `sdlc-repair`. These native profiles accept the inputs described in their prompts and return proposals. To deploy just the profiles in a repo, run `python -m sdlc_team export-agents ../app/.github/agents`.

Direct delegation to a native profile follows Copilot's custom-agent configuration. In the CLI, an explicit per-call model takes precedence over the user's `subagents` settings and the `.agent.md` model field. A parent session using server-selected Auto can cause a subagent to inherit the session model. [Copilot CLI model precedence and custom agent fields](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference#custom-agent-frontmatter-fields)

The plugin requires a Copilot session for interactive execution. The standalone runner can use either provider and is the reliable entry point for automation. See [Copilot custom agents](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/create-custom-agents-for-cli) and [plugin packaging](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/plugins-creating).

### Desktop and web smoke tests

Advanced setup offers an explicit opt-in to enable the CLI's bundled `computer-use` (Windows desktop apps: WPF, MFC, WinForms) and `browser-use` (ASP.NET Core web UI) plugins. The default leaves the CLI profile unchanged. Enabling the plugins affects future sessions in the current CLI profile. Organization policy and Copilot's ordinary tool approvals still apply. Marketplace installation loads the SDLC Team plugin. [Copilot CLI plugin activation](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference)

In a new interactive CLI session, check `/mcp list`, `/computer show`, or `/browser-use:doctor`. Computer use requires a supported local desktop and may ask for OS permissions. Browser use requires Node.js 22 or later and the GitHub Copilot browser extension. [Desktop requirements](https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/computer-use) · [Browser requirements](https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/browser-use)

For example, ask in chat, “Use computer use to launch the verified WPF desktop candidate, open the settings dialog, and report what happened.” The Python runner verifies the candidate with its saved MSBuild/dotnet/native test commands. Interactive smoke tests add firsthand observations for the human review.

## Tickets, documents and verification inputs

An operator-owned job describes acceptance criteria and trusted checks. See [the example job](../examples/job.json) and [ticket](../examples/ticket.json). Use a clean local checkout at the intended base commit. `target_branch` is handoff metadata and the checkout's `HEAD` determines the base. A job can stand on its own, with no tracker or ID. If you include a `ticket_id`, use the same ID as the attached ticket.

Pass a local file with `--ticket path/to/request.md` or `--ticket path/to/request.json`. Use `--ticket-md` or `--ticket-json` to specify a format explicitly. IDs are optional and can be integers or single lines of up to 200 printable characters. They never determine a Git branch or local filename.

```markdown
# [team/project#42] Keep drafts after a restart

## Acceptance criteria
- Reopen the last saved draft after restarting.
- Leave an existing draft intact if saving fails.
```

Omit the bracketed ID for a title-only heading. Short IDs like `#42` and `APP-123` can also precede the title without brackets.

```json
{
  "ticket_id": 42,
  "title": "Keep drafts after a restart",
  "description": "Preserve work across restarts.",
  "acceptance": ["Reopen the last saved draft after restarting."]
}
```

The reader accepts `title` or `summary`, `description` or `body`, and `acceptance` or `acceptance_criteria`. It can also extract Markdown criteria from the description. Fields can sit in a nested `fields` object or an MCP `structuredContent` result. It looks for an identifier in order of `ticket_id`, `key`, `number`, `iid`, `index`, then `id`. Add `ticket_source` to label the tracker and project when IDs overlap. Normalize ambiguous exports first. A ticket cannot supply verification commands, permissions, or a destination branch.

| Input | How the runner handles it |
| --- | --- |
| Numbered issues such as GitHub and Gitea exports | Uses `number`, `title` and `body` even when a separate internal `id` exists. |
| Keyed work items | Uses `key`, `fields.summary` and `fields.description`. Supports plain text and simple structured documents with headings, paragraphs, lists and code blocks. Convert unsupported rich content to reviewed Markdown. |
| Archived issue exports | Reads `id`, `title` and `content.raw`. A saved export works independently of the original service. |

Set `--project-profile` to a JSON file containing approved `checks` and optional `focus`, `write_paths`, `documents`, `target_branch`, `vs_dev_env`, `git_lfs`, and `limits`. File references in `documents` are relative to the profile. A job using a profile can narrow an approved write scope and add context. It uses the profile's checks. See [the Visual Studio 2026 C#/C++ desktop profile](../examples/desktop/project-profile.json), [the MSBuild `.sln` template](../examples/vs2026-msbuild-profile.json), and [utilities profile](../examples/utilities-project-profile.json).

Either ticket format works with an approved project profile and no separate job JSON. For an export without criteria, add an approved `acceptance` array using a job JSON. Attach extra Markdown or plain-text reference files using repeatable `--document` arguments.

- `documents` accepts UTF-8 Markdown and plain-text paths relative to the job file (up to 12 files, 64 KB each, 120,000 characters combined). Export PDFs, Word documents, or Confluence pages to text first. Include only the portions approved for transmission to the selected provider.
- `focus` and `write_paths` accept exact repo-relative paths, directory prefixes (`src/SimCore/`), glob patterns (`src/**/*.cs`, `native/*.cpp`), and `!` exclusions (`!tests/Golden/**`, `!**/*.sln`). Keep golden acceptance tests and verification infrastructure outside the write scope when practical.
- `checks` contains one or more objects with `name`, `argv`, and optional `timeout` (1–3600s, default 300), `cwd` (repo-relative directory), `env` (key/value map), `vs_dev_env` (`true`, `"x64"`, `"x86"`, `"arm64"` to initialize Visual Studio `VsDevCmd.bat`), and `continue_on_fail` (default `false` so a build failure skips downstream tests and goes straight to repair). Supported placeholders in `argv` include `{python}`, `{dotnet}`, `{msbuild}`, `{vstest}`, `{cmake}`, `{ctest}`, `{ninja}`, `{vs_install}`, `{build_dir}` (a clean per-attempt out-of-tree build directory outside the checkout), `{cache_dir}` (a persistent per-run cache directory across attempts), and `{checkout}`.
- `limits` optionally overrides default context and review budgets (`max_file_bytes`: 128 KB, `max_context_chars`: 300,000, `max_diff_bytes`: 250 KB, `max_log_bytes`: 12 KB, `max_inventory_bytes`: 60 KB).
- UTF-8 BOM and CRLF/LF line endings are preserved on committed files so Visual Studio `.cs`, `.xaml`, `.csproj`, and `.vcxproj` edits do not create noisy diffs. The runner detects Git LFS from the root `.gitattributes`. Set `"git_lfs": true` if a project configures it elsewhere. Candidate and verification checkouts hydrate assets from the source checkout's local LFS cache. Hydrate the source first if it has missing objects. Commits inherit the local checkout's `user.name` and `user.email` when configured.

### Project notes and test policy

Use existing repository instructions for shared rules. Where permitted, attach a human-maintained [SDLC-NOTES.md](../examples/SDLC-NOTES.md) with `--document` or include its path in the approved project profile's `documents` array. Paths in a profile are relative to the profile. The exact filename selects the brief for all implementation workers. The planner and reviewer see the supplied documents. Independent QA still receives only its contract and acceptance inputs. Write down durable decisions, their scope and where to confirm them. Leave out credentials, transcripts, customer data and temporary approvals. Notes are included in saved plans and model requests. Changed notes invalidate the old plan inputs.

Fresh plans targeting conventional test source paths require a `test_value` with distinct `exercise`, `failure` and `expected` descriptions. Names are a heuristic. The reviewer must still judge whether a test would catch the stated regression. A `verification_gap` stays visible in the plan, dashboard, report and handoff. Passing the configured checks does not establish that an unexercised path is safe.

The runner screens generated test edits and repairs for common combinations of a literal source filename, file reads and text searches. This heuristic can miss indirect access or flag legitimate file processing. For a parser or static analyzer that legitimately takes source as input, the project owner can add exact test file paths under `"source_input_tests": ["tests/ParserTests.cpp"]` in the approved profile. That option only exempts the listed paths from this screen. It grants no new write access. Keep static checks in the analyzer or build pipeline and use the affected rule and configuration when interpreting findings.

### Require real CTest results

For CMake 3.21 or newer, add `--no-tests=error` and `--output-junit` to an approved CTest command. Add a `ctest` object to the same check with a report filename and the expected test names. See the [Tideglass profile](../examples/tideglass/project-profile.json). The report must be new, inside the attempt's build directory, and contain distinct named CTest results. Empty suites, missing tests, skipped tests, mismatched totals and exit codes that disagree with the report block the run. A plain CTest command without the object only gets a check for the standard no-tests message on successful exit.

For a reproducible defect, set `ctest.baseline_failures` to the exact names that should fail before the fix. After plan approval the runner runs the approved checks through the last such suite in a separate unmodified checkout. An unexpected result stops the run before implementation. Every baseline case must appear and pass in the candidate. Omit this setting for changes without a known failing test. The [C# and C++ desktop example](../examples/desktop/project-profile.json) requires the native loader test without assuming the base builds.

Hold acceptance tests and their CMake definitions outside the write scope. These checks catch mistakes and missing evidence. A process running under your account can still alter files or fabricate output. Run untrusted candidates on isolated infrastructure.

### Independent QA

Use the [Tideglass profile](../examples/tideglass/project-profile.json) and its [C++ probe](../examples/tideglass/game/tests/probe.cpp) as a working example. This feature is optional. Existing profiles without a final `qa` check use the usual checks and review.

1. Put a deterministic test program outside the workers' edit scope. Add it as the final check, with approved `argv` and a `qa.contract` describing the inputs, rules, starting state and exact output format. Treat inputs as data. Never evaluate them as code or commands.
   Optionally specify `qa.input_chars` and `qa.expected_chars` as literal strings of allowed characters. These catch malformed data during planning. Check the meaning of each expected result separately.
2. During planning, the `qa` role receives the goal, acceptance criteria and contract. Its separate call receives no implementation, worker replies or mutation list. It may propose 1–32 distinct input lines with expected answers and must cover every numbered criterion. Review the examples in `plan.md` before approving. They are saved in `plan.json` and reused on resume. Implementation workers do not receive the cases.
3. The runner sends only the inputs to the probe on standard input. For each line, reset state and print one exact UTF-8 answer on standard output in order. Each input and answer is a nonempty printable line of at most 500 characters. The runner accepts up to 64 KiB of output. Use standard error for diagnostics. A wrong answer on the candidate blocks review so a person can check both the code and the expected result.
4. Optionally define up to six faults in `qa.mutations`. Each needs a unique `name`, a one-based `criterion`, an approved source `path`, a unique matching snippet `old` and its replacement `text`. The runner applies each change separately to the passing candidate in a disposable clone. It repeats every check except those with a `ctest` object, so budget for extra builds. The original candidate stays intact.
5. Only a normal probe exit and a wrong answer in a case assigned to the fault's criterion count as detection. A missing edit anchor, build failure, crash or malformed response is inconclusive. A surviving fault means the assigned cases missed it. Both outcomes stop the run at the first such fault. Review the test design before approving a revised plan.

Keep the `mutation-*` folders alongside the candidate. The report checks each mutation against the candidate commit and scores the saved outputs again. Ask Copilot “Which cases caught each fault?” Detection applies only to the selected examples and faults. The runner cannot prove the contract is correct or prevent arbitrary code running under your account from fabricating evidence.

### Connect an existing ticket MCP server

The interactive skill can use the MCP server already installed in your Copilot setup. For unattended intake, install the optional Python adapter in your environment using `python -m pip install -r requirements-mcp.txt`. These commands use an explicit server and tool. Names vary by company deployment.

```sh
python -m sdlc_team mcp-tools --config ../inputs/mcp-config.json --server ticket
python -m sdlc_team mcp-ticket --config ../inputs/mcp-config.json --server ticket --tool read_ticket --ticket-id 42 --id-arg number --id-type integer --id-field number --output ../inputs/issue.json
```

`mcp-tools` prints the server's argument schemas. `mcp-ticket` takes `--arguments` for extra fields such as the project or repository. Choose a read tool and match its schema. The ID argument defaults to `id` with string type. The runner compares the returned ID with the request before writing normalized ticket JSON. Use `--id-field` to choose a specific response field. It accepts a structured issue object or a single JSON text result containing the requested issue. The adapter supports stdio, Streamable HTTP, and SSE with Copilot-style `mcpServers` or VS Code-style `servers` configuration. It supports literal `env` and `headers` values and whole-value `${ENV_VAR}` substitutions. Keep credentials out of version control. Connector-specific SSO and unusual response wrappers can be handled through your existing interactive MCP session by saving a normalized issue JSON. See [Copilot MCP configuration](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers).

#### Gitea example

In chat, prefer an existing connected read tool. For the optional CLI adapter, save the following as a private `.sdlc-connectors.local.json` and replace the example host with your trusted server. Use an existing `GITEA_ACCESS_TOKEN` environment variable. Never put its value in the file or command. Only use connector configurations you trust, since they can launch a program.

```json
{
  "mcpServers": {
    "gitea": {
      "type": "stdio",
      "command": "gitea-mcp",
      "args": ["--read-only", "--host", "https://git.example.org/", "--tools", "issue_read"],
      "env": {"GITEA_ACCESS_TOKEN": "${GITEA_ACCESS_TOKEN}"},
      "tools": ["issue_read"]
    }
  }
}
```

Save `{"owner":"team","repo":"app","method":"get"}` as `request.local.json` with the correct project. Use a new output path for each read.

```sh
python -m sdlc_team mcp-tools --config .sdlc-connectors.local.json --server gitea
python -m sdlc_team mcp-ticket --config .sdlc-connectors.local.json --server gitea --tool issue_read --arguments request.local.json --ticket-id 42 --id-arg issue_number --id-type integer --output ticket.local.json
```

Pass the result to `run --ticket ticket.local.json --plan-only` with your project and checks. The adapter labels this ticket `gitea/team/app` using the server name and requested owner and repository. For other tracker layouts supply a nonsecret label with `--source`. Use `recent --ticket-id 42 --source gitea/team/app` to find matching runs. This label helps locate the run. Verify the selected repository separately before publication.

## Create and run automated tasks

For chat status requests, the plugin uses `python -m sdlc_team recent --ticket-id DEMO-41` to find runs and `python -m sdlc_team report <run-directory>` to check the selected result. Discovery reads up to 15 matching entries from a run root and its immediate groups. Set `--runs` on `recent` for a custom root. The report checks a completed candidate against its saved diff, check records, CTest reports where configured, handoff and review citations. It does not repeat tests or authenticate the author of the artifacts. Retain the candidate clone and logs. Missing or conflicting evidence prevents a positive report.

Add `--plan-only` to the normal run command to write `plan.md`, `plan.json`, and a board without coding. To execute after inspecting the plan, launch the same command with `--use-plan /path/to/plan.json`. A saved plan is pinned to the normalized job and the Git base commit. The same issue, profile, and document inputs must be available. `python -m sdlc_team status <run-directory>` prints its machine-readable board. `run` exits `0` for `planned` or `ready_for_human_review` and `2` for a blocked run.

When a worker fails, independent work can still finish and dependents of the failed ticket are marked as waiting. Read `run-summary.md` for individual outcomes and links to verification logs. To retry the same approved plan, use the same job inputs, replacing any mode flag with `--resume <prior-run-directory>`. The runner starts in a new clone, validates the saved plan against the same base and normalized job, and replays drafts whose recorded inputs and response match. Keep the generated plan with its board so the runner can check the recorded plan fingerprint before execution. It reruns tickets without matching drafts and performs fresh checks and review. Earlier runs with a saved plan can also be retried. Drafts without a validation receipt are regenerated.

Add `--resume-repairs` to `run --resume <blocked-run-directory>` to recover a recorded repair for an individual run. All worker drafts must match. The runner reconstructs only approved paths from the prior candidate commit, compares the complete Git tree and runs verification and review again. Keep the previous checkout intact. A new commit can have a different ID. Older runs without a repair checkpoint support ordinary draft reuse only. Both `run` and `execute` accept `--repairs 0` through `--repairs 6`. The default stays at one extra attempt.

Use the normal `run` invocation as a Windows Task Scheduler action, cron command, or a stage in your existing CI pipeline. Set its working directory to this toolkit and use absolute paths and a clean checkout for the job. If a pipeline fetches a ticket through MCP, put `mcp-ticket` before `run` with a fresh issue output path. Collect the per-run artifacts and treat `board.json` as the status authority. The scheduler should register the frequency and the list of approved jobs. Each invocation creates a separate run. Repeated invocations of the same job produce independent candidates, so deduplicate by ticket ID, project and base in the calling system if necessary.

## Review locally or publish to a Git remote

Successful runs contain `run-summary.md`, `board.json`, `plan.json`, `proof-N/results.json`, command logs, `review-N.json`, `candidate.diff`, `candidate.bundle`, `handoff.json`, and `handoff.md`. The run prints the directory and progress for each ticket and check. The verification clone and initial candidate clone also remain available there to inspect. A check launch error or timeout blocks the run and links its log directly from the summary. Use `--repairs 0` to inspect the first verification failure before asking for a repair. Check the final board status before using any candidate.

From any Git checkout containing the recorded base commit, verify the bundle and import its branch under an unused name. Substitute the full source branch from `handoff.json` for each occurrence of `SOURCE-BRANCH`.

```sh
git bundle verify /absolute/path/to/candidate.bundle
git fetch /absolute/path/to/candidate.bundle refs/heads/SOURCE-BRANCH:refs/heads/SOURCE-BRANCH
git show SOURCE-BRANCH
```

Compare the imported commit with `verified_commit` in `handoff.json`. The runner stops with local artifacts. For publication, name the destination remote or review service and the requested action. The `sdlc-handoff` skill supports host-specific submission through your chosen integration, subject to explicit authorization. A local review requires neither a tracker nor a remote.

### After a merge

Tell the chief “I merged PR #42” with the review link. The [handoff skill](../skills/sdlc-handoff/SKILL.md#after-a-merge) reads the host and resolves the original execution. The local dashboard has no host credentials or polling loop for PRs.

The local `record-merge` command relies on the caller to identify the host and supply its observations. It rechecks saved evidence, compares the recorded head and approved target, checks the local tracking ref against the supplied tip and verifies Git ancestry. It recognizes an exact commit, a two-parent merge with the candidate as second parent, or a single replacement commit on the original base with an identical tree. Other rewritten histories require manual inspection. A merge can include additional changes. Check `same_tree` before relying on the original review.

The command writes a checksummed `merge.json` beside the original board. It records a point-in-time observation. It cannot authenticate the caller, attest to current host state or prove that tests ran on the landing. Run history, saved plan links and the dashboard show the recorded outcome without rewriting candidate proof. The dashboard refreshes when this local file changes.

### Moving an existing setup to 0.10

Use `--ticket` for file intake, `ticket_id` for optional IDs, `mcp-ticket` for connector reads and `handoff.md` for new review summaries. Use a fresh clone after the history rewrite. Keep any private settings and previous runs separate. Older boards may require lookup by run directory. Regenerate and approve plans created under an earlier ticket schema before implementation.

## Limits and checks

Run the toolkit checks with `python -m unittest discover -s tests -v`. `--use-plan` runs an existing plan in a new directory. `--resume` also reuses matching worker drafts.

The starter handles small, scoped UTF-8 code changes in regular Git files. It bounds plan size, supplied context, and diff length so review receives the full candidate. Large generated files, binaries, and submodule changes require a different workflow. A clean clone provides version-control isolation. Configured checks execute candidate software with the permissions of the operating-system account. Use your CI or a dedicated VM when running code from repositories you do not fully trust. Keep run directories, prompts, and logs under the same data policy as your source and tickets.

## Related skills and plugins

[BMad Method](https://github.com/bmad-code-org/BMAD-METHOD) has detailed product, planning, architecture, build, and review skills. It can help shape a job's upstream requirements. [Awesome Copilot](https://github.com/github/awesome-copilot) catalogs language-specific prompts, test skills, and plugins. This toolkit ships its own profiles and skills so its automated path can enforce the same workflow on both providers.
