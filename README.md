![PersonaQA — multi-role workflow testing](docs/assets/en/banner.png)

[简体中文](README.zh-CN.md) · [繁體中文](README.zh-TW.md) · **English**

# PersonaQA

PersonaQA tests web workflows involving different people and roles. It runs real browser actions and checks whether everyone sees the expected business state.

Imagine one person requests approval, a reviewer approves it, and an observer confirms the result. The approval should remain visible to the requester after a reload. PersonaQA runs that complete handoff across separate browser sessions, checks the declared business rules and saves enough evidence to reproduce a failure.

## Quick start

**[Download PersonaQA 0.3.0rc5 for Windows x64 (~191 MB)](https://github.com/Reizen721/PersonaQA/releases/download/v0.3.0rc5/PersonaQA-0.3.0rc5-portable-windows-x64.zip)** · [Release details](https://github.com/Reizen721/PersonaQA/releases/tag/v0.3.0rc5)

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

These are local, controlled tests from the RC5 engineering preview.

| Scenario | Result |
| --- | --- |
| Built-in three-role approval workflow | 18/18 steps, 10/10 assertions passed |
| Approval persistence fault | Detected at observer step 15 |
| Gitea 28.5.0, real two-role multi-agent handoff | 28/28 steps and 13/13 assertions passed, with 2 live OpenAI responses. Independent HTTP readback confirmed the comments and open issue state. |
| Full W17 browser regression | 84 runs, 1,329 events, zero differences against the reference histories |
| Automated tests | 372 passed |

The W17 regression includes intentionally faulty variants. It reproduced the expected distribution of 30 PASS, 51 FAIL and 3 UNKNOWN with zero execution errors.

### Research on agent strategies

The product's generic workflow uses the declared order and role-scoped decision mechanism shown above. Earlier experiments separately explored V1–V4 research strategies. V4 tested model-generated role planning, live observation, operation receipts, an independent reviewer and a deterministic checker.

In the ZenAnalysis and personal blog benchmarks, V4 passed 4/4 healthy workflows and hit 7/8 seeded probes. The fixed script also passed 4/4 healthy workflows. In the separate Gitea and Vikunja collaboration study, V4 completed 20/24 matched tasks and the single agent completed 24/24. Both completed the eight harder routing tasks, as did a task-specific rule.

These comparisons are task-specific. The ZenAnalysis and blog experiments reused a single user workspace across QA roles. See [the generation-comparison results and conditions](docs/GENERATION_RESULTS.md).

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
