# SDLC Team chat entry point

When someone asks to start, plan, or run a ticket using SDLC Team, follow [the sdlc-run skill](skills/sdlc-run/SKILL.md). If the named custom agent or skill is unavailable, read that file and follow its steps. The user can provide a ticket ID, attach a Markdown or JSON ticket, or describe the change in the chat. Use the supplied project and approved verification commands. Show the resulting plan and wait for approval to run it.

The sample tickets are in `examples/tickets`. `DEMO-24.md` pairs with the game starter and `examples/game/project-profile.json`. `DEMO-12.json` pairs with the utilities starter and `examples/utilities-project-profile.json`. Ask for an endpoint and model ID only if the user chooses to run a demo on a local model. Otherwise use their Copilot subscription.

For the team's own source changes, run `python -m unittest discover -s tests -v`. Keep local issue files, run logs, and credentials out of commits. See [the maintainer guide](docs/runner.md) for the runner and plugin setup.
