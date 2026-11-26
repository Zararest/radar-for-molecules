# POC: how to test the workflow and what to look for

Branch: `poc`. Purpose: **test the workflow and find weak spots**, not find good candidates.

## What the POC implements

The project lead's workflow (`workflow.md`), run in Claude Code:

![Radar POC workflow](img/workflow.svg)

More diagrams are in `workflow-schema.md`: step order and gates, one agent task end to end, who sees what, and record lineage.

**Enforced by the MCP server (`src/radar_mcp/`):**
- Steps run in order. A step's tools are rejected until the previous gate passes.
- A gate passes only when:
  - all tasks of the step are completed
  - the artifact is complete (every country covered, every record in exactly one cluster, every target estimated, every estimate verified)
  - a `decision` text is given
- Every submission is validated against an exact schema (`schemas.py`).
- Every cited source must be in the server cache, and every quote must appear in its source text. The `registry_id` must appear in a cited source.
- Search records must fall inside the slice's country and period.
- The market calculation is done by a script (`market.py`). The agent only supplies the inputs, each with a source or marked as an assumption.
- Verdict rule: any `not_reproduced` or `contradicted` check sets the status to `flagged`. Choosing a flagged candidate requires a written reason.
- Isolation:
  - subagents get their input only through `get_task`
  - the verifier doesn't see the estimator's reasoning
  - the main agent's tools return counts, not records
- Every tool call is logged to `runs/<run>/log.jsonl`, and every step closes with a decision record.

**Taken from the review (`workflow-review.md`):**
- C9: the database is written through validated tools.
- C8: the main agent sees counts only.
- Part of C5: the market is calculated by a script.

**Deliberately not taken**, so the original design is what gets tested:
- script-based search and dedup (C1, C3)
- a screening step (C4)
- estimators split by dossier section (C5)
- verification after every step (C6)
- pairwise ranking (C7)

**Other POC simplifications:**
- Verifiers are Claude Code subagents. The question of the MCP server calling a model itself stays open.
- The server runs from `.venv`, not as a bundled binary.
- Specialist knowledge sections in `domain/pharma/*.md` are empty placeholders.

## How to run

1. `scripts/setup.sh` (already done on the author's machine; `.venv` exists).
2. Open Claude Code in this folder. Approve the project MCP server `radar`, then check `/mcp`: `radar` should be connected.
3. Ask, for example: «Запусти радар: рак предстательной железы, период 2026-09-01 — 2026-11-25, страны US, JP, CN».
4. Results:
   - `runs/<run_id>/artifacts/`: `run_spec.json`, `all_targets.json`, `unique_targets.json`, `estimated_targets.json`, `verified_targets.json`, `release.json`, `release.md`
   - `runs/<run_id>/log.jsonl`: every tool call and every step decision
   - `runs/radar.db`: SQLite with everything, including cached source texts

To restart, just start a new run (`start_run` makes it the active run). To change instructions, edit `domain/pharma/*.md`; they are re-read on every `get_task`.

## Weak spots already found while building

| # | Weak spot | Evidence |
|---|---|---|
| W1 | ClinicalTrials.gov can only be filtered by *last update* date. An update is not an event, so agents must dig out the real event, and many matches are noise. | One live query (prostate cancer, 2026-09-01..11-25) matched US 326, JP 60, CN 98 studies |
| W2 | jRCT and ChiCTR are hard to read directly | A jRCT detail URL returned HTTP 500; a ChiCTR page is rendered by JavaScript (no text). PDFs aren't supported. |
| W3 | Quote checking is exact substring matching (after normalization) | Japanese and Chinese sources must be quoted in the original language. Paraphrased or translated quotes are rejected. |
| W4 | The dedup agent sees all records in one context | Fine at POC scale, but it doesn't scale |
| W5 | The main agent's isolation relies on instructions | It still has access to `get_records`, the files and the logs |
| W6 | The retry limit (2) is only in the skill text | The server doesn't count retries |
| W7 | Token cost and time per step aren't measured | The log has tool durations only. The server can't see token usage. |
| W8 | The low/high scenarios set *all* inputs to their low/high at once | This gives extreme bounds |
| W9 | Rule-breaking calls are returned as normal results with an `error` field, not MCP errors | Agents may ignore them |

## What to watch during the test run

- [ ] Do search agents stay inside their slice and find **events** in the period, or do they just record updated trials?
- [ ] How many records are rejected by script checks, and do agents fix them or give up?
- [ ] Do agents ever cite sources they didn't fetch, or invent data in the fields that aren't checked (sponsor, mechanism)?
- [ ] Coverage: do JP and CN slices find anything outside ClinicalTrials.gov?
- [ ] Dedup: are real duplicates merged? Are distinct drugs wrongly merged?
- [ ] Estimates: how much of `market_inputs` is assumptions? Are Russian sources (GRLS, guidelines) reachable at all?
- [ ] Verifiers: do they really re-check sources, or rubber-stamp? How many flags?
- [ ] Main agent: does it keep to counts, or start reading records? Does it pass only `task_id` to subagents?
- [ ] Context: does any agent hit compaction?
- [ ] Time and cost per step (watch Claude Code's usage display), and the number of manual interventions.
- [ ] Is `release.md` understandable to a business reader? Can every statement be traced back through `log.jsonl` and the artifacts?
