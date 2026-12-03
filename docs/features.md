# Feature backlog

Features proposed for the environment. Each one is added here with its status, then moves into `decisions.md` once it's accepted for implementation.

---

## F1. Record explorer: keyword search + readable record reports

Status: **proposed** (2026-11-26)

**For:** researchers who want to understand why the agents made a decision.

**What it does:**
- A script that searches the run databases (all steps' artifacts) for keywords.
- For each matching record, it generates a human-readable file that reads as a coherent text.
- **Every part and sentence of that text is copied from the database.** Nothing is paraphrased or invented.

```mermaid
flowchart LR
    Q["Researcher:<br/>keyword, e.g. 'BRCA'"] --> S["Search all run tables<br/>(targets, clusters, market context,<br/>estimates, verdicts, release)"]
    S --> L["Follow lineage<br/>source → record → cluster →<br/>estimate → verdict → release"]
    L --> T["Fill fixed template<br/>(no LLM)"]
    T --> MD[/"record_U-001.md<br/>copied text + footnotes<br/>(record, field, source, date)"/]
```

**Notes for implementation:**
- Build the text from **fixed templates** (one per record type and step), not with an LLM. The connecting words come from the template, and all content comes verbatim from database fields. The output is then deterministic and fully traceable.
- Each copied fragment keeps a reference to its origin (record ID, field, step, source link), for example as footnotes.
- Follow the record's lineage, so the text shows the chain from raw source → extracted record → dedup cluster (with the link decisions) → market context → estimate → completeness verdict → final decision.
- Superseded record versions (D21) can be shown as history.
- Empty or missing fields are stated explicitly ("no data"), not skipped.
- Output format: Markdown (readable as-is, convertible to HTML or PDF).
- Runs as a standalone script for researchers, and can also be exposed as an MCP tool so the agent can answer "why?" questions with it.

---

## F3. Result verification step (optional)

Status: **proposed** (2026-11-26)

A separate step, after the completeness check (D15), that re-checks the key claims of the selected candidates against their sources. It would run only on the release shortlist, to keep cost down. This is what the original verify step tried to do for every claim of every candidate (run 1, V2–V3).

---

## F2. Run profiles: agent count, model tier and effort from one config

Status: **implemented in the POC** (2026-11-26; extended by D18–D20, D44, D45).
- Config: `radar.toml` (profiles `smoke`, `test`, `economy`, `standard`, `deep`; every agent step, `context`
  included). Server: `src/radar_mcp/config.py`.
- One instruction source: `instructions/main.md` (main-agent runbook, served by `get_runbook`) and
  `instructions/agents/` (subagent roles). Writers of thin harness files: `src/radar_mcp/adapters.py` (`claude`,
  `codex`); wrapper `scripts/gen_adapters.py` (D46).
- Claude Code files are committed; other harnesses' files are generated on demand by `start_run` (D18).
- Model self-report (D19), the `smoke` profile and the spending guard (D20), a smoke run per harness (D45).

**For:**
- the user, who picks how much a run may spend ("economy / standard / deep")
- the team, who match model strength to each task: e.g. a small model for mechanical claim checks, a stronger one for estimation.

**Idea:** one harness-independent config file, `radar.toml`, read by the MCP server:
- **Profiles** set, per step: the maximum number of agents, the work per agent, the model **tier** (`small` / `medium` / `large`) and the **effort** (`low` / `medium` / `high`). Tool calls were limited at first; since run 1 they are only counted (D17).
- **Harness mappings** translate a tier into a concrete model for each harness. Profiles never name a vendor's model.

```toml
default_profile = "test"

[harness.claude]                 # tier -> model, per harness
small = "haiku"
medium = "sonnet"
large = "opus"

[harness.codex]
small = "<model>"
medium = "<model>"
large = "<model>"

[profiles.standard.search]
max_agents = 6                   # server never creates more tasks than this
max_records_per_agent = 5
tier = "medium"
effort = "medium"

[profiles.standard.estimate]
max_agents = 5
candidates_per_agent = 2
tier = "large"
effort = "high"

[profiles.standard.verify]
max_agents = 4
candidates_per_agent = 3
tier = "small"
effort = "medium"
```

```mermaid
flowchart LR
    CFG[["radar.toml<br/>profiles + harness mappings"]] --> SRV["MCP server"]
    U["User picks a profile<br/>(economy / standard / deep)"] --> MA["Main agent"]
    MA -- "start_run(profile)" --> SRV
    SRV -- "create_tasks → task_ids +<br/>spawn spec: agent, model, effort" --> MA
    MA -- "spawns with that model/effort" --> SUB["Subagents"]
    SUB -- "research calls counted<br/>for the run report" --> SRV
    CFG -. "generator (start_run preflight<br/>or gen_adapters.py)" .-> AD["Harness adapters<br/>.claude/agents, .codex/agents …<br/>(default model baked in)"]
```

**What the server can enforce, and what it can only ask for:**

| Limit | Enforced by | Strength |
|---|---|---|
| Number of agents per step | Server creates at most `max_agents` tasks. Without a `task_id` an agent can't write anything. | Hard |
| Work per agent | Server sets records or candidates per task | Hard |
| Tool calls per agent | Server counts research calls per `task_id`; instructions ask for economy. Past `max_research_calls_per_task` or `max_run_minutes` the spending guard stops the whole run (D20). | Single calls not limited (D17) |
| Model and effort | The harness spawns the agent. The server returns a spawn spec; adapters generated from the config set the model. Agents report their model in `get_task`; a mismatch is logged or refused (D19). | Depends on the harness |
| Tokens and cost | Only the harness sees them | Measure only (W7) |

**Notes:**
- A weaker verifier may let errors pass that a stronger author made. Test it before relying on it: plant known errors in estimates and measure how many each tier catches.
- One option is to split verification: mechanical claim checks on `small`, consistency checks on `medium`.
