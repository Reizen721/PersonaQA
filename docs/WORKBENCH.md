# Local workbench | 本地工作台

## Windows x64 便携预览版

1. 下载 `PersonaQA-0.3.0rc4-portable-windows-x64.zip`。
2. 完整解压到当前账户可以写入的目录，例如“文档”下的 `PersonaQA` 文件夹。
3. 双击 `Start-PersonaQA.cmd`，浏览器会自动打开工作台。启动窗口会显示本机访问地址。
4. 在配置面板确认浏览器可用，选择内置 W17 示例开始测试。

便携包自带 Python 3.12、Playwright 和 Chromium，可以离线运行固定流程，无须管理员权限，无须安装 Python 或浏览器。

需要 AI 策略时，在工作台配置自己的 OpenAI API 密钥。密钥仅保存在当前运行会话的内存中。使用模型策略会产生 API 费用，需要明确选择后方可启动。

报告默认保存在解压目录下的 `runs/workbench`。使用过程中请保持启动窗口开启。同一输出目录再次启动时会尝试打开现有工作台。完成后可在启动窗口按 Ctrl+C 停止服务，下次启动仍可查看以前的记录。

如果无法自动打开网页，复制启动窗口显示的本机地址。如果提示预览包不完整，请重新完整解压 ZIP 文件。

## Using the workbench

- **执行测试** starts a fixed W17 regression, a single W17 case (fixed, scripted exploration, single agent or separated operators), or the pinned application strategy experiment. The latter can compare complete workflows or independent seeded-fault probes.
- **运行记录** displays persistent jobs, execution logs, live progress, rule results, evidence files and W17 replay. The worker runs one job at a time. A restart marks unfinished jobs as interrupted.
- **策略对照** displays the included ZenAnalysis and personal blog research results by project, version and strategy. The package includes saved summaries of 72 end-to-end workflow runs, 36 original fault probes and two retry records. New research jobs require a prepared source workspace and explicit API consent for modeled methods.

The server listens only on 127.0.0.1 and opens an available port. Requests that queue or cancel work require the workbench session and same-origin headers. API keys can be supplied through the configuration panel or inherited from `OPENAI_API_KEY` in the local launch environment. Reports are served from the selected job's evidence directory.

Choose another output directory using PowerShell in the extracted folder.

```powershell
.\Start-PersonaQA.cmd --output D:\PersonaQA-runs --no-open
```

## Developing or running research

For source development, use Python 3.11 or 3.12, create a virtual environment, install the package and matching Chromium, and launch `python -m personaqa.workbench`.

To start new pinned ZenAnalysis or personal blog experiments, prepare the source workspace using Git, Node.js, npm and network access.

```powershell
.\.venv\Scripts\python.exe -m experiments.project_bench.bootstrap
.\.venv\Scripts\python.exe -m personaqa.workbench
```

On Windows x64 with Python 3.12 and setuptools installed, rebuild the portable ZIP from the public source repository. The builder downloads the pinned dependencies and verifies actual Chromium startup using the embedded runtime.

```powershell
python -B tools/build_workbench_release.py --portable --source artifacts/preview/source --dist dist/preview
```

Use a new output directory for each build. The release metadata and SHA-256 checksum are saved alongside the ZIP.

An intentionally faulty W17 case can return a business failure even when execution succeeds. A suite is compared against its reference labels. UNKNOWN means there is insufficient evidence to reach a conclusion. The research matrix records actual browser actions and separate model responses.
