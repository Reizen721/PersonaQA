# Local workbench

Launch `personaqa-workbench` after installing the package, or use `python -m personaqa.workbench` from a source checkout.

- **执行测试** starts a fixed W17 regression, a single W17 case (fixed, scripted exploration, single agent or separated operators), or the pinned application strategy experiment. The latter can compare complete workflows or independent seeded-fault probes.
- **运行记录** displays persistent jobs, execution logs, rule results, evidence files and W17 replay. The worker runs one job at a time; a restart marks unfinished jobs as interrupted.
- **策略对照** displays the available ZenAnalysis and personal blog runs by project, version and strategy. A research job requires a prepared source workspace and explicit API consent for modeled methods.

The server listens only on 127.0.0.1 and opens an available port. Requests that queue or cancel work require the workbench session and same-origin headers. API keys are read from the launch environment, and reports are served from the selected job's evidence directory.

The default output is `runs/workbench`. For another directory, run:

```powershell
personaqa-workbench --output D:\PersonaQA-runs
```

The Windows preview bundle includes local wheels and a launcher. Python 3.11 or 3.12 x64 is required. The matching Chromium headless shell is installed if missing. The source workspace is required for the optional project benchmarks.

An intentionally faulty W17 case can return a business failure even when execution succeeds. A suite is compared against its reference labels. UNKNOWN means there is insufficient evidence to reach a conclusion. The research matrix records actual browser actions and separate model responses.
