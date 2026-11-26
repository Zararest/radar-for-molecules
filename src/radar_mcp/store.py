"""Run storage: SQLite for state, append-only JSONL log, frozen JSON artifacts per step."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .schemas import STEPS

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, spec TEXT, created_at TEXT, current_step TEXT);
CREATE TABLE IF NOT EXISTS steps (
    run_id TEXT, step TEXT, status TEXT, started_at TEXT, completed_at TEXT,
    decision TEXT, gate_report TEXT, PRIMARY KEY (run_id, step));
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT, run_id TEXT, step TEXT, payload TEXT, status TEXT,
    summary TEXT, created_at TEXT, completed_at TEXT, tool_calls INTEGER DEFAULT 0,
    PRIMARY KEY (run_id, task_id));
CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT, run_id TEXT, url TEXT, title TEXT, kind TEXT,
    fetched_at TEXT, sha256 TEXT, text TEXT, PRIMARY KEY (run_id, source_id));
CREATE TABLE IF NOT EXISTS records (
    record_id TEXT, run_id TEXT, kind TEXT, task_id TEXT, ref TEXT,
    data TEXT, created_at TEXT, PRIMARY KEY (run_id, record_id));
"""

ARTIFACT_NAMES = {
    "search": "all_targets.json",
    "dedup": "unique_targets.json",
    "estimate": "estimated_targets.json",
    "verify": "verified_targets.json",
    "final": "release.json",
}


class GateError(ValueError):
    """A request that breaks the workflow rules. The message is meant for the agent."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, runs_dir: Path):
        self.runs_dir = runs_dir
        runs_dir.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(runs_dir / "radar.db", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    # ---------- runs and steps ----------
    def active_run(self) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key='active_run'").fetchone()
        return row["value"] if row else None

    def require_run(self) -> str:
        run_id = self.active_run()
        if not run_id:
            raise GateError("No active run. The main worker must call start_run first.")
        return run_id

    def create_run(self, spec: dict) -> str:
        run_id = "R" + datetime.now().strftime("%Y%m%d-%H%M%S")
        self.db.execute("INSERT INTO runs VALUES (?,?,?,?)", (run_id, json.dumps(spec, ensure_ascii=False), now(), "search"))
        for step in STEPS:
            status = "completed" if step == "intake" else ("open" if step == "search" else "locked")
            self.db.execute(
                "INSERT INTO steps VALUES (?,?,?,?,?,?,?)",
                (run_id, step, status, now() if step in ("intake", "search") else None,
                 now() if step == "intake" else None, "Run spec validated" if step == "intake" else None, None),
            )
        self.db.execute("INSERT OR REPLACE INTO meta VALUES ('active_run', ?)", (run_id,))
        self.db.commit()
        self.run_dir(run_id).mkdir(parents=True, exist_ok=True)
        self.write_artifact(run_id, "run_spec.json", spec)
        return run_id

    def spec(self, run_id: str) -> dict:
        return json.loads(self.db.execute("SELECT spec FROM runs WHERE run_id=?", (run_id,)).fetchone()["spec"])

    def current_step(self, run_id: str) -> str:
        return self.db.execute("SELECT current_step FROM runs WHERE run_id=?", (run_id,)).fetchone()["current_step"]

    def require_step(self, run_id: str, step: str) -> None:
        current = self.current_step(run_id)
        if current != step:
            raise GateError(f"Step '{step}' is not open. Current step is '{current}'. Steps run in order: {STEPS}")

    def complete_step(self, run_id: str, step: str, decision: str, report: dict) -> str | None:
        self.db.execute(
            "UPDATE steps SET status='completed', completed_at=?, decision=?, gate_report=? WHERE run_id=? AND step=?",
            (now(), decision, json.dumps(report, ensure_ascii=False), run_id, step),
        )
        idx = STEPS.index(step)
        nxt = STEPS[idx + 1] if idx + 1 < len(STEPS) else "done"
        if nxt != "done":
            self.db.execute("UPDATE steps SET status='open', started_at=? WHERE run_id=? AND step=?", (now(), run_id, nxt))
        self.db.execute("UPDATE runs SET current_step=? WHERE run_id=?", (nxt, run_id))
        self.db.commit()
        return nxt

    def steps(self, run_id: str) -> list[dict]:
        rows = self.db.execute("SELECT step, status, decision FROM steps WHERE run_id=?", (run_id,)).fetchall()
        order = {s: i for i, s in enumerate(STEPS)}
        return sorted((dict(r) for r in rows), key=lambda r: order[r["step"]])

    # ---------- tasks ----------
    def add_task(self, run_id: str, step: str, payload: dict) -> str:
        n = self.db.execute("SELECT COUNT(*) c FROM tasks WHERE run_id=? AND step=?", (run_id, step)).fetchone()["c"]
        task_id = f"T-{step}-{n + 1:02d}"
        self.db.execute(
            "INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?)",
            (task_id, run_id, step, json.dumps(payload, ensure_ascii=False), "open", None, now(), None, 0),
        )
        self.db.commit()
        return task_id

    def task(self, run_id: str, task_id: str) -> dict:
        row = self.db.execute("SELECT * FROM tasks WHERE run_id=? AND task_id=?", (run_id, task_id)).fetchone()
        if not row:
            raise GateError(f"Unknown task_id {task_id}")
        d = dict(row)
        d["payload"] = json.loads(d["payload"])
        return d

    def tasks(self, run_id: str, step: str | None = None) -> list[dict]:
        q = "SELECT task_id, step, status, tool_calls, summary FROM tasks WHERE run_id=?"
        args: tuple = (run_id,)
        if step:
            q += " AND step=?"
            args += (step,)
        return [dict(r) for r in self.db.execute(q, args).fetchall()]

    def count_tool_call(self, run_id: str, task_id: str) -> int:
        self.db.execute("UPDATE tasks SET tool_calls = tool_calls + 1 WHERE run_id=? AND task_id=?", (run_id, task_id))
        self.db.commit()
        return self.task(run_id, task_id)["tool_calls"]

    def finish_task(self, run_id: str, task_id: str, summary: str) -> None:
        self.db.execute(
            "UPDATE tasks SET status='done', summary=?, completed_at=? WHERE run_id=? AND task_id=?",
            (summary, now(), run_id, task_id),
        )
        self.db.commit()

    # ---------- sources ----------
    def find_source_by_url(self, run_id: str, url: str) -> str | None:
        row = self.db.execute("SELECT source_id FROM sources WHERE run_id=? AND url=?", (run_id, url)).fetchone()
        return row["source_id"] if row else None

    def add_source(self, run_id: str, url: str, title: str, kind: str, text: str) -> str:
        existing = self.find_source_by_url(run_id, url)
        if existing:
            return existing
        n = self.db.execute("SELECT COUNT(*) c FROM sources WHERE run_id=?", (run_id,)).fetchone()["c"]
        source_id = f"S-{n + 1:04d}"
        digest = hashlib.sha256(text.encode()).hexdigest()
        self.db.execute(
            "INSERT INTO sources VALUES (?,?,?,?,?,?,?,?)", (source_id, run_id, url, title, kind, now(), digest, text)
        )
        self.db.commit()
        return source_id

    def source(self, run_id: str, source_id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM sources WHERE run_id=? AND source_id=?", (run_id, source_id)).fetchone()
        return dict(row) if row else None

    def source_index(self, run_id: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT source_id, url, title, kind, fetched_at, sha256 FROM sources WHERE run_id=?", (run_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    # ---------- records ----------
    def add_record(self, run_id: str, kind: str, prefix: str, task_id: str | None, ref: str | None, data: dict) -> str:
        n = self.db.execute("SELECT COUNT(*) c FROM records WHERE run_id=? AND kind=?", (run_id, kind)).fetchone()["c"]
        record_id = f"{prefix}-{n + 1:04d}"
        self.db.execute(
            "INSERT INTO records VALUES (?,?,?,?,?,?,?)",
            (record_id, run_id, kind, task_id, ref, json.dumps(data, ensure_ascii=False), now()),
        )
        self.db.commit()
        return record_id

    def delete_records(self, run_id: str, kind: str, ref: str | None = None) -> None:
        if ref is None:
            self.db.execute("DELETE FROM records WHERE run_id=? AND kind=?", (run_id, kind))
        else:
            self.db.execute("DELETE FROM records WHERE run_id=? AND kind=? AND ref=?", (run_id, kind, ref))
        self.db.commit()

    def records(self, run_id: str, kind: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT record_id, task_id, ref, data, created_at FROM records WHERE run_id=? AND kind=? ORDER BY record_id",
            (run_id, kind),
        ).fetchall()
        out = []
        for r in rows:
            d = json.loads(r["data"])
            d.update({"record_id": r["record_id"], "task_id": r["task_id"], "created_at": r["created_at"]})
            out.append(d)
        return out

    # ---------- files ----------
    def run_dir(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def write_artifact(self, run_id: str, name: str, content) -> Path:
        path = self.run_dir(run_id) / "artifacts" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            path.write_text(content, encoding="utf-8")
        else:
            path.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def log(self, run_id: str | None, entry: dict) -> None:
        target = self.run_dir(run_id) / "log.jsonl" if run_id else self.runs_dir / "log.jsonl"
        target.parent.mkdir(parents=True, exist_ok=True)
        entry = {"ts": now(), "run_id": run_id, **entry}
        with target.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
