# Local workbench | 本地工作台

Read the [Quick start](QUICKSTART_RC5.md) ([简体中文](QUICKSTART_RC5.zh-CN.md) · [繁體中文](QUICKSTART_RC5.zh-TW.md)) for first launch and the [User guide](USER_GUIDE.md) ([简体中文](USER_GUIDE.zh-CN.md) · [繁體中文](USER_GUIDE.zh-TW.md)) for configuring projects, roles, assertions, model connections and evidence replay.

## Windows x64 便携预览版

1. 下载 `PersonaQA-0.3.0rc6-portable-windows-x64.zip`。
2. 完整解压到当前账户可以写入的目录，例如“文档”下的 `PersonaQA` 文件夹。
3. 双击 `Start-PersonaQA.cmd`，浏览器会自动打开工作台。启动窗口会显示本机访问地址。
4. 在配置面板确认浏览器可用，选择内置三角色审批演示或 W17 示例开始测试。

便携包自带 Python 3.12、Playwright 和 Chromium，可以离线运行固定流程，无须管理员权限，无须安装 Python 或浏览器。

## 模型连接

固定流程、规则探索和无模型项目扫描均可离线执行。要启动单智能体、多智能体或模型引导的项目扫描，请先在工作台配置真实模型连接。选择提供方，输入模型 ID、API 密钥及必要的 API 地址，然后保存。保存只检查配置格式。

| 提供方 | 接口与默认 Base URL |
| --- | --- |
| OpenAI | Responses，`https://api.openai.com/v1` |
| OpenAI-compatible | Chat Completions，自行填写 Base URL |
| Anthropic | Messages，`https://api.anthropic.com/v1` |
| Gemini | GenerateContent，`https://generativelanguage.googleapis.com/v1beta` |

密钥仅保存在当前会话内存中。兼容接口可以使用自己的本地模型服务，支持本机回环 HTTP 或 HTTPS。在线任务需要明确确认，使用请求次数及单次输出 token 上限控制。已锁定费率的模型还可设置美元预算。未知费率的模型单独提示并记录实际用量。

顶部的语言、主题控件可切换简体中文、繁體中文、English 和明暗配色。

## 自选项目

在执行页选择「项目测试」，浏览或填写本地项目目录，或输入公开 GitHub 仓库地址。公开仓库下载到独立任务目录并记录提交号。静态网站或已构建的前端目录可自动本机托管。动态应用请先自行启动本地开发服务器，再填写本机回环 URL。

### 多人业务流程

角色是互相独立的测试账号或浏览器会话，例如申请者 A、审批者 B 和核对人 O。逐步定义每个角色的交互与期望结果。每条业务断言对应明确的页面状态或文字条件。

内置审批演示包含可编辑的 18 步约定，使用真实本地应用与共享业务状态，选择「载入示例流程」即可查看。正常模式与人为植入审批未持久化故障模式可分别演示通过与失败证据。

- 输入为项目及启动入口、角色定义、业务步骤、预期结果和策略。敏感输入可标记为仅在本次任务内使用。
- 输出为真实浏览器角色轨迹、逐步截图、断言判定、缺陷记录、原始项目版本及最终验收结果。
- 已执行的模型选择可生成确定性复现流程 JSON。将文件导入编辑器，再补充标记为会话敏感的输入，即可发起新的本地测试。

固定脚本执行你明确声明的步骤。对于明确设置候选操作的选择步骤，单智能体与多智能体可以使用真实模型做出选择。多智能体的角色观察和决策相互隔离，最终业务断言由确定性检查执行。

### 页面扫描

页面扫描支持真实 Chromium 页面导航、HTTP 状态、可见控件、JavaScript 错误、用户提供的页面文字断言及截图。模型引导模式根据已观察到的候选链接规划检查顺序。可按需填写明确的 HTTPS 静态资源主机列表，默认仅允许同源资源。外部页面导航、修改型请求及外部 API 调用均受到限制。

通用页面扫描覆盖指定的只读浏览器范围。多人、多账号业务验收使用独立角色会话及用户声明的业务规则。

报告默认保存在解压目录下的 `runs/workbench`。使用过程中请保持启动窗口开启。同一输出目录再次启动时会尝试打开现有工作台。完成后可在启动窗口按 Ctrl+C 停止服务，下次启动仍可查看以前的记录。

如果无法自动打开网页，复制启动窗口显示的本机地址。如果提示预览包不完整，请重新完整解压 ZIP 文件。

## Using the workbench

- **执行测试** starts a fixed W17 regression, selected W17 case, generic project scan or pinned application strategy experiment. Single-agent, multi-agent and AI-guided scan strategies require a configured real model connection. The pinned research can compare complete workflows or independent seeded-fault probes.
- **运行记录** displays persistent jobs, execution logs, live progress, rule results, evidence files and W17 replay. The worker runs one job at a time. A restart marks unfinished jobs as interrupted.
- **策略对照** displays the included ZenAnalysis and personal blog research results by project, version and strategy. The package includes saved summaries of 72 end-to-end workflow runs, 36 original fault probes and two retry records. New research jobs require a prepared source workspace and explicit API consent for modeled methods.

The server listens only on 127.0.0.1 and opens an available port. Requests that queue or cancel work, choose a folder or configure models require the workbench session and same-origin headers. The launch environment can also supply an OpenAI API key for the original pinned model. Secrets are held in memory and scoped to authorized model jobs. Reports are served from the selected job's evidence directory.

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
