# PersonaQA User Guide

[English README](../README.md) · [简体中文指南](USER_GUIDE.zh-CN.md) · [繁體中文指南](USER_GUIDE.zh-TW.md) · [Quick start](QUICKSTART_RC5.md) · [Download 0.3.0rc6](https://github.com/Reizen721/PersonaQA/releases/tag/v0.3.0rc6)

This guide covers the PersonaQA 0.3.0rc6 Windows x64 portable preview using the English interface. Start with the local approval demo, then try your own web project. Learn to read a failure report before connecting your own business workflow and model.

## Contents

- [1. Installation and first launch](#1-installation-and-first-launch)
- [2. Quick start](#2-quick-start)
- [3. Model connection and cost settings](#3-model-connection-and-cost-settings)
- [4. Test your own project](#4-test-your-own-project)
- [5. Build a multi-role business workflow](#5-build-a-multi-role-business-workflow)
- [6. Page scan](#6-page-scan)
- [7. W17 fixed regression and single scenarios](#7-w17-fixed-regression-and-single-scenarios)
- [8. Read reports and reproduce issues](#8-read-reports-and-reproduce-issues)
- [9. Strategy comparison](#9-strategy-comparison)
- [10. Troubleshooting](#10-troubleshooting)

## 1. Installation and first launch

1. Open the [0.3.0rc6 release page](https://github.com/Reizen721/PersonaQA/releases/tag/v0.3.0rc6), expand **Assets**, and download `PersonaQA-0.3.0rc6-portable-windows-x64.zip` (approximately 193 MB).
2. **Extract the entire ZIP** into a local directory where your account can write files, such as `D:\Tools\PersonaQA-rc6`. Preserve the package's directory structure and files. Launching the script directly from a ZIP preview window can prevent it from finding bundled dependencies.
3. Double-click `Start-PersonaQA.cmd` in the extracted directory. The portable package includes Python, Playwright and Chromium. The built-in fixed workflow runs without additional installations or an API key.
4. The workbench opens in your browser. Keep the launcher's command window running while you use it. If the browser fails to open automatically, copy the `http://127.0.0.1:port/` address shown in the command window and open it yourself. The port may change between launches.
5. Wait for **Console connected** in the lower-left corner. Select **English**, **简体中文** or **繁體中文** in the upper-right corner and choose **Dark** or **Light** to switch themes. Your preferences are saved with the local workbench data.

![PersonaQA English workbench on first launch](assets/en/workbench.png)

There are four pages in the sidebar. **Run tests** configures and submits jobs. **Run history** opens prior jobs and reports. **Strategy comparison** lets you inspect research batches and compare testing methods. **About** shows the release version, author and release link.

Run records are saved under `runs/workbench` in the extracted directory by default. Press Ctrl+C in the launcher window to stop the service. Restarting with the same output directory lets you revisit saved records. Wait for active jobs to finish or cancel them through **Run history** before stopping. Unfinished jobs are marked as interrupted the next time you start the workbench.

## 2. Quick start

### Step 1. Check that the browser can run

1. Open **Run tests** and expand **Quick start** at the top of the page.
2. Under **Local Chromium**, click **Check browser**. The **Environment check** button in the upper-right corner starts the same check.
3. The workbench switches to **Run history**. Wait for the Chromium environment check to finish and inspect the job log and check results if needed.
4. Return to **Run tests**. Confirm the browser status is **Verified** and the card shows the Chromium version and check time. If the status is **Needs attention**, inspect the check results first.

### Step 2. Run the three-role approval demo

1. Under **Local examples** in **Quick start**, click **Run approval demo**.
2. The workbench launches an isolated fictional approval application on your computer and automatically submits its preset workflow. It requires no test accounts, separate project setup or model connection.
3. Wait for the job to finish in **Run history**, which opens automatically. The execution diagram updates as the job progresses, collecting evidence for requester A, reviewer B and observer O.
4. The expected normal result is `PASS`, three roles, 18 steps, 10/10 assertions passed and zero model calls. The three roles jointly verify a conference travel reimbursement request. The requester submits it, the reviewer approves it, the observer verifies its approval status and the requester reloads the page to confirm the status.
5. Click **Open test report ↗**. Inspect the roles, actions, verdicts and screenshots for each step. Return to the workbench to review **Role session evidence**, **Actual step outcomes** and **Evidence files**.

![Run history after the normal approval demo completed](assets/en/result.png)

### Step 3. Inspect a real business assertion failure

The normal approval demo succeeds. Run the fault variant with the same business expectations to see how PersonaQA detects a reviewer-facing success message that disagrees with the shared business state.

1. Return to **Run tests**. Keep **Test type** set to **Project test** and **Test objective** set to **Multi-role business workflow**.
2. In the workflow editor, click **Load runnable example (replaces current workflow)**. This replaces the current editor contents with the executable 18-step demo and sets **Project source** to **Built-in approval demo**.
3. Change **Demo configuration** from **Normal approval** to **Seeded fault: approval does not persist**. Keep **Execution strategy** set to **Fixed workflow**.
4. Optionally expand several steps to read the roles, element locators, expected text and candidate actions. Keep all business assertions in place for this run.
5. Click **Start test** at the bottom of the page. Select the new job in **Run history** and wait for execution to finish.
6. Expect a `FAIL` at step 15, after the first 14 steps have succeeded. The reviewer's page previously showed `Approval recorded`, while the observer could not find the expected `Status: Approved`. Open the screenshot for step 15 and click **Open test report ↗** to identify the failure. Dependent steps are skipped after the failure and remain unverified.

![Run history for the seeded approval persistence defect](assets/en/fault.png)

This is a deliberately seeded defect. It demonstrates that the actual browser interactions and assertions can distinguish a successful workflow from an incorrect state. Switch back to **Normal approval** and run the demo again for a comparison.

### Step 4. Try the W17 registration handoff

Return to **Run tests** and click **W17 example →** in **Quick start**. This preset workflow involves Ahe canceling a registration, Xiaochuan claiming the available place, and the organizer verifying the roster. It uses real local Chromium sessions and a fixed reference script. Open its report to review each role's observation timeline and business checks.

See [section 7](#7-w17-fixed-regression-and-single-scenarios) for W17's preset fault variants. To use a model for the decision steps in the approval demo, continue to the next section.

## 3. Model connection and cost settings

Fixed workflows, fixed regression, rule-based exploration and deterministic browser scans work directly. Single-agent, multi-agent and model-guided navigation strategies require a live model connection.

### 3.1 Configure a model connection

1. In **Run tests**, click **Configure model** under **Quick start**.
2. Select the **Provider** in the expanded **Model connection** panel.
3. Enter the **API base URL** and **API key**. For official providers, keep the default endpoint. For a compatible service, use its actual base URL.
4. Enter the provider's exact **Model ID**, if known. Alternatively, complete the provider, address and key fields, click **List models**, and choose an entry under **Choose from returned models**. It fills the **Model ID** field. Some compatible services have no model catalog endpoint. Their valid model IDs can still be entered manually.
5. Click **Save connection**. The interface displays **Configured** and the model name, and agent strategies become available. Saving validates the local configuration format without making an inference call. Confirm the endpoint, model and permissions with a small test job.

![English model connection panel with an empty API key](assets/en/model.png)

| Provider option | Interface and base URL |
| --- | --- |
| OpenAI | Responses API, default `https://api.openai.com/v1` |
| OpenAI-compatible API | Chat Completions API. Enter the provider's base URL, for example `http://127.0.0.1:11434/v1` for a local model service |
| Anthropic | Messages API, default `https://api.anthropic.com/v1` |
| Google Gemini | GenerateContent API, default `https://generativelanguage.googleapis.com/v1beta` |

Enter the API base URL, omitting the inference method path and API credentials. Use HTTPS for remote services or loopback HTTP for a local compatible service. OpenAI, Anthropic and Google Gemini require API keys. For OpenAI-compatible services, use their own authentication requirements or leave the key empty when the local service permits unauthenticated access.

**List models** queries the model catalog endpoint without running inference. The key is retained in the current service session only. If you change the model while keeping the same provider and endpoint, the key field can remain blank to reuse the saved session key. You must configure it again after clicking **Clear connection** or stopping the launcher. The connection remains locked until queued or running live-model jobs finish or are canceled.

### 3.2 Confirm this run's live-model settings

After you select a model-based strategy, **Live model settings** appears in the test configuration.

| Field | Purpose |
| --- | --- |
| Maximum calls | The number of permitted model requests for this run. Project tests allow 1–20, and W17 single scenarios allow 1–50 |
| Maximum output tokens per call | Limit for each model response, from 128 to 8192 |
| Cost cap (USD) | Appears when the preview has a known pinned price for the selected model. Enter a budget between 0.01 and 100 USD |
| Live-call consent | Select **I agree to send limited browser observations to the selected model API and pay for its calls.** |
| Unknown-price consent | For models without known pricing, also select **I understand pricing is unknown for this model and its cost cannot be estimated in advance.** |

For unknown prices, request and output-token limits cannot guarantee a dollar-denominated cost cap. After execution, open **Model API record** to see real model responses, model decisions, reported token usage, known usage costs and requests with unknown costs. Unconfirmed prices remain unknown. Refer to your provider for the billed amount.

### 3.3 Run your first single-agent or multi-agent approval test

1. Load the approval example and keep **Demo configuration** set to **Normal approval**.
2. Change **Execution strategy** to **Single agent** or **Multi-agent**. The demo includes a request submission or draft-saving choice for the requester, and an approval or rejection choice for the reviewer, satisfying the requirements of both strategies.
3. Review the preset objectives, candidate actions and all subsequent business assertions. You can retain the default request and output-token limits, enter a budget according to the current model price and confirm the online calls.
4. Click **Start test**. When the job finishes, check the **Selected** receipts and actual actions executed under **Actual step outcomes** for the choice steps. Review the model responses and cost in **Model API record**.

Decisions can vary from run to run. Read the actual execution evidence for each result. If a model chooses to save a draft or reject the approval, a later business assertion may fail. Use **Fixed workflow** for an additional no-model comparison.

## 4. Test your own project

Prepare a web application that you own or have authorization to test. A multi-role business workflow needs roles that can access shared business data while retaining separate accounts, permissions and sessions. Use a test environment and dedicated test accounts to make state changes reproducible.

On **Run tests**, select **Project test**, then choose **Multi-role business workflow** or **Page scan** under **Test objective**.

### 4.1 Choose the project source and serve mode

| Project source | What to enter |
| --- | --- |
| Local directory | Enter the project's absolute directory, such as `D:\Projects\MyApp`. On Windows, use **Browse…** to choose a directory |
| Public GitHub repository | Paste a public repository URL in the form `https://github.com/owner/repository`. The workbench downloads a separate source directory and records the retrieved commit. Network access is required |
| Built-in approval demo | Select normal approval or the seeded fault. This option supports multi-role business workflows |

For local directories and public repositories, select the appropriate **Serve mode**.

| Serve mode | When to use it and what to enter |
| --- | --- |
| Detect static site automatically | Projects with a ready web entry point, such as `index.html` or `index.htm` in the project root, `dist`, `build` or `public` |
| Specify static directory | When an already-built frontend is in a particular subdirectory, enter a path relative to the project root, such as `frontend/dist`. Keep the directory within the project |
| Already-running local site | Applications that need a backend, database, development server or specialized startup process. Start the application using its own instructions, then enter a local test URL such as `http://127.0.0.1:3000/`. Use localhost, 127.0.0.1 or an IPv6 loopback address, omitting credentials, query strings and fragments |

For **Already-running local site**, complete the project source and its directory or public repository fields as well. PersonaQA serves existing static files. For dynamic projects, complete builds, dependency installation, database initialization, account preparation and service startup using the project's own procedures. Visit the configured address in your normal browser before submitting a job to confirm the service is working.

### 4.2 When pages depend on external static assets

The default test scope is same-origin pages of the target site. If the report identifies required CSS, JavaScript, images or fonts blocked because they are hosted on an external CDN, expand **Advanced network settings**. Enter authorized, exact HTTPS hostnames in **Allow external static asset hosts (optional)**, for example `cdn.example.com, assets.example.org`. Use up to 12 hostnames, separated by commas or newlines, and omit `https://`, paths, ports and wildcards.

This setting allows static asset requests from the declared hosts. Off-site page navigation and external API requests remain restricted. Reported network blocks, diagnostics and related metrics help you identify application faults or dependencies missing from the test environment. For required business backend services, configure them as same-origin local test services where possible.

## 5. Build a multi-role business workflow

Use this mode for scenarios involving several users who need to observe the same business outcome, such as approvals, order handoffs, task assignments and content publishing. The workbench supports 1–6 roles with up to 60 ordered steps. Each role starts with a new isolated browser session. Define the account and permissions for each role as part of the test.

### 5.1 Define roles

1. Set **Test objective** to **Multi-role business workflow**. Click **New blank workflow (clears steps)** to begin a new contract, or use **Import workflow JSON** to load a saved one.
2. In **Roles (isolated sessions)**, rename the existing roles, for example A as Requester, B as Reviewer and C as Observer. Click **＋ Add role** to add another role.
3. Assign at least one action or assertion step to each role. A role referenced by a step can be removed after you reassign or remove those steps.

Role names identify responsibilities and handoffs. For a website that requires login, include opening the login page, entering credentials and clicking the sign-in control in each corresponding role's workflow. Sessions remain independent after login.

### 5.2 Enter actions and assertions in order

Expand the corresponding steps under **Actions and assertions (in order)**. Click **＋ Add step** to append steps and use **Move up**, **Move down** or **Remove** to arrange the sequence. **Duplicate** creates a copy of one step for editing, which is useful for repeated login flows. Complete **Role** and **Action or assertion** for every step.

| Step type | Input and examples |
| --- | --- |
| Navigate | Page path starting with `/`, such as `/login` or `/requests`. First navigate to the appropriate page for each role |
| Click control | Element locator that finds exactly one visible, usable control, such as `button[data-testid="submit"]` |
| Fill text | Locator such as `input[name="title"]` and the text to enter |
| Select option | Locator for a standard HTML select control and its option value, such as `select[name="status"]` and `approved`. Use the option's `value` |
| Reload page | Select the role that should reload and recheck the state. No further locator is needed |
| Expected visible text | Required expected text and an optional check scope such as `#status`. Leaving it empty searches the visible page |
| Expect control visible | Locator for an element that should be visible, such as `#approval-result` |
| Expect control absent | Locator for an element that should no longer be visible, such as `[data-testid="review-pending"]`. A hidden or nonexistent matching control satisfies this check |
| Choose a candidate action | See the next subsection |

Enter locators using syntax supported by Playwright, commonly CSS or text locators such as `text=Approve`. Use F12 in your target page to inspect elements. Prefer stable IDs, `data-testid` attributes and clearly identified controls. If an expression matches multiple controls, a click or fill action may lack an unambiguous target.

Write explicit, observable business outcomes when you define assertions. For example, after a reviewer receives a success message, let another role check the approved status, count or record. A workflow needs at least one explicit business assertion. A successful ordinary action confirms that the browser performed that action. Subsequent assertions confirm the business outcome.

Here is a conceptual 10-step approval workflow. Substitute the actual paths, controls and text from your website, and add login steps to each role where needed.

| Order | Role | Action |
| --- | --- | --- |
| 1 | A Requester | Navigate to `/requests/new` |
| 2 | A Requester | Enter a request title, such as `QA review task` |
| 3 | A Requester | Click the submit request control |
| 4 | A Requester | Check that the status contains the pending-review text |
| 5 | B Reviewer | Open the list of requests awaiting review |
| 6 | B Reviewer | Check the request title |
| 7 | B Reviewer | Click the approval control |
| 8 | B Reviewer | Check the approval confirmation |
| 9 | A Requester | Reload the page showing the request status |
| 10 | A Requester | Check that the status has changed to approved |

If you need another page to observe the status, add a navigation step to the details page before reloading it.

### 5.3 Let a model choose among candidate actions

When a business objective involves clearly bounded choices, such as approving or rejecting a request, add a **Choose a candidate action** step.

1. Set **Action or assertion** to **Choose a candidate action** and assign the responsible role.
2. Declare 2–8 distinct candidate actions. Each action must be **Click control** or **Navigate**, with its corresponding locator or same-origin page path.
3. Enter a **Candidate label (optional)** to help explain the business meaning. Set the **Choice objective (for model)** to a clear goal, such as “Approve an eligible request”.
4. Keep the deterministic business assertions after the choice. These will check whether the actual page state satisfies the declared expectations.
5. Select the appropriate **Execution strategy** and review the configuration.

![Roles and the configurable candidate action editor in the built-in workflow](assets/en/workflow.png)

| Execution strategy | How to use it |
| --- | --- |
| Fixed workflow | Executes in the declared order. For a choice step it uses the first candidate, so place your baseline action first. Model connection is optional |
| Single agent | Requires at least one choice step. The configured live model selects from the candidates available to the current role and can reference limited receipts produced by other roles earlier in the workflow |
| Multi-agent | Requires at least two distinct roles, each with one or more choice steps. Each role selects actions using its own observations and receipts, with independent browser sessions |

All strategies preserve the same deterministic assertions. Models select from the declared candidate actions, while the business expectations remain fixed. To compare strategies, preserve the same roles, candidates, assertions and test data, and run each strategy separately.

### 5.4 Handle sensitive input

In a **Fill text** step, select **Sensitive input · this job only** for passwords and other dedicated test-account secrets. The input field masks the value. PersonaQA submits it with the current job and retains it in the session only. After successful submission, the editor clears sensitive inputs. Screenshots of sensitive-input steps are omitted.

Re-enter these values each time you execute the workflow. After importing a replay file, fill in the omitted sensitive inputs before starting another test. Keep secrets out of role names, step notes, candidate labels and expected text. Reports and page screenshots contain test data, so review the evidence for private content before sharing it.

Click **Save workflow JSON** to download your current editable workflow before running it. The downloaded contract omits the values of correctly marked sensitive inputs. Click **Import workflow JSON** to resume editing it later, and re-enter the omitted inputs before submitting a test.

### 5.5 Submit the workflow and inspect the result

1. Verify that every role has at least one step and that the workflow includes explicit business assertions.
2. Check the serve mode, test environment, account permissions and initial business data. For state-changing workflows, establish reproducible initial test data.
3. If using an agent strategy, complete the limits and authorization in **Live model settings**.
4. Check the planned roles, steps and whether the job uses a model at the bottom of the form. If **Start test** is disabled, review the displayed requirements for incomplete fields.
5. Click **Start test** and wait for the result in **Run history**. After a failure, inspect the first unusual step and confirm the business state before adjusting the locator, action or test environment.

## 6. Page scan

Use page scans to inspect basic web pages and links, such as a homepage, documentation, list pages or a static website. Use a multi-role business workflow when you need to verify shared state across users after actual interactions.

1. In **Run tests**, select **Project test** and set the test objective to **Page scan**.
2. Choose a local directory or public GitHub repository and the appropriate serve mode.
3. Set **Maximum pages** between 1 and 20. Choose a small limit appropriate to the task.
4. Under **Navigation strategy**, select **Deterministic browser scan** or, when a model is configured, **Model-guided navigation**. The model-based strategy allows the model to prioritize links based on observed candidate links and requires authorization for live calls.
5. To check specific page content, click **＋ Add check** under **Expected text checks (optional)**. Enter a **Page path** and **Expected visible text**, such as `/about` and `About us`. The entry page and distinct check pages must fit within the page limit.
6. If the site depends on authorized external CDN assets, enter the relevant advanced network settings.
7. Click **Start test**. Review the visited pages, HTTP status, console errors, text check results, screenshots and findings in the report.

The scan visits same-origin pages within a bound and restricts external navigation and mutation requests. Use a multi-role business workflow for active login, form submission and state verification across accounts.

## 7. W17 fixed regression and single scenarios

W17 is a bundled fictional three-role registration handoff with 28 preset variants. The variants cover normal business behavior, seeded faults and insufficient-evidence cases.

- Select **Fixed regression** and set one, two or three repetitions to run 28, 56 or 84 tests. Fixed regression runs the real browser and compares individual results against the frozen reference, with zero required model calls.
- Select **Single scenario** and choose a case from **Case**. Use **Fixed reference script** or **Rule-based exploration** for model-free testing, or connect an actual model and choose **Single agent** or **Multi-agent**.
- `base` is the normal base scenario. `claim_evaporates` is one seeded fault case for observing unexpected information after claiming a place and refreshing the page.

After fixed regression completes, examine result statistics, **Baseline differences** and any execution errors. Certain preset variants expect FAIL for seeded defects or UNKNOWN when evidence is insufficient. The historical acceptance distribution for the complete 84-run set is 30 PASS, 51 FAIL and 3 UNKNOWN, with zero baseline differences.

## 8. Read reports and reproduce issues

### 8.1 Run history and evidence

1. Click **Run history** in the sidebar. Select a job from **Test history** and filter using **All statuses**, **Running**, **Completed**, **Defect found**, **Error** or **Canceled**. The running filter also includes queued jobs.
2. Review the job status, execution architecture and actual progress on the right. Highlighted stages reflect observed execution stages, and progress counts saved receipts.
3. Inspect **Verification results** to find the actual verdict. Multi-role workflows also show the number of roles and assertions passed versus planned. A failed workflow may only save some of its steps.
4. Use **Role session evidence** to verify isolated sessions and observations. In **Actual step outcomes**, inspect the role, action, expected text, choice receipt, verdict and screenshot.
5. Select **Open test report ↗** to read the report in a new page. Click items under **Evidence files** to access available JSON, JSONL, HTML and other evidence. Some original evidence text remains in English.
6. After an unexpected execution error, use **Execution log**, screenshots and the recorded reason to determine whether the issue is associated with the environment, locator, action, business assertion or model connection.

| Verdict | Meaning |
| --- | --- |
| PASS | Declared workflow and required assertions passed, or the checks for this project scan passed |
| FAIL | An unsatisfied business assertion or specific issue was observed. Review the first failure and its evidence |
| UNKNOWN | Execution could not obtain sufficient evidence, such as an ambiguous locator, a model failing to select a valid candidate or restricted execution |
| ERROR | An execution exception occurred. Inspect the operating environment, log and recorded reason |

The **Completed** job status indicates that the job ended. Interpret batches like fixed regression using their individual verdict counts and baseline differences.

### 8.2 Reproduce a W17 case

Replayable W17 single-scenario records display **Independent replay**. Click it to create a replay job. For fixed regression, choose the case and run number, then click **Replay selected case**.

The replay uses recorded actions and observation evidence, executes the browser path again, and reports whether it reproduces the behavior or observes differences. It needs no additional model calls. The original run remains available for comparison.

### 8.3 Reproduce a custom multi-role project workflow

After a multi-role workflow ends, **Evidence files** normally includes `workflow.json`, `steps.json`, `roles.json`, `findings.json`, `manifest.json`, `report.html` and `replay-plan.json`.

1. Open `replay-plan.json` under **Evidence files** and use your browser's save function to store it locally. You can also retrieve it from `runs/workbench/<job ID>/evidence/` under the extracted directory.
2. Verify that your test application remains accessible. Reset the business data and account state as needed to reproduce the scenario.
3. Return to **Run tests**, select **Project test** and **Multi-role business workflow**, click **Import workflow JSON**, and choose the file.
4. After **Workflow loaded. Review the configuration and start manually.** appears, review the project source, address, steps and strategy. The replay plan converts successfully resolved model choices into deterministic actions and sets the strategy to **Fixed workflow**. Steps following the first failure may be absent if they were never executed.
5. Re-enter sensitive inputs and check the assertions and current test project revision. Click **Start test** to submit a new job.
6. Compare the new and original reports, focusing on whether the initial failure or completed business outcome reproduced.

You can also import `workflow.json` to edit the original business contract. Confirm the strategy and online-call settings before rerunning. Import fills the editor for you, after which you review the configuration and submit the job manually.

## 9. Strategy comparison

In the portable preview, click **Strategy comparison** in the sidebar to explore bundled historical research results. Use **Batch**, **Project** and **Version** to distinguish complete business workflows from independent defect probes.

- For full workflows, **Strict passes** counts complete business task successes, and **Task checkpoints** shows the completion of individual checkpoints.
- For probe batches, inspect **Observed original defects** or **Seeded faults detected**, along with **Selected probes**.
- **Median duration** and **Execution error** help you understand the costs and error conditions associated with the strategies.

The saved batches are historical research data from real experiments. Changing the filters initiates zero model calls. Results for different tasks and projects are specific to those recorded test conditions.

To create new comparisons for the pinned versions of ZenAnalysis or PersonalSite from the workbench, prepare the public source snapshots and static mirrors in the source workspace. Follow the source installation and strategy experiment instructions in the [README](../README.md). Then select **Strategy experiment** in **Run tests** and choose the comparison target, project, version, repetitions and strategies. A live rerun of the historical experiment requires its original OpenAI GPT-6.2 Sol model, plus online-call and cost authorization. The portable preview can still display historical batches and perform general project tests while the research projects are unprepared.

See [strategy generation results](GENERATION_RESULTS.md) for the experiment conditions and saved data.

## 10. Troubleshooting

| Situation | What to do |
| --- | --- |
| The browser does not open when you double-click the launcher | Keep the command window open, copy its local address and open it directly. Confirm you extracted the complete package to a writable directory |
| A repeated launch opens the previous workbench | A running workbench using the same output directory may be reused. Stop it with Ctrl+C in its original launcher window when needed |
| Chromium environment check fails | Open the check log in **Run history**. Make sure the ZIP was fully extracted. Download a fresh release package and choose another writable local directory if needed |
| Project test cannot find a static entry point | Verify that an `index.html` or `index.htm` already exists, and select the real build output directory. For dynamic projects, start the service, then select **Already-running local site** |
| A GitHub repository cannot be downloaded | Verify the URL points to the public repository homepage and that GitHub is reachable. You can also obtain the project yourself and select **Local directory** |
| Pages lack scripts or styles and show many network errors | Review network blocks and resource errors in the report. Add the exact hostnames for authorized external HTTPS static assets to **Advanced network settings** before retrying |
| The agent option is unavailable or Start test is disabled | Complete the live model connection, roles and assertions. Choice-step counts must meet the strategy requirements, and live jobs require both limits and consent |
| Model listing fails or a model run errors | Check the provider, base URL, model ID, API key and account quota. Enter the model ID manually if needed and try a small job first |
| The USD budget field is missing | The model has no configured known price. Confirm unknown pricing and set request and output-token limits before proceeding |
| You started the wrong job or need to stop | Select a queued or running job in **Run history** and click **Cancel test**. Wait until the job stops and review its saved evidence. Clean up modified business data using the application's own procedures |
| Reports, screenshots or records are hard to locate | The default output directory is `runs/workbench`. Find the job ID in the record and look under the job's `evidence` subdirectory |

To specify another output directory, open PowerShell in the extracted directory and start the workbench with the following command. The `--no-open` flag displays the local visit address in the command window without automatically opening the browser.

```powershell
.\Start-PersonaQA.cmd --output D:\PersonaQA-runs --no-open
```

Each output directory maintains its own run records. Keep reports, evidence and relevant test project revisions together when you need to reproduce or inspect a result later.
