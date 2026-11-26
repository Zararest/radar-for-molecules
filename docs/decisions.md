# Project decisions

The decisions made so far for the Radar for Molecules environment, with the reasoning behind each.
The original task is the "Izvarino Pharma: Radar of promising drug molecules" case.
Background web research is in `../research/`. It was collected from search snippets and has not been verified.

Status: **accepted** unless marked otherwise. Date: 2026-11-25.

---

## D1. Product goal

Build a **reusable, maintainable environment**, not a one-off solution to the case.
The pharma radar is the first domain the environment runs. The environment itself must work with any model and any field.
The code follows standard engineering practice.

**Why:** a single, well-built tool serves both the case presentation and real use afterwards.

## D2. Competitive advantage

The competing baseline simply asks ChatGPT for candidates.
We aim to beat it through **process, not model choice**:
- a fixed, multi-agent workflow
- deterministic scripts for every data-processing step
- forced deep research, where every claim needs a source
- knowledge from the team's pharma and business specialists

## D3. Priorities (from the case's judging criteria)

1. Run time and cost
2. Few manual fixes
3. Calculations that can be checked
4. No duplicate records
5. No false signals

## D4. Reasoning is constrained by design

- The agent follows a **fixed workflow**. Each step's output can be checked on its own.
- **Data processing runs in scripts** that follow fixed algorithms. The LLM is used only for judgment calls, and those points are named explicitly.
- Every fact is linked to a source. The event date, publication date and download date are stored separately.
- Assumptions are labelled and can be edited.
- Missing data, conflicting data and unavailable sources are shown, never hidden.

## D5. Form: Agent Skills + MCP server

| Part | Holds | Portable? |
|---|---|---|
| **Skills** (Agent Skills format: `SKILL.md` + `scripts/` + `references/`) | Workflow instructions and the specialists' knowledge (rules, examples, checklists) | Yes, an open standard |
| **MCP server** | Tools: data access, normalization, deduplication, calculations, run log | Yes, supported by all major harnesses |
| `AGENTS.md` | Standing instructions for the environment | Mostly |
| Subagent definitions, hooks | Roles and step order inside a given harness | No. A thin adapter per harness |

```mermaid
flowchart TB
    subgraph HARNESS["Harness (replaceable)"]
        MA["Main agent"] -- "spawns, passes task_id" --> SUB["Subagents"]
        AD["Claude Code, OpenCode, Codex…<br/>thin adapter per harness:<br/>subagent definitions, skill entry point"]
    end
    subgraph PORTABLE["Portable layer (ours)"]
        SK[["Skills<br/>workflow instructions"]]
        DP[["Domain pack<br/>step rules + specialist knowledge"]]
        MCP["Radar MCP server<br/>gates · schemas · script checks<br/>source cache · run log"]
    end
    SK -. "read by" .-> MA
    MA -- "MCP tools" --> MCP
    SUB -- "MCP tools" --> MCP
    MCP -- "serves step briefs from" --> DP
    MCP --> RUN[("Run folder<br/>artifacts + log")]
```

**Workflow enforcement lives inside the MCP server, not in harness hooks.** Tools refuse to run when the previous step's output is missing or invalid, validate their inputs against schemas, and write their own audit log. The constraints therefore travel with any harness that connects to the server.

**Why:** this makes the environment work in any harness (Claude Code, OpenCode, Codex, …) without rewriting the parts that matter.

## D6. Language

Rules, instructions and skill content written for the agent are in **Russian**, because the specialists write them and the end user reads the results.

## D7. User experience

**User:** a business person. They only set the goal and answer questions the agent asks. They never deal with setup, keys, config or code.

**Before the first run, the user only needs to:**
1. receive the project folder;
2. open their harness in it.

Everything else (MCP server registration, dependencies) is automatic, through config files shipped in the folder.

**A session:**
1. The user states the goal in plain language.
2. The agent asks only for missing inputs, in business language, and proposes defaults (labelled as assumptions).
3. The agent shows the plan with estimated time and cost, and waits for approval.
4. The agent reports progress in plain language (counts per step).
5. Output goes to a per-run folder: the release, dossiers, an editable revenue model, and a step-by-step report.
6. Review: the user asks "why?" questions, and the agent answers from the run log with sources.
7. Recalculation: changing an assumption (price, prescription share, launch year) re-runs only the deterministic calculation.
8. Update: a new dated snapshot, compared with the previous one.

## D8. Human verification

A human verifies at the **final stage**, using the logs and the prompts of every step: inputs, script or prompt used, model, output and cost.

## D9. Stack and distribution

- **Python.**
- The MCP server ships **bundled** as a self-contained executable, so the user doesn't need Python, `uv` or Node installed.

## D10. Roles

- Claude writes the code, and the project lead reviews it.
- Specialists provide knowledge in free form, which is turned into skills, rules, examples and tools.

---

## D11. Verification happens per step, not per harness call

The harness may work however it wants inside a step. Each step is closed through the MCP server, which records the step's decision and checks it with scripts and then with verifier subagents.
Harness transcripts are not part of the audit trail.
Design proposal: `step-verification.md`.

## D12. Artifact gates between workflow steps

After each step there must be an artifact in a specified format. Without it, the harness can't move to the next step.
The workflow proposal is in `workflow.md`. The review with suggested changes is in `workflow-review.md` and is still under discussion.

## D13. Context and isolation

- Use enough agents that no agent has to compact its history.
- Tasks are isolated, so only specified information can affect the final decision.

## D14. Run profiles (F2)

Agent count, work per agent, model tier and effort are set per step by a profile in `radar.toml`.

- **Enforced by the MCP server:**
  - number of tasks (agents)
  - work per task
- **Applied by the harness:** model and effort, through the spawn spec returned by `create_tasks`. Generated adapters set the default model.
- Profiles use tiers (`small` / `medium` / `large`); a mapping per harness turns a tier into a model.
- The profile is copied into the run spec at `start_run`, so later config changes don't affect a running run.

## D15. Verification is a completeness check

The verify step answers one question: **is all information present, and can every fact be checked through its source?**
It doesn't re-check each claim on its merits.
- **Script checks:** quotes are in their sources, the market matches the script, required fields are filled, assumptions appear in the data gaps, records have dates.
- **Agent:** a checklist; each item is present, missing or unclear.
- **Verdict:** `complete` or `incomplete`, with what to add.

Re-checking results against sources may become a separate, optional step (F3). Source: run 1 findings (`poc-run-1.md`).

## D16. Handoff between steps

Every search record and every estimate carries a required `handoff` block for the next agent: notes, useful cached sources, open questions.
Search records also have structured trial and rights fields. The server passes them on through `get_item`, so later agents don't search again for what earlier agents already found.

## D17. No hard limit on tool calls

Tool calls aren't limited by the server. Economy is asked for in the agents' instructions:
- read cached sources before searching again
- prefer targeted lookups
- record a gap instead of searching endlessly

The server still **counts** each task's research calls (`ctgov_search`, `fetch_source`, `read_source`, `find_in_source`, `get_records`) for the run report.

**Why:** in run 1, hard per-agent call limits blocked agents from handing in finished work (`poc-run-1.md`, V2).

**Still limited by the profile:** the number of agents and the work per agent.

---

## Open questions

- Which workflow changes from `workflow-review.md` (C1–C11) to accept.
- Proposed features in `features.md` (F1: record explorer).
- How the server calls verifier subagents: direct LLM API, MCP sampling or a headless CLI. See `step-verification.md`.
- Bundling tool for the executable (PyInstaller, Nuitka, PyApp, …) and the target operating systems.
- How harness-specific adapters are structured (subagents, step order).
- Output formats for the dossiers and the revenue model.
- The disease area for the case demo and the snapshot periods (to be chosen after the first results).
- The language of code and code comments.
- The research workflow itself (next discussion).
