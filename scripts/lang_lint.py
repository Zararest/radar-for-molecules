"""Language lint of a run (warnings only): Latin words in Russian free text, English abbreviations where the
glossary has a Russian one, source IDs in prose. Per candidate (search records' indication and population, the
estimate) and for the market context.

Usage: .venv/bin/python scripts/lang_lint.py [run_id]   (default: the active run)
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from radar_mcp import language, source_registry  # noqa: E402


def main() -> int:
    db = sqlite3.connect(ROOT / "runs" / "radar.db")
    db.row_factory = sqlite3.Row
    run_id = sys.argv[1] if len(sys.argv) > 1 else db.execute("SELECT value FROM meta WHERE key='active_run'").fetchone()[0]
    spec = json.loads(db.execute("SELECT spec FROM runs WHERE run_id=?", (run_id,)).fetchone()["spec"])
    domain = ROOT / "domain" / spec.get("domain", "pharma")

    def records(kind):
        rows = db.execute("SELECT record_id, data FROM records WHERE run_id=? AND kind=? AND superseded_at IS NULL",
                          (run_id, kind)).fetchall()
        return [json.loads(r["data"]) | {"record_id": r["record_id"]} for r in rows]

    contexts = records("context")
    registry = source_registry.load(domain / "sources.toml") if (domain / "sources.toml").exists() else []
    result = language.lint_run(records("target"), records("cluster"), {e["unique_id"]: e for e in records("estimate")},
                               contexts[-1] if contexts else None, [s.name for s in registry],
                               language.load_glossary(domain / "glossary.md"))
    parts = ([("market context", result["context"])] if result["context"] else []) + list(result["candidates"].items())
    total = 0
    for name, res in parts:
        total += res["count"]
        print(f"{name}: {res['count']} {res['by_kind']}")
        for ex in res["examples"]:
            print(f"  - {ex}")
    print(f"Total: {total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
