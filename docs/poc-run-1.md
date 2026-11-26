# POC run 1: findings

- Run `R20261126-171501`, Claude Code session `598a68b2…`, 2026-11-26.
- Query: prostate cancer, 2026-09-01 — 2026-11-25, US / JP / CN, profile `test`.
- Data sources:
  - server side: `scripts/run_report.py` → `runs/R20261126-171501/run_report.md`
  - agent side: `scripts/session_report.py` → `runs/R20261126-171501/session_report.md`

## Outcome

```mermaid
flowchart LR
    S["Search<br/>3 Sonnet agents<br/>6 records, 129 sources"] --> D["Dedup<br/>1 Haiku<br/>6 → 5 candidates"]
    D --> E["Estimate<br/>3 Sonnet<br/>5 estimates"]
    E --> V["Verify<br/>4 Haiku runs<br/>0 verdicts ✗"]
    V -.-> F["Final<br/>not reached"]
    style V fill:#FBE3E1,stroke:#C2413A
```

- The run took 18 min until it stopped at verification. Search, dedup and estimate passed their gates.
- All 5 estimates ended in `watch` or `deprioritize`, and **every market input of every estimate is an assumption**: Russian epidemiology, prices and procurement data weren't reachable.
- Verification produced no verdicts. The causes are below.

## Verification errors: root causes

| # | What happened | Cause | Fix |
|---|---|---|---|
| V1 | Group 1 (3 candidates): both Haiku runs read nothing and gave up | `get_task` returned **64 KB**, so Claude Code saved it to a file instead of showing it. The verifier has no file-reading tool, so it never saw its input. | Estimate and verify tasks now return a short list; each candidate comes from **`get_item(task_id, unique_id)`**. On this run's data that's 11 KB per task and 16–20 KB per candidate. |
| V2 | Group 2: the first Haiku run made 30 `find_in_source` calls, then `submit_verdict` was refused ("budget used up"). The retry found the budget already spent and did nothing. | The tool budget counted **submissions** as well as research. The verifier spent all of it re-checking claims one by one. | First, submissions were made free. Then call limits were **removed altogether** (D17): agents are asked to be economical in their instructions, and the server only counts research calls for the report. |
| V3 | Verifiers tried to reproduce every claim | The step was defined as claim reproduction | Redefined as a **completeness check** (see below and D15) |

## Verification redefined: "everything is present and you can check it"

Verification no longer re-checks each claim. It answers one question: can a human open this dossier, find everything needed, and check any fact through its link?

- **Script part** (`completeness_checks`):
  - every quote is in its cached source
  - the market numbers match the script
  - the required estimate fields are filled (an explicit "no data" counts)
  - assumptions are reflected in `data_gaps`
  - every record has an event date

  If any of these fail, the server refuses `complete`.
- **Agent part:** a 10-item checklist in `domain/pharma/verify.md`, each item marked `present`, `missing` or `unclear`. The verdict is `complete` or `incomplete`, with a list of what to add.
- The verifier no longer needs web search or fetching: only `get_item` plus optional `read_source` / `find_in_source`.
- Re-checking results against sources could become a separate, optional step later (F3).

## Context usage

Context = input + cache tokens of one request, i.e. how much the model saw on that request.

| Agent | Model | Start ctx | Peak ctx | Requests | Tool calls | Of which WebSearch | Output tok | Min |
|---|---|---|---|---|---|---|---|---|
| main agent | Sonnet (session) | 71,918 | 129,750 | 34 | 32 | 0 | 10,785 | 18.0 |
| search US | Sonnet | 7,660 | 52,709 | 9 | 19 | 4 | 6,306 | 4.3 |
| search JP | Sonnet | 7,660 | 48,398 | 9 | 18 | 7 | 6,552 | 4.3 |
| search CN | Sonnet | 7,660 | 83,972 | 18 | 33 | 13 | 10,517 | 6.4 |
| dedup | Haiku | 5,279 | 12,889 | 4 | 4 | 0 | 1,954 | 0.2 |
| estimate 1 | Sonnet | 9,314 | 121,903 | 12 | 40 | 14 | 16,291 | 6.9 |
| estimate 2 | Sonnet | 9,314 | 140,009 | 14 | 54 | 14 | 19,150 | 6.5 |
| estimate 3 | Sonnet | 9,314 | 113,177 | 13 | 48 | 13 | 14,186 | 4.0 |
| verify 1 (+retry) | Haiku | 6,571 | 9,909 | 2 + 3 | 3 + 4 | 0 | 2,612 | 0.5 |
| verify 2 (+retry) | Haiku | 6,571 | 65,012 | 8 + 2 | 35 + 3 | 0 | 24,433 | 2.0 |

Totals: 109 Sonnet and 19 Haiku requests, 7.8 M input tokens (mostly cache reads), 113 K output tokens. **No agent compacted.**

```mermaid
xychart-beta
    title "Peak context per agent (thousand tokens)"
    x-axis ["main", "srch US", "srch JP", "srch CN", "dedup", "est 1", "est 2", "est 3", "ver 2"]
    y-axis "tokens (k)" 0 --> 150
    bar [130, 53, 48, 84, 13, 122, 140, 113, 65]
```

**Observations:**
- **The main agent starts at 72 K.** That's the harness's own system prompt plus the tool definitions of every MCP server in the session, not our workflow. It grew by 58 K: about 32 K characters of `run_status` (3 calls; it returns every task's summary), 12 K characters of subagent reports (the "one line" instruction was ignored), and its own messages.
- **Estimators peak at 113–140 K.** Each made 13–14 `WebSearch` calls (results are large, and the server can't count them) and 30–40 source reads of up to 6,000 characters. This is the most expensive step, and it's where your "no compaction" rule is closest to breaking.
- **Subagents start small (5–9 K):** task-based isolation works.
- **Verify group 2 reached 65 K** reading sources claim by claim. The new completeness check doesn't need that.

## Other findings

| # | Finding | Evidence | Status |
|---|---|---|---|
| R1 | Search records were too thin for the next steps: no structured trial fields, and no pointers to the useful sources found | The estimators re-searched (13–14 WebSearch and 10–16 fetches each) | **Fixed:** structured fields (line of therapy, biomarkers, comparator, design, enrollment, endpoints, status, developer/partners) and a required **`handoff`** block (notes, useful sources, open questions) on every record and estimate. `get_item` hands estimators the sources search already cached. |
| R2 | PDFs aren't supported | 4 rejections, all for clinical guidelines or drug labels | Open. A PDF text extractor would close it. |
| R3 | Russian market data is unreachable | 30 of 30 market inputs are assumptions | Open. Needs data sources the specialists trust (GRLS, procurement, epidemiology). |
| R4 | `WebSearch` is invisible to the server | 13–14 per estimator | Open. It's a harness tool, so only the session transcript shows it (`session_report.py`). |
| R5 | Agents prefer `WebSearch` over `ctgov_search` | Search agents made 1–2 `ctgov_search` calls and 4–13 WebSearch | Open. Revisit the search instructions with the specialists. |
| R6 | The main agent's context is driven by `run_status` and long subagent reports | See above | Open. Make `run_status` shorter; enforce the one-line report. |
| R7 | One doubtful dedup merge (JNJ-6143), flagged by the dedup agent itself | TR-0004 has no codes; the link rests on a name | Expected: that's what `rationale` is for |
| R8 | The session analysis script counted repeated transcript entries twice | Tool counts doubled | Fixed in `scripts/session_report.py` |

## How to redo verification on this run

```bash
.venv/bin/python scripts/reset_step.py R20261126-171501 verify
```

Then start a **new** Claude Code session (so it loads the new server code) and ask: «Продолжи запуск радара с текущего шага».
