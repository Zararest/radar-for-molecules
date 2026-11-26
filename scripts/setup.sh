#!/bin/sh
# Creates the project virtualenv and installs the radar MCP server (POC; the product will ship a bundled binary).
set -e
cd "$(dirname "$0")/.."
python3 -m venv .venv
.venv/bin/pip install -q -e ".[dev]"
echo "Done. Open Claude Code in $(pwd) and approve the 'radar' MCP server."
