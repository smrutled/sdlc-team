# SDLC Team for managed workstations

Give developers a shortcut to **Start SDLC Team.cmd** and the [first-use guide](../README.md). They can ask one agent for a change, review a plan and ask for evidence. Project owners maintain the build and test instructions.

## Before distributing the plugin

1. Confirm which projects, ticket data and source files may be sent to GitHub Copilot. Planning can send material before implementation is approved. Confirm CLI access, allowed models, plugin sources and connectors with the organization administrator. See [enterprise CLI controls](https://docs.github.com/en/copilot/how-tos/copilot-cli/administer-copilot-cli-for-your-enterprise).
2. Distribute an approved release of this entire folder, including the Python package, agents and skills. Supply Python 3.12+, Git 2.28+ and GitHub Copilot CLI through your normal software distribution channel. Core features need no pip packages. Provide the build tools the project requires. Use a standard user account.
3. For VS Code and the Copilot app, publish the [marketplace manifest](../.github/plugin/marketplace.json) and matching plugin in an approved repository. Administrators can [configure plugins for organization teams](https://docs.github.com/en/copilot/how-tos/administer-copilot/manage-for-organization/configure-plugins-for-organization-teams) on supported clients. Verify **sdlc-intake** appears for a pilot user. The Windows launcher loads the local plugin for that CLI session. Use it only where local plugins and command scripts are allowed.
4. Configure the environment below before starting clients. A shared toolkit should be read-only to developers. Give each user a private, writable data folder outside every product checkout. Set its access controls and retention through IT. Keep it off shared and synced drives unless explicitly approved.

| Environment setting | Recommended value and purpose |
| --- | --- |
| `SDLC_TEAM_HOME` | Absolute path of the approved toolkit, for example `C:\Company\SDLC Team`. Helps chat find the runner across projects. |
| `SDLC_TEAM_DATA` | Absolute, expanded per-user path such as `C:\Users\Example\AppData\Local\Company\SDLC`. Holds `.sdlc-settings.local.json` and `.sdlc-runs`. |
| `SDLC_TEAM_WORK_ONLY` | Set to `1` for company use. The runner rejects local models and requires a plan step. Setup omits development providers and the option to enable desktop and browser controls. |

Without a data override, setup uses the toolkit folder and the CLI writes runs under its working directory. Chat uses the toolkit as its working directory. Changing the data folder does not move existing runs. Explicit paths such as `--settings` and `--runs` still take precedence. Work-only mode loads the default settings file for `run` when present. Other automation should pass `--settings` explicitly.

## Prepare a project once

- Provide a reviewed profile with an explicit, narrow `write_paths` list and trusted build and test commands. Keep the tests, test harness and profile outside the allowed edit scope. See the [C++ example](../examples/tideglass/project-profile.json) and [C# and C++ example](../examples/desktop/project-profile.json).
- Review associated scripts, dependencies, build definitions and referenced documents. A profile may point to files outside the checkout. Keep credentials out of profiles, ticket text, arguments, logs and documents.
- Put the approved profile at `.sdlc/project.json` or supply its location through advanced setup. Tell developers how to identify the approved version. Option **2** remembers one project. Saving an approved profile records a SHA-256 fingerprint of its parsed JSON, including environment values. Whitespace and key order do not affect it. This does not cover the contents of referenced files.
- After a profile update, have the project owner review it. Save the project again and create a fresh plan. Older settings without a fingerprint remain usable. Save them again to enable change detection.

## Pilot checklist

1. Run **Setup SDLC Team.cmd** and press Enter. Expect the work-only indicator and no setup changes. A local diagnostic can also be run with `python -m sdlc_team doctor --repo <folder>`. It checks tool discovery, Git metadata and profile structure. It does not run project commands, contact a model, verify sign-in or test actual write access.
2. Open your approved chat client. Keep tool approvals enabled. In a session that cannot prompt for permission, chat may be unable to run the diagnostic. Do not grant general Python or shell access to automate this check. Ask **Help me get started** and **Check my setup**. Check that no ticket runs, and that a restricted user gets an actionable message if access is missing.
3. Use only the fictional DEMO-41 sample for the first end-to-end test. Check the plan and file scope before saying **Run this plan**. Verify that the baseline failures, fixed tests and QA results are visible in a new chat using the same data directory. Test each client you intend to deploy.
4. Send only the relevant FIX code and tool name to support. Keep run folders private. They can contain full source clones, ticket data, model output, logs and patches. Retain the evidence for the review period specified by your organization.

## Limits

Work-only mode and profile fingerprints help prevent mistakes. A user with control over the environment or toolkit can change them. They do not authenticate a person's plan approval or enforce organization policy. Existing browser and desktop permissions remain unchanged. Administer model access, application permissions, network restrictions and publishing rights separately.

Builds execute code with the current user's privileges. A separate Git clone protects the original checkout from ordinary edits but offers no process isolation. Use an approved isolated build environment for untrusted code. Require human review and normal repository protections before merging.
