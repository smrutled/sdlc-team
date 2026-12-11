# SDLC Team maintainer guide

Run a development task through planning, implementation, independent review, and executable checks. The runner works on a disposable clone of a local Git repository and prepares a change request handoff for a person. Use GitHub Copilot subscription models on the work machine and an OpenAI-compatible endpoint for local testing.

For chat setup, start with [the quick start](../README.md). Run commands in this guide from the repository root.

## How the team works

| Role | Responsibility |
| --- | --- |
| CHIEF | Reads the issue and supporting documents, then creates dependency-ordered tickets with acceptance criteria and specific file paths. |
| FEATURE_DEV, BUG_HUNTER, MISC | Propose scoped changes as separate model calls with their own ticket and file context. Independent tickets can run in parallel. Dependents also receive their prerequisites' resulting files. |
| CHECKER | Reviews the committed candidate against the issue, current source, diff, and check evidence in a fresh model call. |
| Repair specialist | Addresses concrete check failures or review findings within the plan's allowed paths, subject to a retry budget. |
| Runner | Owns the board, validates proposals, commits in the isolated clone, runs operator-configured commands, and prepares the handoff. |

The model never supplies the commands the runner executes. The runner verifies the candidate commit in a fresh clone and requires every configured check to exit zero and a passing independent review. A repair creates a new commit and repeats both gates. A task's `done` state means it passed those gates and is awaiting human review. Each model call gets only the context needed for its stage. A single model can fill every role.

## Try it locally

Requires Python 3.12+ and Git 2.28+ on Windows, macOS, or Linux. The core runner uses Python's standard library. Run commands from the root of this repository. These single-line commands work in PowerShell and POSIX shells with `python` on PATH. Use `python3` where that is the executable name.

```sh
python examples/create_demo.py ../sdlc-demo-game --scenario game
python -m sdlc_team run --repo ../sdlc-demo-game --ticket-md examples/tickets/DEMO-24.md --project-profile examples/game/project-profile.json --runs ../sdlc-runs --provider local --endpoint http://your-model-host:8888/v1 --model YOUR_MODEL_ID --repairs 2 --plan-only
```

Use the server's advertised model ID from `/v1/models`. Set `SDLC_LOCAL_API_KEY` in the process environment if your local endpoint requires a bearer token. Use `--reasoning-effort` only when the endpoint supports it. Start with `--workers 2` and adjust for endpoint capacity. For a smaller parallel test, create the default demo without `--scenario game` and use `--ticket-json examples/tickets/DEMO-12.json --project-profile examples/utilities-project-profile.json`.

## Use GitHub Copilot on the work machine

Install or update the [GitHub Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli). Sign in with the organization-enabled Copilot account using `copilot login`. The runner calls the installed CLI in programmatic mode and selects `auto` by default. To pin a model, pass a subscription model ID shown by `/model`. The runner clears custom provider settings for child calls and supplies an empty provider registry. It uses the existing Copilot login or standard Copilot authentication environment. Use `--copilot-exe` if `copilot.exe` is installed outside `PATH`.

```sh
python -m sdlc_team run --repo ../app --job ../inputs/job.json --ticket-json ../inputs/issue.json --runs ../sdlc-runs --provider copilot
```

For a service account, sign in as the identity that will actually run the job and configure approved Copilot authentication for that identity. You can set `COPILOT_HOME` during sign-in and pass the same settings directory with `--copilot-home` for the run. A dedicated Copilot home without interactive MCPs or plugins is suitable for unattended inference. Keep the interactive plugin and company connectors in the regular Copilot profile. See [Copilot CLI authentication](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli) and [programmatic use](https://docs.github.com/en/copilot/how-tos/copilot-cli/automate-copilot-cli/run-cli-programmatically).

### Interactive plugin and individual agents

Set `SDLC_TEAM_HOME` to the toolkit's absolute path. From the toolkit root, run `$env:SDLC_TEAM_HOME = (Get-Location).Path` in PowerShell or `export SDLC_TEAM_HOME="$PWD"` in a POSIX shell. Start `copilot --plugin-dir ./` to load the plugin for one session, or pass the toolkit's absolute path to `--plugin-dir` from another directory. For a managed rollout, publish this directory through your company's Copilot plugin marketplace. In CLI 1.0.125, `copilot plugin install ./` also works, with a deprecation warning for direct installs.

- Choose `sdlc-intake` or ask Copilot to use `sdlc-run`. Either path uses the runner to create a plan and can use your existing ticket connector for intake. The chat workflow pauses before implementation until the operator approves the plan.
- Ask Copilot to use `sdlc-handoff` to verify and present a completed candidate or, when explicitly authorized, submit it through your configured Git host MCP tool.
- Use `/agent` or ask the main Copilot agent to delegate a scoped task to `sdlc-chief`, `sdlc-feature-dev`, `sdlc-bug-hunter`, `sdlc-misc`, `sdlc-checker`, or `sdlc-repair`. These native profiles accept the inputs described in their prompts and return proposals. To deploy just the profiles in a repo, run `python -m sdlc_team export-agents ../app/.github/agents`.

The plugin requires a Copilot session for interactive execution. The standalone runner can use either provider and is the reliable entry point for automation. See [Copilot custom agents](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/create-custom-agents-for-cli) and [plugin packaging](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/plugins-creating).

## Tickets, documents, and verification inputs

An operator-owned job describes acceptance criteria and trusted checks. See [the example job](../examples/job.json) and [ticket](../examples/ticket.json). Use a clean local checkout at the intended base commit. `target_branch` is handoff metadata and the checkout's `HEAD` determines the base. A ticket JSON input supports the nested shape `{"key":"APP-123","fields":{"summary":"...","description":"..."}}` or the flat MCP shape with top-level `key`, `summary`, and plain-text `description`.

Set `--project-profile` to a JSON file containing approved `checks` and optional `focus`, `write_paths`, `documents`, and `target_branch`. File references in `documents` are relative to the profile. A job using a profile can narrow an approved write scope and add context. It uses the profile's checks. Here are [game](../examples/game/project-profile.json) and [utilities](../examples/utilities-project-profile.json) profiles to try.

A local Markdown ticket starts with `# APP-123 Ticket title` and contains acceptance bullets under `## Acceptance criteria`. Give it to `--ticket-md`. A JSON issue can carry a top-level `acceptance` array. Either form can be used with a project profile and no separate job JSON. For an export without criteria, add an approved `acceptance` array using a job JSON. Attach extra Markdown or plain-text reference files using repeatable `--document` arguments.

- `documents` accepts UTF-8 Markdown and plain-text paths relative to the job file. Export PDFs, Word documents, or Confluence pages to text first. Include only the portions approved for transmission to the selected provider.
- `focus` lists committed files CHIEF should see, such as relevant code, tests, and repository conventions. `write_paths` can limit the entire run to exact repo-relative paths. Keep acceptance tests and verification infrastructure outside that write scope when practical.
- `checks` contains one or more `{ "name": "Unit tests", "argv": ["{python}", "-m", "unittest", "discover"], "timeout": 300 }` objects. Each verification round starts with a fresh candidate checkout and runs these commands in order. `{python}` resolves to the runner's interpreter. Install needed tools and project dependencies in the verification environment or provide an explicit, trusted setup check. Use the actual platform-appropriate executable or an explicit shell invocation in the trusted configuration.

### Connect an existing ticket MCP server

The interactive skill can use the MCP server already installed in your Copilot setup. For unattended intake, install the optional Python adapter in your environment using `python -m pip install -r requirements-mcp.txt`. These commands use an explicit server and tool. Names vary by company deployment.

```sh
python -m sdlc_team mcp-tools --config ../inputs/mcp-config.json --server ticket
python -m sdlc_team mcp-ticket --config ../inputs/mcp-config.json --server ticket --tool get_issue --issue APP-123 --key-arg issue_key --output ../inputs/issue.json
```

`mcp-tools` prints the server's argument schemas. `mcp-ticket` can take `--arguments` for additional fields required by your tool. It accepts a structured issue object or a single JSON text result containing the requested issue. The adapter supports stdio, Streamable HTTP, and SSE with Copilot-style `mcpServers` or VS Code-style `servers` configuration. It supports literal `env` and `headers` values and whole-value `${ENV_VAR}` substitutions. Keep credentials out of version control. Connector-specific SSO and unusual response wrappers can be handled through your existing interactive MCP session by saving a normalized issue JSON. See [Copilot MCP configuration](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers).

## Create and run automated tasks

Add `--plan-only` to the normal run command to write `plan.md`, `plan.json`, and a board without coding. To execute after inspecting the plan, launch the same command with `--use-plan /path/to/plan.json`. A saved plan is pinned to the normalized job and the Git base commit. The same issue, profile, and document inputs must be available. `python -m sdlc_team status <run-directory>` prints its machine-readable board. `run` exits `0` for `planned` or `ready_for_human_review` and `2` for a blocked run.

Use the normal `run` invocation as a Windows Task Scheduler action, cron command, or a stage in your existing CI pipeline. Set its working directory to this toolkit and use absolute paths and a clean checkout for the job. If a pipeline fetches a ticket through MCP, put `mcp-ticket` before `run` with a fresh issue output path. Collect the per-run artifacts and treat `board.json` as the status authority. The scheduler should register the frequency and the list of approved jobs. Each invocation creates a separate run. Repeated invocations of the same job produce independent candidates, so deduplicate by issue key and base in the calling system if necessary.

## Hand off to a Git hosting service

Successful runs contain `board.json`, `plan.json`, `proof-N/results.json`, command logs, `review-N.json`, `candidate.diff`, `candidate.bundle`, `handoff.json`, and `pull-request.md`. The run prints the directory. The verification clone and initial candidate clone also remain available there to inspect. A blocked run can contain a provisional diff and logs. Check the final board status before using any candidate.

From a clone of the target Git repo with the recorded base commit, import the verified branch locally. Substitute the full source branch from `handoff.json` for both occurrences of `SOURCE-BRANCH`.

```sh
git fetch /absolute/path/to/candidate.bundle refs/heads/SOURCE-BRANCH:refs/heads/SOURCE-BRANCH
git show SOURCE-BRANCH
```

Review the diff and push that branch through your normal Git process when ready. Open the pull request in the Git host using `pull-request.md` or ask the interactive `sdlc-handoff` skill to use your Git host MCP. The skill checks that the pushed source head matches the verified commit before filing the PR. The scheduled runner stops with local artifacts.

## Limits and checks

Run the toolkit checks with `python -m unittest discover -s tests -v`. `--use-plan` runs an existing plan in a new directory. An interrupted or blocked execution can be inspected through its board and logs before starting a fresh run.

The starter handles small, scoped UTF-8 code changes in regular Git files. It bounds plan size, supplied context, and diff length so review receives the full candidate. Large generated files, binaries, and submodule changes require a different workflow. A clean clone provides version-control isolation. Configured checks execute candidate software with the permissions of the operating-system account. Use your CI or a dedicated VM when running code from repositories you do not fully trust. Keep run directories, prompts, and logs under the same data policy as your source and tickets.

## Related skills and plugins

[BMad Method](https://github.com/bmad-code-org/BMAD-METHOD) has detailed product, planning, architecture, build, and review skills. It can help shape a job's upstream requirements. [Awesome Copilot](https://github.com/github/awesome-copilot) catalogs language-specific prompts, test skills, and plugins. This toolkit ships its own profiles and skills so its automated path can enforce the same workflow on both providers.
