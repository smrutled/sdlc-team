# Using the team from a Git checkout

Each developer can clone the repository, follow the [quick start](../README.md) and work with a separate project. Use the clone as the toolkit root. It contains the Python runner, plugin manifest, agents and skills. No marketplace or global plugin registration is needed for the included Windows launcher.

## Optional paths

The launcher sets `SDLC_TEAM_HOME` for its session. If you start chat from another project, give it the path to the clone or set `SDLC_TEAM_HOME` to that folder.

Chat stores settings in `.sdlc-settings.local.json` and run history in `.sdlc-runs` inside the clone by default. Both are ignored by Git. To put these in a separate private folder, set `SDLC_TEAM_DATA` to an absolute path outside the product. Changing that path does not move old files. For automation, use `--settings` to specify the saved file. Without a data override the command line writes runs under its working directory.

## Prepare a project once

- Provide a reviewed profile with an explicit, narrow `write_paths` list and trusted build and test commands. Keep the tests, test harness and profile outside the allowed edit scope. See the [C++ example](../examples/tideglass/project-profile.json) and [C# and C++ example](../examples/desktop/project-profile.json).
- Review associated scripts, dependencies, build definitions and referenced documents. A profile may point to files outside the checkout. Keep credentials out of profiles, ticket text, arguments, logs and documents.
- Put the approved profile at `.sdlc/project.json` or supply its location through advanced setup. Tell developers how to identify the approved version. Option **2** remembers one project. Saving an approved profile records a SHA-256 fingerprint of its parsed JSON, including environment values. Whitespace and key order do not affect it. This does not cover the contents of referenced files.
- After a profile update, have the project owner review it. Save the project again and create a fresh plan. Older settings without a fingerprint remain usable. Save them again to enable change detection.

## Troubleshooting

Run **Setup SDLC Team.cmd** to check the local tools. A diagnostic can also be run with `python -m sdlc_team doctor --repo <folder>`. It checks tool discovery, Git metadata and profile structure. It does not run project commands, contact a model, verify sign-in or test actual write access.

If the chat client cannot obtain permission to run a diagnostic, use the local setup check where permitted. Keep run folders private. They can contain full source clones, ticket data, model output, logs and patches. Profile fingerprints help detect changes to saved checks. They do not authenticate approvals.

Builds execute code with the current user's privileges. A separate Git clone protects the original checkout from ordinary edits but offers no process isolation. Use an approved isolated build environment for untrusted code. Require human review and normal repository protections before merging.
