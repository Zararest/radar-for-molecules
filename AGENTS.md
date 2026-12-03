# Radar for Molecules (POC)

An environment that makes agents research drug candidates through a fixed, checkable workflow.
This is the POC branch: its purpose is to test the workflow and find its weak spots, not to produce good results.

## Running the radar
Use the `radar` skill (`.claude/skills/radar/SKILL.md`). The main agent orchestrates;
subagents (`.claude/agents/radar-*.md`) do the research through the `radar` MCP server.

## Layout
- `src/radar_mcp/`: MCP server (Python). Step gates, schemas, source cache, run log, run profiles.
- `radar.toml`: run profiles (agents per step, work per agent, model tier, effort) and tier → model per harness.
- `adapters/agents/`: harness-neutral subagent definitions. `.claude/agents/` (committed) and `.codex/agents/`
  (git-ignored, generated on demand by `start_run`) are generated from them by `src/radar_mcp/adapters.py`
  (`scripts/gen_adapters.py --harness <name>`). Don't edit the generated files.
- `domain/pharma/`: domain instructions for each step (Russian, fixed sections: decision D33), the source registry
  (`sources.toml` → generated `sources.md`) and the glossary (`glossary.md`). Specialist knowledge goes here.
- `runs/`: run data (SQLite, `log.jsonl`, `artifacts/`). Not committed.
- `draft/`: local notes and reports. Not committed.
- `docs/`: decisions, workflow, POC notes. The workflow diagram is `docs/workflow-schema.md`.
- `tests/`: `.venv/bin/python -m pytest`.

## Development
- Setup: `scripts/setup.sh` (creates `.venv` and installs the server).
- After changing `adapters/agents/` or `radar.toml` tiers: `.venv/bin/python scripts/gen_adapters.py`.
- After changing `domain/<domain>/sources.toml` or `src/radar_mcp/checks.py`: `.venv/bin/python scripts/gen_domain.py`.
- Review a run: `.venv/bin/python scripts/run_report.py [run_id]`; language details: `scripts/lang_lint.py [run_id]`.
- Check the data tools against the live sites: `.venv/bin/python scripts/check_sources.py`.
- Code and comments in English; agent instructions in Russian (decision D6).
- Repository files are self-contained: no references to outside material (a test checks a blocklist, D37).
