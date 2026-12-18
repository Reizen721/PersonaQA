# Quick start · PersonaQA 0.3.0rc6

[English README](../README.md) · [User guide](USER_GUIDE.md) · [简体中文](QUICKSTART_RC5.zh-CN.md) · [繁體中文](QUICKSTART_RC5.zh-TW.md)

Start with the bundled approval demo, then connect a live model and test a separate web project with multiple roles. The first two tests require no API key. To use an online agent in the later steps, have a valid API key and model access from your chosen provider, and use fictional test data in a local application that you are allowed to test.

## 1. Download and launch

1. On Windows x64, open the [0.3.0rc6 release page](https://github.com/Reizen721/PersonaQA/releases/tag/v0.3.0rc6).
2. Under Assets, download `PersonaQA-0.3.0rc6-portable-windows-x64.zip` (about 193 MB).
3. **Extract the entire ZIP** to a writable local folder such as `D:\Tools\PersonaQA-rc6`. Keep all the extracted files together. Python, Playwright and Chromium are included.
4. Double-click `Start-PersonaQA.cmd` in the extracted folder and wait for the QA Console to open.
5. Keep the launcher window running. If your browser does not open automatically, copy the local address displayed in the launcher and open it in your browser.
6. Select **English** from the language menu at the top right. The bottom of the sidebar should display **Console connected**.

![PersonaQA Run tests page in English](assets/en/workbench.png)

## 2. Check the browser

1. Select **Run tests** in the sidebar and expand **Quick start**.
2. In the **Local Chromium** card, click **Check browser**. The **Environment check** button at the top right starts the same check.
3. The console opens **Run history**. Wait for the browser check to finish.
4. Return to **Run tests** and confirm that the Local Chromium status shows **Verified**, together with the Chromium version.

If the check fails, inspect the job results and log, and verify that you extracted the complete ZIP. Model configuration is unnecessary for this step.

## 3. Run a healthy approval workflow

1. In the **Local examples** card, click **Run approval demo**.
2. The console starts a three-role task and opens **Run history**.
3. Wait for the task to finish. This exercise uses fictional reimbursement data. The requester submits an application, the reviewer approves it, the observer checks the shared status, and the requester reloads the page to confirm the outcome.
4. Inspect the **Verification results**. In the healthy demo, all 18 steps and 10 of 10 planned assertions should pass, with a PASS verdict. The fixed workflow makes zero model calls.
5. Click **Open test report ↗** to read the step outcomes and screenshots. **Role session evidence** and **Actual step outcomes** let you trace which role performed each action and verified the business state.

![Run history showing a successful approval workflow](assets/en/result.png)

## 4. Reproduce a seeded fault

1. Return to **Run tests** and select **Project test** and **Multi-role business workflow**.
2. Scroll to the workflow editor and click **Load runnable example (replaces current workflow)**. The 3 roles and 18 steps appear in the editor, and the project source is set to **Built-in approval demo**.
3. Under **Demo configuration**, select **Seeded fault: approval does not persist**. Keep **Execution strategy** set to **Fixed workflow**, with the example assertions intact.
4. Scroll to the bottom and click **Start test**. Wait for the new job to finish.
5. Expect a FAIL result after the first 14 steps pass. At step 15, observer O is unable to see the expected text `Status: Approved`. The reviewer received a success message, but the shared business state was not updated correctly.
6. Open the screenshot for step 15 and the report to inspect the evidence. Keep this run and compare it with the outcome for **Normal approval**.

![Run history showing the approval persistence fault at step 15](assets/en/fault.png)

## 5. Connect a real model

1. Return to **Run tests**, expand **Quick start** and click **Configure model**.
2. Choose the **Provider** in the **Model connection** panel. For example, select OpenAI, keep `https://api.openai.com/v1` as the **API base URL**, and enter your provider's API key in **API key**. Use the provider's actual endpoint for a compatible service.
3. Click **List models** to query the service's available models. Use **Choose from returned models** to fill **Model ID**, or enter the exact ID manually. For OpenAI, `gpt-5.4-mini-2026-03-17` is an example of a model for which the preview has a pinned price, if your account offers it. A model-list response confirms catalog access. Inference availability is checked during a test run.
4. Click **Save connection**. The model connection should display **Configured** and the model name. Saving makes no inference call. The key stays in the current console session and will need to be configured again after stopping the launcher or clearing the connection.

![English model connection panel](assets/en/model.png)

### Set a small budget for your first live test

When you select **Multi-agent** or **Single agent** in the workflow editor, the **Live model settings** section appears. The following controls apply to each submitted job.

- Set **Maximum calls** at least as high as the number of intended choice steps. For a workflow with two choices, start with 2 calls and 1024 maximum output tokens per call.
- If **Cost cap (USD)** appears, enter an amount you authorize, for example `0.10` USD for a small first test. Budget admission depends on the selected model's configured price and estimated request size.
- Select **I agree to send limited browser observations to the selected model API and pay for its calls.**
- If the model has no configured known price, the dollar-cap field is unavailable. Read and accept the additional unknown-price consent only if you are comfortable with your provider's charges. Request and output-token limits alone cannot guarantee a dollar limit.

Choose **Fixed workflow** to test the same contract without API calls. You can return to the built-in normal approval workflow and select **Multi-agent** for a small live test first. Its requester and reviewer each have a model-choice step. Review the preset candidates and assertions, then submit it using the budget controls above.

## 6. Import a separate project and test its business handoff

Use a project that you control or are authorized to test. For a stateful application, prepare dedicated test accounts with different permissions and reproducible starting data. Your browser should be able to open the application's local address before you configure PersonaQA.

### 6.1 Try a real helpdesk application

For an executable example outside PersonaQA, use the open-source [django-helpdesk](https://github.com/django-helpdesk/django-helpdesk) application, pinned at v2.6.2. The task is to hand a support ticket from a customer to an assigned support agent, then back to the customer for confirmation and closure. Each uses a different signed-in account. This application's own dependencies are separate from the PersonaQA portable package. You need Git, Python 3.12 with its Windows launcher, and network access for the initial installation.

Open a PowerShell window in a writable directory intended for the temporary demo project. Run the following commands in order. The expected revision printed by `git rev-parse HEAD` is `649be7b084f888042f79a6a744a279bfd342417a`.

```powershell
git clone --branch v2.6.2 --depth 1 https://github.com/django-helpdesk/django-helpdesk.git
cd django-helpdesk
git rev-parse HEAD
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install django-helpdesk==2.6.2
.\.venv\Scripts\python manage.py migrate --noinput
.\.venv\Scripts\python manage.py demo_data --reset
.\.venv\Scripts\python manage.py runserver 127.0.0.1:51891 --noreload
```

Keep this window running alongside the PersonaQA launcher. Open `http://127.0.0.1:51891/` in your browser and confirm that the helpdesk page loads. The upstream `demo_data` command creates fictional accounts and tickets. Use `--reset` only on this dedicated demo database because it replaces the sample data. The example's initial ticket is `SP-136`, titled `Reports export cuts off long names`, with status Open.

### 6.2 Connect the project and import the workflow

For the helpdesk example, get [helpdesk-workflow.json](examples/helpdesk-workflow.json) from the GitHub file page (use its Raw or download action and save the JSON) or directly from the `docs/examples` directory inside the portable package. Then follow these steps in PersonaQA.

1. Choose **Project test → Multi-role business workflow** and click **Import workflow JSON** to open the downloaded file. It loads two roles and 33 ordered steps.
2. Verify **Project source** is **Local directory**, and use **Browse…** or enter the absolute path of the `django-helpdesk` folder you cloned. Verify **Serve mode** is **Already-running local site**, and **Local test URL** is `http://127.0.0.1:51891`.
3. Expand steps 3 and 16. Both are marked **Sensitive input · this job only**, for the two fictional accounts `sam` (customer) and `bruno` (assigned support agent). Enter their upstream demo password `Pa33w0rd` in each masked field. Keep the rest of the imported steps and the declared expectations intact.
4. Review the two **Choose a candidate action** steps. In step 8, the customer chooses between searching for the existing ticket and canceling. In step 23, the assigned agent chooses a resolution status after reading the customer's message. Later assertions check the status and response across the two sessions. The customer accepts the resolution and closes the ticket, and the agent refreshes to check Closed and the final history entry.

Continue to section 6.4 to execute the imported workflow. Section 6.3 explains how to define one yourself for a different application.

### 6.3 Configure a different application or create a new workflow

1. On **Run tests**, choose **Project test** and **Multi-role business workflow**.
2. Under **Project source**, choose **Local directory** and enter the absolute source directory, or choose **Public GitHub repository** and paste the repository homepage URL. PersonaQA records the retrieved revision for a downloaded repository.
3. Under **Serve mode**, select **Detect static site automatically** or **Specify static directory** for a ready-to-serve static site. A project with a backend or database must already be running locally. Start the application using its own installation and startup procedures, select **Already-running local site** and enter the loopback URL, for example `http://127.0.0.1:8000/`. Complete both the project source and the local site address.

To use an existing workflow, click **Import workflow JSON**, select the local file, check the loaded roles and steps, and review the project directory and URL. To create one for an unfamiliar application, click **New blank workflow (clears steps)**, inspect the application's sign-in pages and business controls, and define the following in the workflow editor. Use **Duplicate** on a step to build similar login sequences faster, then update the role and inputs for that step.

| What to define | How to enter it |
| --- | --- |
| Roles | Under **Roles (isolated sessions)**, add names such as Requester, Reviewer and Observer. Each role begins with fresh browser storage. Add its own login steps if the application requires sign-in. |
| Navigation and operations | Under **Actions and assertions (in order)**, append steps with a role and action. Use same-origin paths for **Navigate**, a unique locator for **Click control**, and a locator and input value for **Fill text**. For example, inspect a title field in the application and use its actual `input[name="title"]` selector. |
| Credentials | On a password fill step, select **Sensitive input · this job only**. Enter the test-account password in the masked field before each submission. The editor clears it after submission, and workflow files omit marked sensitive values. |
| Candidate choices | Assign each participating agent role a **Choose a candidate action** step. Define 2–8 distinct click or navigate candidates that exist in the app, and a clear **Choice objective (for model)**. For example, choose an eligible approval action from Approve and Reject. Put the reference action first for the fixed workflow. |
| Business expectations | Add **Expected visible text**, **Expect control visible** or **Expect control absent** steps. After B changes the shared business data, let A reload or navigate and verify the new state independently. Use the actual visible text and unique locators on your application. |

![Example workflow editor with roles, steps and candidate choices](assets/en/workflow.png)

Click **Save workflow JSON** to download the current contract for later editing. Sensitive input values marked correctly in the editor are omitted. Re-enter them when you import the file.

### 6.4 Run the agents

Select **Multi-agent** under **Execution strategy**. At least two distinct roles must each have a choice step. Single agent requires at least one choice step. Every role must have a step, and the workflow needs at least one explicit business assertion. Keep the declared business checks intact.

Enter the live-model settings from section 5 and review the summary at the bottom of the form. Click **Start test**. The browser executor follows the declared steps and runs the model-selected actions only when the choice is valid. The assertions independently determine whether the workflow passes. If a role selects a wrong action, the following checks can expose that business failure.

For the helpdesk workflow, the planned run has 33 steps, 13 assertions and two model-choice steps. When both choices and the application behavior meet the expectations, the result is PASS, both model choices have live response receipts, and each separate role sees Closed in its own session. You can also start with **Fixed workflow** as a rehearsal. Reset the fictional helpdesk data to its initial state before every new run, including a replay. Stop the helpdesk server with Ctrl+C in its PowerShell window, rerun `.\.venv\Scripts\python manage.py demo_data --reset` in the project directory, then start the server again using the same `runserver` command. Re-enter the two password fields and submit the next workflow.

## 7. Check the result and replay it

1. In **Run history**, wait for the new job to finish. Review **Verification results**, the number of planned and completed steps, assertions passed, and **Model API record**. To confirm that a genuinely online multi-agent run occurred, check live-model responses and the selected-action receipts for each distinct role that had a choice step.
2. Open **Role session evidence** and **Actual step outcomes**, including screenshots and the first failed or unconfirmed step. Click **Open test report ↗** for the full report. A PASS means the declared business expectations were met. FAIL means a declared business check failed. UNKNOWN means insufficient evidence, and ERROR means execution failed.
3. In **Evidence files**, save `replay-plan.json` to your computer. It is also available in `runs/workbench/<job ID>/evidence/` under the extracted directory when generated by the run. Reset the project's business data to its starting state before replaying.
4. Return to **Run tests** and choose **Project test → Multi-role business workflow**. Click **Import workflow JSON** and open the replay plan. Check the project source, URL, and resolved steps. Re-enter sensitive inputs, then submit **Fixed workflow**. Resolved model choices can now execute without new model calls. Compare the new and original assertions and evidence.

If the result is unexpected, use the first failed or unconfirmed step and its screenshot to investigate the application, locator, permissions or environment. Correct the actual problem and run again with the same business expectations.

## 8. Where to go next

- Click **W17 example →** under Quick start to run a registration handoff. **Fixed regression** runs the 28 preset W17 variants.
- Choose a local directory or public GitHub repository under **Project test** to define your own roles, actions and business assertions.
- For single-agent, multi-agent or model-guided scanning, click **Configure model** to connect a real API, then review the request limits and cost conditions for the run.
- Select **Strategy comparison** to explore the previously saved experiment results included with the preview.

See the [User guide](USER_GUIDE.md) for project setup, workflow editing, model configuration, reports and replay.

When finished, press Ctrl+C in the launcher window. Reports are saved in `runs/workbench` by default and are available when you start the console again from the same folder.
