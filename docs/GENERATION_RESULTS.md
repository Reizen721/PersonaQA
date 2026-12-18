# ZenAnalysis and personal blog — generation comparison

All live decisions used GPT-6.2 Sol with high reasoning effort. The tests ran in local Chromium against pinned copies of ZenAnalysis and Reizen721's personal blog. The original snapshots and separately created fault-injected variants were kept apart.

## Complete workflows — 72 runs

Each method ran twice per project and version. ZenAnalysis tasks required importing data, correct median imputation, JSON export, and an HTML report with the correct title and data. The blog task required search, category navigation, persisted theme, and mobile About navigation. All four checks had to pass.

| Method | Zen original | Blog original | Zen variant | Blog variant |
| --- | ---: | ---: | ---: | ---: |
| Fixed script | 2/2 (8/8) | 2/2 (8/8) | 0/2 (2/8) | 0/2 (4/8) |
| Weak prompt | 0/2 (2/8) | 0/2 (1/8) | 0/2 (2/8) | 0/2 (1/8) |
| Strong prompt | 0/2 (2/8) | 0/2 (0/8) | 0/2 (2/8) | 0/2 (1/8) |
| Single agent | 2/2 (8/8) | 0/2 (6/8) | 0/2 (2/8) | 0/2 (2/8) |
| Original multi-agent | 2/2 (8/8) | 0/2 (4/8) | 0/2 (2/8) | 0/2 (0/8) |
| V1 independent plans | 0/2 (2/8) | 0/2 (1/8) | 0/2 (2/8) | 0/2 (0/8) |
| V2 live handoff | 1/2 (6/8) | 0/2 (4/8) | 0/2 (2/8) | 0/2 (1/8) |
| V3 observation and review | 1/2 (5/8) | 0/2 (6/8) | 0/2 (1/8) | 0/2 (1/8) |
| V4 model planning | 2/2 (8/8) | 2/2 (8/8) | 0/2 (2/8) | 0/2 (4/8) |

Cells show complete passes and individual checks in parentheses.
The website and data tool are single-user workspaces. QA roles share the actual browser workspace with separate decision context. They do not simulate separate product accounts.

## Seeded-fault probe coverage — 36 first attempts

Each method ran one time on the original and one time on the variant of each project. A run could execute at most eight real browser probes. A seeded hit means the corresponding independently scored probe observed the planted failure. Original failures are user-visible observations from the original snapshot, and are not counted as seeded hits.

| Method | Zen seeded / 4 | Blog seeded / 4 | Total / 8 | First-attempt errors |
| --- | ---: | ---: | ---: | ---: |
| Fixed script | 0/4 | 0/4 | 0/8 | 0 |
| Weak prompt | 0/4 | 4/4 | 4/8 | 1 |
| Strong prompt | 3/4 | 4/4 | 7/8 | 0 |
| Single agent | 2/4 | 1/4 | 3/8 | 0 |
| Original multi-agent | 3/4 | 4/4 | 7/8 | 0 |
| V1 independent plans | 0/4 | 2/4 | 2/8 | 1 |
| V2 live handoff | 2/4 | 4/4 | 6/8 | 0 |
| V3 observation and review | 2/4 | 4/4 | 6/8 | 0 |
| V4 model planning | 4/4 | 3/4 | 7/8 | 0 |

The fault-probe menu already exposes structured tool descriptions and observations. V2 and V3 therefore share nearly the same feedback policy in this probe experiment. The low-level workflow experiment additionally gives V3/V4 accessible control names. The small sample is a diagnostic comparison.

## Recoverable API failures

Original failed rows remain in the first-attempt table. Separate retries:

- ZenAnalysis / variant / V1 independent plans: seeded 2/4, selected 8, execution errors 0.
- ZenAnalysis / variant / Weak prompt: seeded 3/4, selected 8, execution errors 0.

## Evidence and usage

The workflow results were checked against saved action records and downloaded files. Probe verdicts were independently recalculated using the frozen probe rules. Transport errors were retained.

- Formal recorded model attempts: 561; successful: 515; confirmed usage estimate USD 7.7987.
- Interrupted worker batch: 4 recorded attempts plus 2 request plans without receipts.
- Separate retry requests: 8.
- Original snapshots: ZenAnalysis `0dd9b82a882b181c952cb9426283c1926e45f2c6`, personal blog `d89e0aa6327a0169211886d90abcc91829e9ed22`.

See the [workflow CSV](workflow.csv), [probe CSV](probe.csv) and [score summary](generation-summary.json) for per-project counts, action errors and elapsed times. The raw local evidence contains the full request, action and browser records.
