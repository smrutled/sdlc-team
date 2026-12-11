# SDLC Team

Start a software development ticket in Copilot Chat. Review the plan in the chat, then tell the team to run it. The runner gives work to specialist agents, checks the resulting code, and prepares a pull request draft for human review.

## Start a ticket in chat

1. **Open VS Code or GitHub Copilot.** Use the Copilot chat in VS Code or a session on **This computer** in the GitHub Copilot app. Open this toolkit as a local folder for a demo, or open the local checkout of the project you want to change.
2. **Choose `sdlc-intake`** from the `sdlc-team` plugin. If you opened this toolkit folder, you can also ask the main agent to use **SDLC Team** by name.
3. **Give it a ticket.** Paste a ticket ID, attach a Markdown or JSON ticket, or describe what you want in plain language. The agent will ask only for missing information it needs to plan the work.
4. **Review the plan.** Say **Run this plan** when it looks right, or describe what you want changed. After the run, the agent shares the results and the pull request draft, if the checks pass.

Try one of these messages.

> Use SDLC Team to plan the sample ticket DEMO-24. Show me what the team will change and what it will test.

> Use SDLC Team to plan APP-123 from the tracker for this project. Show me the plan first.

> Use SDLC Team to plan the attached ticket. Ask me about any acceptance criteria the team can't determine.

## Try it without the tracker

The [sample ticket folder](examples/tickets/) contains two fictional issues.

| Ticket | Demo |
| --- | --- |
| [DEMO-24.md](examples/tickets/DEMO-24.md) or [DEMO-24.json](examples/tickets/DEMO-24.json) | Implement Lantern Courier, an original terminal puzzle. |
| [DEMO-12.json](examples/tickets/DEMO-12.json) | Add two independent Python utilities and their tests. |

The agent creates a disposable demo checkout for either ticket. If you ask to use a local model, give it your endpoint URL and model ID. A demo requires no the tracker or the Git host connection. For local testing with your own tickets, put them in `local-tickets/` and attach the file in chat. Git ignores that folder.

## One-time setup

**Runner.** Install Python 3.12+, Git, and the standalone GitHub Copilot CLI. Sign in to the CLI with your work Copilot account. The VS Code and Copilot app integrations use that CLI for the verified workflow. A teammate can do the initial setup and provide a project profile with approved test commands. To try the toolkit locally as a separate chat session on Windows, double-click **Start SDLC Team.cmd**. [Copilot CLI setup and sign-in](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli)

**VS Code.** Open **Chat: Open Customizations** and use the Agent Customizations editor to install the plugin from this local folder. After the repo is published, users can add the published GitHub repo under **Browse → Configure Marketplaces**, then install **sdlc-team**. Open Chat with the **Copilot** harness and choose **sdlc-intake**. [VS Code plugin setup](https://code.visualstudio.com/docs/agent-customization/agent-plugins)

**GitHub Copilot app.** After the repo is published, use **Customize** and its marketplace settings to add the GitHub repo. Search for **sdlc-team** under **Browse** and click **Install**. Start a session on **This computer** and choose **sdlc-intake** in the agent picker. While testing a local clone, open the toolkit with **Open local folder** and ask the main agent to follow the toolkit's `AGENTS.md` to plan a sample. [Copilot app setup](https://docs.github.com/en/copilot/how-tos/github-copilot-app/customize-github-copilot-app)

If you open a separate project, give the agent the local path to the toolkit once, or have your setup owner set `SDLC_TEAM_HOME` to that folder before starting the app. For ticket intake and the Git host submission, use your company's existing connectors. In the absence of a ticket connector, attach an exported ticket or paste its text. Opening a pull request is a separate action you can request after seeing a verified draft.

## For project owners

Give the agent the path to an approved project profile, or keep it at `.sdlc/project.json` in the product repo. A profile names the checks that may run and can limit which files the team may edit. Start with [the example profile](examples/utilities-project-profile.json) and substitute the product's actual checks.

The [maintainer guide](docs/runner.md) covers CLI use, local formats, verification, automation, and the tracker and the Git host setup. The marketplace manifest is [in this repo](.github/plugin/marketplace.json), so when the repo is published it can serve as the plugin marketplace.
