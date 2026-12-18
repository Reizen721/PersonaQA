# Quick start · PersonaQA 0.3.0rc5

[English README](../README.md) · [User guide](USER_GUIDE.md) · [简体中文](QUICKSTART_RC5.zh-CN.md) · [繁體中文](QUICKSTART_RC5.zh-TW.md)

Follow these steps to run your first successful business workflow and reproduce a deliberately seeded fault. Both examples use the bundled Chromium browser and a local demo site. They require no API key.

## 1. Download and launch

1. On Windows x64, open the [0.3.0rc5 release page](https://github.com/Reizen721/PersonaQA/releases/tag/v0.3.0rc5).
2. Under Assets, download `PersonaQA-0.3.0rc5-portable-windows-x64.zip` (about 191 MB).
3. **Extract the entire ZIP** to a writable local folder such as `D:\Tools\PersonaQA-rc5`. Keep all the extracted files together. Python, Playwright and Chromium are included.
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

## 5. Where to go next

- Click **W17 example →** under Quick start to run a registration handoff. **Fixed regression** runs the 28 preset W17 variants.
- Choose a local directory or public GitHub repository under **Project test** to define your own roles, actions and business assertions.
- For single-agent, multi-agent or model-guided scanning, click **Configure model** to connect a real API, then review the request limits and cost conditions for the run.
- Select **Strategy comparison** to explore the previously saved experiment results included with the preview.

See the [User guide](USER_GUIDE.md) for project setup, workflow editing, model configuration, reports and replay.

When finished, press Ctrl+C in the launcher window. Reports are saved in `runs/workbench` by default and are available when you start the console again from the same folder.
