# Workflow review: similar systems, challenges, suggestions

Status: **suggestions for discussion** (2026-11-26). They review the proposal in `workflow.md`. Nothing here is accepted until the project lead agrees.

---

## 1. Similar existing systems

| System | What it does | What we can borrow |
|---|---|---|
| **Anthropic multi-agent Research** ([post](https://www.anthropic.com/engineering/multi-agent-research-system)) | A lead agent spawns 3–5 parallel subagents. A separate citation agent attaches sources at the end. | Our "main worker + search agents" is the same orchestrator–worker pattern. Lessons: every subagent brief needs **an objective, an output format, the tools and sources to use, and clear boundaries**; vague briefs caused duplicated searches. Multi-agent runs used roughly **15× more tokens** than a normal chat, which matters because cost is priority #1. |
| **Hunt Globally / Bioptic Agent** ([arXiv 2602.15019](https://arxiv.org/abs/2602.15019)) | Deep-research agents for **drug asset scouting** for BD and investors. A completeness-first benchmark built from real BD queries, with a "criteria match validator" (LLM judge). | Closest to our task. They report that general deep-research agents (i.e. the ChatGPT baseline) **miss many assets**; completeness is the main problem. Borrow: measure recall on a set of known answers, and validate each candidate against the query criteria. |
| **LLM competitive landscape mapping** ([arXiv 2508.16571](https://arxiv.org/html/2508.16571v3)) | Agents that find competing drugs for drug-asset due diligence, evaluated on a VC fund's memos. | Same need as our "competitors" section. LLMs alone don't reliably list *all* competitors, so they need structured sources and an evaluation set. |
| **TrialMind** ([arXiv 2406.17755](https://arxiv.org/abs/2406.17755)) | Clinical evidence synthesis: query generation from PICO → screening → extraction → synthesis, with a benchmark. | A proven step order: **search → screen → extract**. Uses PICO (population, intervention, comparator, outcome) as the structure for clinical data, which matches the case's "cohort / regimen / comparator / endpoints". |
| **Google Co-Scientist** ([DeepMind](https://deepmind.google/blog/co-scientist-a-multi-agent-ai-partner-to-accelerate-research/)) | Generation → reflection (review) → **ranking by pairwise tournament (Elo)**, plus a proximity agent that deduplicates. | For the final selection: **pairwise comparison** of candidates is more reliable than asking one agent to "pick the best". |
| **PaperQA2 / ContraCrow** ([FutureHouse](https://www.futurehouse.org/paperqa)) | Extracts every claim from a paper and checks it against the literature for contradictions. | The same idea as our verificators: break the output into atomic claims, then check each one against sources. |
| **Entity resolution practice** ([survey of LLM matching](https://arxiv.org/html/2405.16884v3), [OpenSanctions Pairs](https://arxiv.org/html/2603.11051)) | Standard pipeline: **blocking** (cheap rules shortlist candidate pairs) → **pairwise matching** (an LLM judges only those pairs) → clustering. | That's how our deduplicator should work (see C3). |

Note: the commercial databases (Citeline Pharmaprojects, Cortellis, GlobalData, Evaluate) are curated by humans and are what BD teams use today. They are both a reference for which fields matter and a possible source of known answers for evaluation.

---

### Baseline vs. our approach

```mermaid
flowchart LR
    subgraph BASE["Baseline: ask ChatGPT"]
        direction TB
        B1["Prompt: 'find promising candidates'"] --> B2["One model, one context,<br/>web search"] --> B3["Answer text<br/>(sources optional,<br/>nothing checked)"]
    end
    subgraph OURS["Radar: fixed workflow"]
        direction TB
        O1["Run spec + coverage slices"] --> O2["Parallel agents,<br/>each with a fresh context"]
        O2 --> O3["Every claim: cached source<br/>+ exact quote, checked by script"]
        O3 --> O4["Gates between steps,<br/>frozen artifacts, run log"]
        O4 --> O5["Verifier agents<br/>re-check claims"]
    end
```

---

## 2. What is already strong in the proposal

- **Artifact gates.** No step without its artifact in a fixed format. This is the main defence against the baseline's failure modes, and it fits the step-verification design.
- **Parallel agents split by field**, each with fresh context. This matches the proven orchestrator–worker pattern.
- **Estimators work on groups of records.** One context per candidate is the right unit.
- **Verificators reproduce claims only from the database.** Same idea as claim checking in PaperQA2.
- **Isolation as a principle.** Only specified information may affect the decision.

---

## 3. Challenges and suggested changes

### C1. Search: scripts collect, agents only where no API exists
**Problem.** Search agents doing free web search can't prove they covered everything: you can't measure what they missed. They also produce false signals (press releases, rumours), and each search costs tokens.
**Suggestion.**
- Most sources (ClinicalTrials.gov, openFDA, Orange and Purple Book) have APIs or bulk files. A **script** downloads all events for each cell of a coverage grid (country × source × period) into a raw store.
- Agents are spawned only for cells without an API (e.g. CDE and NMPA web pages), or to *read and structure* records.
- A coverage-check script makes "covers all demands in the input" provable. Every cell must be `done`, `empty` or `failed + reason`.

### C2. Split "search" into collect → extract
Collecting raw records and turning them into the `all_targets` schema are different jobs.
- **Extraction** (raw record → structured fields with a citation for each field) suits agents working in batches.
- **Collection** suits scripts.

Keeping them apart makes each step's artifact simpler to check.

### C3. Deduplicator: scripts first, agent only for ambiguous pairs, never delete
**Problem.** One agent scanning the whole database doesn't scale: the database won't fit in its context, which breaks your own "no compaction" rule. Its results also aren't reproducible.
**Suggestion.**
1. A **script** links exact matches: trial IDs that appear in several registries, and drug codes and names through synonym tables.
2. A **script** does blocking, producing a shortlist of *possible* duplicate pairs (same sponsor + similar code, same indication + phase, …).
3. An **agent judges only those pairs**, each pair with only the two records in context.
4. The output is **clusters**: one canonical target linked to all its source records. Nothing is deleted. That way the case requirement "duplicates don't inflate the results" can be checked, and a wrong merge can be undone.

Note that there are two levels of duplicate: the **same trial** in different registries, and the **same drug** under different codes or names. The case example (a US code vs a Japanese name) is the second kind.

### C4. Add a screening step before the estimators
**Problem.** Estimation is the most expensive step: market sizing, competitors and patents for every candidate. Running it on all unique targets conflicts with priority #1 (cost and time).
**Suggestion.** A cheap **screening** step between dedup and estimation:
- **Script rules:** phase, date within the period, indication matches the target, already registered in Russia (GRLS).
- **A short LLM rubric** from the specialists for the rest.

The output is a shortlist plus a recorded reason for every excluded record, which also covers the case's "negative results lower priority".

### C5. Estimators: split by dossier section; arithmetic only in scripts
**Problem.** One estimator doing cohort + competitors + market + patents loads too much into one context and mixes unrelated knowledge.
**Suggestion.**
- Per candidate, use section agents (clinical/cohort, competitors and alternatives in Russia, market inputs, patents and rights). Each has its own specialist instructions and examples.
- The market model is **calculated by a script**. The agent only supplies the inputs (number of patients, share with access to therapy, share of prescriptions, course length, price), each with a source or labelled as an assumption. That's what makes the low/base/high scenarios and the "change price and recalculate" demo deterministic.

### C6. Verify after every step, not only at the end
**Problem.** An error in extraction (wrong phase, wrong country) spreads through every later step. A single final check finds it late and expensively.
**Suggestion.**
- Each gate runs **script checks**, using the step-verification design.
- **Verifier agents** run where judgment is needed: after extraction, after dedup decisions on ambiguous pairs, and after estimation.
- The final verificators then focus on consistency across the whole record, as you proposed.
- Flags stay attached to records and count in ranking.

### C7. Final selection: don't leave it to the main worker alone
**Problem.** The main worker has the most mixed context, which conflicts with your isolation principle. "Pick the best" is also the least checkable decision in the pipeline.
**Suggestion.**
1. A **deterministic score** from a rubric written by the specialists (clinical strength, unmet need in Russia, competition, rights availability, time to launch, revenue), with visible weights.
2. An **isolated ranking agent** compares the top candidates **pairwise**, as in Co-Scientist, seeing only verified records.
3. The main worker only assembles the release:
   - recommended action
   - main reason
   - main risk
   - condition for revisiting (the case requires these four)

### C8. The main worker should never read records
To keep its context small, the main worker sees only gate summaries ("412 events → 37 targets → 9 shortlisted; 2 flags"). Everything else flows through the MCP server between isolated agents. This enforces isolation in the server, not just in prompts.

### C9. A database written through tools, not JSON edited by agents
**Problem.** Parallel agents editing a shared `.json` file overwrite each other's writes. Nothing stops a malformed record.
**Suggestion.**
- Agents write one record at a time through an MCP tool (`add_record`) that **validates it against the schema** and rejects bad records with a reason.
- Storage is SQLite (one file, safe concurrent writes).
- At each gate, the server **exports** `all_targets.json`, `unique_targets.json`, … as frozen, versioned artifacts.
- Every record carries the IDs of the records it came from (lineage), so any final claim can be traced back to its raw source.

### C10. Context budget versus cost
"Enough agents so none compacts" is right for quality. But each agent adds tokens, and cost is priority #1. So batch sizes and agent counts should come from a **budget per step** (records per agent, maximum agents) that the server enforces and logs, not be chosen freely by the main worker.

### C11. Missing pieces the case requires
- **Intake output**: a run specification (target, period, countries, sources, the company's capabilities: develop, license or manufacture). Every later step reads it.
- **Snapshot diff**: "which events changed the priority since the last run" is part of the demo.
- **Evaluation set**: a list of known candidates from the specialists, so recall can be measured and compared with the ChatGPT baseline. Hunt Globally shows completeness is where baselines fail.

---

## 4. Suggested workflow (for discussion)

```mermaid
flowchart TD
    I["0. Intake<br/>agent + user → run_spec.json<br/>+ coverage grid"] --> C
    C["1. Collect<br/>scripts per grid cell; agents only for cells without API<br/>→ raw_events + source cache"] --> E
    E["2. Extract<br/>agents in batches, one citation per field<br/>→ all_targets.json"] --> D
    D["3. Deduplicate<br/>script linking + blocking → agent judges ambiguous pairs<br/>→ unique_targets.json (clusters)"] --> S
    S["4. Screen<br/>script rules + short rubric<br/>→ shortlist.json + exclusion reasons"] --> ES
    ES["5. Estimate<br/>section agents per candidate; market calc by script<br/>→ estimated_targets.json"] --> V
    V["6. Verify<br/>claim reproduction + cross-section consistency<br/>→ flags"] --> R
    R["7. Rank & recommend<br/>rubric score + isolated pairwise ranking<br/>→ release + dossiers"] --> DF
    DF["8. Diff vs previous snapshot<br/>→ what changed and why"]

    G{{"Every arrow is a gate:<br/>artifact exists + schema valid + script checks pass"}}
```

Agents marked above are separate contexts. The main worker only starts steps and reads gate summaries.

---

## 5. Notes for prompt engineering (since you're new to it)

- **One agent, one job, one output schema.** Narrow agents are easier to evaluate and to improve.
- **Each brief contains:** objective, inputs, output format, tools and sources allowed, boundaries (what *not* to do), and when to stop.
- **Always allow "unknown / not found".** Agents that are forced to answer make things up.
- **Specialist knowledge works best as:**
  - checklists and rubrics (what to check, how to score)
  - a few worked examples, including **negative** ones ("this looks promising but isn't, because…")
  - definitions of terms

  Long essays work less well.
- **Quote first, then claim.** Ask agents to quote the source text before stating a fact. Scripts can check quotes.
- **Measure before tuning.** Without an evaluation set, prompt changes are guesswork.
