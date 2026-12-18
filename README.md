![PersonaQA — multi-role workflow testing](docs/assets/en/banner.png)

[简体中文](README.zh-CN.md) · [繁體中文](README.zh-TW.md) · **English**

# PersonaQA

In approval, procurement and issue-tracking systems, a success message can hide a broken business handoff. A reviewer receives confirmation of an approval. The requester refreshes the page and still sees a pending request. Each role's page can pass its individual tests while the shared transaction remains incomplete. Testing these systems requires checking state transitions across independently authenticated sessions.

**PersonaQA runs the entire handoff as a real browser test**, with separate Chromium sessions for the participating roles. Take the bundled $120 travel reimbursement workflow as an example.

1. Requester A submits the reimbursement and verifies that it is pending review.
2. Reviewer B opens the same request, checks its title and amount, then approves it and verifies the confirmation.
3. Observer O verifies the shared approval status and the number of approved requests. Requester A reloads the page to confirm the decision persists.

In the demo with an injected persistence defect, the reviewer still sees `Approval recorded`. The observer's independent check for `Status: Approved` fails at step 15. PersonaQA captures the failed assertion, the role's screenshot and the steps needed to reproduce the problem. You can run this exact example in the preview below.

## Quick start

**[Download PersonaQA 0.3.0rc6 for Windows x64 (~193 MB)](https://github.com/Reizen721/PersonaQA/releases/download/v0.3.0rc6/PersonaQA-0.3.0rc6-portable-windows-x64.zip)** · [Release details](https://github.com/Reizen721/PersonaQA/releases/tag/v0.3.0rc6)

Python, Playwright and Chromium come with the portable preview.

1. Extract the complete ZIP to a writable folder.
2. Double-click `Start-PersonaQA.cmd`. Keep its window open while testing.
3. On the **Quick start** panel, click **Check browser** and then **Run approval demo**. No API key is required.
4. Open the completed run in **Run history**. The normal demo finishes 18 steps and passes 10 business assertions. Open its report to see the role sessions, step results and screenshots.

![PersonaQA quick-start workbench in English](docs/assets/en/workbench.png)

Try the fault-injected version next. Choose **Project test → Built-in approval demo**, load the example workflow, select **Seeded fault: approval does not persist** and start the test. The observer's step 15 assertion exposes the failure.

[Quick start guide](docs/QUICKSTART_RC5.md) · [Complete user manual](docs/USER_GUIDE.md)

## The core method

![Multi-role execution architecture with single-agent and role-scoped multi-agent decisions](docs/assets/en/architecture.svg)

A test contract defines the roles, ordered interactions, allowed choices and business assertions. Each role gets its own Chromium context and session. Their interactions affect the same test application.

PersonaQA offers three workflow strategies.

| Strategy | Decision policy |
| --- | --- |
| Fixed script | Executes the declared steps and scripted choices. Works offline. |
| Single agent | Selects from available, declared candidates at model-choice steps. The decision context can include bounded public receipts from other roles. |
| Multi-agent | Makes role-scoped choices using the current role's visible page information and its own public receipts. At least two distinct roles must have model-choice steps. |

The executor validates each candidate against the contract before interacting with the page. Independent deterministic assertions determine the business verdict. The configured model can influence which eligible operation to try. The assertions remain fixed.

## Test your own application

- Open **Project test** and select a local folder or public GitHub repository. PersonaQA records the downloaded revision. A static site or built frontend directory can be served locally. For a dynamic app, start its local server and enter its loopback URL.
- Choose **Multi-role business workflow**. Define the roles and their ordered actions, including expected page text and other business checks. Mark sensitive input for use only in the current run.
- Start with the fixed script. For live AI choices, configure OpenAI, an OpenAI-compatible endpoint, Anthropic or Gemini in **Configure model**. Set the model ID, provide your key if required, and authorize the model run. Request and output-token limits apply. A model with no pinned price is identified separately.
- Review the recorded results. Import a saved replay plan as a workflow and run its recorded choices again without new model calls. Supply any sensitive inputs again before starting.

For simpler web checks, **Page scan** inspects reachable pages, HTTP status, JavaScript errors, visible controls and supplied text assertions. Navigation is bounded and read-only. External static asset hosts require explicit configuration.

## Evidence and replay

![PersonaQA run results in English](docs/assets/en/result.png)

The workbench records the project revision when available, separate role sessions, step receipts, screenshots, business assertions and model usage. Its reports distinguish `PASS`, `FAIL`, `UNKNOWN` and `ERROR`. `UNKNOWN` means the available evidence cannot establish the expected result.

Reports are saved under `runs/workbench` by default. Completed workflow runs can produce a `replay-plan.json` containing the resolved choices. This helps reproduce a failure with a fixed script in fresh browser contexts.

## Verified results

The preview was validated with real Chromium sessions, including the built-in approval persistence defect and multi-account handoffs in open-source collaboration software using live OpenAI decisions. The complete 84-run W17 regression reproduced every expected event, including deliberately faulty and inconclusive cases, with zero differences from the reference histories.

### Research on agent strategies

Earlier controlled experiments compared fixed scripts, prompt-only approaches, single agents and multi-agent strategies V1–V4 on two anonymized web projects and open-source collaboration applications. V4 explored model-generated role planning, live observations, receipts, independent review and deterministic checks. Performance varied by task and strategy. The two anonymized project studies simulated QA roles within a single application user workspace.

[Detailed benchmark results and experimental conditions](docs/GENERATION_RESULTS.md)

## Run from source

With Python 3.11 or 3.12 on Windows, run the following:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e .
.\.venv\Scripts\python -m playwright install chromium --only-shell
.\.venv\Scripts\python -m personaqa.workbench
```

The workbench includes saved strategy comparisons. Preparing new runs of the pinned research experiments is covered in [the workbench documentation](docs/WORKBENCH.md).

## Current limits

PersonaQA is a local research and engineering preview. Users must declare the workflow, roles and business expectations. Complex external authentication, backend queues and non-browser protocols may require adapters. OpenAI live inference has been verified. Anthropic, Gemini and third-party compatible interfaces have passed local protocol tests and still need live provider verification.

All bundled accounts and test applications are fictional. Use test environments you are authorized to operate and keep your credentials outside the repository.

Maintained by [Reizen721](https://github.com/Reizen721).

**Keywords** · AI software testing · multi-agent QA · multi-role workflow testing · browser automation · Playwright · end-to-end testing · business rule verification · reproducible test evidence
