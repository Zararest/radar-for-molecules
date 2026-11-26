# POC run 2: findings

- Run `R20261126-195112`, Claude Code session `c4e61a9a…`, 2026-11-26.
- Same query as run 1: prostate cancer, 2026-09-01 — 2026-11-25, US / JP / CN, profile `test`.
- What changed since run 1: per-candidate `get_item`, completeness verification (D15), handoff fields (D16), no call limits (D17).
- Data sources: `runs/R20261126-195112/run_report.md` (server side) and `runs/R20261126-195112/session_report.md` (agent side).

## Outcome

```mermaid
flowchart LR
    S["Search<br/>3 Sonnet agents<br/>6 records, 137 sources"] --> D["Dedup<br/>1 Haiku<br/>6 → 5 candidates"]
    D --> E["Estimate<br/>3 Sonnet<br/>5 estimates"]
    E --> V["Verify<br/>2 Haiku<br/>4 complete, 1 incomplete"]
    V --> F["Final<br/>3 candidates released"]
    style F fill:#E3F4E1,stroke:#3A8C2F
```

- **The whole workflow passed for the first time:** about 11 minutes (server log 16:51 → 17:02 UTC; the main agent's session took 13.9 min). No gate failures, no retries of subagents, no manual fixes.
- The main agent behaved as required: it passed only `task_id`, used the model from `spawn` for every subagent, and read no records.
- Release: 3 candidates, all `watch`. Market inputs are still all assumptions: Russian data is still unreachable (R3 from run 1).

## Run 1 fixes: did they work?

| Run 1 issue | Run 2 result |
|---|---|
| V1: verifier never saw its input (64 KB `get_task`) | **Fixed.** Each verifier called `get_task` once and `get_item` per candidate; peak context 40–47 K. |
| V2: budget blocked `submit_verdict` | **Fixed.** No limits; verifiers made 1 research call each. |
| V3: verifiers re-checked every claim | **Fixed.** 0.4–0.5 min per verifier, and they still caught a real problem (see Q1). |
| R1: estimators re-searched what search had found | **Partly.** Estimators fetched none of the 65 URLs search had cached, so the handoff worked, but they still made 14–18 `WebSearch` and 21–30 `fetch_source` calls each, mostly for Russian data. |

## New findings

| # | Finding | Evidence | Status |
|---|---|---|---|
| Q1 | **The quote check accepts a quote that doesn't contain the claimed number.** U-002 claims 18.1 % of cases at stage IV; the quote is "8,1%", because the page text has a line break inside the number ("1\n8,1%"). The script check passed; the Haiku verifier caught it and marked the dossier `incomplete`. | V-0002 | **Fixed.** `submit_market` rejects a sourced input unless low, base or high is stated in its quote (percent, thousands separators and «млн» are read). A derived value must be an assumption with the derivation in `note`. Quote matching also joins a line break inside a number. The number check is coarse: any matching number in the quote passes. |
| Q2 | **Estimator context grew to 152–214 K** (run 1: 113–140 K). No compaction, but this is the step most likely to break the "no compaction" rule. | session report | **Changed:** profile `test` now gives each estimator 1 candidate (up to 6 estimators). Run 2's estimator with one candidate peaked at 152 K. A separate step for Russian market data is still an option. |
| Q3 | `submit_estimate` payloads of 9–10 KB failed JSON parsing 4 times (each succeeded on retry). The harness rejected them before they reached the server. | session report, errors | **Fixed:** market inputs (about 18 % of an estimate) go separately through `submit_market`, which replaces `calc_market`; `submit_estimate` uses the saved inputs. Estimators are also asked to keep fields short. The parse error itself couldn't be located: the transcript keeps only the first 2 KB of a failed call. |
| Q4 | Every estimator's first `calc_market` call failed: assumptions without `note`. The rule is in `estimate.md`, but agents follow the schema. | 3 × validation errors | **Fixed:** the `note`, `source_id` and `quote` field descriptions now say when each is required. |
| Q5 | The final step ranked an **incomplete** dossier (U-002) first, with an `accept_incomplete_reason`. This is allowed by the rules, but a business reader may miss that its revenue figure is unverified. | `release.md` | Open: a question for the specialists. |
| Q6 | Search agents still prefer `WebSearch` (8–11) over `ctgov_search` (1–4), and all three report their search as incomplete because of the 2-record limit. | session report | Open (R5). The limit is intentional for `test`. |
| Q7 | `fetch_source` failed 21 times: PDFs (7), timeouts (8), 403/404, JS pages. | run report | Open (R2). |

## Context usage

| Agent | Model | Peak ctx | Requests | Tool calls | Of which WebSearch | Output tok | Min |
|---|---|---|---|---|---|---|---|
| main agent | Sonnet (session) | 129,774 (start 72,367) | 37 | 39 | 0 | 11,014 | 13.9 |
| search US | Sonnet | 75,852 | 14 | 30 | 8 | 9,853 | 1.9 |
| search JP | Sonnet | 79,331 | 16 | 29 | 11 | 9,706 | 2.8 |
| search CN | Sonnet | 76,899 | 14 | 26 | 10 | 8,285 | 2.1 |
| dedup | Haiku | 14,632 | 4 | 4 | 0 | 2,261 | 0.2 |
| estimate 1 | Sonnet | 213,975 | 20 | 80 | 18 | 32,150 | 6.5 |
| estimate 2 | Sonnet | 210,297 | 20 | 89 | 14 | 33,054 | 6.1 |
| estimate 3 | Sonnet | 151,655 | 17 | 62 | 14 | 17,023 | 5.7 |
| verify 1 | Haiku | 47,153 | 6 | 10 | 0 | 6,481 | 0.5 |
| verify 2 | Haiku | 39,862 | 6 | 8 | 0 | 5,326 | 0.4 |

Totals: 138 Sonnet and 16 Haiku requests, 11.6 M input tokens (mostly cache reads), 135 K output tokens. **No agent compacted.**

```mermaid
xychart-beta
    title "Peak context per agent (thousand tokens)"
    x-axis ["main", "srch US", "srch JP", "srch CN", "dedup", "est 1", "est 2", "est 3", "ver 1", "ver 2"]
    y-axis "tokens (k)" 0 --> 220
    bar [130, 76, 79, 77, 15, 214, 210, 152, 47, 40]
```
