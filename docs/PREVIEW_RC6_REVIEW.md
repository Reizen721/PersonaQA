# PersonaQA RC6 first-use review

## Clean-install validation

Downloaded the public RC5 Windows x64 archive and verified the published SHA-256 (`aa0ea0bde004ee1185955f879297528bf5691ca7a90aeb2bdac1fbe6b22e8258`). Extracted to a new writable directory with spaces and started the bundled launcher. The workbench had no saved jobs, model connection or browser profile. Browser automation used fresh Chromium contexts.

Followed the original quick start: browser self-check, healthy approval (18 steps, 10 assertions), and seeded approval-persistence failure at step 15. Model catalog discovery returned 95 real OpenAI model IDs for the test account. Configured the pinned model through the actual UI and ran the three-role example with two genuine Responses API decisions.

## Independent application

A fresh checkout of [django-helpdesk v2.6.2](https://github.com/django-helpdesk/django-helpdesk/tree/v2.6.2), revision `649be7b084f888042f79a6a744a279bfd342417a`, used the upstream demo data command, a separate Python environment, and a loopback-only server. No tracked application files changed. Customer Sam and support agent Bruno independently signed in, exchanged ticket updates, resolved a shared ticket, and closed it after the customer accepted the resolution. Independent ORM readback confirmed the final Closed state and the expected public follow-up sequence. The test uses fictional data.

| Installed preview | Workflow steps | Assertions | Actual model responses |
| --- | ---: | ---: | ---: |
| Public RC5 | 33/33 | 13/13 | 2 |
| RC6 candidate, imported documentation sample | 33/33 | 13/13 | 2 |

A first rehearsal stopped at a locator matching a hidden duplicate; the exact visible control locator was corrected while keeping all business assertions intact. The original UNKNOWN evidence is retained locally.

## Changes shipped in RC6

- More direct provider → address → key → model flow, an explicit list of returned models, and reuse of the session credential when editing the same connection.
- Clear explanation of why Start test is disabled, and guidance for starting dynamic applications and supplying unique locators.
- Blank workflow, step duplication, descriptive step summaries and draft JSON export/import. Marked sensitive values are omitted from exports and cleared after submission.
- Corrected replay import of zero-based sensitive input indexes so usernames adjacent to passwords remain populated. The first replay attempt exposed this issue; the business assertions were unchanged.
- The bounded job submission size accommodates larger valid workflow contracts. Configuration and control requests retain their smaller limit.
- Three-language quick start expanded to cover live API setup, a pinned open-source helpdesk setup, the importable test contract, evidence and replay. Fifteen localized screenshots captured from an extracted RC6 candidate replace the previous screenshots.

The fixed 28-variant W17 regression ran three times using the bundled real browser: 84 runs, 1,329 observations, 30 PASS, 51 FAIL, 3 UNKNOWN, zero execution errors and zero differences against the frozen reference. The failure and unknown variants are deliberately part of the expected distribution. The RC6 candidate's archive verifier also checked the actual browser UI, desktop and mobile layouts, model gating, safe JSON draft export and import, and session-key reuse. The catalog-picker protocol fixture in that UI verifier is simulated; the first-use OpenAI catalog and workflow calls were real.

These are controlled local first-user rehearsal results. External team adoption has not been measured.

[Quick start](QUICKSTART_RC5.md) · [Example workflow](examples/helpdesk-workflow.json)

