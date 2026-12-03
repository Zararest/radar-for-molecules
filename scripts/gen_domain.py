"""Generate the generated parts of the domain instructions: domain/<domain>/sources.md from sources.toml, and the
"Что проверяет сервер" table of every step file from src/radar_mcp/checks.py.

Usage: .venv/bin/python scripts/gen_domain.py [--domain pharma] [--check]
  --check: exit 1 if the generated parts differ from what is on disk (for CI / review).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from radar_mcp.domain_docs import cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:], ROOT / "domain"))
