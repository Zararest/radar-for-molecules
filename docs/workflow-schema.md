# Workflow schema (POC)

How the POC on the `poc` branch works, shown from five angles: the whole workflow, the order of steps, one agent task end to end, who sees which data, and how records connect.
The text description is in `poc.md`.

## 1. The whole workflow

![Radar POC workflow](img/workflow.svg)

Steps: 0 intake → 1 search → 2 dedup → 3 context → 4 estimate → 5 verify → 6 final.

Each column is one step. Agents (purple) submit through MCP tools (blue outline). Every submission goes through script checks (blue). A step closes only when its gate (amber) passes, and then its artifact is frozen.
Below the columns: the tools every step shares (task tools, data tools, the source cache), and how the run profile and the harness adapters decide which agents run on which models.
The main agent's runbook comes from the server (`get_runbook(harness)`, source `instructions/main.md`); harness files
(`.claude/`, `.codex/`) are thin generated pointers (D46).

## 2. Step order and gates

```mermaid
stateDiagram-v2
    direction LR
    [*] --> intake
    intake --> search: start_run (spec valid)
    search --> dedup: gate passed
    dedup --> context: gate passed
    context --> estimate: gate passed
    estimate --> verify: gate passed
    verify --> final: gate passed
    final --> [*]: gate passed, release.md written

    search --> search: gate failed, re-spawn agents
    dedup --> dedup: gate failed
    context --> context: gate failed
    estimate --> estimate: gate failed
    verify --> verify: gate failed
    final --> final: gate failed
```

Only one step is open at a time. Any tool that belongs to another step is rejected with the message "Step X is not open".

## 3. One agent task, end to end

```mermaid
sequenceDiagram
    autonumber
    participant M as Main agent
    participant S as Subagent (e.g. radar-search)
    participant R as radar MCP server
    participant W as Registries / web

    M->>R: create_tasks(step, slices)
    R-->>M: task_ids + spawn spec (agent, model, effort)
    M->>S: spawn with that model/effort: "task_id: T-search-01" (nothing else)
    S->>R: get_task(task_id, agent_model)
    Note over R: compares agent_model with the step's tier:<br/>mismatch logged (warn) or task refused (stop)
    R-->>S: brief (domain rules) + input + list of reference parts
    S->>R: get_reference(task_id, part)
    R-->>S: glossary / sources / fields / schema / ...
    loop research (calls counted; the spending guard stops a runaway run)
        S->>R: fetch_source / data tools (ctgov_search, clinrec_read, price_limits, ...)
        R->>W: HTTP request
        W-->>R: page or JSON
        R-->>S: source_id + preview (full text cached)
        S->>R: find_in_source (to copy exact quotes)
    end
    S->>R: add_target_record(record)
    alt a script check fails
        R-->>S: accepted = false + errors
        S->>R: corrected record
    end
    R-->>S: accepted, record_id
    S->>R: complete_task(summary)
    S-->>M: one-line report
    M->>R: complete_step(step, decision)
    R-->>M: passed + counts, or the list of issues
```

Every call in this diagram is written to `runs/<run_id>/log.jsonl`, with its arguments, result and duration.

## 4. Who sees what (isolation)

```mermaid
flowchart TB
    SA["radar-search"] -- "writes own slice" --> T[("target records")]
    T -. "compact view of all<br/>+ script link proposals" .-> DD["radar-dedup"]
    DD -- writes --> C[("clusters")]
    C -. "candidate names, indications, lines" .-> CX["radar-context"]
    CX -- writes --> MC[("market context")]
    MC -. "compact view; full context<br/>via get_reference" .-> ES
    C -. "own candidates only" .-> ES["radar-estimate"]
    ES -- writes --> E[("estimates")]
    E -. "own estimates via get_item,<br/>without author reasoning,<br/>+ automatic checks" .-> VF["radar-verify"]
    VF -- writes --> V[("verdicts")]
    V -. "summary table<br/>(final step only)" .-> MA["Main agent"]
```

Solid arrow: what an agent writes. Dashed arrow: the only data it reads, delivered by `get_task`.
- During steps 1–5 the main agent sees only counts and step decisions, and passes nothing to subagents but the `task_id`.
- Search, context, estimate and verify agents also read the cached sources they cite.
- Run comments reach only the main agent (and the final step); research agents never get them.
- The company profile (if set) reaches the estimators and the final step.

## 5. Record lineage

```mermaid
erDiagram
    RUN ||--o{ TASK : "has"
    RUN ||--o{ SOURCE : "caches"
    TASK ||--o{ TARGET_RECORD : "search writes"
    TARGET_RECORD }o--|| CLUSTER : "grouped into"
    RUN ||--o| MARKET_CONTEXT : "has one"
    ESTIMATE }o--o| MARKET_CONTEXT : "populations reference funnel nodes"
    CLUSTER ||--o{ ESTIMATE_SECTION : "submitted by section"
    CLUSTER ||--o| MARKET : "submit_market"
    ESTIMATE_SECTION }o--|| ESTIMATE : "assembled into"
    MARKET ||--|| ESTIMATE : "assembled into"
    CLUSTER ||--o| ESTIMATE : "estimated as"
    ESTIMATE ||--o| VERDICT : "checked by"
    ESTIMATE ||--o| RELEASE_ITEM : "selected as"
    TARGET_RECORD }o--o{ SOURCE : "evidence cites"
    ESTIMATE }o--o{ SOURCE : "evidence cites"

    RUN {
        string run_id "R20261126-1530"
        json spec "target, period, countries"
    }
    TARGET_RECORD {
        string record_id "TR-0001"
        string drug_name
        string phase
        string event_type
        string event_date
        string date_kind
        string country
        string registry_id
        json secondary_ids
        bool pinned
    }
    CLUSTER {
        string unique_id "U-001"
        string canonical_name
        string rationale
    }
    MARKET_CONTEXT {
        json funnel "nodes: value, kind, parent, source"
        json guideline "clinrec id, version, therapies"
        json reimbursement
    }
    ESTIMATE_SECTION {
        string ref "U-001:cohort"
        string section "cohort, evidence, competition, product, decision"
    }
    MARKET {
        string unique_id
        json inputs "funnel node x share, prices, course"
        json market "monthly model, years 1-3, low / base / high"
    }
    ESTIMATE {
        string unique_id
        string recommendation
        json launch_year "source with quote or assumption"
        json market "copied from MARKET"
    }
    VERDICT {
        string unique_id
        string status "complete or incomplete"
        json checklist "present, missing or unclear"
    }
    SOURCE {
        string source_id "S-0001"
        string url
        string fetched_at
        string sha256
    }
```

Records are never deleted between steps. A resubmission marks the previous version `superseded_at` and keeps it; the workflow reads only current versions (D21). Resubmitting an estimate section supersedes the assembled estimate, so it must be assembled again (D34). Any line of `release.md` can be followed back: release item → estimate → cluster → target records → cached source with its download date.

## 6. Who decides what: scripts or agents

| Step | Script (deterministic) | Agent (judgment) |
|---|---|---|
| 0 Intake | Validates the spec (period, countries, domain, profile, harness); harness agent files current (else regenerated and `restart_required`); a non-`smoke` profile needs a smoke run on the harness first; company profile validated and frozen | Main agent asks the user for missing input |
| 1 Search | Country and period inside the slice (`GLOBAL` slice: country may be null with a note; pinned slice: no period, only the pinned candidates); `event_date` and `date_kind` required, `date_kind` fits the event type; quote found in source; registry ID in source; secondary IDs added from a cited ClinicalTrials.gov record; record limit | Which events are relevant; filling in the fields |
| 2 Dedup | Link proposals (shared registry, secondary ID or drug code; similar titles across registries with the same sponsor or date, D41); every proposal decided; accepted pairs share a cluster, rejected pairs don't; every record in exactly one cluster | Which records are the same drug; accept or reject each proposal with a reason |
| 3 Context | Quotes; sourced numbers stated in their quote; funnel is a tree (unique IDs, parents exist, no cycles; a child larger than its parent is a warning) | Funnel nodes, guideline, standard of care, reimbursement |
| 4 Estimate | Each section checked on its own, then the assembled estimate (D34); quotes; evidence dated (`info_date` or `info_date_unknown`); every market input sourced or marked as an assumption; populations from funnel nodes of the right kind; **monthly demand model**; a market at 0 needs `market_not_estimated_reason` and `deprioritize`; `launch_year` sourced (year in the quote) or an assumption; sources of development history and Russia fields | Cohort, development history, competitors, novelty, Russia fields, rights, market inputs, recommendation |
| 5 Verify (completeness) | Quotes found; market recomputed; required fields filled; assumptions listed as gaps; records and evidence dated. Any failure forces `incomplete`. Language lint: a non-blocking warning | Checklist: is everything present and checkable? |
| 6 Final | 1–5 items; ranks 1..N; an incomplete dossier needs `accept_incomplete_reason`, and above a complete one also `rank_over_complete_reason` (D42); a warning when more than half are incomplete | Which candidates make the release, in which order |
| Every gate | All tasks completed; artifact complete; decision written | — |
