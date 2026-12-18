# SDLC Team

Talk to one **SDLC Team chief** in GitHub Copilot. The chief assigns the work, keeps each ticket on its own branch and brings the results back to your chat. You decide which plans to run, what needs another pass and when to open a pull request. The dashboard is optional.

## Start from Git

You need Git, Python 3.12 or newer and the standalone GitHub Copilot CLI. Use your usual Copilot sign-in. The core team runs directly from this folder. There is no installer, package restore or required setup wizard.

1. **Clone this repository** into its own folder. In VS Code, press **Ctrl+Shift+P**, choose **Git: Clone**, paste `https://github.com/smrutled/sdlc-team.git` and open the resulting folder. If you already have a clone, use it.
2. **Open the team** using any one of the options below.
3. **Type “Help me get started”** or paste the sample request.

| Where you work | How to open SDLC Team |
| --- | --- |
| Windows | Double-click **[Start SDLC Team.cmd](Start%20SDLC%20Team.cmd)** in File Explorer. It loads the plugin from this clone and selects the chief (`sdlc-intake`). |
| VS Code | Open the cloned **sdlc-team** folder. In Copilot Chat select **SDLC Team** in the agent picker. If it is missing, ask the main agent to follow this folder's `AGENTS.md`. |
| GitHub Copilot app | Open the clone as a local folder, choose **This computer** and ask Copilot to use SDLC Team from this folder. |
| macOS or Linux | In the cloned folder run `python3 -m sdlc_team chat`. |

## Work in one chat

With a project and ticket access set up, a conversation might go like this.

| When | What you can say |
| --- | --- |
| Save a project fact | “Remember that the host loads this DLL through the public API. Show me the proposed notes first.” |
| Return to work | “Where were we? Show me just the blockers and decisions for this project.” |
| Investigate | “In parallel, trace the callers of common.cpp and find out which tests actually exercise them.” |
| Start | “Plan APP-42 and APP-43 separately. Show me how you'll test each one.” |
| Approve | “Run both plans in parallel in the background. Keep this chat available.” |
| Check progress | “What needs my attention? Show me what passed and what you couldn't verify.” |
| Ask about a decision | “Read the APP-42 reviewer's session. What did it flag, and which tests support that?” |
| Give feedback | “APP-42 still misses empty input. Plan a fix. Leave APP-43 alone.” |
| Publish | “I reviewed APP-43. Open a draft PR against main.” |
| After you merge | “I merged that PR. Check what landed and whether the other PRs have conflicts.” |

If several PRs are in play, paste the PR link. The chief can find the saved work from a new chat on the same machine. Keep using the same toolkit clone and run folder.

## Try a sample first

> Which samples can I try on this computer?

The team checks for build tools locally. It waits for you to pick a project before planning.

> Plan the C++ game sample DEMO-41. Explain what is broken and how you will test the fixes. Wait for me to approve.

This sample uses a disposable project. Building it needs Visual Studio C++ tools, CMake and Ninja on Windows. For a Python-only sample, ask for **DEMO-12** instead.

Check the proposed files and tests. Say **Run this plan** to proceed, or describe what you want changed. When it finishes, ask **What passed, what failed, and what still needs a person to check?**

## Give several issues to separate teams

Paste a list of issues into Copilot Chat or attach the tickets. For example,

> Plan issues 101 through 108 from my tracker for my saved project. Use four teams. Give each issue its own branch even if several teams touch the same file. Show me all plans before starting.

You can use an existing personal skill in the same chat.

> Use my report reader on this file. Give SDLC Team one item per finding. Group findings only when one fix covers them. Show me the proposed groups and checks before running anything.

Each item gets its own team, Git worktree, branch, checks and review. A group shares one branch and retains each member's ID. Once you've reviewed the plans, say **Run all these plans** or **Run only items 1 and 3**. By default two teams can work concurrently and one build runs at a time. Ask for more teams or builds when your machine has capacity.

## Pick up a plan in a new chat

Open SDLC Team from the same clone and ask

> What plans can I review? Show the ticket IDs, proposed files, checks and any work that already ran.

For a second opinion before you approve, try

> Use Copilot subagents to review plans 1 and 3 in parallel. What could still go wrong if the checks passed? Don't start implementation.

Where the chat client supports custom subagents, SDLC Team can send each proposed item to a separate reviewer with tools disabled. These reviews are advice. They do not run tests or approve changes.

Once you've reviewed the batch, you can say

> I approve items 1 and 3 only. Implement both separately in parallel. Leave the rest for later.

Keep the original ticket files, attachments, project and settings available. The runner remembers where to find them for new Copilot plans. If the plan predates this feature, Copilot needs the original inputs or a new plan.

The dashboard flags shared files. Teams can keep working on separate branches. Ask Copilot to open a PR for each verified item when you're ready. Leave merge conflicts for human review in your Git host. Each result covers its own commit. Check the combined code after other PRs land.

[Batch commands and report-reader input](docs/runner.md#parallel-teams)

### One PR from separate teams

> Preview one PR for APP-42 and APP-44. Leave APP-43 alone.

The chief finds the original branches, checks their evidence and shows exactly which commits would be combined. You can also select completed items on the dashboard and click **Copy combined PR preview**.

> Combine that selection and verify it. Don't publish yet.

The team cherry-picks those commits onto a new branch in a disposable checkout. It repeats the checks and requests a fresh review of the combined code. A conflict or failed check stops the handoff. The original branches stay intact. Once you've reviewed the new result, ask the chief to open one draft PR.

### Ask about a worker's session

Each Copilot call starts a fresh named session. Ask the chief about a particular worker or use **Message the chief → Ask about a session** on a new run. The dashboard lets you choose a specific reply, including a rejected attempt.

The chief uses [Copilot CLI's local session history](https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/chronicle) when available. Only a matching local session is eligible. Tests and Git records establish what happened. If the client cannot access the session, the chief can still explain the saved evidence.

## Watch progress live

Select a run and choose **Message the chief**. Pick a question, add a note if needed, then **Copy message** and paste it into Copilot. The preview includes the run and, when available, its review commit. On a completed run choose **I merged the PR** and paste the PR link to ask the chief to check it. For line-specific feedback use **Review changes**.

Double-click **[SDLC Dashboard.cmd](SDLC%20Dashboard.cmd)** on Windows, or run `python3 -m sdlc_team dashboard` from the clone on macOS or Linux. You can also ask Copilot **“Open the SDLC dashboard.”** Leave the dashboard terminal open while you work.

The page opens in your browser. **Live** means the local server is watching for changes. If streaming is unavailable, the page checks every three seconds. **Follow latest** follows the most recently updated run. Click a run to stay with it. **Pause** freezes the display while the team keeps working.

Select a saved plan and click **Copy review request**. Paste the message into Copilot Chat to see the details. For several plans, tick the items you want and choose **Copy approval for selection** after review. Check the item numbers and send the message in chat. Copying starts no work. All tickets in a grouped item share one approval.

Click **Active**, **Blocked** or **Shared files** to narrow a batch. Larger batches also have a search box for tickets, teams and shared files. **View run** takes you from a planned item to its latest linked execution. Expand **Activity** to see when the team picked up work, started checks, received feedback or stopped.

Check **Assignments** to see who's working or blocked. In **Verification**, compare the baseline with each attempt and copy the path to a failing log. **Recheck evidence** validates the saved files without rerunning tests.

Close the dashboard terminal to stop it. [Local access and custom run folders](docs/runner.md#local-dashboard)

## Ready for your review

Use one SDLC Team chat to coordinate several branches. Click **Review changes** on a completed run. The dashboard checks the saved evidence and shows the diff for that commit.

- **Want a change?** Select a diff line number, write your comment and click **Copy feedback**. Paste it into the same Copilot chat. The message identifies the exact run, commit and diff line. Closing the tab discards unsent notes.
- **Happy with the change?** Click **Copy draft PR request** and paste the message into Copilot. Name the destination if needed. For example, “I reviewed APP-42. Open a draft pull request against main in our app repository. Leave it unmerged.”
- **Merged it?** In the same chat, say “I merged PR #42 in our app repository. Check what landed.” A PR link works across chats. Copilot needs read access to the Git host and the saved run. Once it verifies the merge, the live dashboard shows **Merged** and flags any differences from the reviewed files. The dashboard watches local records only, so tell the chief when you merge.

Copying a message does not send it. Each item has its own review. A ticket's tracker and the Git host can be different systems. If two teams changed the same file, check the combined result again before merging.

## Use your own project

For legacy code, tell the chief how the problem was found. For example,

> This is a possible null dereference reported by our analyzer. Keep the DLL interface unchanged. Use the approved build and rescan if available. Only propose a new test if it exercises real behavior. Tell me what remains unverified.

The plan explains the value of proposed test edits. A useful test can catch a regression even after a refactor. Searching for the text of an `if` statement cannot prove the pointer is safe. The team flags checks like that and keeps any planned verification gaps visible through handoff.

Ask the chief **“What do you remember about this project?”** It can save a short local brief after you review the exact text. New plans include the approved brief. Changing it requires a fresh plan. Ask to forget the brief to remove the active copy. Earlier plans and draft files remain in your private runs folder. For shared guidance, a project owner can include [project notes](examples/SDLC-NOTES.md) in an approved profile. [Project notes and test policy](docs/runner.md#project-notes-and-test-policy) · [Test a reviewer with C++](docs/runner.md#check-a-reviewer-with-real-c-tests)

For automatic catch-up, use **Start SDLC Team.cmd** with your project saved. The chief receives local counts and recent run IDs when Copilot enables the plugin hooks. A visible agent alone does not confirm hook access. It checks the original evidence when you ask about results. Other clients can use “Where were we?” directly. Background commands depend on your client. Keep the session open until the teams finish. [How the chief uses Copilot](docs/runner.md#native-copilot-workflow)

You can keep your product open in a separate window. Paste its folder path in chat, or double-click **[Setup SDLC Team.cmd](Setup%20SDLC%20Team.cmd)** and choose **2** to remember one project. Select **Yes** for a test profile only if your project owner approved this version. It contains commands that can run on your computer. If unsure, press Enter to save just the folder for a new project. If a previously saved profile changes, have the owner check it before saving again.

The team scans the committed project automatically before planning. To preview what it sees, try this in chat with your own folder and file.

> Map `C:\Projects\my-app`. Which instructions apply to `src/codec/decode.cpp`? Show me relevant skills and tests. Don’t start work.

The preview reads local Git data and shows likely build and test files. Each plan lists the instructions and selected skill references for its proposed edits. Check those against your team's expectations before approving. [See what the scan covers](docs/runner.md#repository-scan).

For a shared file, try asking about its impact before requesting edits.

> Which projects use this file? Which settings change its behavior? Show me which tests could cover the change and what we still need to check.

When the team recognizes a build system, it uses the project's own build declarations as clues. Other projects still get the file inventory, instructions and normal planning workflow. Only recorded checks can tell you what ran.

Describe a change in your own words, attach a Markdown or JSON ticket, or give a ticket ID if your team has connected a tracker. A title and acceptance criteria are enough for a local ticket. The team will also need approved project checks before it runs.

> Read issue 42 in team/app using the Gitea connector. Plan the change in my saved project. Wait for my approval.

You can name a different tracker and a different Git destination. The team keeps the ticket source with the ID so projects can reuse the same number. [Ticket formats and connector setup](docs/runner.md#tickets-documents-and-verification-inputs)

SDLC Team works with a local Git checkout. You can review the diff, Git bundle and `handoff.md` without a remote. To publish, name the destination and the action you want, such as pushing a branch or opening a review.

> In `C:\Projects\my-app`, add a way to reopen a saved message. If the file is invalid, keep the current message open and explain the error. Show me the plan first.

Use approved work material only. Planning can send ticket text, documents and project context to Copilot. Never paste passwords, tokens or real customer records. If a permission prompt is unclear, stop and ask your team lead.

## Talk to the team

| If you want to… | Say this |
| --- | --- |
| Get oriented | “Help me get started.” |
| Check prerequisites | “Check my setup.” |
| Check progress | “What happened on the latest DEMO-41 run?” |
| Reopen a plan in a new chat | “Show me the saved DEMO-41 plan, including the files and checks. Don't start work.” |
| Investigate a failure | “Explain why it stopped. Don't retry yet.” |
| Challenge a result | “Which tests failed before the fix? Which QA cases caught the injected faults?” |
| Retry an approved plan | “Resume that run.” |

A status lookup checks the saved evidence. It does not rerun tests. A result marked **ready for human review** is still local. Review the diff before anyone publishes it.

## Update or customize

Close the team, pull the latest changes in the same clone and reopen it. From a terminal in the clone, use `git pull --ff-only` if your branch tracks a remote. Your saved preferences and previous results stay local.

**Setup SDLC Team.cmd** is optional. It checks prerequisites and offers project and model preferences. On macOS and Linux use `python3 -m sdlc_team setup`. To use the plugin in a separate VS Code workspace, see [plugin options](docs/runner.md#interactive-plugin-and-individual-agents).

## Get help

| What you see | What to do |
| --- | --- |
| FIX PYTHON, GIT, CLI, PLUGIN or TOOLS | Give IT the code and the missing tool name. |
| FIX PROJECT, PROFILE or CHANGED | Ask the project owner to confirm the checkout, test commands and permitted files. |
| FIX SETTINGS | Open Setup and choose **3** for advanced settings. Use your work Copilot account. |
| FIX STORAGE or LOCATION | Ask IT for a private, writable data folder outside the project. |
| Plugin missing or blocked | Ask IT whether the team plugin and Copilot CLI are approved. Leave managed permissions in place. |

Local checks only verify prerequisites. Sign-in, company permissions and a working build still need to be confirmed. Share the code with support instead of sending a full run folder.

## Practice tickets

Each sample uses its own disposable project, even if you have a saved work project. Samples require no ticket tracker or Git host. You can return to the same plan in a new chat on this machine. If several plans match, choose the one you reviewed. Ask for a revised plan in chat instead of editing the saved files.

| Ticket | Demo |
| --- | --- |
| [DEMO-30.md](examples/tickets/DEMO-30.md) | Add summary statistics across a Visual Studio 2026 C++ dynamic DLL and C# MEF plugin library. |
| [DEMO-41.md](examples/tickets/DEMO-41.md) | Fix two regressions in [Tideglass](examples/tideglass/game/README.md), a three-level C++17 sailing puzzle. Prove three tests fail before the fixes and seven pass afterward. Challenge the independent QA cases with three seeded faults. |
| [DEMO-12.json](examples/tickets/DEMO-12.json) | Add two independent Python utilities and their tests. |
| [DEMO-24.md](examples/tickets/DEMO-24.md) or [DEMO-24.json](examples/tickets/DEMO-24.json) | Implement Lantern Courier, a terminal puzzle. |

## For project owners and IT

See [how to prepare a project](docs/rollout.md). See the [runner guide](docs/runner.md) for [model assignments](docs/runner.md#choose-a-model-for-each-role), [independent QA](docs/runner.md#independent-qa), build profiles, interactive checks and automation.
