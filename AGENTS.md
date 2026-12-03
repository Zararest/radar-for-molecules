# Radar for Molecules (POC)

An environment that makes agents research drug candidates through a fixed, checkable workflow.
This is the POC branch: its purpose is to test the workflow and find its weak spots, not to produce good results.

## Запуск радара (running the radar)
The instructions live in one harness-neutral place and are served by the `radar` MCP server; harness files only
point to it (D46). Any harness:
1. Connect the `radar` MCP server: `.mcp.json` at the project root (`.venv/bin/python -m radar_mcp.server`; setup:
   `scripts/setup.sh`).
2. Call `get_runbook(harness=<your harness>)` (`claude`, `codex`) and follow the runbook it returns. You are the
   main agent: you orchestrate; subagents do the research. Each subagent gets only `task_id: T-...`, calls
   `get_task(task_id, agent_model)` and follows the brief; reference parts come from `get_reference` (D38).
3. User prompt example: «Запусти радар: рак предстательной железы, период 2026-09-01 — 2026-11-25, страны US, JP,
   CN, профиль test».

Harness adapters (thin generated pointers; don't edit them):
- Claude Code (reference harness, committed): skill `.claude/skills/radar/SKILL.md`, subagents `.claude/agents/radar-*.md`.
- Codex (git-ignored, generated on demand by `start_run` or `radar-mcp adapters --harness codex`): skill
  `.codex/skills/radar/SKILL.md`, subagents `.codex/agents/radar-*.toml` (model and effort pinned per run profile).
- Generate or check: `radar-mcp adapters --harness <name> [--profile NAME] [--check]`
  (same as `.venv/bin/python scripts/gen_adapters.py`). A new harness needs a writer in `src/radar_mcp/adapters.py`.

## Layout
- `src/radar_mcp/`: MCP server (Python). `server.py` (MCP tools), `engine.py` (step gates, task isolation, script
  checks), `schemas.py`, `store.py` (SQLite, log, artifacts), `config.py` (run profiles), `market.py` (monthly demand
  model), `links.py` (dedup link proposals), `report.py` (`release.md`), `sources.py` (source cache, PDF, optional
  browser), `registries.py` (data tools for Russian registries, procurement, patents, publications),
  `source_registry.py`, `language.py` (glossary and language lint), `checks.py` + `domain_docs.py` (generated parts of
  the domain files), `adapters.py` (runbook for `get_runbook` and the thin harness adapters).
- `radar.toml`: run profiles (agents per step, work per agent, model tier, effort) and tier → model per harness.
- `instructions/`: the one instruction source for every harness. `instructions/main.md`: the main-agent runbook
  (served by `get_runbook` with a generated per-harness section on starting subagents and the domain's final-step
  rules); `instructions/agents/<step>.md`: subagent roles (frontmatter + a short `get_task` bootstrap).
  `.claude/agents/` and `.claude/skills/radar/` (committed), `.codex/agents/` and `.codex/skills/radar/` (git-ignored)
  are thin pointers generated from them by `src/radar_mcp/adapters.py`. Don't edit the generated files.
- `company_profile.toml` (optional, git-ignored; see `company_profile.example.toml`): the company's capabilities,
  budget and preferred options, frozen into each run (D43).
- `domain/pharma/`: domain instructions for each step (Russian, fixed sections: decision D33), the source registry
  (`sources.toml` → generated `sources.md`) and the glossary (`glossary.md`). Specialist knowledge goes here, as general rules in the step files (D47).
- `runs/`: run data (SQLite, `log.jsonl`, `artifacts/`). Not committed.
- `draft/`: local notes and reports. Not committed.
- `docs/`: decisions, workflow, POC notes. The workflow diagrams are in `docs/workflow-schema.md` (picture: `docs/img/workflow.svg`).
- `tests/`: `.venv/bin/python -m pytest`.

## Development
- Setup: `scripts/setup.sh` (creates `.venv` and installs the server). Optional browser fetch for sites that block
  plain HTTP: `.venv/bin/pip install -e '.[browser]' && .venv/bin/playwright install chromium` (D40).
- After changing `instructions/`, `radar.toml` tiers or `[require_smoke]`: `.venv/bin/python scripts/gen_adapters.py`.
- After changing `domain/<domain>/sources.toml` or `src/radar_mcp/checks.py`: `.venv/bin/python scripts/gen_domain.py`.
- Review a run: `.venv/bin/python scripts/run_report.py [run_id]`; language details: `scripts/lang_lint.py [run_id]`;
  tokens and models per agent of a Claude Code session: `scripts/session_report.py <session_id>`.
- Redo the current step of a run: `.venv/bin/python scripts/reset_step.py <run_id> <step>`.
- Check the data tools against the live sites: `.venv/bin/python scripts/check_sources.py`.
- Task answers stay within 25 000 characters (`tests/test_task_size.py`); put bulky content behind `get_reference`.
- Code and comments in English; agent instructions in Russian (decision D6).
- Repository files are self-contained: no references to outside material (a test checks a blocklist, D37).
