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
    run_id TEXT PRIMARY KEY, spec TEXT, created_at TEXT, current_step TEXT, stopped_reason TEXT);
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
    data TEXT, created_at TEXT, superseded_at TEXT, PRIMARY KEY (run_id, record_id));
CREATE TABLE IF NOT EXISTS harness_smoke (harness TEXT PRIMARY KEY, run_id TEXT, reached_at TEXT);
"""
# Columns added after the first runs: (table, column, type). Added to older databases on open.
MIGRATIONS = [("runs", "stopped_reason", "TEXT"), ("records", "superseded_at", "TEXT")]

ARTIFACT_NAMES = {
    "search": "all_targets.json",
    "dedup": "unique_targets.json",
    "context": "market_context.json",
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
        for table, column, ctype in MIGRATIONS:
            if column not in {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ctype}")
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
        base = run_id = "R" + datetime.now().strftime("%Y%m%d-%H%M%S")
        n = 1
        while self.db.execute("SELECT 1 FROM runs WHERE run_id=?", (run_id,)).fetchone():  # two runs in one second
            n += 1
            run_id = f"{base}-{n}"
        self.db.execute("INSERT INTO runs (run_id, spec, created_at, current_step) VALUES (?,?,?,?)",
                        (run_id, json.dumps(spec, ensure_ascii=False), now(), "search"))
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

    def created_at(self, run_id: str) -> datetime:
        row = self.db.execute("SELECT created_at FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return datetime.fromisoformat(row["created_at"])

    def stopped_reason(self, run_id: str) -> str | None:
        return self.db.execute("SELECT stopped_reason FROM runs WHERE run_id=?", (run_id,)).fetchone()["stopped_reason"]

    def stop_run(self, run_id: str, reason: str) -> None:
        self.db.execute("UPDATE runs SET stopped_reason=? WHERE run_id=? AND stopped_reason IS NULL", (reason, run_id))
        self.db.commit()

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

    # ---------- harness smoke runs (A4) ----------
    def smoke_passed(self, harness: str) -> dict | None:
        row = self.db.execute("SELECT * FROM harness_smoke WHERE harness=?", (harness,)).fetchone()
        return dict(row) if row else None

    def record_smoke(self, harness: str, run_id: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO harness_smoke VALUES (?,?,?)", (harness, run_id, now()))
        self.db.commit()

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
    def add_record(self, run_id: str, kind: str, prefix: str, task_id: str | None, ref: str | None, data: dict,
                   replace: bool = False) -> str:
        """Add one record. replace=True marks the current records of this kind and ref as superseded."""
        return self.add_records(run_id, kind, prefix, task_id, [(ref, data)], "ref" if replace else None)[0]

    def add_records(self, run_id: str, kind: str, prefix: str, task_id: str | None,
                    items: list[tuple[str | None, dict]], replace: str | None = None) -> list[str]:
        """Add records in one transaction. IDs continue from the highest existing number of this kind.
        replace: None keeps current records; "ref" supersedes current records with the same ref as an item;
        "all" supersedes every current record of the kind. Superseded records are kept, not deleted."""
        ts = now()
        if not self.db.in_transaction:
            self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute(
                "SELECT MAX(CAST(substr(record_id, ?) AS INTEGER)) m FROM records WHERE run_id=? AND kind=?",
                (len(prefix) + 2, run_id, kind)).fetchone()
            n = row["m"] or 0
            if replace == "all":
                self.db.execute("UPDATE records SET superseded_at=? WHERE run_id=? AND kind=? AND superseded_at IS NULL",
                                (ts, run_id, kind))
            elif replace == "ref":
                for ref, _ in items:
                    self.db.execute("UPDATE records SET superseded_at=? WHERE run_id=? AND kind=? AND ref=? "
                                    "AND superseded_at IS NULL", (ts, run_id, kind, ref))
            ids = []
            for ref, data in items:
                n += 1
                record_id = f"{prefix}-{n:04d}"
                self.db.execute(
                    "INSERT INTO records (record_id, run_id, kind, task_id, ref, data, created_at) VALUES (?,?,?,?,?,?,?)",
                    (record_id, run_id, kind, task_id, ref, json.dumps(data, ensure_ascii=False), ts),
                )
                ids.append(record_id)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return ids

    def supersede(self, run_id: str, kind: str, ref: str) -> int:
        """Mark the current records of a kind and ref as superseded. Returns how many were."""
        cur = self.db.execute("UPDATE records SET superseded_at=? WHERE run_id=? AND kind=? AND ref=? "
                              "AND superseded_at IS NULL", (now(), run_id, kind, ref))
        self.db.commit()
        return cur.rowcount

    def records(self, run_id: str, kind: str) -> list[dict]:
        """Current (not superseded) records of a kind."""
        rows = self.db.execute(
            "SELECT record_id, task_id, ref, data, created_at FROM records "
            "WHERE run_id=? AND kind=? AND superseded_at IS NULL ORDER BY record_id",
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
