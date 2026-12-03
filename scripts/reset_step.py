"""Reset the current step of a run so it can be redone (e.g. after changing agent instructions).

Deletes the step's tasks and the records that step produced; earlier steps and their artifacts stay.
Usage: .venv/bin/python scripts/reset_step.py <run_id> <step>
Then in Claude Code: «Продолжи запуск радара с текущего шага».
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STEP_RECORDS = {"search": ["target"], "dedup": ["cluster"], "context": ["context"], "estimate": ["market", "estimate"],
                "verify": ["verdict"], "final": ["release"]}


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[2] not in STEP_RECORDS:
        print(__doc__)
        return 2
    run_id, step = sys.argv[1], sys.argv[2]
    db = sqlite3.connect(ROOT / "runs" / "radar.db")
    row = db.execute("SELECT current_step FROM runs WHERE run_id=?", (run_id,)).fetchone()
    if not row:
        print(f"Unknown run {run_id}")
        return 1
    if row[0] != step:
        print(f"Only the current step can be reset; {run_id} is at '{row[0]}'.")
        return 1
    tasks = db.execute("DELETE FROM tasks WHERE run_id=? AND step=?", (run_id, step)).rowcount
    kinds = STEP_RECORDS[step]
    records = db.execute(f"DELETE FROM records WHERE run_id=? AND kind IN ({','.join('?' * len(kinds))})",
                         (run_id, *kinds)).rowcount
    db.execute("INSERT OR REPLACE INTO meta VALUES ('active_run', ?)", (run_id,))
    db.commit()
    print(f"{run_id}: step '{step}' reset ({tasks} tasks, {records} {'/'.join(kinds)} records deleted). "
          f"It is the active run again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
