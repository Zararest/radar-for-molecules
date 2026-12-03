# Project decisions

The decisions made so far for the Radar for Molecules environment, with the reasoning behind each.

Status: **accepted** unless marked otherwise. Date: 2026-11-25.

---

## D1. Product goal

Build a **reusable, maintainable environment**, not a one-off solution.
The pharma radar is the first domain the environment runs. The environment itself must work with any model and any field.
The code follows standard engineering practice.

**Why:** a single, well-built tool serves every later use of the radar.

## D2. Competitive advantage

The quality bar is higher than a single chat-model answer, reached through **process, not model choice**:
- a fixed, multi-agent workflow
- deterministic scripts for every data-processing step
- forced deep research, where every claim needs a source
- knowledge from the team's pharma and business specialists

## D3. Priorities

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

Re-checking results against sources may become a separate, optional step (F3).

## D16. Handoff between steps

Every search record and every estimate carries a required `handoff` block for the next agent: notes, useful cached sources, open questions.
Search records also have structured trial and rights fields. The server passes them on through `get_item`, so later agents don't search again for what earlier agents already found.

## D17. No hard limit on tool calls

Tool calls aren't limited by the server. Economy is asked for in the agents' instructions:
- read cached sources before searching again
- prefer targeted lookups
- record a gap instead of searching endlessly

The server still **counts** each task's research calls (`ctgov_search`, `fetch_source`, `read_source`, `find_in_source`, `get_records`) for the run report.

**Why:** hard per-agent call limits blocked agents from handing in finished work.

**Still limited by the profile:** the number of agents and the work per agent.

## D18. Subagent files per harness, generated on demand

A model named in instructions doesn't pin a subagent's model; only the harness's agent file does.
- One writer per harness in `src/radar_mcp/adapters.py`: `claude` (`.claude/agents/radar-<step>.md`) and `codex` (`.codex/agents/radar-<step>.toml` with `model` and `model_reasoning_effort`). `scripts/gen_adapters.py` and `radar-mcp adapters` wrap it.
- Every file carries a hash of its inputs (neutral definition, model, effort).
- Claude Code files are committed and use the default profile (the spawn spec sets the model per run). Files for other harnesses are git-ignored and generated for the run's profile.
- `start_run` checks the files of the run's harness. Claude Code: stale files are refused with the command to regenerate. Other harnesses: the server writes them and refuses the run with `restart_required: true`, because the harness loads agent files only at session start.
- The MCP client name from the handshake is logged with the run; a mismatch with `harness` is a warning.

## D19. Model self-report

`get_task` requires `agent_model`. The server compares it with the model mapped for the step's tier (substring match, so `claude-sonnet-…` matches `sonnet`) and logs `model_mismatch`. Profile option `on_model_mismatch`: `warn` (default) or `stop` (the task is refused). Self-reported, so it is an alarm; D18 is the guarantee.

## D20. Smoke profile and spending guard

- Profile `smoke`: one agent per step, one record, one candidate, small tier. The first run on a new harness uses it.
- Per profile: `max_research_calls_per_task` and `max_run_minutes` (defaults about 3x the largest seen). Past either, the server marks the run stopped and refuses every step tool; `run_status` still works. This keeps D17: single calls are never refused while the run is going.

## D21. Records are superseded, not deleted

Record IDs continue from the highest existing number per run and kind, in the same transaction as the insert (`COUNT(*) + 1` collided after a replacement). A resubmission marks the previous version `superseded_at`; only current records are read by the workflow, so every version stays in the database.

## D22. Stricter inputs

- Search records need `event_date`: a record without one is refused.
- `submit_market` refuses `new_patients_per_year` (computed from its funnel node), `price_rub` or `packs_per_month` at 0 unless `market_not_estimated_reason` is given. The estimate must then be `deprioritize`, and the release says the market was not estimated instead of showing zeros.
- `launch_year` has the same structure as a market input: a source with a quote that states the year, or an explained assumption.

## D23. Russian release template

`release.md` is Russian throughout: phases, event types, countries, recommendations and market fields have Russian labels; the calculation is described in words; patients and packs are integers in Russian number format; dates are `DD.MM.YYYY`. The completeness line says when the market rests on assumptions.

## D24. Data tools for Russian registries and PDF sources

- New tools, each caching what it returns as a source so quotes are checked as for any page: `clinrec_search` / `clinrec_read` (Russian clinical guidelines, JSON API; one guideline = one source at its public page URL, sections as `## ` headings), `price_limits` (register of maximum selling prices: INN, trade name, form, holder, RU number, price without VAT, date), `grls_search` / `grls_card` (ГРЛС: search by INN then trade name with the site's ASP.NET form post; the card's fields, packs included), `pubs_search` (Europe PMC with abstracts). `ctgov_search` returns secondary IDs and has `all_trials_of_drug` (no date or country filter) for development history.
- Parsers are pure functions tested on trimmed recorded responses (`tests/fixtures/`); `scripts/check_sources.py` checks the live sites.
- Tools are allowed per step by `STEP_TOOLS`: search gets `pubs_search`; estimate gets all of them; verify gets none (it only reads the cache).
- `fetch_source` extracts PDF text with `pypdf`; every page starts with `[стр. N]`, same size limit as HTML.
- The guideline catalogue is cached per server process for a day.

## D25. Market context step

A step `context` between dedup and estimate: one `radar-context` agent per run (profile limit `max_agents = 1`) builds the shared market context with `submit_context`:
- an epidemiology funnel: nodes with `node_id`, `label`, `value`, `kind` (`incidence` per year or `prevalence` pool), `parent_id`, `info_date` and a source with a quote or an explained assumption;
- the current Russian clinical guideline (id, version, date) and recommended therapies by line and goal, with quotes;
- standard-of-care drugs with ГРЛС status and price limits; reimbursement status.

The server checks quotes, numbers in quotes (as for market inputs) and the funnel's structure (unique IDs, existing parents, no cycles); a child larger than its parent of the same kind is a warning. Gate: a context was submitted. Artifact: `market_context.json`. Estimators get a compact view in `get_task` and the full context in `get_item`.

**Why:** in one run five estimators used populations from 0 to 28 M for the same disease; the spread came from guesses, not molecules.

## D26. Populations reference funnel nodes

Market populations are `{from_node: {node_id, share, share_low, share_high, + source or assumption}}`; the server computes node value × share and records the derivation (`market.populations`). New patients need an `incidence` node, the prevalent pool a `prevalence` node. A typed number is allowed only with `no_node_reason`, or when the market is not estimated (`market_not_estimated_reason`).

## D27. Monthly demand model

`market.py` simulates 36 months: new starts = (new patients / 12 + 1/12 of the remaining prevalent pool) × access × prescription share, the share rising linearly to its peak over `months_to_peak`; on therapy = starts of the last `course_months` months (`fixed`) or last month's patients × 0.5^(1/median) + new starts (`continuous`). Output per scenario: the monthly series and years 1–3 (new patients, patient-months, packs, revenue). With a fixed course and no ramp or pool, years 2–3 equal the old annual formula. Low/high scenarios take every input's low/high, except `months_to_peak`, which is inverted (the low scenario ramps slower). The final step ranks by base revenue in year 3. The release shows a table by year.

**Simplification:** prevalent patients who don't start in the month they are drawn from the pool are not offered the drug again.

## D28. Development history and Russia fields in the estimate

New required estimate fields: `development_history` (every trial of the molecule, each with a source; its registry ID must appear in the source), `sponsor_russia`, `sponsor_portfolio_russia`, `novelty` (with the candidate's own class), `russian_trials`; optional `reimbursement`, which defaults to the context's. A status other than `unknown` (or `found: true`) needs a cached source. The verifier checklist and the release cover them.

## D29. Recommendation rules

The estimate instructions say: early phase (I / early II) → `watch` unless a strong, stated differentiation; competitors only with the same cohort, line and goal; the guideline's recommendation is the first competitor source; the candidate's class is not the competitors' class. These are instructions, not server checks. Extended by D48 (recommendation criteria; `watch` needs an awaited event and a date, checked by the server).

## D30. Event date rules

Each search record states `date_kind`; the server refuses a kind that doesn't fit the event type (`EVENT_DATE_KINDS` in `schemas.py`; the table is in `search.md`). Results events accept a results posting, a presentation or a publication date; `other` accepts any kind.

## D31. Pinned candidates and the GLOBAL slice

- `RunSpec.pinned_candidates` (names or registry IDs): `create_tasks("search")` adds one extra slice (country `GLOBAL`, no period) that doesn't count against `max_agents`. Its records must name a pinned candidate, skip the period check (date and `date_kind` still required) and are marked `pinned: true`.
- A slice may have country `GLOBAL` (trials not tied to US/JP/CN or without sites); its records may have `country: null` with `country_note`. The coverage gate still needs a slice per run country.
- Run comments go only to the main agent and the final step; research agents no longer receive them.

## D32. Source registry

`domain/pharma/sources.toml` lists every data source: ID, name, country (US/JP/CN/RU/GLOBAL), kind (trials, regulatory, russia, publications), dossier sections it feeds, access (server tool, `fetch_source` or `browser`), URL and URL prefixes, status (works / blocked / untested, from live probes) and a Russian paragraph for agents. `sources.md` is generated from it (`scripts/gen_domain.py`, `--check` in tests). `get_task` returns the entries relevant to the task (`sources`): by the step's source kinds (dedup and verify get none) and, for a country slice, that country plus GLOBAL. `run_report.py` counts cached and cited sources per registry entry by URL prefix and lists the entries a run never reached.

## D33. Fixed structure of the instruction files

Every `domain/pharma/*.md` step file has the same sections in the same order: Цель; Вход и выход; Порядок работы; Правила (each rule marked **Обязательно** / **Желательно** / **Можно**); Источники (registry IDs); Поля (field | what to write | where from | if no data); Что проверяет сервер; Пояснения (optional). (An empty «Знания специалистов» section was removed in D47.) A test checks the order and the markers. The procedure lives only in the domain files: `instructions/agents/*.md` (formerly `adapters/agents/`) keep the role, the `get_task` bootstrap and the last-message format. The main-agent skill stays a runbook with the same rule markers.

"Что проверяет сервер" is generated from `src/radar_mcp/checks.py` (check, what to do when refused). A test extracts every refusal and warning message of the agent-facing engine code and the schema validators and requires each to match an entry, and every entry to match a message.

## D34. Estimates are submitted by section

`submit_estimate_section(task_id, unique_id, section, data)` saves one of five sections, each validated on its own (schema and cache checks): `cohort` (cohort, regimen, guideline_ref), `evidence` (clinical_evidence, comparability, development_history, evidence), `competition`, `product` (sponsor, portfolio, novelty, reimbursement, Russian trials, patents, launch year), `decision` (recommendation, reasons, gaps, reasoning, handoff). `submit_estimate(task_id, unique_id)` assembles the saved sections and market inputs, re-runs every check and stores the estimate. Resubmitting a section replaces it and supersedes the assembled estimate, so the agent must assemble again. The old one-shot `submit_estimate(task_id, estimate)` is gone (one path).

**Why:** large single submissions failed JSON parsing in two runs; small flat calls also localize a refusal to one section.

## D35. Date of the information and the dossier map

`Evidence` has `info_date` (the date the information refers to: guideline version, statistics year, price registration, publication) and `info_date_unknown`. Required in estimate evidence (one of the two); optional in search records. The estimate instructions open with the dossier map: section → inputs (registry IDs) → result → fields and submission section. The cohort section can cite the guideline it follows (`guideline_ref`).

## D36. Russian language rules, glossary and lint

- `common.md`: all free text in Russian; names, codes, genes and registry IDs as in the source; no source IDs in prose; quotes in the source's language; short sentences, active voice, no officialese; a table of bad → good phrasings.
- `glossary.md`: English term → abbreviation → Russian term → Russian abbreviation, a parsable Markdown table owned by the specialists. It is appended to every task's brief.
- Search records keep `indication` and `population` in Russian; the original wording stays in the quotes.
- `language.py` lints Russian free text (estimates, market context, records' indication and population): Latin words that are not names, codes, genes, units, INN-like drug names or glossary terms kept in Latin; English abbreviations where the glossary has a Russian one; source IDs in prose. It is a warning, never a refusal: `language_warnings` in submission responses, a non-blocking item in the verifier's `automatic_checks` (`blocking: false`), a count per candidate in `run_report.py`, details in `scripts/lang_lint.py`.

**Why:** releases mixed Russian and English terms and raw English text; measuring false positives comes before any refusal.

## D37. No references to outside material in the repository

Instructions, skills, code and docs are self-contained. A test fails if a tracked file contains a word from a short blocklist.

## D38. Task size budget: brief in get_task, the rest in get_reference

`get_task` returns the step brief (Цель, Вход и выход, Порядок работы, Правила of `common.md` and the step file), `input`, `allowed_tools` and `reference`: the list of parts an agent fetches with `get_reference(task_id, part)` when the brief says so: `glossary`, `sources` (the step's «Источники» section and the registry entries with their notes), `fields`, `schema` (estimate: `schema:<section>`, `schema:market`), `server_checks`, `explanations`, and for estimate and verify `context` (the full market context, no longer repeated in every `get_item`). The verifier's `get_item` shows the candidate's records in short form. The Russian style table moved to `common.md` «Пояснения». Budget: every `get_task`, `get_reference` and `get_item` answer ≤ 25 000 characters as the MCP server serializes it (`TASK_SIZE_BUDGET`); `tests/test_task_size.py` measures every step on a 6-candidate run with a market context. Supersedes the `sources` / `output_schema` fields of D32 and D34.

**Why:** the estimate task had grown to about 54 000 characters; a harness saves a large tool result to a file, which small models could not read in run 1.

## D39. Procurement and patent tools

- `procurement_search(task_id, query)` (context, estimate): zakupki.gov.ru search results (server-rendered): total found and the newest 50 purchases with law, method, number, status, subject, customer, initial price, dates and link; the page is cached as a source. The initial price is the whole purchase, not a pack.
- `patent_read(task_id, number)` (estimate): the Rospatent register page (new.fips.ru, windows-1251): title, status, fee, holders, authors, application, term start, publication, extension if stated; `term_end_estimate` = term start + 20 years when no extension is stated (a computed value: an assumption in the dossier). The page text is cached.
- Registry HTTP calls verify certificates against the system trust store and certifi's bundle: zakupki.gov.ru uses a national root CA that certifi lacks.

## D40. Optional browser fetch

Registry entries with `access = ["browser"]` (jRCT, ChiCTR, CDE, NMPA) are fetched by `fetch_source` through a headless Chromium backend when Playwright is installed (`pip install 'radar-mcp[browser]' && playwright install chromium`); it is not part of the default install. Without it, `fetch_source` refuses those hosts with the install hint and logs `source_skipped`; `run_report.py` lists skipped sources. Other hosts never go through the browser. Tested with a fake backend.

## D41. Cross-registry link proposals in dedup

Search records carry `secondary_ids` (the server adds those of a cited ClinicalTrials.gov record) and `trial_title`. `create_tasks("dedup")` computes link proposals (`links.py`, stdlib only): (a) a shared registry ID, secondary ID or drug code (normalised: letters and digits, upper case); (b) records of different registries with trial titles at least 0.85 similar (difflib) and the same sponsor or event date. Proposals and their reasons are in the dedup task's input. `submit_clusters` requires `link_decisions` with one decision per proposal (`record_ids`, `accepted`, `reason`); accepted pairs must share a cluster, rejected pairs must not. Titles within one registry are not compared: a registry has one record per trial, and one sponsor's titles often differ only by the drug.

## D42. Final ranking rule for incomplete dossiers

Complete dossiers rank above incomplete ones. An incomplete dossier above a complete one needs `accept_incomplete_reason` and `rank_over_complete_reason`. The release marks each incomplete item at its top («Досье неполное» with what is missing) and starts with a warning paragraph when more than half of the released dossiers are incomplete.

## D43. Company profile

An optional `company_profile.toml` at the project root (git-ignored; `company_profile.example.toml` shows the fields: capabilities, modalities, budget range, preferred options, therapeutic areas, notes) is validated and frozen into the run spec by `start_run`. Estimate tasks get it in `input.company_profile`, the final step in `get_final_candidates`. Without it they get «профиль компании не задан», and the estimate instructions require a data gap for it (instruction, not a server check).

## D44. Main-agent skill per harness

The skill's neutral text is `adapters/skills/radar.md` (now `instructions/main.md`, served by `get_runbook`: D46); the adapter writers generate it per harness with a section «Как запускать субагентов» built from `radar.toml`: Claude Code (`.claude/skills/radar/SKILL.md`, committed): the `Agent` tool with `spawn.agent`, `spawn.model`, `spawn.effort`; Codex (`.codex/skills/radar/SKILL.md`, generated on demand with the agent files): start the named custom agent and never pass a model in the text. `gen_adapters.py --check` covers the skill.

## D45. A smoke run per harness before other profiles

`[require_smoke]` in `radar.toml` (default true for any harness except `claude`): `start_run` refuses a non-`smoke` profile on a harness until a `smoke` run on it has reached the estimate step (recorded per harness in the `harness_smoke` table).

## D46. One instruction source for every harness

The instructions lived in generated `.claude/` files, which made the project look tied to Claude Code. Now there is one harness-neutral source, and harness files are thin generated pointers:
- `instructions/main.md`: the main-agent runbook (formerly `adapters/skills/radar.md`). The MCP server serves it with `get_runbook(harness, domain="pharma")`: the runbook with the harness's section «Как запускать субагентов» (from `radar.toml`) and the domain's final-step rules (`domain/<domain>/final.md`, so the main agent no longer reads that file itself). The answer also carries `runbook_hash`.
- `instructions/agents/<step>.md`: subagent roles: frontmatter (name, step, description, tools) and a 4-line bootstrap (role, `get_task(task_id, agent_model)`, follow the brief, last-message format). Subagents get everything else from `get_task` / `get_reference`, as before.
- Generated per harness: the skill is frontmatter (name, trigger description) and a short pointer «call `get_runbook(harness=...)` and follow it»; subagent files are frontmatter (tools, model) and the bootstrap (Claude Code `.md`, Codex `.toml` `developer_instructions`).
- `AGENTS.md`, read by many harnesses, says how to run: connect the `radar` MCP server, call `get_runbook`, follow it; and lists the adapters and `radar-mcp adapters --harness X`.
- Unchanged: Claude Code files are committed (reference harness), others generated on demand; every generated file carries an input hash, and the skill's header also carries the runbook's hash, so `--check` and the `start_run` preflight still catch a changed runbook. A harness without a writer gets a clear error from `get_runbook`.

**Why:** a runbook served by the server is the same text in every harness and can't drift from the per-harness copies; a new harness needs only a writer for its file formats.

## D47. Specialists' method as general rules; no empty sections

The «Знания специалистов» sections were empty in every domain file; they are removed (fixed structure test and `BRIEF_SECTIONS` updated). The method a specialist follows when analysing a candidate is written into the step rules as general rules instead:
- Estimate: the «Порядок работы» follows one reasoning chain per candidate: the trial found → earlier phases and their results → the molecule's class and what is new in it → the developer's position in Russia → the current Russian clinical guideline: cohort and competitors for the same goal → patients from the context funnel → what is missing → the options and the recommendation.
- Context: the shared links of that chain: patient numbers from at least two independent sources, compared; numbers that differ many-fold usually measure different things (registered with a diagnosis vs prevalence from surveys) and become different funnel nodes; a share is applied to the base it was measured on.
- One short worked example in estimate «Пояснения» (a reference part, not the brief) with a fictional molecule, XR-17, labelled «пример хода рассуждения, не шаблон: не переносить выводы и числа».

**Why:** general rules apply to any target; a worked example on a real drug anchors agents on its conclusions and numbers. A fictional molecule shows the chain without that risk, and keeping it out of the brief keeps `get_task` within the size budget.

## D48. Recommendation criteria

Stored runs had 16 `watch`, 4 `deprioritize` and no `develop` / `license` / `manufacture`. Causes: the field table's «если нет данных» for `recommendation` was `watch` (a default), no option had positive criteria, and `watch` was defined as «данных мало». Now:
- No default. The estimate's «Поля» has a decision table with the conditions of each option: `license` (efficacy shown, not registered in Russia, the rights holder has no own presence in Russia or licenses territories, demand in Russia), `manufacture` (used in Russia or in a guideline / ЖНВЛП, Russian patent expired or expiring within about 3 years, procurement volume, technology within the company's reach), `develop` (validated mechanism with room for an improved product, feasible for the company), `watch` (a specific missing piece expected at a known time), `deprioritize` (negative or stopped, rights unavailable, market too small).
- A new required decision field `options_considered`: one line each for `develop`, `license`, `manufacture` on which conditions hold. It is shown in the release under the recommendation, linted as Russian text, and the verifier checklist has an item for it.
- Server check: `watch` needs a `revisit_condition` that names an awaited event (a word such as results, analysis, registration, decision, patent, completion) and a date or period (a year, a month or a quarter). The early-phase rule reads «ранняя фаза без отличий → watch с датой ожидаемых данных».

**Why:** a recommendation must follow from stated criteria, and `watch` must say what is awaited and when, so it can be revisited.

## D49. Glossary contexts

Where an English term has more than one Russian rendering, the Russian cell says which to use where (the 4-column format is unchanged, so the lint still parses it). Russian clinical guidelines use «побочное действие» about five times as often as «нежелательное явление», and always «рандомизированное», so: adverse event → «нежелательное явление» in trial results, «побочное действие» for a drug's known effects; a new entry adverse drug reaction (ADR → НР); stable / progressive disease → a response category (RECIST) vs the course of the disease; randomized, open-label, double-blind, placebo-controlled with a short explanation and the wrong renderings to avoid; context for approval, label, indication, enrollment, arm, response, line of therapy, sponsor, withdrawn; new entries for biosimilar, biobetter, licensing agreement, completed, disease progression.

---

## Open questions

- Proposed features in `features.md` (F1: record explorer).
- How the server calls verifier subagents: direct LLM API, MCP sampling or a headless CLI. See `step-verification.md`.
- Bundling tool for the executable (PyInstaller, Nuitka, PyApp, …) and the target operating systems.
- How harness-specific adapters are structured (subagents, step order).
- Output formats for the dossiers and the revenue model.
- The disease areas and snapshot periods for demonstration runs.
- The language of code and code comments.
- The research workflow itself (next discussion).
