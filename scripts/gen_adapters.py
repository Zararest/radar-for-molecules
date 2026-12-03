"""Generate the thin harness files (subagent bootstraps and the skill that points to get_runbook) from
instructions/ and radar.toml.

Thin wrapper over radar_mcp.adapters (the server uses the same code for its start_run preflight).
Claude Code: the default model of each agent comes from the default profile's tier for its step; the main agent
still sets model and effort per run with the spawn spec returned by create_tasks.
Codex: model and effort come from --profile (default profile if omitted), because Codex reads them from the file.

Usage: .venv/bin/python scripts/gen_adapters.py [--harness claude|codex] [--profile NAME] [--check]
  --check: exit 1 if the generated files differ from what is on disk (for CI / review).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from radar_mcp.adapters import cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:], ROOT, ROOT / "radar.toml"))
