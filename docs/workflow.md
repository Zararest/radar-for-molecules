# Research workflow: the project lead's proposal

Status: **proposal, as stated by the project lead** (2026-11-26). Taken from a hand-drawn diagram and notes.
The review, challenges and suggested changes are in `workflow-review.md`.

## Goal

The target can be pharma or anything else the user wants. The workflow is domain-independent, and the domain is plugged in.

## Diagram (transcribed)

```mermaid
flowchart LR
    IN[/"Input:<br/>date, target, location, comments"/] --> MW[Main worker]
    MW -- sets up --> SA[Search agents<br/>multiple]
    SA --> DB1[("all_targets.json")]
    DB1 --> DD[Deduplicator]
    DD --> DB2[("unique_targets.json")]
    DB2 --> ES[Estimators<br/>multiple]
    ES --> DB3[("estimated_targets.json")]
    DB3 --> VF[Verificators]
    VF --> FR[/Final recommendations/]
```

## Rule: artifact gates

After each step there must be an artifact in a specified format.
**Without it, the harness can't move to the next step.**

## Steps

### 0. Input
Date (period), target, location, and free-form comments from the user.

### 1. Main worker → search agents
- The main worker spawns the search agents.
- Search agents are split by research field (e.g. time period, country, etc.).
- Together they must **cover every demand in the input**.
- They write their findings to a database with a specified format: **`all_targets.json`**.
- Record fields (examples; the final field list comes from the pharma teammates):
  - date, location, phase, id
  - a broad explanation of what it is
  - proofs, experiments
  - reasoning, links
- This database must have an **exact format**.

### 2. Deduplicator
- An agent that scans the database and removes similar findings.
- Output: **`unique_targets.json`**.

### 3. Estimators
- Agents that apply the initial findings to business needs in Russia.
- Each one handles an exclusive (non-overlapping) set of records.
- Records should probably be grouped, so that one estimator can handle several related records in one context.
- Output: a new database, **`estimated_targets.json`**, in which every record from the previous database is accounted for.
- Record fields (examples): applications to Russia, number of patients, accessibility, course length, reasoning, links.

### 4. Verificators
- Agents that check that the data in the estimated database is consistent.
- They must be able to **reproduce claims using only the information in the database**.
- If something is wrong, the record is **flagged**.

### 5. Final selection
The main worker picks the best records and produces the final recommendations.

## Cross-cutting principles
- **Context management.** There are enough agents that none of them has to compact its history.
- **Task isolation.** Only specified information may affect the final decision.
