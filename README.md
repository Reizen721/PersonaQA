# PersonaQA

PersonaQA tests web workflows that involve several people doing different things.

A simple example is an event with one available seat. One person cancels, another claims the seat, and the organizer checks the roster. A success message alone is not enough. The three accounts need to agree, the seat should be assigned once, and the result should survive a reload.

That's the kind of problem this project is built for.

## What it does

- Runs separate, real Chromium browser sessions for different users.
- Checks business rules and the order of events.
- Captures page state, actions, screenshots and the first observed failure.
- Replays recorded steps in a fresh environment without another model call.
- Provides a local web workbench for launching tests, inspecting reports and comparing strategies.

The AI can decide what to do. The recorded browser state and test rules decide whether the run passed.

## Download the Windows preview

The current preview is **0.3.0rc4**. It bundles Python, Playwright and Chromium for Windows x64.

1. Download the ZIP from the [preview release](https://github.com/Reizen721/PersonaQA/releases/tag/v0.3.0rc4).
2. Extract the whole folder to a location where you can write files.
3. Double-click `Start-PersonaQA.cmd`. Keep the launcher open while you use the workbench.
4. Check the browser in the setup panel and run the built-in example.

The example works offline with no API key. When you need a model, configure your own key in the workbench. It stays in the running session. Reports and screenshots are saved locally.

The workbench shows actual execution progress, active components, results, evidence and replay. It also includes saved comparison results from our earlier research.

![PersonaQA workbench](docs/workbench-preview.png)

## Run from source

Python 3.12 (3.11 also supported), Playwright and Chromium are required for a source installation.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e .
.\.venv\Scripts\python -m playwright install chromium --only-shell
.\.venv\Scripts\python -m personaqa.workbench
```

The workbench opens in your browser at a local address. Pick **固定回归** to run the built-in registration workflow, or **单个场景** to inspect an individual case. No API key is required for the fixed tests.

You can also use the CLI.

```powershell
.\.venv\Scripts\python -m personaqa run --scenario w17 --engine browser --case claim_evaporates --out runs/demo
```

This intentionally faulty case reports a problem after the second user claims the seat and refreshes. Open `runs/demo/report.html` for the result.

## AI strategies

The project includes a fixed script, one-shot weak and strong prompts, a single agent, and several generations of multi-agent execution.

V4 is the latest research architecture. It asks a planner for the role order, lets each role inspect the current page, passes actual operation receipts between roles, and uses an independent reviewer to suggest recovery. A deterministic checker still makes the final decision.

For the two public application benchmarks, prepare the pinned ZenAnalysis and personal blog snapshots from a source checkout.

```powershell
.\.venv\Scripts\python -m experiments.project_bench.bootstrap
```

This step requires Git, Node.js, npm and network access. It builds the pinned originals and separate fault-injected copies. After preparation, select **策略实验** in the workbench. Set your session API key in the setup panel or provide `OPENAI_API_KEY` in the local launch environment. The browser tests use local copies. The portable preview includes the built-in W17 workflow; run new external application experiments from the prepared source checkout.

## Results

The built-in W17 regression covers 28 synthetic variants, with three repeats. In the M6 run all 1,329 observed events matched the frozen references. The experiment contains intentionally faulty variants, so the expected distribution is 30 PASS, 51 FAIL and 3 UNKNOWN.

In the separate Gitea and Vikunja collaboration study, V4 completed 20 of 24 matched tasks and the single agent completed 24. In the eight harder routing tasks, both completed all eight. A task-specific deterministic rule also completed all eight.

We also ran every generation on ZenAnalysis and a personal blog using GPT-6.2 Sol. The benchmark contains 72 end-to-end workflow runs and 36 first-attempt fault-probe runs, plus two retries after API failures.

| Strategy | Healthy workflow passes / 4 | Seeded probes hit / 8 |
| --- | ---: | ---: |
| Fixed script | 4 | 0 |
| Weak prompt | 0 | 4 (7 after retry) |
| Strong prompt | 0 | 7 |
| Single agent | 2 | 3 |
| Original multi-agent | 2 | 7 |
| V1 | 0 | 2 (4 after retry) |
| V2 | 1 | 6 |
| V3 | 1 | 6 |
| V4 | 4 | 7 |

Different tasks favor different methods. V4 matched the reference script on the healthy workflows, and strong prompts also performed well on the fault probes. [Full benchmark tables and conditions](docs/GENERATION_RESULTS.md).

## Current limits

The built-in acceptance flow is W17. New applications need adapters and business rules. The ZenAnalysis and blog experiments reuse one user workspace across QA roles. The Gitea and Vikunja study uses separate local test accounts.

The project is still a local research and engineering preview. We are testing which AI strategies actually improve software testing, including cases where a simple script or single agent performs better.

## Project layout

- `personaqa/` – browser execution, role controllers, checking and replay
- `personaqa/workbench/` – local web interface and background jobs
- `contracts/` and `baseline/` – the frozen W17 fixture and rules
- `experiments/project_bench/` – pinned application comparisons
- `experiments/sol_study/` – multi-role research
- `docs/` – technical notes and benchmark summaries

All included test accounts and fixtures are fictional. Keep API keys, browser profiles and private test data outside the repository.
