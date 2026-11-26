"""Analyze a Claude Code session transcript: context usage, tokens, models and tool calls per agent.

Usage: .venv/bin/python scripts/session_report.py <session_id> [--out FILE]
Transcripts are read from ~/.claude/projects/<project-slug>/<session_id>.jsonl and its subagents/ folder.
Context per request = input + cache read + cache creation tokens (what the model saw on that request).
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT_DIR = Path.home() / ".claude" / "projects" / str(ROOT).replace("/", "-")


def analyze(path: Path) -> dict:
    # Transcripts repeat content blocks across streamed entries: count each tool call/result once by id.
    seen, ctx, out_tokens, models, tools, errors = set(), [], 0, Counter(), Counter(), []
    seen_blocks = set()
    times, compactions, handback, first_prompt = [], 0, "", None
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("timestamp"):
            times.append(datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00")))
        if e.get("type") == "system" and "compact" in str(e.get("subtype", "")).lower():
            compactions += 1
        m = e.get("message") or {}
        if not isinstance(m, dict):
            continue
        content = m.get("content")
        if e.get("type") == "user" and first_prompt is None and isinstance(content, str):
            first_prompt = content
        if e.get("type") == "assistant" and m.get("usage") and m.get("id") not in seen:
            seen.add(m.get("id"))
            u = m["usage"]
            ctx.append(u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                       + u.get("cache_creation_input_tokens", 0))
            out_tokens += u.get("output_tokens", 0)
            models[m.get("model")] += 1
        if isinstance(content, list):
            for c in content:
                if not isinstance(c, dict):
                    continue
                block_id = (c.get("type"), c.get("id") or c.get("tool_use_id"))
                if block_id[1]:
                    if block_id in seen_blocks:
                        continue
                    seen_blocks.add(block_id)
                if c.get("type") == "tool_use":
                    name = c["name"].replace("mcp__radar__", "")
                    tools[name] += 1
                    if name == "SubagentHandback":
                        handback = c["input"].get("message", "")
                if c.get("type") == "tool_result":
                    text = json.dumps(c.get("content"), ensure_ascii=False)
                    if c.get("is_error") or '\\"error\\"' in text or '\\"accepted\\": false' in text:
                        errors.append(text[:160])
    return {
        "models": dict(models), "requests": len(ctx), "peak_context": max(ctx, default=0),
        "final_context": ctx[-1] if ctx else 0, "context_series": ctx, "output_tokens": out_tokens,
        "input_tokens_total": sum(ctx), "tools": tools, "errors": errors, "compactions": compactions,
        "minutes": (max(times) - min(times)).total_seconds() / 60 if times else 0,
        "handback": handback, "first_prompt": first_prompt,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("session_id")
    ap.add_argument("--out")
    args = ap.parse_args()
    main_path = PROJECT_DIR / f"{args.session_id}.jsonl"
    sub_dir = PROJECT_DIR / args.session_id / "subagents"

    rows = [("main agent", {}, analyze(main_path))]
    for f in sorted(sub_dir.glob("agent-*.jsonl")):
        meta_path = f.with_suffix(".meta.json")
        meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
        rows.append((meta.get("agentType", f.stem), meta, analyze(f)))
    rows[1:] = sorted(rows[1:], key=lambda r: (r[0], r[2]["first_prompt"] or ""))

    out = [f"# Session report {args.session_id}", "",
           "| Agent | Task | Model (spawned → used) | Effort | Requests | Peak ctx | Final ctx | Output tok | Tool calls | Errors | Compactions | Min |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    totals = Counter()
    for name, meta, a in rows:
        used = ", ".join(m.replace("claude-", "") for m in a["models"] if m)
        task = (a["first_prompt"] or "").replace("task_id:", "").strip()[:20] if name != "main agent" else ""
        out.append(f"| {name} | {task} | {meta.get('model', 'session')} → {used} | {meta.get('effort', '')} | "
                   f"{a['requests']} | {a['peak_context']:,} | {a['final_context']:,} | {a['output_tokens']:,} | "
                   f"{sum(a['tools'].values())} | {len(a['errors'])} | {a['compactions']} | {a['minutes']:.1f} |")
        for m, n in a["models"].items():
            totals[f"{m} requests"] += n
        totals["input tokens (incl. cache)"] += a["input_tokens_total"]
        totals["output tokens"] += a["output_tokens"]
    out += ["", "## Totals", ""] + [f"- {k}: {v:,}" for k, v in totals.items()]
    out += ["", "## Tool calls per agent", ""]
    for name, meta, a in rows:
        out.append(f"- **{name}** {meta.get('description', '')}: " + ", ".join(f"{k} {v}" for k, v in a["tools"].most_common()))
    out += ["", "## Errors seen by agents", ""]
    for name, meta, a in rows:
        for err in a["errors"]:
            out.append(f"- {name} ({meta.get('description', 'main')}): {err}")
    out += ["", "## Final reports of subagents", ""]
    for name, meta, a in rows[1:]:
        out.append(f"- **{meta.get('description', name)}**: {a['handback'][:400] or '(no report)'}")
    text = "\n".join(out) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
