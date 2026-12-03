"""Summarize a run for review: steps, tasks and their research calls, rejections, gate failures, sources by
registry, estimates with the language lint count.

Usage: .venv/bin/python scripts/run_report.py [run_id]   (default: the active run)
Prints Markdown and writes it to runs/<run_id>/run_report.md.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs"
sys.path.insert(0, str(ROOT / "src"))

from radar_mcp import language, source_registry  # noqa: E402


def cut(text, n=110) -> str:
    text = str(text or "").replace("\n", " ").replace("|", "/")
    return text if len(text) <= n else text[: n - 1] + "…"


def main() -> int:
    db = sqlite3.connect(RUNS / "radar.db")
    db.row_factory = sqlite3.Row
    run_id = sys.argv[1] if len(sys.argv) > 1 else db.execute("SELECT value FROM meta WHERE key='active_run'").fetchone()[0]
    spec = json.loads(db.execute("SELECT spec FROM runs WHERE run_id=?", (run_id,)).fetchone()["spec"])
    run = dict(db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone())
    current = run["current_step"]
    log = [json.loads(line) for line in (RUNS / run_id / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    calls = [e for e in log if e["event"] == "tool_call"]

    out = [f"# Run report {run_id}", ""]
    out += [f"- Target: {spec['target']} · period {spec['period_from']} — {spec['period_to']} · countries {', '.join(spec['countries'])}",
            f"- Profile: **{spec.get('profile')}** · harness {spec.get('harness')} · models {spec.get('models')}",
            f"- Company profile: {'set' if spec.get('company_profile') else 'not set'}",
            f"- Current step: **{current}** · tool calls logged: {len(calls)} "
            f"(rejected or failed: {sum(1 for c in calls if not c['ok'])})"]
    if run.get("stopped_reason"):
        out.append(f"- **Stopped by the spending guard:** {run['stopped_reason']}")
    out.append("")

    out += ["## Steps", "", "| Step | Status | Decision |", "|---|---|---|"]
    for r in db.execute("SELECT step, status, decision FROM steps WHERE run_id=? ORDER BY rowid", (run_id,)):
        out.append(f"| {r['step']} | {r['status']} | {cut(r['decision'], 160)} |")

    by_task = defaultdict(list)
    for c in calls:
        if c.get("task_id"):
            by_task[c["task_id"]].append(c)
    out += ["", "## Tasks", "", "| Task | Status | Research calls | Rejected | Minutes | Summary |", "|---|---|---|---|---|---|"]
    for t in db.execute("SELECT * FROM tasks WHERE run_id=? ORDER BY step, task_id", (run_id,)):
        tc = by_task.get(t["task_id"], [])
        rejected = sum(1 for c in tc if not c["ok"])
        minutes = ""
        if tc:
            a, b = (datetime.fromisoformat(tc[0]["ts"]), datetime.fromisoformat(tc[-1]["ts"]))
            minutes = f"{(b - a).total_seconds() / 60:.1f}"
        out.append(f"| {t['task_id']} | {t['status']} | {t['tool_calls']} | {rejected} | {minutes} | {cut(t['summary'])} |")

    tools = Counter(c["tool"] for c in calls)
    out += ["", "## Tool usage", "", ", ".join(f"{k}: {v}" for k, v in tools.most_common())]

    reasons = Counter()
    for c in calls:
        if not c["ok"]:
            try:
                res = json.loads(c["result"])
                msgs = res.get("errors") or [res.get("error")]
            except (json.JSONDecodeError, AttributeError):
                msgs = [c["result"]]
            for m in msgs:
                reasons[f"{c['tool']}: {cut(m, 140)}"] += 1
    out += ["", "## Rejections (most common)", ""]
    out += [f"- {n} × {msg}" for msg, n in reasons.most_common(15)] or ["- none"]

    gates = [e for e in log if e["event"] == "gate_failed"]
    out += ["", "## Gate failures", ""]
    out += [f"- {g['step']}: {cut('; '.join(g['issues']), 200)}" for g in gates] or ["- none"]
    mismatches = [e for e in log if e["event"] == "model_mismatch"]
    out += ["", "## Model mismatches (agent's self-report vs. expected)", ""]
    out += [f"- {e['task_id']} ({e['step']}): expected {e['expected']}, reported {cut(e['reported'], 60)} · "
            f"policy {e['policy']}" for e in mismatches] or ["- none"]
    exc = [e for e in log if e["event"] == "tool_exception"]
    out += ["", "## Server exceptions", ""]
    out += [f"- {e['tool']}: {cut(e['trace'].strip().splitlines()[-1], 200)}" for e in exc] or ["- none"]

    has_superseded = "superseded_at" in {r["name"] for r in db.execute("PRAGMA table_info(records)")}

    def records(kind):  # current versions only
        current = " AND superseded_at IS NULL" if has_superseded else ""
        rows = db.execute(f"SELECT record_id, data FROM records WHERE run_id=? AND kind=?{current}",
                          (run_id, kind)).fetchall()
        return [json.loads(r["data"]) | {"record_id": r["record_id"]} for r in rows]

    domain = ROOT / "domain" / spec.get("domain", "pharma")
    registry = source_registry.load(domain / "sources.toml") if (domain / "sources.toml").exists() else []
    cited = set()
    for r in db.execute("SELECT data FROM records WHERE run_id=?" + (" AND superseded_at IS NULL" if has_superseded
                                                                   else ""), (run_id,)):
        cited |= set(re.findall(r"S-\d{4}", r["data"]))
    by_registry: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in db.execute("SELECT source_id, url FROM sources WHERE run_id=?", (run_id,)):
        key = source_registry.match_url(registry, r["url"]) or "not in the registry"
        by_registry[key][0] += 1
        by_registry[key][1] += r["source_id"] in cited
    names = {s.id: s.name for s in registry}
    out += ["", "## Sources by registry", "", "| Registry | Source | Cached | Cited |", "|---|---|---|---|"]
    out += [f"| {k} | {names.get(k, '—')} | {v[0]} | {v[1]} |"
            for k, v in sorted(by_registry.items(), key=lambda kv: -kv[1][0])] or ["| — | none | 0 | 0 |"]
    unused = [s.id for s in registry if s.id not in by_registry]
    out.append(f"\nRegistry sources not reached in this run: {', '.join(unused) or 'none'}")
    skipped = Counter(f"{e['registry_id']} ({e['reason']})" for e in log if e["event"] == "source_skipped")
    out.append("Sources skipped (need the browser backend): "
               + (", ".join(f"{k} × {v}" for k, v in skipped.most_common()) or "none"))

    targets = records("target")
    out += ["", "## Search output", "", f"- Records: {len(targets)}; sources cached: "
            f"{db.execute('SELECT COUNT(*) FROM sources WHERE run_id=?', (run_id,)).fetchone()[0]}"]
    out += [f"- {k}: {v}" for k, v in Counter(f"{t['country']} · {t['event_type']} · phase {t['phase']}" for t in targets).most_common()]
    clusters = records("cluster")
    if clusters:
        merged = [c for c in clusters if len(c["member_record_ids"]) > 1]
        out += [f"- Dedup: {len(targets)} records → {len(clusters)} candidates ({len(merged)} merged clusters)"]
        decided = ([e for e in log if e["event"] == "link_decisions"] or [{"decisions": []}])[-1]["decisions"]
        proposals = sum(e["count"] for e in log if e["event"] == "link_proposals")
        if proposals:
            out += [f"- Link proposals: {proposals}; accepted {sum(1 for d in decided if d['accepted'])}, "
                    f"rejected {sum(1 for d in decided if not d['accepted'])} (last submission)"]

    if pinned := [t for t in targets if t.get("pinned")]:
        out += [f"- Pinned-candidate records: {len(pinned)} ({', '.join(sorted({t['drug_name'] for t in pinned}))})"]
    contexts = records("context")
    if contexts:
        ctx = contexts[-1]
        g = ctx["guideline"]
        out += ["", "## Market context", "",
                f"- Disease: {cut(ctx['disease'])} · guideline: "
                + (f"{g['clinrec_id']} v{g.get('version')} ({g.get('date')})" if g["found"] else "not found")
                + f" · reimbursement: {ctx['reimbursement']['status']} · standard-of-care drugs: "
                  f"{len(ctx['standard_of_care'])} ({sum(1 for d in ctx['standard_of_care'] if d.get('price_limit_rub'))}"
                  " with a price limit)",
                "", "| Node | Parent | Kind | Value | Basis |", "|---|---|---|---|---|"]
        out += [f"| {n['node_id']}: {cut(n['label'], 60)} | {n.get('parent_id') or '—'} | {n['kind']} | "
                f"{n['value']:,.0f} | {'assumption' if n['is_assumption'] else n['source_id']} |" for n in ctx["funnel"]]

    estimates, verdicts = records("estimate"), {v["unique_id"]: v for v in records("verdict")}
    lint = language.lint_run(targets, clusters, {e["unique_id"]: e for e in estimates},
                             contexts[-1] if contexts else None, [s.name for s in registry],
                             language.load_glossary(domain / "glossary.md"))
    if estimates:
        out += ["", "## Estimates", "", "| Candidate | Recommendation | Year 3 base revenue, ₽ | Population from | "
                "Assumed inputs | Data gaps | Language lint | Verdict |", "|---|---|---|---|---|---|---|---|"]
        for e in estimates:
            v, m = verdicts.get(e["unique_id"], {}), e["market"]
            years = m["scenarios"]["base"].get("years")
            revenue = years[2]["revenue_rub"] if years else m["scenarios"]["base"].get("revenue_rub", 0)  # old runs
            pop = m.get("populations", {}).get("new_patients_per_year", {})
            source = f"node {pop['node_id']}" if pop.get("node_id") else ("typed" if pop else "—")
            n_lint = lint["candidates"].get(e["unique_id"], {}).get("count", 0)
            out.append(f"| {e['unique_id']} | {e['recommendation']} | {revenue:,.0f} | {source} | "
                       f"{len(m['assumption_inputs'])}/{m.get('input_count', 6)} | {len(e['data_gaps'])} | "
                       f"{n_lint} | {v.get('status', '—')} {cut('; '.join(v.get('missing', [])), 80)} |")
    out += ["", "## Language lint (warnings; details: scripts/lang_lint.py)", ""]
    if lint["context"]:
        out.append(f"- Market context: {lint['context']['count']} {lint['context']['by_kind']}")
    out += [f"- {uid}: {res['count']} {res['by_kind']}" for uid, res in lint["candidates"].items()] or ["- nothing to lint"]

    text = "\n".join(out) + "\n"
    (RUNS / run_id / "run_report.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
