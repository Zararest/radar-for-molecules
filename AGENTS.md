# Radar for Molecules (POC)

An environment that makes agents research drug candidates through a fixed, checkable workflow.
This is the POC branch: its purpose is to test the workflow and find its weak spots, not to produce good results.

## Running the radar
Use the `radar` skill (`.claude/skills/radar/SKILL.md`). The main agent orchestrates;
subagents (`.claude/agents/radar-*.md`) do the research through the `radar` MCP server.

## Layout
- `src/radar_mcp/`: MCP server (Python). Step gates, schemas, source cache, run log.
- `domain/pharma/`: domain instructions for each step (Russian). Specialist knowledge goes here.
- `runs/`: run data (SQLite, `log.jsonl`, `artifacts/`). Not committed.
- `docs/`: decisions, workflow, POC notes. The workflow diagram is `docs/workflow-schema.md`.
- `tests/`: `.venv/bin/python -m pytest`.

## Development
- Setup: `scripts/setup.sh` (creates `.venv` and installs the server).
- Code and comments in English; agent instructions in Russian (decision D6).
