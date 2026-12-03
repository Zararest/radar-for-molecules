# Step verification: design proposal

> **Update (run 1, D15):** the verify step was redefined as a completeness check, "everything is present and checkable". Re-checking each claim is no longer its job. Per-claim reproduction described below is kept as a reference for an optional later step (F3).
>
> **What the POC implements of this proposal:** the step boundary is owned by the MCP server, but through `create_tasks` / `complete_step` (no `start_step` / `submit_step`); the gate checks that all tasks are done, the artifact is complete and a decision is written (D12). Script checks run on every submission (schemas, quotes and registry IDs in cached sources, funnel structure, market recomputation; see `src/radar_mcp/checks.py`). Verifiers are harness subagents (`radar-verify`) started by the main agent, not LLM calls made by the server; they get the automatic checks and fill a checklist (`complete` / `incomplete`). Step decisions and every tool call go to `log.jsonl`; no per-claim verifier records, attempt counter or `needs_human` state exist yet. How the server would call a verifier model itself is still open (options below).

Status: **proposal** (not yet accepted). Date: 2026-11-25. Related decisions: D4, D5 and D8 in `decisions.md`.

## Idea

The harness and the main agent may work however they want *inside* a step.
**The boundary between steps** is owned by the MCP server:

- A step is opened with `start_step` and closed with `submit_step`.
- On `submit_step`, the server checks the result in two layers:
  1. **Scripts.** Deterministic checks: schema, links, identifiers, recomputation.
  2. **Verifier subagents.** Separate LLM calls made by the server, each with its own narrow prompt written by the specialists.
- The server writes a **step record**: decision, rationale, sources, checks and verdict. The record goes to an append-only log.
- The next step can't start until the current one is accepted.

The harness's own transcripts don't need to be logged. The step records are the audit trail.

## Components

```mermaid
flowchart LR
    U([Business user]) <--> H

    subgraph H[Harness: Claude Code / OpenCode / Codex ...]
        MA[Main agent]
        SK[[Skills<br/>workflow + specialist knowledge]]
        MA -. reads .-> SK
    end

    MA <-- MCP tools --> GW

    subgraph S[Radar MCP server: bundled Python]
        GW[Step gate<br/>start_step / submit_step]
        DT[Data tools<br/>registry search, fetch_source]
        SC[Source cache<br/>text snapshot + hash + download date]
        CHK[Script checks<br/>schema, links, IDs, quotes, recompute]
        VR[Verifier runner]
        VP[[Verifier prompts<br/>RU, from specialists]]
        LOG[(Run log<br/>step records JSONL + artifacts)]
        RPT[Report builder]

        DT --> SC
        GW --> CHK
        CHK --> SC
        GW --> VR
        VR --> VP
        VR --> SC
        GW --> LOG
        LOG --> RPT
    end

    VR -- LLM call --> LLM[(Verifier model<br/>may differ from main model)]
    DT --> EXT[(Registries & regulators<br/>CT.gov, FDA, jRCT, CDE ...)]
    RPT --> OUT[/Run folder: release, dossiers,<br/>model, step-by-step report/]
```

## One step, end to end

```mermaid
sequenceDiagram
    participant MA as Main agent (harness)
    participant G as Step gate (MCP)
    participant C as Script checks
    participant V as Verifier subagent(s)
    participant L as Run log

    MA->>G: start_step(run, "dedup")
    G->>L: is the previous step accepted?
    G-->>MA: instructions ref, inputs, output schema
    Note over MA: works freely: tools, reasoning,<br/>fetch_source for every cited source
    MA->>G: submit_step(output, decision, rationale, claims[])
    G->>C: validate
    C-->>G: errors / ok
    alt script checks failed
        G->>L: record (rejected, script issues)
        G-->>MA: rejected + issue list → fix and resubmit
    else ok
        G->>V: each claim + cached source text only
        V-->>G: supported / contradicted / not found + quote
        G->>L: step record (decision, checks, verdicts)
        G-->>MA: accepted | rejected | needs_human
    end
```

After N rejected attempts, the step is marked `needs_human` and the run continues or stops, as configured.

## Two layers of checks

| Layer | Examples | Cost |
|---|---|---|
| **Script (always first)** | The output matches its schema. Each cited `source_id` exists in the cache (fetched by the server, never typed in by the agent). The URL responded at download time. The trial ID really exists in its registry, and the drug and phase match. Quoted text appears in the cached document. Dates are consistent (event ≤ publication ≤ download). Deduplication invariants hold (one trial is never counted twice). Calculations are recomputed by the script and must match. | ~0 |
| **Verifier subagent (only after the scripts pass)** | "Does this source support this claim?" Clinical comparability (same population, line of therapy, endpoint?). "Is this competitor relevant to this cohort?" "Is this recommendation consistent with the evidence and the stated risks?" | LLM tokens |

Rules for verifiers:
- **Independent.** A verifier sees the claim and the cached source text, not the main agent's reasoning.
- **Narrow.** One prompt per check type. Prompts live in the domain pack and are written with the specialists.
- **Structured output.** A verdict plus a supporting quote. The quote is then checked by a script against the source.
- **Cheaper model where possible.** It may come from a different provider than the main model, which makes the check more independent.

The key constraint: **a claim may cite only a source that the server itself fetched and cached.** That alone rules out made-up links and quotes.

## Step record (log entry)

```json
{
  "run_id": "2026-11-25T14:02_prostate",
  "step": "dedup",
  "attempt": 2,
  "started_at": "...", "submitted_at": "...",
  "decision": "37 unique drugs out of 412 events; 6 merges across registries",
  "rationale": "NCT0xxxx and jRCT2xxxx: same development code and sponsor ...",
  "output_ref": "artifacts/dedup.v2.json",
  "claims": [
    {"id": "c1", "text": "...", "source_id": "src_8f3a", "quote": "..."}
  ],
  "script_checks": [{"check": "quote_in_source", "claim": "c1", "result": "pass"}],
  "verifier_checks": [{"verifier": "claim_support.ru", "model": "...", "claim": "c1",
                       "verdict": "supported", "quote": "...", "prompt_ref": "...", "cost_usd": 0.002}],
  "verdict": "accepted",
  "cost": {"llm_usd": 0.04, "seconds": 51}
}
```

The human reviewer at the end reads these records (and the report built from them). Each one shows what was decided, on what basis, what checked it, and which prompt the checks used.

## Ways the MCP server can call an agent

| Option | How | Pros | Cons |
|---|---|---|---|
| **A. Direct LLM API** from the server | The server calls a provider API through a small provider-independent interface | Full control over prompt, model and logging. Works in any harness. Verifier is independent of the main model. | Needs an API key, which conflicts with "the user never touches keys" (D7) unless keys are provided centrally |
| **B. MCP sampling** (`sampling/createMessage`) | The server asks the *client's* model to generate a completion | No keys. Uses the user's existing harness subscription. | Harness support varies (needs checking per harness). Verifier = same model as the main agent. Less control. |
| **C. Headless agent CLI** | The server starts e.g. `claude -p` / `opencode run` as a subprocess | Uses the user's existing login. The verifier can use tools. | Specific to each harness. Slower. Harder to make reproducible. |

**Proposal:** define a single `VerifierBackend` interface and implement **A** first: simplest, deterministic and fully logged.
Add **B** later as a fallback for harnesses that support sampling.
Verifiers don't need tools: the server gives them the cached source text, so a plain LLM call is enough.

## Implementation sketch (Python)

- `mcp` official SDK (FastMCP) for the server; `pydantic` for step input/output schemas; `httpx` for fetching sources.
- **Step registry:** a declarative list of steps, each with:
  - its input/output schema
  - its script checks
  - its verifier prompts
  - its allowed predecessors
  - Defined per domain pack, so the engine stays domain-independent.
- **Run state:** a run folder with `steps.jsonl` (append-only), `artifacts/` (versioned outputs) and `sources/` (cached snapshots + hashes).
- **Long checks:** verification can take minutes. Use MCP progress notifications, or return a job id and let the agent poll `get_step_status`, so harness tool timeouts aren't hit.
- **Cost control:**
  - scripts run before verifiers
  - claims are batched per verifier call
  - only claims that feed a decision go to a verifier
  - a token budget per run

## Open questions

1. Provisioning LLM keys for the verifier backend (option A) without involving the business user.
2. Whether the verifier must use a different model/provider than the main agent.
3. Retry limit per step, and what happens on `needs_human` (pause or continue and flag).
4. Which steps get which verifiers. This is decided together with the research workflow.
