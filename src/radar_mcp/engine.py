"""Workflow engine: step gates, task isolation and script checks. MCP-independent so it can be tested directly."""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from pathlib import Path

from . import adapters, market, registries, sources
from .config import AGENT_STEPS, Config, spawn_spec
from .report import render_release
from .schemas import (
    STEPS, ClusterIn, EstimateIn, Evidence, MarketInputs, ReleaseItem, RunSpec, SearchTaskIn,
    TargetRecordIn, VerdictIn,
)
from .store import ARTIFACT_NAMES, GateError, Store

DEDUP_VIEW_FIELDS = [
    "record_id", "drug_name", "drug_codes", "sponsor", "modality", "indication", "phase",
    "event_type", "event_date", "country", "registry", "registry_id",
]
OUTPUT_SCHEMAS = {
    "search": TargetRecordIn,
    "dedup": ClusterIn,
    "estimate": EstimateIn,
    "verify": VerdictIn,
}
# Research calls are counted per task for the run report. Nothing is limited (D17): run 1 showed that
# hard call limits blocked agents from handing in their work.
NOT_COUNTED_TOOLS = {"get_task", "get_item", "complete_task", "add_target_record", "submit_clusters",
                     "submit_market", "submit_estimate", "submit_verdict"}
STEP_TOOLS = {
    "search": ["ctgov_search", "pubs_search", "fetch_source", "read_source", "find_in_source", "add_target_record",
               "complete_task"],
    "dedup": ["get_records", "submit_clusters", "complete_task"],
    "estimate": ["get_item", "read_source", "find_in_source", "fetch_source", "ctgov_search", "clinrec_search",
                 "clinrec_read", "price_limits", "grls_search", "grls_card", "pubs_search", "submit_market",
                 "submit_estimate", "complete_task"],
    "verify": ["get_item", "read_source", "find_in_source", "submit_verdict", "complete_task"],
}
# A market with one of these at 0 is not estimated: allowed only with market_not_estimated_reason (B6).
MARKET_ZERO_FIELDS = ("eligible_patients", "price_rub", "packs_per_month")
REGENERATE_CMD = ".venv/bin/python scripts/gen_adapters.py --harness {harness}"
# Fields of an estimate that must carry content (an explicit "no data" counts as content).
ESTIMATE_TEXT_FIELDS = ["regimen", "clinical_evidence", "comparability", "patents_rights",
                        "main_reason", "main_risk", "revisit_condition"]


def _in_period(date: str, start: str, end: str) -> bool:
    n = len(date)
    return start[:n] <= date <= end[:n]


class Radar:
    def __init__(self, runs_dir: Path, domain_root: Path, config: Config, project_root: Path | None = None):
        self.store = Store(runs_dir)
        self.domain_root = domain_root
        self.config = config
        # Where adapters/agents/ and the harness agent folders live. None (tests) skips the adapter preflight.
        self.project_root = project_root

    # ------------------------------------------------------------------ helpers
    def _run(self, allow_stopped: bool = False) -> str:
        """The active run. Refused once the spending guard has stopped it (except for status)."""
        run_id = self.store.require_run()
        if allow_stopped:
            return run_id
        reason = self.store.stopped_reason(run_id)
        guard = self.store.spec(run_id).get("guard")
        if not reason and guard:
            minutes = (datetime.now(timezone.utc) - self.store.created_at(run_id)).total_seconds() / 60
            if minutes > guard["max_run_minutes"]:
                reason = self._stop(run_id, f"run time {minutes:.0f} min exceeded max_run_minutes "
                                            f"{guard['max_run_minutes']}")
        if reason:
            raise GateError(f"Run {run_id} was stopped by the spending guard: {reason}. No step tools are accepted "
                            "for this run. Stop and report this to the user (review: scripts/run_report.py).")
        return run_id

    def _stop(self, run_id: str, reason: str) -> str:
        self.store.stop_run(run_id, reason)
        self.store.log(run_id, {"event": "run_stopped", "reason": reason})
        return reason

    def _task_for_step(self, run_id: str, task_id: str, step: str) -> dict:
        task = self.store.task(run_id, task_id)
        if task["step"] != step:
            raise GateError(f"Task {task_id} belongs to step '{task['step']}', not '{step}'.")
        self.store.require_step(run_id, step)
        return task

    def _task_with_tool(self, run_id: str, task_id: str, tool: str) -> dict:
        """The task, if its step is open and allows the tool (STEP_TOOLS)."""
        task = self.store.task(run_id, task_id)
        if tool not in STEP_TOOLS[task["step"]]:
            raise GateError(f"{tool} is not available at step '{task['step']}'.")
        self.store.require_step(run_id, task["step"])
        return task

    def _limits(self, run_id: str, step: str) -> dict:
        return self.store.spec(run_id)["limits"][step]

    def count_call(self, task_id: str) -> None:
        """Count one research call of a task (for the run report). The task's step must be open."""
        run_id = self._run()
        task = self.store.task(run_id, task_id)
        self.store.require_step(run_id, task["step"])
        calls = self.store.count_tool_call(run_id, task_id)
        guard = self.store.spec(run_id).get("guard")
        if guard and calls > guard["max_research_calls_per_task"]:
            self._stop(run_id, f"task {task_id} made {calls} research calls, more than max_research_calls_per_task "
                               f"{guard['max_research_calls_per_task']}")
            self._run()  # raises: the run is stopped

    def _quote_error(self, run_id: str, source_id: str | None, quote: str | None, label: str) -> str | None:
        if not source_id:
            return None
        src = self.store.source(run_id, source_id)
        if not src:
            return f"{label}: source {source_id} is not in the server cache. Fetch it with fetch_source/ctgov_search first."
        if quote and not sources.quote_in_text(quote, src["text"]):
            return f"{label}: the quote was not found in {source_id}. Copy the text exactly (use find_in_source)."
        return None

    def _handoff_errors(self, run_id: str, handoff) -> list[str]:
        return [f"handoff.useful_sources: {s.source_id} is not in the server cache."
                for s in handoff.useful_sources if not self.store.source(run_id, s.source_id)]

    def _evidence_errors(self, run_id: str, evidence: list[Evidence]) -> list[str]:
        errors = []
        for i, ev in enumerate(evidence):
            err = self._quote_error(run_id, ev.source_id, ev.quote, f"evidence[{i}]")
            if err:
                errors.append(err)
        return errors

    def _brief(self, run_id: str, step: str) -> str:
        domain = self.store.spec(run_id).get("domain", "pharma")
        folder = self.domain_root / domain
        parts = []
        for name in ("common.md", f"{step}.md"):
            path = folder / name
            if path.exists():
                parts.append(path.read_text(encoding="utf-8"))
        return "\n\n---\n\n".join(parts)

    def _targets(self, run_id: str) -> list[dict]:
        return self.store.records(run_id, "target")

    def _clusters(self, run_id: str) -> list[dict]:
        return self.store.records(run_id, "cluster")

    def _by_unique(self, run_id: str, kind: str) -> dict[str, dict]:
        return {r["unique_id"]: r for r in self.store.records(run_id, kind)}

    # ------------------------------------------------------------------ main worker
    def start_run(self, spec: RunSpec, client: str | None = None) -> dict:
        if not (self.domain_root / spec.domain).is_dir():
            raise GateError(f"Unknown domain '{spec.domain}'. Available: {[p.name for p in self.domain_root.iterdir() if p.is_dir()]}")
        try:
            pname, profile, hname, models = self.config.resolve(spec.profile, spec.harness)
        except ValueError as e:
            raise GateError(str(e)) from e
        if profile.search.max_agents < len(spec.countries):
            raise GateError(f"Profile '{pname}' allows {profile.search.max_agents} search agents, "
                            f"but the run covers {len(spec.countries)} countries (one slice per country at least).")
        refused = self._adapter_preflight(hname, pname)
        if refused:
            return refused
        warnings = []
        if client and hname not in client.lower():
            warnings.append(f"The MCP client is '{client}', but the run's harness is '{hname}'. "
                            "Check the harness in the run spec.")
        data = spec.model_dump() | {
            "profile": pname, "harness": hname, "models": dict(models), "client": client,
            "limits": {s: profile.step(s).model_dump() for s in AGENT_STEPS},
            "guard": {"on_model_mismatch": profile.on_model_mismatch,
                      "max_research_calls_per_task": profile.max_research_calls_per_task,
                      "max_run_minutes": profile.max_run_minutes},
        }
        run_id = self.store.create_run(data)
        self.store.log(run_id, {"event": "step_completed", "step": "intake", "decision": "Run spec validated",
                                "spec": data, "warnings": warnings})
        search = profile.search
        return {"run_id": run_id, "current_step": "search", "profile": pname, "harness": hname,
                "search_limits": {"max_agents": search.max_agents,
                                  "max_records_per_agent": search.max_records_per_agent},
                "guard": data["guard"], "warnings": warnings,
                "next": "Plan search slices (at most max_agents, every country covered) and call create_tasks."}

    def _adapter_preflight(self, harness: str, profile: str) -> dict | None:
        """Check the harness's subagent files before a run starts. None = current, else the refusal to return.
        Claude Code files are committed, so stale ones are refused with the command to regenerate them.
        Other harnesses' files are generated here; the harness loads them only after a restart."""
        if self.project_root is None:
            return None
        try:
            stale = adapters.stale(self.project_root, self.config, harness, profile)
        except ValueError as e:
            raise GateError(str(e)) from e
        if not stale:
            return None
        if harness == "claude":
            raise GateError(f"Claude Code agent files are missing or out of date: {stale}. Run "
                            f"`{REGENERATE_CMD.format(harness=harness)}`, restart the session, then start the run again.")
        prepared = self.prepare_harness(harness, profile)
        return {"started": False, "restart_required": True, "written": prepared["written"],
                "message": prepared["message"]}

    def prepare_harness(self, harness: str, profile: str | None = None) -> dict:
        """Generate the harness's subagent files (only missing or stale ones)."""
        if self.project_root is None:
            raise GateError("The server has no project folder for adapter files.")
        try:
            written = adapters.generate(self.project_root, self.config, harness, profile)
        except ValueError as e:
            raise GateError(str(e)) from e
        paths = [str(f.path) for f in written]
        self.store.log(None, {"event": "adapters_generated", "harness": harness, "profile": profile, "written": paths})
        if not written:
            return {"harness": harness, "written": [], "restart_required": False,
                    "message": f"Adapters for {harness} are current."}
        folder = str(written[0].path.parent)
        return {"harness": harness, "written": paths, "restart_required": True,
                "message": f"Adapters for {harness} were generated in {folder}; restart the session so the harness "
                           "loads them, then start the run again."}

    def list_profiles(self) -> dict:
        out = {}
        for name, p in self.config.profiles.items():
            out[name] = {"description": p.description,
                         "steps": {s: {k: v for k, v in p.step(s).model_dump().items() if v is not None}
                                   for s in AGENT_STEPS}}
        return {"default_profile": self.config.default_profile, "default_harness": self.config.default_harness,
                "harness_models": self.config.harness, "profiles": out}

    def status(self) -> dict:
        run_id = self._run(allow_stopped=True)
        verdicts = self.store.records(run_id, "verdict")
        return {
            "run_id": run_id,
            "spec": {k: v for k, v in self.store.spec(run_id).items() if k not in ("limits", "models")},
            "profile": self.store.spec(run_id)["profile"],
            "current_step": self.store.current_step(run_id),
            "stopped_reason": self.store.stopped_reason(run_id),
            "steps": self.store.steps(run_id),
            "tasks": self.store.tasks(run_id),
            "counts": {
                "sources": len(self.store.source_index(run_id)),
                "targets": len(self._targets(run_id)),
                "unique_targets": len(self._clusters(run_id)),
                "estimates": len(self.store.records(run_id, "estimate")),
                "verdicts": len(verdicts),
                "incomplete": sum(1 for v in verdicts if v["status"] == "incomplete"),
            },
            "run_dir": str(self.store.run_dir(run_id)),
        }

    def create_tasks(self, step: str, tasks: list[SearchTaskIn] | None = None) -> dict:
        run_id = self._run()
        self.store.require_step(run_id, step)
        if step not in AGENT_STEPS:
            raise GateError(f"Step '{step}' has no agent tasks.")
        if self.store.tasks(run_id, step):
            raise GateError(f"Tasks for '{step}' already exist. Re-spawn agents for open tasks instead.")
        spec = self.store.spec(run_id)
        limits = self._limits(run_id, step)
        created, warnings = [], []
        if step == "search":
            if not tasks:
                raise GateError("The search step needs an explicit list of search slices (tasks).")
            if len(tasks) > limits["max_agents"]:
                raise GateError(f"Profile '{spec['profile']}' allows at most {limits['max_agents']} search agents; "
                                f"got {len(tasks)} slices. Merge slices.")
            for t in tasks:
                if t.country not in spec["countries"]:
                    raise GateError(f"Country {t.country} is not in the run spec {spec['countries']}.")
                payload = t.model_dump() | {"max_records": limits["max_records_per_agent"] or 5}
                payload["period_from"] = payload["period_from"] or spec["period_from"]
                payload["period_to"] = payload["period_to"] or spec["period_to"]
                if payload["period_from"] < spec["period_from"] or payload["period_to"] > spec["period_to"]:
                    raise GateError("A search slice period must lie inside the run period.")
                created.append(self.store.add_task(run_id, step, payload))
        elif step == "dedup":
            created.append(self.store.add_task(run_id, step, {}))
        else:  # estimate / verify: split candidates over at most max_agents tasks
            if step == "estimate":
                ids = [c["unique_id"] for c in self._clusters(run_id)]
            else:
                ids = [e["unique_id"] for e in self.store.records(run_id, "estimate")]
            per_agent = limits["candidates_per_agent"] or 2
            n_tasks = min(limits["max_agents"], math.ceil(len(ids) / per_agent))
            group = math.ceil(len(ids) / n_tasks) if n_tasks else 0
            if group > per_agent:
                warnings.append(f"{len(ids)} candidates over max {limits['max_agents']} agents: {group} per agent "
                                f"instead of {per_agent}. Context per agent will be larger.")
            for i in range(0, len(ids), group or 1):
                created.append(self.store.add_task(run_id, step, {"unique_ids": ids[i:i + group]}))
        return {"step": step, "task_ids": created, "warnings": warnings,
                "spawn": spawn_spec(step, limits, spec["models"]),
                "next": "Spawn one subagent per task_id with the agent, model and effort from 'spawn', in parallel."}

    def complete_step(self, step: str, decision: str) -> dict:
        run_id = self._run()
        self.store.require_step(run_id, step)
        if len(decision.strip()) < 20:
            raise GateError("Write a decision (>= 20 characters): what was done at this step and why.")
        issues, artifact = self._gate(run_id, step)
        report = {"issues": issues, "counts": self.status()["counts"]}
        if issues:
            self.store.log(run_id, {"event": "gate_failed", "step": step, "decision": decision, "issues": issues})
            return {"passed": False, "step": step, "issues": issues}
        name = ARTIFACT_NAMES[step]
        path = self.store.write_artifact(run_id, name, artifact)
        if step == "final":
            md = render_release(self.store.spec(run_id), run_id, artifact)
            self.store.write_artifact(run_id, "release.md", md)
        nxt = self.store.complete_step(run_id, step, decision, report)
        self.store.log(run_id, {"event": "step_completed", "step": step, "decision": decision,
                                "artifact": str(path), "counts": report["counts"]})
        return {"passed": True, "step": step, "artifact": str(path), "counts": report["counts"], "next_step": nxt}

    def _gate(self, run_id: str, step: str) -> tuple[list[str], object]:
        issues: list[str] = []
        tasks = self.store.tasks(run_id, step)
        if step != "final":
            if not tasks:
                issues.append(f"No tasks were created for '{step}'.")
            issues += [f"Task {t['task_id']} is not completed." for t in tasks if t["status"] != "done"]
        spec = self.store.spec(run_id)
        targets = self._targets(run_id)
        clusters = self._clusters(run_id)
        estimates = self._by_unique(run_id, "estimate")
        verdicts = self._by_unique(run_id, "verdict")

        if step == "search":
            covered = {self.store.task(run_id, t["task_id"])["payload"]["country"] for t in tasks}
            issues += [f"Country {c} has no search slice." for c in spec["countries"] if c not in covered]
            if not targets:
                issues.append("No target records were found. Nothing to pass on.")
            return issues, {"run_id": run_id, "spec": spec, "records": targets,
                            "sources": self.store.source_index(run_id)}
        if step == "dedup":
            issues += self._partition_issues(targets, [c["member_record_ids"] for c in clusters])
            return issues, {"run_id": run_id, "clusters": clusters}
        if step == "estimate":
            issues += [f"{c['unique_id']} has no estimate." for c in clusters if c["unique_id"] not in estimates]
            return issues, {"run_id": run_id, "estimates": list(estimates.values())}
        if step == "verify":
            issues += [f"{uid} has no verdict." for uid in estimates if uid not in verdicts]
            return issues, {"run_id": run_id,
                            "records": [{"estimate": e, "verdict": verdicts.get(uid)} for uid, e in estimates.items()]}
        if step == "final":
            release = self.store.records(run_id, "release")
            if not release:
                issues.append("No release submitted. Call submit_release first.")
            return issues, self._release_artifact(run_id, release)
        raise GateError(f"Unknown step '{step}'.")

    @staticmethod
    def _partition_issues(targets: list[dict], groups: list[list[str]]) -> list[str]:
        issues = []
        all_ids = {t["record_id"] for t in targets}
        seen: dict[str, int] = {}
        for g in groups:
            for rid in g:
                seen[rid] = seen.get(rid, 0) + 1
        issues += [f"{rid} is not in any cluster." for rid in sorted(all_ids - seen.keys())]
        issues += [f"{rid} is in {n} clusters." for rid, n in sorted(seen.items()) if n > 1]
        issues += [f"{rid} is not a known target record." for rid in sorted(seen.keys() - all_ids)]
        if not groups:
            issues.append("No clusters submitted.")
        return issues

    # ------------------------------------------------------------------ subagent: tasks
    def get_task(self, task_id: str, agent_model: str) -> dict:
        run_id = self._run()
        task = self.store.task(run_id, task_id)
        step = task["step"]
        self.store.require_step(run_id, step)
        payload = task["payload"]
        spec = self.store.spec(run_id)
        warnings = self._model_check(run_id, spec, task_id, step, agent_model)
        if step == "search":
            mine = [t for t in self._targets(run_id) if t["task_id"] == task_id]
            data = {"run_target": spec["target"], "run_comments": spec["comments"], "slice": payload,
                    "already_submitted": [{"record_id": t["record_id"], "drug_name": t["drug_name"]} for t in mine]}
        elif step == "dedup":
            data = {"records": [{k: t.get(k) for k in DEDUP_VIEW_FIELDS} for t in self._targets(run_id)]}
        elif step in ("estimate", "verify"):
            # Only the list here: full content comes one candidate at a time from get_item, so no single
            # response grows too large for the harness (run 1: a 64 KB get_task was unreadable for the agent).
            clusters = {c["unique_id"]: c for c in self._clusters(run_id)}
            data = {"run_target": spec["target"], "run_comments": spec["comments"],
                    "items": [{"unique_id": uid, "name": clusters[uid]["canonical_name"]}
                              for uid in payload["unique_ids"]],
                    "next": "Call get_item(task_id, unique_id) for each item, one at a time."}
        else:
            raise GateError(f"Step '{step}' has no agent tasks.")
        out = {"task_id": task_id, "step": step}
        if warnings:
            out["warnings"] = warnings
        if step == "search":
            out["max_records"] = payload["max_records"]
        return out | {
            "brief": self._brief(run_id, step), "input": data,
            "output_schema": OUTPUT_SCHEMAS[step].model_json_schema(), "allowed_tools": STEP_TOOLS[step],
        }

    def _model_check(self, run_id: str, spec: dict, task_id: str, step: str, agent_model: str) -> list[str]:
        """Compare the agent's self-reported model with the model mapped for its step's tier (A3).
        Self-reported, so it is an alarm, not a guarantee; pinned adapter files are the guarantee."""
        if len(agent_model.strip()) < 2:
            raise GateError("Pass agent_model: the name or ID of the model you run on.")
        expected = spec["models"][spec["limits"][step]["tier"]]
        if expected.lower() in agent_model.lower():
            return []
        policy = spec.get("guard", {}).get("on_model_mismatch", "warn")
        self.store.log(run_id, {"event": "model_mismatch", "task_id": task_id, "step": step,
                                "expected": expected, "reported": agent_model, "policy": policy})
        msg = (f"Model mismatch: this task expects '{expected}' (harness {spec['harness']}, tier "
               f"{spec['limits'][step]['tier']}), the agent reports '{agent_model}'.")
        if policy == "stop":
            raise GateError(msg + " The run profile refuses tasks on a mismatch: stop and report this to the "
                                  "main agent, which must re-spawn the agent with the right model.")
        return [msg + " Logged; continue the task."]

    def _candidate_view(self, run_id: str, uid: str) -> dict:
        cluster = next(c for c in self._clusters(run_id) if c["unique_id"] == uid)
        members = {t["record_id"]: t for t in self._targets(run_id)}
        return {"unique_id": uid, "canonical_name": cluster["canonical_name"], "aliases": cluster["aliases"],
                "dedup_rationale": cluster["rationale"],
                "records": [members[r] for r in cluster["member_record_ids"]]}

    def get_item(self, task_id: str, unique_id: str) -> dict:
        """One candidate's full package for an estimate or verify task."""
        run_id = self._run()
        task = self.store.task(run_id, task_id)
        step = task["step"]
        self.store.require_step(run_id, step)
        if step not in ("estimate", "verify") or unique_id not in task["payload"]["unique_ids"]:
            raise GateError(f"{unique_id} is not an item of task {task_id}.")
        candidate = self._candidate_view(run_id, unique_id)
        if step == "estimate":
            return {"candidate": candidate, "sources_from_search": self._source_titles(run_id, candidate)}
        estimate = self._by_unique(run_id, "estimate")[unique_id]
        return {
            "estimate": {k: v for k, v in estimate.items() if k != "reasoning"},  # isolation: no author reasoning
            "candidate": candidate,
            "automatic_checks": self.completeness_checks(run_id, estimate, candidate),
        }

    def _source_titles(self, run_id: str, candidate: dict) -> list[dict]:
        ids = []
        for rec in candidate["records"]:
            ids += [ev["source_id"] for ev in rec["evidence"]]
            ids += [s["source_id"] for s in rec.get("handoff", {}).get("useful_sources", [])]
        out = []
        for sid in dict.fromkeys(ids):
            src = self.store.source(run_id, sid)
            if src:
                out.append({"source_id": sid, "title": src["title"], "url": src["url"], "length": len(src["text"])})
        return out

    def completeness_checks(self, run_id: str, estimate: dict, candidate: dict) -> list[dict]:
        """Deterministic part of verification: is everything present and traceable?"""
        checks = []

        def add(name: str, passed: bool, detail) -> None:
            checks.append({"check": name, "passed": passed, "detail": detail})

        bad_quotes = []
        for owner, evidence in [("estimate", estimate["evidence"])] + [
                (r["record_id"], r["evidence"]) for r in candidate["records"]]:
            for ev in evidence:
                err = self._quote_error(run_id, ev["source_id"], ev["quote"], owner)
                if err:
                    bad_quotes.append(err)
        add("every quote found in its cached source", not bad_quotes, bad_quotes or "ok")
        recomputed = market.compute(MarketInputs.model_validate(estimate["market_inputs"]))
        add("market numbers match the script", recomputed["scenarios"] == estimate["market"]["scenarios"],
            recomputed["scenarios"]["base"])
        empty = [f for f in ESTIMATE_TEXT_FIELDS if len(str(estimate.get(f) or "").strip()) < 5]
        empty += [f"cohort.{k}" for k, v in estimate["cohort"].items() if len(str(v or "").strip()) < 5]
        add("required estimate fields are filled (an explicit 'no data' counts)", not empty, empty or "ok")
        assumed = estimate["market"]["assumption_inputs"]
        add("market inputs: sourced or explained assumptions", True,
            f"{6 - len(assumed)} sourced, {len(assumed)} assumptions: {assumed}")
        add("assumptions are reflected in data_gaps", not assumed or bool(estimate["data_gaps"]),
            f"{len(estimate['data_gaps'])} data gaps listed")
        no_date = [r["record_id"] for r in candidate["records"] if not r.get("event_date")]
        add("every found record has an event date", not no_date, no_date or "ok")
        return checks

    def complete_task(self, task_id: str, summary: str) -> dict:
        run_id = self._run()
        task = self.store.task(run_id, task_id)
        step = task["step"]
        self.store.require_step(run_id, step)
        if len(summary.strip()) < 10:
            raise GateError("Write a summary (>= 10 characters) of what you did and what you could not do.")
        missing: list[str] = []
        if step == "dedup":
            if not self._clusters(run_id):
                missing.append("No clusters submitted (submit_clusters).")
        elif step in ("estimate", "verify"):
            done = self._by_unique(run_id, "estimate" if step == "estimate" else "verdict")
            missing = [f"{uid} has no {'estimate' if step == 'estimate' else 'verdict'}."
                       for uid in task["payload"]["unique_ids"] if uid not in done]
        if missing:
            return {"completed": False, "issues": missing}
        self.store.finish_task(run_id, task_id, summary)
        return {"completed": True, "task_id": task_id}

    # ------------------------------------------------------------------ sources
    def ctgov_search(self, task_id: str, condition: str = "", intervention: str = "",
                     phases: list[str] | None = None, max_results: int = 20, all_trials_of_drug: bool = False) -> dict:
        run_id = self._run()
        if all_trials_of_drug:
            self._task_with_tool(run_id, task_id, "ctgov_search")
            if not intervention.strip():
                raise GateError("all_trials_of_drug needs `intervention`: the drug's name or code.")
            studies, total = sources.ctgov_query(condition, intervention, None, phases or [], None, None,
                                                 max_results, sort="StudyFirstPostDate")
            note = "All trials of the drug: any date, any country, newest first posted first."
        else:
            task = self._task_for_step(run_id, task_id, "search")
            p = task["payload"]
            phases = phases if phases is not None else ["EARLY_PHASE1", "PHASE1", "PHASE2", "PHASE3"]
            studies, total = sources.ctgov_query(condition, intervention, p["country"], phases,
                                                 p["period_from"], p["period_to"], max_results)
            note = "Filtered by last update date within the slice period. Read details with read_source."
        out = []
        for st in studies:
            nct, title, text = sources.render_ctgov_study(st)
            sid = self.store.add_source(run_id, f"https://clinicaltrials.gov/study/{nct}", title, "ctgov", text)
            design = st.get("protocolSection", {}).get("designModule", {})
            status = st.get("protocolSection", {}).get("statusModule", {})
            out.append({"source_id": sid, "nct_id": nct, "title": title, "phases": design.get("phases", []),
                        "status": status.get("overallStatus"),
                        "start": status.get("startDateStruct", {}).get("date"),
                        "last_update": status.get("lastUpdatePostDateStruct", {}).get("date"),
                        "secondary_ids": sources.ctgov_secondary_ids(st)})
        return {"total_matching": total, "returned": len(out), "studies": out, "note": note}

    # Russian registries and publications (C2). Each result is cached as a source, so it can be quoted.
    def clinrec_search(self, task_id: str, query: str) -> dict:
        run_id = self._run()
        self._task_with_tool(run_id, task_id, "clinrec_search")
        found = registries.clinrec_find(registries.clinrec_catalogue(), query)
        return {"found": len(found), "guidelines": found,
                "note": "Search is by words of the name or by an ICD-10 code (e.g. G43). Applied versions first. "
                        "Read one with clinrec_read(clinrec_id)."}

    def clinrec_read(self, task_id: str, clinrec_id: str, section: str | None = None) -> dict:
        run_id = self._run()
        self._task_with_tool(run_id, task_id, "clinrec_read")
        url = registries.CR_PAGE.format(id=clinrec_id.strip())
        sid = self.store.find_source_by_url(run_id, url)
        if not sid:
            title, text = registries.clinrec_document(clinrec_id.strip())
            sid = self.store.add_source(run_id, url, title, "clinrec", text)
        src = self.store.source(run_id, sid)
        text, secs = src["text"], registries.text_sections(src["text"])
        if not section:
            header = text[:secs[0]["start"] if secs else 600].strip()
            return {"source_id": sid, "title": src["title"], "length": len(text), "header": header,
                    "sections": [{"heading": s["heading"], "start": s["start"], "length": s["end"] - s["start"]}
                                 for s in secs],
                    "note": "Call again with `section` (part of a heading) or use read_source / find_in_source."}
        hits = [s for s in secs if section.lower().strip() in s["heading"].lower()]
        if not hits:
            raise GateError(f"No section heading contains '{section}'. Headings: "
                            + "; ".join(s["heading"] for s in secs))
        body = "\n\n".join(text[s["start"]:s["end"]].strip() for s in hits)
        limit = 20000
        return {"source_id": sid, "title": src["title"], "sections": [s["heading"] for s in hits],
                "text": body[:limit],
                "truncated": len(body) > limit,
                "note": (f"Text cut at {limit} characters: continue with read_source(source_id, start="
                         f"{hits[0]['start'] + limit}) or find_in_source." if len(body) > limit else "")}

    def price_limits(self, task_id: str, query: str) -> dict:
        run_id = self._run()
        self._task_with_tool(run_id, task_id, "price_limits")
        url, total, rows = registries.price_limits(query)
        sid = self.store.add_source(run_id, url, f"Предельные отпускные цены: {query}", "price_limits",
                                    registries.render_price_limits(query, total, rows))
        keys = ["trade_name", "inn", "form_dosage_pack", "holder", "ru_number", "price_limit_rub_no_vat",
                "price_limit_text", "price_registered", "status"]
        return {"source_id": sid, "total_found": total, "returned": len(rows),
                "rows": [{k: r.get(k) for k in keys} for r in rows],
                "note": ("Quote the line 'Предельная цена руб. без НДС: ...' from the source. " if rows else
                         "Nothing found: price limits exist only for drugs on the essential drugs list (ЖНВЛП); "
                         "also try the other name (INN or trade name).")
                        + (" Only the first 100 rows are returned." if total > len(rows) else "")}

    def grls_search(self, task_id: str, query: str) -> dict:
        run_id = self._run()
        self._task_with_tool(run_id, task_id, "grls_search")
        url, total, rows = registries.grls_search(query)
        sid = self.store.add_source(run_id, url, f"ГРЛС, поиск: {query}", "grls_search",
                                    registries.render_grls_search(query, total, rows))
        return {"source_id": sid, "total_found": total, "returned": len(rows), "rows": rows,
                "note": "Searched by INN, then by trade name. Status 'Д' = active. Open a card with grls_card(card_url)."}

    def grls_card(self, task_id: str, url: str) -> dict:
        run_id = self._run()
        self._task_with_tool(run_id, task_id, "grls_card")
        card = registries.grls_card(url.strip())
        sid = self.store.add_source(run_id, url.strip(), f"ГРЛС: {card['trade_name']} ({card['reg_number']})",
                                    "grls_card", registries.render_grls_card(card))
        return {"source_id": sid, **card}

    def pubs_search(self, task_id: str, query: str, limit: int = 5) -> dict:
        run_id = self._run()
        self._task_with_tool(run_id, task_id, "pubs_search")
        hits, results = registries.epmc_search(query, limit)
        out = []
        for r in results:
            url, title, text = registries.render_epmc(r)
            sid = self.store.add_source(run_id, url, title, "publication", text)
            abstract = text.split("Abstract: ", 1)[-1]
            out.append({"source_id": sid, "title": title, "journal": (r.get("journalInfo") or {}).get(
                "journal", {}).get("title", ""), "year": r.get("pubYear"), "doi": r.get("doi"),
                        "pmid": r.get("pmid"), "abstract": abstract[:1200] + ("..." if len(abstract) > 1200 else "")})
        return {"total_matching": hits, "returned": len(out), "publications": out,
                "note": "Europe PMC search syntax works (e.g. \"drug name\" AND phase 3). Full abstracts are in the "
                        "cached sources."}

    def fetch_source(self, url: str) -> dict:
        run_id = self._run()
        existing = self.store.find_source_by_url(run_id, url)
        if existing:
            src = self.store.source(run_id, existing)
        else:
            title, text, ctype = sources.fetch_url(url)
            if len(text.strip()) < 50:
                raise GateError("The page returned almost no text (possibly blocked or rendered by JavaScript).")
            sid = self.store.add_source(run_id, url, title, ctype, text)
            src = self.store.source(run_id, sid)
        return {"source_id": src["source_id"], "title": src["title"], "length": len(src["text"]),
                "fetched_at": src["fetched_at"], "preview": src["text"][:1500]}

    def read_source(self, source_id: str, start: int = 0, length: int = 6000) -> dict:
        run_id = self._run()
        src = self.store.source(run_id, source_id)
        if not src:
            raise GateError(f"Unknown source {source_id}.")
        length = max(100, min(length, 20000))
        return {"source_id": source_id, "url": src["url"], "total_length": len(src["text"]),
                "start": start, "text": src["text"][start:start + length]}

    def find_in_source(self, source_id: str, keyword: str, context_chars: int = 300) -> dict:
        run_id = self._run()
        src = self.store.source(run_id, source_id)
        if not src:
            raise GateError(f"Unknown source {source_id}.")
        text = src["text"]
        hits = []
        for m in re.finditer(re.escape(keyword), text, flags=re.IGNORECASE):
            a, b = max(0, m.start() - context_chars), min(len(text), m.end() + context_chars)
            hits.append({"position": m.start(), "snippet": text[a:b]})
            if len(hits) >= 10:
                break
        return {"source_id": source_id, "keyword": keyword, "hits": hits}

    # ------------------------------------------------------------------ step: search
    def add_target_record(self, task_id: str, record: TargetRecordIn) -> dict:
        run_id = self._run()
        task = self._task_for_step(run_id, task_id, "search")
        p = task["payload"]
        errors = []
        if record.country != p["country"]:
            errors.append(f"country must be {p['country']} for this slice.")
        if not _in_period(record.event_date, p["period_from"], p["period_to"]):
            errors.append(f"event_date {record.event_date} is outside the slice period {p['period_from']}..{p['period_to']}.")
        if record.registry.lower().startswith("clinicaltrials") and not re.fullmatch(r"NCT\d{8}", record.registry_id or ""):
            errors.append("registry_id must look like NCT######## for ClinicalTrials.gov.")
        errors += self._evidence_errors(run_id, record.evidence)
        errors += self._handoff_errors(run_id, record.handoff)
        if record.registry_id and not errors:
            texts = [self.store.source(run_id, ev.source_id)["text"] for ev in record.evidence]
            if not any(sources.quote_in_text(record.registry_id, t) for t in texts):
                errors.append(f"registry_id {record.registry_id} does not appear in any cited source.")
        mine = [t for t in self._targets(run_id) if t["task_id"] == task_id]
        if len(mine) >= p["max_records"]:
            errors.append(f"This slice already has the maximum of {p['max_records']} records.")
        if errors:
            return {"accepted": False, "errors": errors}
        rid = self.store.add_record(run_id, "target", "TR", task_id, None, record.model_dump())
        return {"accepted": True, "record_id": rid}

    def get_records(self, record_ids: list[str]) -> dict:
        run_id = self._run()
        if self.store.current_step(run_id) == "search":
            raise GateError("get_records is available after the search step.")
        by_id = {t["record_id"]: t for t in self._targets(run_id)}
        return {"records": [by_id[r] for r in record_ids if r in by_id],
                "unknown": [r for r in record_ids if r not in by_id]}

    # ------------------------------------------------------------------ step: dedup
    def submit_clusters(self, task_id: str, clusters: list[ClusterIn]) -> dict:
        run_id = self._run()
        self._task_for_step(run_id, task_id, "dedup")
        issues = self._partition_issues(self._targets(run_id), [c.member_record_ids for c in clusters])
        if issues:
            return {"accepted": False, "errors": issues}
        ids = [f"U-{i:03d}" for i in range(1, len(clusters) + 1)]
        self.store.add_records(run_id, "cluster", "C", task_id,
                               [(uid, {"unique_id": uid, **c.model_dump()}) for uid, c in zip(ids, clusters)],
                               replace="all")
        merged = sum(1 for c in clusters if len(c.member_record_ids) > 1)
        return {"accepted": True, "unique_targets": len(ids), "merged_clusters": merged}

    # ------------------------------------------------------------------ step: estimate
    def _market_errors(self, run_id: str, inputs: MarketInputs) -> list[str]:
        errors = []
        for name, inp in inputs:
            err = self._quote_error(run_id, inp.source_id, inp.quote, name)
            if err:
                errors.append(err)
            elif not inp.is_assumption and not sources.value_in_quote(
                    [v for v in (inp.low, inp.base, inp.high) if v is not None], inp.quote):
                errors.append(f"{name}: none of low/base/high ({inp.low}/{inp.base}/{inp.high}) is stated in the "
                              "quote. Quote the text with the number, or, if the value is derived or adjusted, "
                              "set is_assumption: true and explain the derivation in note.")
        return errors

    def submit_market(self, task_id: str, unique_id: str, inputs: MarketInputs,
                      market_not_estimated_reason: str | None = None) -> dict:
        """Save one candidate's market inputs and return the computed scenarios. submit_estimate uses them."""
        run_id = self._run()
        task = self._task_for_step(run_id, task_id, "estimate")
        if unique_id not in task["payload"]["unique_ids"]:
            return {"accepted": False, "errors": [f"{unique_id} is not assigned to {task_id}."]}
        errors = self._market_errors(run_id, inputs)
        reason = (market_not_estimated_reason or "").strip() or None
        zeros = [f for f in MARKET_ZERO_FIELDS if getattr(inputs, f).base == 0]
        if zeros and not reason:
            errors.append(f"{', '.join(zeros)}: base is 0, so the market is not estimated. Give real values, or "
                          "give market_not_estimated_reason (why the market can't be estimated); the estimate "
                          "must then be 'deprioritize'.")
        if reason and not zeros:
            errors.append("market_not_estimated_reason is only for a market that is not estimated (eligible_patients, "
                          "price_rub or packs_per_month at 0). Remove it or set those inputs to 0.")
        if errors:
            return {"accepted": False, "errors": errors}
        self.store.add_record(run_id, "market", "M", task_id, unique_id,
                              {"unique_id": unique_id, "market_inputs": inputs.model_dump(),
                               "market_not_estimated_reason": reason}, replace=True)
        out = {"accepted": True, "market": market.compute(inputs)}
        if reason:
            out["note"] = "Market not estimated: the estimate for this candidate must be 'deprioritize'."
        return out

    def submit_estimate(self, task_id: str, estimate: EstimateIn) -> dict:
        run_id = self._run()
        task = self._task_for_step(run_id, task_id, "estimate")
        if estimate.unique_id not in task["payload"]["unique_ids"]:
            return {"accepted": False, "errors": [f"{estimate.unique_id} is not assigned to {task_id}."]}
        saved = self._by_unique(run_id, "market").get(estimate.unique_id)
        if not saved:
            return {"accepted": False, "errors": [f"No market inputs for {estimate.unique_id}: "
                                                  "call submit_market first."]}
        errors = self._evidence_errors(run_id, estimate.evidence) + self._handoff_errors(run_id, estimate.handoff)
        for i, c in enumerate(estimate.competitors):
            err = self._quote_error(run_id, c.source_id, None, f"competitors[{i}]")
            if err:
                errors.append(err)
        for i, a in enumerate(estimate.russia_alternatives):
            err = self._quote_error(run_id, a.source_id, None, f"russia_alternatives[{i}]")
            if err:
                errors.append(err)
        ly = estimate.launch_year
        if ly:
            err = self._quote_error(run_id, ly.source_id, ly.quote, "launch_year")
            if err:
                errors.append(err)
            elif not ly.is_assumption and not re.search(rf"(?<!\d){ly.value}(?!\d)", ly.quote):  # exact year
                errors.append(f"launch_year: {ly.value} is not stated in the quote. Quote the text with the year, or "
                              "set is_assumption: true and explain in note how the year was derived.")
        reason = saved.get("market_not_estimated_reason")
        if reason and estimate.recommendation != "deprioritize":
            errors.append(f"The market of {estimate.unique_id} was not estimated ({reason}), so the recommendation "
                          "must be 'deprioritize'. Estimate the market with submit_market or change the recommendation.")
        if errors:
            return {"accepted": False, "errors": errors}
        inputs = MarketInputs.model_validate(saved["market_inputs"])
        data = {**estimate.model_dump(), "market_inputs": inputs.model_dump(), "market_not_estimated_reason": reason}
        data["market"] = market.compute(inputs)
        rid = self.store.add_record(run_id, "estimate", "E", task_id, estimate.unique_id, data, replace=True)
        return {"accepted": True, "record_id": rid, "market": data["market"]}

    # ------------------------------------------------------------------ step: verify
    def submit_verdict(self, task_id: str, verdict: VerdictIn) -> dict:
        run_id = self._run()
        task = self._task_for_step(run_id, task_id, "verify")
        if verdict.unique_id not in task["payload"]["unique_ids"]:
            return {"accepted": False, "errors": [f"{verdict.unique_id} is not assigned to {task_id}."]}
        estimate = self._by_unique(run_id, "estimate")[verdict.unique_id]
        failed = [c["check"] for c in self.completeness_checks(run_id, estimate,
                                                               self._candidate_view(run_id, verdict.unique_id))
                  if not c["passed"]]
        if failed and verdict.status == "complete":
            return {"accepted": False, "errors": [f"Automatic checks failed ({failed}), so status must be "
                                                  "'incomplete' with these gaps listed in 'missing'."]}
        rid = self.store.add_record(run_id, "verdict", "V", task_id, verdict.unique_id, verdict.model_dump(),
                                    replace=True)
        return {"accepted": True, "record_id": rid}

    # ------------------------------------------------------------------ step: final
    def get_final_candidates(self) -> dict:
        run_id = self._run()
        self.store.require_step(run_id, "final")
        verdicts = self._by_unique(run_id, "verdict")
        clusters = {c["unique_id"]: c for c in self._clusters(run_id)}
        targets = {t["record_id"]: t for t in self._targets(run_id)}
        rows = []
        for uid, e in self._by_unique(run_id, "estimate").items():
            members = [targets[r] for r in clusters[uid]["member_record_ids"]]
            v = verdicts.get(uid, {})
            rows.append({
                "unique_id": uid, "name": clusters[uid]["canonical_name"],
                "indications": sorted({m["indication"] for m in members}),
                "phases": sorted({m["phase"] for m in members}),
                "countries": sorted({m["country"] for m in members}),
                "recommendation": e["recommendation"], "main_reason": e["main_reason"], "main_risk": e["main_risk"],
                "revenue_base_rub": e["market"]["scenarios"]["base"]["revenue_rub"],
                "market_not_estimated_reason": e.get("market_not_estimated_reason"),
                "assumption_inputs": e["market"]["assumption_inputs"], "data_gaps": len(e["data_gaps"]),
                "verdict": v.get("status"), "verdict_missing": v.get("missing", []),
            })
        return {"candidates": rows}

    def submit_release(self, items: list[ReleaseItem]) -> dict:
        run_id = self._run()
        self.store.require_step(run_id, "final")
        estimates = self._by_unique(run_id, "estimate")
        verdicts = self._by_unique(run_id, "verdict")
        errors = []
        if not 1 <= len(items) <= 5:
            errors.append("A release has 1 to 5 candidates (3-5 when enough events exist).")
        ranks = sorted(i.rank for i in items)
        if ranks != list(range(1, len(items) + 1)):
            errors.append("Ranks must be 1..N without gaps or repeats.")
        for it in items:
            if it.unique_id not in estimates:
                errors.append(f"{it.unique_id} has no estimate.")
            elif verdicts.get(it.unique_id, {}).get("status") == "incomplete" and not it.accept_incomplete_reason:
                errors.append(f"{it.unique_id} has an incomplete dossier: give accept_incomplete_reason "
                              "or pick another candidate.")
        if errors:
            return {"accepted": False, "errors": errors}
        self.store.add_records(run_id, "release", "RL", None, [(it.unique_id, it.model_dump()) for it in items],
                               replace="all")
        return {"accepted": True, "items": len(items), "next": "Call complete_step('final', decision)."}

    def _release_artifact(self, run_id: str, release: list[dict]) -> dict:
        estimates = self._by_unique(run_id, "estimate")
        verdicts = self._by_unique(run_id, "verdict")
        items = []
        for r in sorted(release, key=lambda x: x["rank"]):
            uid = r["unique_id"]
            cand = self._candidate_view(run_id, uid)
            est = estimates.get(uid, {})
            src_ids = {ev["source_id"] for ev in est.get("evidence", [])}
            for rec in cand["records"]:
                src_ids |= {ev["source_id"] for ev in rec["evidence"]}
            items.append({"selection": r, "candidate": cand, "estimate": est, "verdict": verdicts.get(uid),
                          "sources": [self.store.source(run_id, s) | {"text": None} for s in sorted(src_ids)]})
        return {"run_id": run_id, "items": items}
