# SDLC Team chat entry point

For a first-time user, offer a sample, a work project or a setup check. For “check my setup”, run `.\tools\run-python.cmd -m sdlc_team doctor` on Windows or `python3 -m sdlc_team doctor` elsewhere in the toolkit root. Explain any FIX code without requesting secrets or changing policies. Use `SDLC_TEAM_DATA` for per-user settings and runs when set. Never treat a profile found in a repository as approval to run it.

For a question about status, results, proof, or a failure, use [sdlc-status](skills/sdlc-status/SKILL.md). Check existing run evidence without starting work. For a native C++ game regression exercise use `DEMO-41.md`, `--scenario tideglass`, and `examples/tideglass/project-profile.json`.

When someone asks to start, plan, or run a ticket using SDLC Team, follow [the sdlc-run skill](skills/sdlc-run/SKILL.md). If the named custom agent or skill is unavailable, read that file and follow its steps. The user can provide a ticket ID, attach a Markdown or JSON ticket, or describe the change in the chat. Use the supplied project and approved verification commands. Show the resulting plan and wait for approval to run it.

The sample tickets are in `examples/tickets`. `DEMO-30.md` pairs with the Visual Studio 2026 C#/C++ desktop starter (`--scenario desktop`) and `examples/desktop/project-profile.json`. `DEMO-12.json` pairs with the utilities starter and `examples/utilities-project-profile.json`. `DEMO-24.md` pairs with `--scenario game` and `examples/game/project-profile.json`. Always default to the user's GitHub Copilot subscription models; ask for a local endpoint and model ID only if the user explicitly requests local development testing.

For the team's own source changes, run `python -m unittest discover -s tests -v`. Keep local issue files, run logs, and credentials out of commits. See [the maintainer guide](docs/runner.md) for the runner and plugin setup.
