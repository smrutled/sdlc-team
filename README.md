# SDLC Team

Tell GitHub Copilot what you want to change. The team proposes a plan, waits for you to approve it, then works in a separate copy of the project. You get the changes, test results and a review to check before publishing.

## Start here on Windows

1. **First time only**, double-click [Setup SDLC Team.cmd](Setup%20SDLC%20Team.cmd) in the folder IT gave you. If the local checks pass, press **Enter** to finish. You can skip the model settings. If a line starts with **FIX**, see [Get help](#get-help).
2. **Everyday use**, double-click [Start SDLC Team.cmd](Start%20SDLC%20Team.cmd). Sign in with your work account if prompted. This opens Copilot with the team already selected.
3. **Type one message.** A good first try is a practice project that uses no company files.

> Plan the C++ game sample DEMO-41. Explain what is broken and how you will test the fixes. Wait for me to approve.

Check the proposed files and tests. Say **Run this plan** to proceed, or describe what you want changed. When it finishes, ask **What passed, what failed, and what still needs a person to check?**

## Use your own project

Choose **2** in Setup to remember your project, then paste its folder path. Select **Yes** for a test profile only if your project owner approved this version. It contains commands that can run on your computer. If unsure, press Enter to save just the folder for a new project. If a previously saved profile changes, have the owner check it before saving again.

Describe a change in your own words, attach an approved ticket, or give a ticket ID if your team has connected the tracker. You can also paste the folder path in chat instead of saving it.

> In my saved project, add a way to reopen a saved message. If the file is invalid, keep the current message open and explain the error. Show me the plan first.

Use approved work material only. Planning can send ticket text, documents and project context to Copilot. Never paste passwords, tokens or real customer records. If a permission prompt is unclear, stop and ask your team lead.

## Talk to the team

| If you want to… | Say this |
| --- | --- |
| Get oriented | “Help me get started.” |
| Check prerequisites | “Check my setup.” |
| Check progress | “What happened on the latest DEMO-41 run?” |
| Investigate a failure | “Explain why it stopped. Don't retry yet.” |
| Challenge a result | “Which tests failed before the fix? Which QA cases caught the injected faults?” |
| Retry an approved plan | “Resume that run.” |

A status lookup checks the saved evidence. It does not rerun tests. A result marked **ready for human review** is still local. Review the diff before anyone publishes it.

## Already using Copilot Chat?

- **VS Code** — Open your project, start a Copilot chat and select **sdlc-intake**. If IT permits local plugins, press **Ctrl+Shift+P**, select **Chat: Install Plugin from Source**, choose the SDLC Team folder and start a new chat. [VS Code instructions](https://code.visualstudio.com/docs/agent-customization/agent-plugins#_install-a-plugin-from-source)
- **GitHub Copilot app** — Use the company plugin from **Customize**. Start a local session on **This computer** and select **sdlc-intake**. [Copilot app instructions](https://docs.github.com/en/copilot/how-tos/github-copilot-app/customize-github-copilot-app)
- **Visual Studio** — Keep your solution open and use **Start SDLC Team.cmd** alongside it.
- **macOS or Linux** — From the toolkit folder, run `python3 -m sdlc_team setup` once, then `python3 -m sdlc_team chat`.

## Get help

| What you see | What to do |
| --- | --- |
| FIX PYTHON, GIT, CLI, PLUGIN or TOOLS | Give IT the code and the missing tool name. |
| FIX PROJECT, PROFILE or CHANGED | Ask the project owner to confirm the checkout, test commands and permitted files. |
| FIX PROVIDER or SETTINGS | Open Setup and choose **3** for advanced settings. Use your work Copilot account. |
| FIX STORAGE or LOCATION | Ask IT for a private, writable data folder outside the project. |
| Plugin missing or blocked | Ask IT whether the team plugin and Copilot CLI are approved. Leave managed permissions in place. |

Local checks only verify prerequisites. Sign-in, company permissions and a working build still need to be confirmed. Share the code with support instead of sending a full run folder.

## Practice tickets

Each sample uses a disposable project. No ticket tracker or Git host connection is needed.

| Ticket | Demo |
| --- | --- |
| [DEMO-30.md](examples/tickets/DEMO-30.md) | Add summary statistics across a Visual Studio 2026 C++ dynamic DLL and C# MEF plugin library. |
| [DEMO-41.md](examples/tickets/DEMO-41.md) | Fix two regressions in [Tideglass](examples/tideglass/game/README.md), a three-level C++17 sailing puzzle. Prove three tests fail before the fixes and seven pass afterward. Challenge the independent QA cases with three seeded faults. |
| [DEMO-12.json](examples/tickets/DEMO-12.json) | Add two independent Python utilities and their tests. |
| [DEMO-24.md](examples/tickets/DEMO-24.md) or [DEMO-24.json](examples/tickets/DEMO-24.json) | Implement Lantern Courier, a terminal puzzle. |

## For project owners and IT

Start with the [corporate rollout guide](docs/rollout.md). See the [runner guide](docs/runner.md) for [model assignments](docs/runner.md#choose-a-model-for-each-role), [independent QA](docs/runner.md#independent-qa), build profiles, interactive checks and automation.
