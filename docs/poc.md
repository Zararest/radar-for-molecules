# POC: how to test the workflow and what to look for

Branch: `poc`. Purpose: **test the workflow and find weak spots**, not find good candidates.

## What the POC implements

The radar workflow, run in Claude Code:

![Radar POC workflow](img/workflow.svg)

Steps: intake → search → dedup → **context** → estimate → verify → final. The picture predates the context step.

More diagrams are in `workflow-schema.md`: step order and gates, one agent task end to end, who sees what, and record lineage.

**Enforced by the MCP server (`src/radar_mcp/`):**
- Steps run in order. A step's tools are rejected until the previous gate passes.
- A gate passes only when:
  - all tasks of the step are completed
  - the artifact is complete (every country covered, every record in exactly one cluster, every target estimated, every estimate verified)
  - a `decision` text is given
- Every submission is validated against an exact schema (`schemas.py`).
- Every cited source must be in the server cache, and every quote must appear in its source text. The `registry_id` must appear in a cited source.
- Search records must fall inside the slice's country and period, and their `date_kind` must fit the event type (B3).
  A `GLOBAL` slice takes trials not tied to US/JP/CN (record `country` may be null with a note); pinned candidates
  get one extra slice with no period check (B4, B5).
- One market context per run (step `context`): epidemiology funnel, current Russian guideline, standard of care with
  ГРЛС status and price limits, reimbursement. Quotes and numbers are checked; the funnel must be a tree.
- The market calculation is done by a script (`market.py`): a monthly model of new and continuing patients over
  36 months, reported by year. The agent only supplies the inputs, each with a source or marked as an assumption;
  populations reference funnel nodes (node value × share), so every estimate starts from the same numbers.
- Estimates are submitted in five sections (`submit_estimate_section`), each checked on its own, then assembled and
  checked as a whole (`submit_estimate`). Every estimate `evidence` carries the date of its information (`info_date`)
  or says there is none.
- Verdict rule: a failed blocking automatic check or a missing checklist item sets the status to `incomplete`. Choosing an incomplete candidate requires a written reason.
- Language: free text must be Russian, terms per `domain/pharma/glossary.md`. A lint flags Latin words, English
  abbreviations with a Russian equivalent and source IDs in prose; it only warns (submission responses, a
  non-blocking automatic check, `run_report.py`, `scripts/lang_lint.py`).
- Isolation:
  - subagents get their input only through `get_task`
  - the verifier doesn't see the estimator's reasoning
  - the main agent's tools return counts, not records
- Every tool call is logged to `runs/<run>/log.jsonl`, and every step closes with a decision record.
- Sources come from one registry (`domain/pharma/sources.toml`, table in `sources.md`): each task gets the entries
  for its step and country, and the run report counts sources per registry entry.

**Not in the POC yet** (candidates for later): script-based search and dedup, a screening step,
estimators split by dossier section, verification after every step, pairwise ranking.

**Other POC simplifications:**
- Verifiers are Claude Code subagents. The question of the MCP server calling a model itself stays open.
- The server runs from `.venv`, not as a bundled binary.
- Specialist knowledge sections in `domain/pharma/*.md` are empty placeholders.

## Run profiles (F2)

`radar.toml` sets, per step: the maximum number of agents, the work per agent, the model tier and the effort.
- The server enforces agent count and work per agent. Tool calls aren't limited, only counted (D17).
- The main agent spawns each subagent with the model and effort from the `spawn` spec returned by `create_tasks`.

Default profile **`test`** (for the first trial run):

| Step | Agents (max) | Work per agent | Model | Effort |
|---|---|---|---|---|
| search | 3 (one per country) | 2 records | Sonnet | medium |
| dedup | 1 | all records | Haiku | low |
| context | 1 | the run's market context | Sonnet | medium |
| estimate | 6 | 1 candidate | Sonnet | medium |
| verify (completeness) | 2 | 3 candidates | Haiku | low |
| final | main agent | 1–5 picks | session model | — |

At most 6 records (plus the pinned slice, if any), so at most 6 candidates. Other profiles: `smoke`, `economy`, `standard`, `deep`.

- **`smoke`**: one agent per step, one record, one candidate, small models, one country. The first run on a new harness must use it.
- **Spending guard** (per profile, D20): `max_research_calls_per_task` and `max_run_minutes`. Past either, the server stops the run.
- **Model check** (D19): subagents report their model in `get_task`; mismatches are logged and shown in `run_report.py`.

## How to run the test

1. **Start a new Claude Code session in this folder.** A session that was already open runs the old server code and agent files.
2. Approve the project MCP server `radar` when asked, then check `/mcp`: `radar` should be connected.
3. Subagents call `mcp__radar__*` tools and `WebSearch`. To avoid a permission prompt on every call, choose "always allow" on the first prompts. Alternatively, add `"mcp__radar"` and `"WebSearch"` to `permissions.allow` in your `.claude/settings.local.json`.
4. Ask: «Запусти радар: рак предстательной железы, период 2026-09-01 — 2026-11-25, страны US, JP, CN, профиль test».
5. Watch for:
   - the main agent showing the plan with models per step, and waiting for your go
   - subagents spawned as Sonnet and Haiku, as the `spawn` spec says
6. After the run (or if it stops), get a summary:
   ```
   .venv/bin/python scripts/run_report.py
   ```
   It covers steps and decisions, each task's research calls, rejections grouped by reason, gate failures, model mismatches, a guard stop, sources by registry, search output, estimates and the language lint count per candidate (details: `scripts/lang_lint.py`). It is saved as `runs/<run_id>/run_report.md`.

Results are in `runs/<run_id>/`:
- `artifacts/`: `run_spec.json` (including the resolved profile), `all_targets.json`, `unique_targets.json`, `market_context.json`, `estimated_targets.json`, `verified_targets.json`, `release.json`, `release.md`
- `log.jsonl`: every tool call and every step decision
- `runs/radar.db`: everything, including cached source texts

Agent procedures and rules live in `domain/pharma/*.md` (fixed sections, see D33). After changing `sources.toml` or
`src/radar_mcp/checks.py`, run `.venv/bin/python scripts/gen_domain.py`. To change the subagent bootstrap, edit
`adapters/agents/*.md` and run `.venv/bin/python scripts/gen_adapters.py`.
For Codex, `start_run` with `harness: "codex"` generates `.codex/agents/*.toml` and asks for a session restart (D18); set the real Codex models in `[harness.codex]` of `radar.toml` first. Domain rules in `domain/pharma/*.md` are re-read on every `get_task`.

## Weak spots already found while building

| # | Weak spot | Evidence |
|---|---|---|
| W1 | ClinicalTrials.gov can only be filtered by *last update* date. An update is not an event, so agents must dig out the real event, and many matches are noise. | One live query (prostate cancer, 2026-09-01..11-25) matched US 326, JP 60, CN 98 studies |
| W2 | jRCT and ChiCTR are hard to read directly | A jRCT detail URL returned HTTP 500; a ChiCTR page is rendered by JavaScript (no text). PDFs aren't supported. |
| W3 | Quote checking is exact substring matching (after normalization) | Japanese and Chinese sources must be quoted in the original language. Paraphrased or translated quotes are rejected. |
| W4 | The dedup agent sees all records in one context | Fine at POC scale, but it doesn't scale |
| W5 | The main agent's isolation relies partly on instructions | Since F2, the tools that read records need a `task_id`, so the main agent can't use them. It can still read files and logs. |
| W6 | The retry limit (2) is only in the skill text | The server doesn't count retries |
| W7 | Token cost isn't measured | Tool calls per task and their timing are now counted (`run_report.py`); tokens are visible only in the harness |
| W8 | The low/high scenarios set *all* inputs to their low/high at once (`months_to_peak` inverted: low = slower uptake) | This gives extreme bounds |
| W9 | Rule-breaking calls are returned as normal results with an `error` field, not MCP errors | Agents may ignore them |
| W10 | The estimate task's `get_task` grew with the fixed instruction structure, the glossary and the source list | About 54 000 characters (was about 29 000); a harness may truncate large tool results |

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
- [ ] Time and cost per step (Claude Code's usage display; tool calls per task in `run_report.py`), and the number of manual interventions.
- [ ] Do Haiku agents (dedup, verify) do their jobs, or do they rubber-stamp? How many research calls does each agent make without limits?
- [ ] Did the main agent spawn every subagent with the model and effort from `spawn`?
- [ ] Context: does the funnel have a node for every candidate's cohort, or do estimators fall back to typed numbers (`no_node_reason`)?
- [ ] Estimates: is `development_history` complete? Are sponsor, novelty and Russian trials sourced or honest `unknown`?
- [ ] Do pinned candidates arrive through their slice, and do search agents pick the right `date_kind`?
- [ ] Do estimators send small sections without JSON failures, and re-assemble after fixing a section?
- [ ] Language lint per candidate: how many warnings, and how many are false positives?
- [ ] Sources by registry: which registry entries were reached, which never?
- [ ] Is `release.md` understandable to a business reader? Can every statement be traced back through `log.jsonl` and the artifacts?
