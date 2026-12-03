"""Workflow engine: step gates, task isolation and script checks. MCP-independent so it can be tested directly."""

from __future__ import annotations

import math
import re
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from . import adapters, language, links, market, registries, source_registry, sources
from .config import AGENT_STEPS, Config, spawn_spec
from .report import render_release
from .schemas import (
    ESTIMATE_SECTIONS, EVENT_DATE_KINDS, STEPS, ClusterIn, CompanyProfile, EstimateIn, Evidence, LinkDecision,
    MarketContextIn, MarketInputs, PopulationInput, ReleaseItem, RunSpec, SearchTaskIn, TargetRecordIn, VerdictIn,
)
from .store import ARTIFACT_NAMES, GateError, Store

DEDUP_VIEW_FIELDS = [
    "record_id", "drug_name", "drug_codes", "sponsor", "modality", "indication", "phase",
    "event_type", "event_date", "country", "registry", "registry_id", "secondary_ids", "trial_title", "pinned",
]
VERIFY_RECORD_FIELDS = ["record_id", "drug_name", "drug_codes", "sponsor", "indication", "population", "phase",
                        "event_type", "event_date", "date_kind", "country", "registry", "registry_id"]
OUTPUT_SCHEMAS = {
    "search": TargetRecordIn,
    "dedup": ClusterIn,
    "context": MarketContextIn,
    "verify": VerdictIn,
}
# Research calls are counted per task for the run report. Nothing is limited (D17): run 1 showed that
# hard call limits blocked agents from handing in their work.
NOT_COUNTED_TOOLS = {"get_task", "get_reference", "get_item", "complete_task", "add_target_record", "submit_clusters",
                     "submit_context", "submit_market", "submit_estimate_section", "submit_estimate",
                     "submit_verdict"}
STEP_TOOLS = {
    "search": ["get_reference", "ctgov_search", "pubs_search", "fetch_source", "read_source", "find_in_source",
               "add_target_record", "complete_task"],
    "dedup": ["get_reference", "get_records", "submit_clusters", "complete_task"],
    "context": ["get_reference", "clinrec_search", "clinrec_read", "price_limits", "grls_search", "grls_card",
                "procurement_search", "pubs_search", "fetch_source", "read_source", "find_in_source", "submit_context",
                "complete_task"],
    "estimate": ["get_reference", "get_item", "read_source", "find_in_source", "fetch_source", "ctgov_search",
                 "clinrec_search", "clinrec_read", "price_limits", "grls_search", "grls_card", "procurement_search",
                 "patent_read", "pubs_search", "submit_market", "submit_estimate_section", "submit_estimate",
                 "complete_task"],
    "verify": ["get_reference", "get_item", "read_source", "find_in_source", "submit_verdict", "complete_task"],
}
# Size budget of every get_task / get_reference / get_item answer (D38): run 1 showed that a harness saves a large
# tool result to a file, which small models can't read. A test measures every step on a 6-candidate fixture run.
TASK_SIZE_BUDGET = 25_000
# Sections of the instruction files that stay in the brief of get_task; the rest is fetched with get_reference.
BRIEF_SECTIONS = ("Цель", "Вход и выход", "Порядок работы", "Правила")
REFERENCE_SECTIONS = {"fields": "Поля", "server_checks": "Что проверяет сервер", "explanations": "Пояснения"}
REFERENCE_PARTS = {
    "glossary": "Глоссарий: английский термин → русский термин и сокращение. Перед тем как писать текст",
    "sources": "Источники шага: что из какого источника брать, реестр источников (доступ, статус, пояснения). "
               "Перед поиском",
    "fields": "Таблица полей: что писать, откуда, что делать без данных. Перед заполнением результата",
    "schema": "Точный формат результата (JSON-схема). Перед первой отправкой",
    "server_checks": "Что проверяет сервер и что делать при отказе. Когда сервер отклонил отправку",
    "explanations": "Пояснения шага (словарь, как считается рынок). Если правило непонятно",
    "context": "Полный контекст рынка: воронка с источниками, рекомендованная терапия по линиям, стандарт "
               "лечения с ценами, возмещение. Оценка: перед входами рынка и конкурентами; проверка: при сверке "
               "узлов воронки",
}
COMPANY_PROFILE_FILE = "company_profile.toml"
NO_COMPANY_PROFILE = "профиль компании не задан"
# A market with one of these at 0 (base) is not estimated: allowed only with market_not_estimated_reason (B6).
MARKET_ZERO_FIELDS = ("new_patients_per_year", "price_rub", "packs_per_month")
# Records of the search slice that holds the run's pinned candidates (B4).
PINNED_FOCUS = "Обязательные кандидаты: события и исследования только этих кандидатов, без ограничения по периоду"
REGENERATE_CMD = ".venv/bin/python scripts/gen_adapters.py --harness {harness}"
# Fields of an estimate that must carry content (an explicit "no data" counts as content).
ESTIMATE_TEXT_FIELDS = ["regimen", "clinical_evidence", "comparability", "patents_rights",
                        "main_reason", "main_risk", "revisit_condition"]
CONTEXT_VIEW_KEYS = ("disease", "funnel", "guideline", "reimbursement")
# A 'watch' revisit condition names an awaited event and when it is due (calendar year, month or quarter).
WATCH_PERIOD = re.compile(r"(?<!\d)(19|20)\d{2}(?!\d)|\b(январ|феврал|март|апрел|ма[йяю]\b|июн|июл|август|сентябр|"
                          r"октябр|ноябр|декабр|квартал|полугоди)", re.I)
WATCH_EVENTS = ("результат", "данные", "анализ", "отчёт", "отчет", "публикац", "доклад", "заверш", "оконч",
                "регистрац", "одобрен", "решени", "заявк", "подач", "патент", "старт", "начал", "запуск", "включен",
                "сделк", "исследован", "фаз")


def _schema(model) -> dict:
    """JSON schema without pydantic's generated titles (they repeat the field names), to keep get_task small."""
    def strip(node, in_properties=False):
        if isinstance(node, dict):
            return {k: strip(v, k == "properties") for k, v in node.items()
                    if in_properties or not (k == "title" and isinstance(v, str))}
        if isinstance(node, list):
            return [strip(v) for v in node]
        return node
    return strip(model.model_json_schema())


def _in_period(date: str, start: str, end: str) -> bool:
    n = len(date)
    return start[:n] <= date <= end[:n]


class Radar:
    def __init__(self, runs_dir: Path, domain_root: Path, config: Config, project_root: Path | None = None,
                 company_profile: Path | None = None, browser=None):
        self.store = Store(runs_dir)
        # Optional company data (D9); default: company_profile.toml at the project root.
        self.company_profile_path = company_profile or (project_root / COMPANY_PROFILE_FILE if project_root else None)
        # Fetch function for registry entries with access "browser" (C4); None = the browser backend isn't installed.
        self.browser = browser if browser is not None else sources.browser_backend()
        self.domain_root = domain_root
        self._domain_cache: dict[tuple[str, str], object] = {}
        self.config = config
        # Where instructions/ and the harness agent folders live. None (tests) skips the adapter preflight.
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
        spec = self.store.spec(run_id)
        if step in spec["limits"]:
            return spec["limits"][step]
        return self.config.profiles[spec["profile"]].step(step).model_dump()  # run started before the step existed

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

    def _domain(self, run_id: str) -> str:
        return self.store.spec(run_id).get("domain", "pharma")

    def _registry(self, run_id: str) -> list[source_registry.Source]:
        """The domain's source registry (empty if the domain has none)."""
        key = (self._domain(run_id), "sources")
        if key not in self._domain_cache:
            path = self.domain_root / key[0] / "sources.toml"
            self._domain_cache[key] = source_registry.load(path) if path.exists() else []
        return self._domain_cache[key]

    def _glossary(self, run_id: str) -> language.Glossary:
        key = (self._domain(run_id), "glossary")
        if key not in self._domain_cache:
            self._domain_cache[key] = language.load_glossary(self.domain_root / key[0] / "glossary.md")
        return self._domain_cache[key]

    def _lint(self, run_id: str, texts: list[tuple[str, str]], candidate: dict | None = None,
              estimate: dict | None = None) -> dict:
        """Language lint of Russian free text (F4): a warning, never a refusal."""
        allowed = language.allowed_for(candidate, estimate, self._context(run_id),
                                       [s.name for s in self._registry(run_id)])
        return language.lint(texts, allowed, self._glossary(run_id))

    def _instruction(self, run_id: str, name: str) -> tuple[str, dict[str, str]]:
        """(title line, {section heading: body}) of an instruction file of the run's domain."""
        path = self.domain_root / self._domain(run_id) / name
        if not path.exists():
            return "", {}
        parts = re.split(r"^## (.+)$", path.read_text(encoding="utf-8"), flags=re.M)
        return parts[0].strip(), {parts[i].strip(): parts[i + 1].strip() for i in range(1, len(parts), 2)}

    def _brief(self, run_id: str, step: str) -> str:
        """The step brief: the essential sections of common.md and the step file. Field tables, server checks,
        explanations, sources and the glossary come from get_reference (D38)."""
        out = []
        for name in ("common.md", f"{step}.md"):
            title, secs = self._instruction(run_id, name)
            if not title and not secs:
                continue
            body = [title] if title else []
            body += [f"## {h}\n{secs[h]}" for h in BRIEF_SECTIONS if h in secs]
            out.append("\n\n".join(body))
        return "\n\n---\n\n".join(out)

    def _reference_sections(self, run_id: str, step: str, heading: str) -> str:
        texts = []
        for name in ("common.md", f"{step}.md"):
            title, secs = self._instruction(run_id, name)
            if secs.get(heading):
                texts.append(f"# {title.lstrip('# ')}: {heading}\n\n{secs[heading]}")
        return "\n\n---\n\n".join(texts) or "Нет."

    def _reference_parts(self, step: str) -> dict[str, str]:
        """Reference parts available to a step, with when to fetch them."""
        parts = dict(REFERENCE_PARTS)
        if step not in ("estimate", "verify"):
            parts.pop("context")
        if step == "estimate":
            parts.pop("schema")
            for name in ESTIMATE_SECTIONS:
                parts[f"schema:{name}"] = f"Формат раздела оценки «{name}». Перед отправкой этого раздела"
            parts["schema:market"] = "Формат входов рынка (submit_market). Перед submit_market"
        return parts

    def _targets(self, run_id: str) -> list[dict]:
        return self.store.records(run_id, "target")

    def _clusters(self, run_id: str) -> list[dict]:
        return self.store.records(run_id, "cluster")

    def _by_unique(self, run_id: str, kind: str) -> dict[str, dict]:
        return {r["unique_id"]: r for r in self.store.records(run_id, kind)}

    def _context(self, run_id: str) -> dict | None:
        found = self.store.records(run_id, "context")
        return found[-1] if found else None

    def _nodes(self, run_id: str) -> tuple[dict[str, float], dict[str, str], dict[str, str]]:
        """Funnel node values, labels and kinds of the run's market context, by node_id."""
        ctx = self._context(run_id) or {"funnel": []}
        return ({n["node_id"]: n["value"] for n in ctx["funnel"]}, {n["node_id"]: n["label"] for n in ctx["funnel"]},
                {n["node_id"]: n["kind"] for n in ctx["funnel"]})

    def _context_view(self, run_id: str) -> dict | None:
        """Compact market context for task inputs: funnel, guideline reference, reimbursement."""
        ctx = self._context(run_id)
        if not ctx:
            return None
        g = ctx["guideline"]
        return {"disease": ctx["disease"],
                "funnel": [{k: n.get(k) for k in ("node_id", "label", "value", "kind", "parent_id", "info_date",
                                                  "is_assumption") if n.get(k) is not None} for n in ctx["funnel"]],
                "guideline": {k: g.get(k) for k in ("found", "clinrec_id", "title", "version", "date", "source_id")},
                "reimbursement": ctx["reimbursement"]}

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
        if pname != "smoke" and self.config.requires_smoke(hname) and not self.store.smoke_passed(hname):
            raise GateError(f"Harness '{hname}' has no smoke run yet: run profile 'smoke' on it first (it must reach "
                            f"the estimate step), then profile '{pname}'. This checks cheaply that subagents start "
                            "on the right models.")
        company = self._load_company_profile()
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
            "company_profile": company,
        }
        run_id = self.store.create_run(data)
        self.store.log(run_id, {"event": "step_completed", "step": "intake", "decision": "Run spec validated",
                                "spec": data, "warnings": warnings})
        search = profile.search
        nxt = "Plan search slices (at most max_agents, every country covered) and call create_tasks."
        if spec.pinned_candidates:
            nxt += (" The server adds one extra slice for the pinned candidates; it does not count against "
                    "max_agents.")
        return {"run_id": run_id, "current_step": "search", "profile": pname, "harness": hname,
                "search_limits": {"max_agents": search.max_agents,
                                  "max_records_per_agent": search.max_records_per_agent},
                "pinned_candidates": spec.pinned_candidates,
                "company_profile": "frozen into the run spec" if company else f"not set ({COMPANY_PROFILE_FILE} "
                                   "is absent): estimates will list it as a data gap",
                "guard": data["guard"], "warnings": warnings, "next": nxt}

    def _load_company_profile(self) -> dict | None:
        """The company profile file, validated, or None if there is none."""
        path = self.company_profile_path
        if not path or not path.exists():
            return None
        try:
            with path.open("rb") as f:
                return CompanyProfile.model_validate(tomllib.load(f)).model_dump()
        except (tomllib.TOMLDecodeError, ValidationError) as e:
            raise GateError(f"{path.name} is not valid: {e}. Fix it (see company_profile.example.toml) or remove it.") \
                from e

    def _company_view(self, run_id: str) -> dict | str:
        return self.store.spec(run_id).get("company_profile") or NO_COMPANY_PROFILE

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
        folders = ", ".join(sorted({str(f.path.parent) for f in written}))
        return {"harness": harness, "written": paths, "restart_required": True,
                "message": f"Adapters for {harness} (subagent files and the main-agent skill radar) were generated in "
                           f"{folders}; restart the session so the harness loads them, then start the run again "
                           "with the radar skill."}

    def get_runbook(self, harness: str, domain: str = "pharma") -> dict:
        """The main-agent runbook for a harness: instructions/main.md with the harness's section on starting
        subagents and the domain's final-step rules (D46)."""
        if self.project_root is None:
            raise GateError("The server has no project folder for the instructions.")
        if not (self.domain_root / domain).is_dir():
            raise GateError(f"Unknown domain '{domain}'. Available: "
                            f"{sorted(p.name for p in self.domain_root.iterdir() if p.is_dir())}")
        try:
            return adapters.runbook(self.project_root, self.config, harness, self.domain_root, domain)
        except ValueError as e:
            raise GateError(str(e)) from e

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
                "context_funnel_nodes": len((self._context(run_id) or {}).get("funnel", [])),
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
                if t.country != "GLOBAL" and t.country not in spec["countries"]:
                    raise GateError(f"Country {t.country} is not in the run spec {spec['countries']} (or GLOBAL).")
                payload = t.model_dump() | {"max_records": limits["max_records_per_agent"] or 5, "pinned": False}
                payload["period_from"] = payload["period_from"] or spec["period_from"]
                payload["period_to"] = payload["period_to"] or spec["period_to"]
                if payload["period_from"] < spec["period_from"] or payload["period_to"] > spec["period_to"]:
                    raise GateError("A search slice period must lie inside the run period.")
                created.append(self.store.add_task(run_id, step, payload))
            pinned = spec.get("pinned_candidates") or []
            if pinned:  # one extra slice, not counted against max_agents (B4)
                created.append(self.store.add_task(run_id, step, {
                    "country": "GLOBAL", "focus": PINNED_FOCUS, "pinned": True, "pinned_candidates": pinned,
                    "period_from": None, "period_to": None, "sources_hint": [],
                    "max_records": max(len(pinned), limits["max_records_per_agent"] or 5)}))
                warnings.append(f"Added the pinned-candidates slice {created[-1]} (extra to max_agents).")
        elif step == "dedup":  # the script pre-step: cross-registry link proposals (D5)
            proposals = links.proposals(self._targets(run_id))
            created.append(self.store.add_task(run_id, step, {"link_proposals": proposals}))
            self.store.log(run_id, {"event": "link_proposals", "count": len(proposals), "proposals": proposals})
        elif step == "context":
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
        spec = self.store.spec(run_id)
        if nxt == "estimate" and spec["profile"] == "smoke" and not self.store.smoke_passed(spec["harness"]):
            self.store.record_smoke(spec["harness"], run_id)  # A4: other profiles are now allowed on this harness
            self.store.log(run_id, {"event": "smoke_passed", "harness": spec["harness"]})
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
        if step == "context":
            context = self._context(run_id)
            if not context:
                issues.append("No market context submitted (submit_context).")
            return issues, {"run_id": run_id, "context": context}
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
        # Run comments go only to the main agent and the final step, never to research agents (B4).
        if step == "search":
            mine = [t for t in self._targets(run_id) if t["task_id"] == task_id]
            data = {"run_target": spec["target"], "slice": payload,
                    "already_submitted": [{"record_id": t["record_id"], "drug_name": t["drug_name"]} for t in mine]}
        elif step == "dedup":
            data = {"records": [{k: t.get(k) for k in DEDUP_VIEW_FIELDS if t.get(k) not in (None, [], False)}
                                for t in self._targets(run_id)],
                    "link_proposals": payload.get("link_proposals", []),
                    "note": "Decide every link proposal in submit_clusters(link_decisions=[{record_ids, accepted, "
                            "reason}]): accepted = the records are in one cluster, rejected = in different clusters."}
        elif step == "context":
            targets = {t["record_id"]: t for t in self._targets(run_id)}
            data = {"run_target": spec["target"],
                    "candidates": [{"name": c["canonical_name"],
                                    "indications": sorted({targets[r]["indication"] for r in c["member_record_ids"]}),
                                    "populations": sorted({targets[r]["population"] for r in c["member_record_ids"]}),
                                    "lines_of_therapy": sorted({targets[r].get("line_of_therapy") or "—"
                                                                for r in c["member_record_ids"]})}
                                   for c in self._clusters(run_id)],
                    "already_submitted": self._context(run_id) is not None}
        elif step in ("estimate", "verify"):
            # Only the list here: full content comes one candidate at a time from get_item, so no single
            # response grows too large for the harness (run 1: a 64 KB get_task was unreadable for the agent).
            clusters = {c["unique_id"]: c for c in self._clusters(run_id)}
            data = {"run_target": spec["target"],
                    "items": [{"unique_id": uid, "name": clusters[uid]["canonical_name"]}
                              for uid in payload["unique_ids"]],
                    "next": "Call get_item(task_id, unique_id) for each item, one at a time."}
            if step == "estimate":
                data["market_context"] = self._context_view(run_id)
                data["company_profile"] = self._company_view(run_id)
        else:
            raise GateError(f"Step '{step}' has no agent tasks.")
        out = {"task_id": task_id, "step": step}
        if warnings:
            out["warnings"] = warnings
        if step == "search":
            out["max_records"] = payload["max_records"]
        return out | {
            "brief": self._brief(run_id, step), "input": data, "allowed_tools": STEP_TOOLS[step],
            "reference": self._reference_parts(step),
            "reference_note": "get_reference(task_id, part) returns one part. Fetch each part when the brief says so.",
        }

    def get_reference(self, task_id: str, part: str) -> dict:
        """One reference part of a task (D38): kept out of get_task so that no answer grows too large."""
        run_id = self._run()
        task = self.store.task(run_id, task_id)
        step = task["step"]
        self.store.require_step(run_id, step)
        parts = self._reference_parts(step)
        if part not in parts:
            raise GateError(f"Unknown reference part '{part}' for step '{step}'. Parts: {sorted(parts)}.")
        if part == "glossary":
            path = self.domain_root / self._domain(run_id) / "glossary.md"
            content = path.read_text(encoding="utf-8") if path.exists() else "Нет."
        elif part == "sources":
            content = {"how_to_use": self._reference_sections(run_id, step, "Источники"),
                       "registry": source_registry.for_task(self._registry(run_id), step,
                                                            task["payload"].get("country"), notes=True)}
        elif part in REFERENCE_SECTIONS:
            content = self._reference_sections(run_id, step, REFERENCE_SECTIONS[part])
        elif part == "schema":
            content = _schema(OUTPUT_SCHEMAS[step])
        elif part == "schema:market":
            content = _schema(MarketInputs)
        elif part.startswith("schema:"):
            content = _schema(ESTIMATE_SECTIONS[part.split(":", 1)[1]])
        else:  # context
            ctx = self._context(run_id)
            content = {k: v for k, v in ctx.items() if k not in ("record_id", "task_id")} if ctx else None
        return {"task_id": task_id, "part": part, "content": content}

    def _model_check(self, run_id: str, spec: dict, task_id: str, step: str, agent_model: str) -> list[str]:
        """Compare the agent's self-reported model with the model mapped for its step's tier (A3).
        Self-reported, so it is an alarm, not a guarantee; pinned adapter files are the guarantee."""
        if len(agent_model.strip()) < 2:
            raise GateError("Pass agent_model: the name or ID of the model you run on.")
        tier = self._limits(run_id, step)["tier"]
        expected = spec["models"][tier]
        if expected.lower() in agent_model.lower():
            return []
        policy = spec.get("guard", {}).get("on_model_mismatch", "warn")
        self.store.log(run_id, {"event": "model_mismatch", "task_id": task_id, "step": step,
                                "expected": expected, "reported": agent_model, "policy": policy})
        msg = (f"Model mismatch: this task expects '{expected}' (harness {spec['harness']}, tier "
               f"{tier}), the agent reports '{agent_model}'.")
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
            return {"candidate": candidate, "sources_from_search": self._source_titles(run_id, candidate),
                    "market_context": "full context: get_reference(task_id, 'context'); compact view in get_task",
                    "estimate_sections_saved": sorted(self._sections(run_id, unique_id)),
                    "market_saved": unique_id in self._by_unique(run_id, "market"),
                    "estimate_assembled": unique_id in self._by_unique(run_id, "estimate")}
        estimate = self._by_unique(run_id, "estimate")[unique_id]
        view = {k: v for k, v in estimate.items() if k not in ("reasoning", "record_id", "task_id", "created_at")}
        view["market"] = market.summary(estimate["market"])  # isolation: no author reasoning
        # Records in short form (D38 size budget): the verifier checks the dossier; the records' quotes are
        # re-checked by the automatic checks, their sources can be read with read_source.
        records = [{k: r.get(k) for k in VERIFY_RECORD_FIELDS if r.get(k) not in (None, [])}
                   | {"evidence_source_ids": sorted({ev["source_id"] for ev in r["evidence"]})}
                   for r in candidate["records"]]
        return {
            "estimate": view,
            "candidate": {k: v for k, v in candidate.items() if k != "records"} | {"records": records},
            "market_context": "compact view and sources: get_reference(task_id, 'context')",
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

        def add(name: str, passed: bool, detail, blocking: bool = True) -> None:
            checks.append({"check": name, "passed": passed, "detail": detail, "blocking": blocking})

        bad_quotes = []
        for owner, evidence in [("estimate", estimate["evidence"])] + [
                (r["record_id"], r["evidence"]) for r in candidate["records"]]:
            for ev in evidence:
                err = self._quote_error(run_id, ev["source_id"], ev["quote"], owner)
                if err:
                    bad_quotes.append(err)
        add("every quote found in its cached source", not bad_quotes, bad_quotes or "ok")
        values, labels, _ = self._nodes(run_id)
        inputs = MarketInputs.model_validate(estimate["market_inputs"])
        missing_nodes = [r.from_node.node_id for r in (inputs.new_patients_per_year, inputs.prevalent_pool)
                         if r is not None and r.from_node and r.from_node.node_id not in values]
        if missing_nodes:
            add("market numbers match the script", False, f"funnel nodes not in the market context: {missing_nodes}")
        else:
            recomputed = market.compute(inputs, values, labels)
            add("market numbers match the script", recomputed["scenarios"] == estimate["market"]["scenarios"],
                recomputed["scenarios"]["base"]["years"])
        empty = [f for f in ESTIMATE_TEXT_FIELDS if len(str(estimate.get(f) or "").strip()) < 5]
        empty += [f"cohort.{k}" for k, v in estimate["cohort"].items() if len(str(v or "").strip()) < 5]
        add("required estimate fields are filled (an explicit 'no data' counts)", not empty, empty or "ok")
        assumed = estimate["market"]["assumption_inputs"]
        n_inputs = estimate["market"].get("input_count", len(assumed))
        add("market inputs: sourced or explained assumptions", True,
            f"{n_inputs - len(assumed)} sourced, {len(assumed)} assumptions: {assumed}")
        add("assumptions are reflected in data_gaps", not assumed or bool(estimate["data_gaps"]),
            f"{len(estimate['data_gaps'])} data gaps listed")
        no_date = [r["record_id"] for r in candidate["records"] if not r.get("event_date")]
        add("every found record has an event date", not no_date, no_date or "ok")
        undated = [f"evidence[{i}]" for i, ev in enumerate(estimate["evidence"])
                   if not ev.get("info_date") and not ev.get("info_date_unknown")]
        add("every estimate evidence has the date of its information", not undated, undated or "ok")
        texts = language.estimate_texts(estimate)
        for r in candidate["records"]:
            texts += language.record_texts(r)
        lint = self._lint(run_id, texts, candidate, estimate)
        add("language: Russian free text (warning, not blocking)", lint["count"] == 0,
            lint if lint["count"] else "ok", blocking=False)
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
        elif step == "context":
            if not self._context(run_id):
                missing.append("No market context submitted (submit_context).")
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
            country = None if p["country"] == "GLOBAL" else p["country"]
            studies, total = sources.ctgov_query(condition, intervention, country, phases,
                                                 p["period_from"], p["period_to"], max_results)
            if p.get("pinned"):
                note = "Pinned slice: no date or country filter. Read details with read_source."
            else:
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

    def procurement_search(self, task_id: str, query: str) -> dict:
        run_id = self._run()
        self._task_with_tool(run_id, task_id, "procurement_search")
        url, total, rows = registries.procurement_search(query)
        sid = self.store.add_source(run_id, url, f"Госзакупки, поиск: {query}", "procurement",
                                    registries.render_procurement(query, total, rows))
        return {"source_id": sid, "total_found": total, "returned": len(rows), "purchases": rows,
                "note": "Newest updates first, at most 50. initial_price is the price of the whole purchase, not of "
                        "a pack: open a purchase with fetch_source(url) for quantities and unit prices. Quote the "
                        "lines of the cached source."}

    def patent_read(self, task_id: str, number: str) -> dict:
        run_id = self._run()
        self._task_with_tool(run_id, task_id, "patent_read")
        url, patent, text = registries.patent_read(number)
        sid = self.store.find_source_by_url(run_id, url) or self.store.add_source(
            run_id, url, f"Патент RU {patent['number']}: {patent['title']}", "patent", text)
        out = {"source_id": sid, **{k: v for k, v in patent.items() if k != "abstract"},
               "abstract": patent["abstract"][:1500]}
        out["note"] = ("term_end_estimate = start of the term + 20 years, computed by the server, not stated by the "
                       "register: in a dossier it is an assumption. The full text (claims) is in the cached source."
                       if "term_end_estimate" in patent else "The full text (claims) is in the cached source.")
        return out

    def fetch_source(self, url: str) -> dict:
        run_id = self._run()
        existing = self.store.find_source_by_url(run_id, url)
        if existing:
            src = self.store.source(run_id, existing)
        else:
            entry = source_registry.needs_browser(self._registry(run_id), url)
            if entry and self.browser is None:
                self.store.log(run_id, {"event": "source_skipped", "registry_id": entry.id, "url": url,
                                        "reason": "browser backend not installed"})
                raise GateError(f"{entry.id} ({entry.name}) blocks plain HTTP and needs the browser backend, which "
                                f"is not installed on this server (install radar-mcp[browser]: "
                                f"{sources.BROWSER_INSTALL}). Use another source and record the gap.")
            fetch = self.browser if entry else sources.fetch_url
            title, text, ctype = fetch(url)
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
        if p["country"] == "GLOBAL":
            if record.country is None and not (record.country_note or "").strip():
                errors.append("country is null: explain why in country_note (e.g. no sites yet).")
        elif record.country != p["country"]:
            errors.append(f"country must be {p['country']} for this slice.")
        allowed_kinds = EVENT_DATE_KINDS[record.event_type]
        if record.date_kind not in allowed_kinds:
            errors.append(f"date_kind '{record.date_kind}' does not fit event_type '{record.event_type}'. Allowed: "
                          f"{allowed_kinds}. Use the date of that kind as event_date (see the date table in the brief).")
        if p.get("pinned"):
            names = [record.drug_name, *record.drug_codes, record.registry_id or ""]
            if not any(pin.lower().strip() in n.lower() for pin in p["pinned_candidates"] for n in names if n):
                errors.append(f"This slice is only for the pinned candidates {p['pinned_candidates']}: drug_name, "
                              "drug_codes or registry_id must contain one of them.")
        elif not _in_period(record.event_date, p["period_from"], p["period_to"]):
            errors.append(f"event_date {record.event_date} is outside the slice period {p['period_from']}..{p['period_to']}.")
        if record.registry.lower().startswith("clinicaltrials") and not re.fullmatch(r"NCT\d{8}", record.registry_id or ""):
            errors.append("registry_id must look like NCT######## for ClinicalTrials.gov.")
        errors += self._evidence_errors(run_id, record.evidence)
        errors += self._handoff_errors(run_id, record.handoff)
        if record.registry_id and not errors:
            texts = [self.store.source(run_id, ev.source_id)["text"] for ev in record.evidence]
            if not any(sources.quote_in_text(record.registry_id, t) for t in texts):
                errors.append(f"registry_id {record.registry_id} does not appear in any cited source.")
            else:  # secondary IDs from the cited registry record (cross-registry links, D5)
                record.secondary_ids = self._secondary_ids(record.registry_id, texts, record.secondary_ids)
        mine = [t for t in self._targets(run_id) if t["task_id"] == task_id]
        if len(mine) >= p["max_records"]:
            errors.append(f"This slice already has the maximum of {p['max_records']} records.")
        if errors:
            return {"accepted": False, "errors": errors}
        rid = self.store.add_record(run_id, "target", "TR", task_id, None,
                                    record.model_dump() | {"pinned": bool(p.get("pinned"))})
        out = {"accepted": True, "record_id": rid}
        lint = self._lint(run_id, language.record_texts(record.model_dump()),
                          {"canonical_name": record.drug_name, "aliases": [], "records": [record.model_dump()]})
        if lint["count"]:
            out["language_warnings"] = lint | {"note": "indication and population are written in Russian; the "
                                                       "original wording stays in the evidence quotes."}
        return out

    @staticmethod
    def _secondary_ids(registry_id: str, texts: list[str], given: list[str]) -> list[str]:
        """The record's secondary IDs plus those of a cited ClinicalTrials.gov record of its registry_id."""
        found = list(given)
        for text in texts:
            if not text.startswith(f"ClinicalTrials.gov {registry_id}"):
                continue
            m = re.search(r"^Secondary IDs: (.*)$", text, flags=re.M)
            for item in (m.group(1).split(";") if m else []):
                ident = item.split("(", 1)[0].strip()
                if ident and links.norm_id(ident) not in {links.norm_id(x) for x in found}:
                    found.append(ident)
        return found

    def get_records(self, record_ids: list[str]) -> dict:
        run_id = self._run()
        if self.store.current_step(run_id) == "search":
            raise GateError("get_records is available after the search step.")
        by_id = {t["record_id"]: t for t in self._targets(run_id)}
        return {"records": [by_id[r] for r in record_ids if r in by_id],
                "unknown": [r for r in record_ids if r not in by_id]}

    # ------------------------------------------------------------------ step: dedup
    def submit_clusters(self, task_id: str, clusters: list[ClusterIn],
                        link_decisions: list[LinkDecision] | None = None) -> dict:
        run_id = self._run()
        task = self._task_for_step(run_id, task_id, "dedup")
        issues = self._partition_issues(self._targets(run_id), [c.member_record_ids for c in clusters])
        issues += self._link_issues(task["payload"].get("link_proposals", []), link_decisions or [], clusters)
        if issues:
            return {"accepted": False, "errors": issues}
        ids = [f"U-{i:03d}" for i in range(1, len(clusters) + 1)]
        self.store.add_records(run_id, "cluster", "C", task_id,
                               [(uid, {"unique_id": uid, **c.model_dump()}) for uid, c in zip(ids, clusters)],
                               replace="all")
        merged = sum(1 for c in clusters if len(c.member_record_ids) > 1)
        if link_decisions:
            self.store.log(run_id, {"event": "link_decisions", "task_id": task_id,
                                    "decisions": [d.model_dump() for d in link_decisions]})
        return {"accepted": True, "unique_targets": len(ids), "merged_clusters": merged}

    @staticmethod
    def _link_issues(proposals: list[dict], decisions: list[LinkDecision], clusters: list[ClusterIn]) -> list[str]:
        """Every link proposal needs exactly one decision, and the grouping must follow it."""
        issues = []
        wanted = {links.decision_key(p["record_ids"]) for p in proposals}
        given: dict[tuple, LinkDecision] = {}
        for d in decisions:
            key = links.decision_key(d.record_ids)
            if key not in wanted:
                issues.append(f"link_decisions: {list(key)} is not a link proposal of this task.")
            elif key in given:
                issues.append(f"link_decisions: {list(key)} is decided more than once.")
            given[key] = d
        issues += [f"link_decisions: no decision for the link proposal {list(k)}: accept or reject it with a reason."
                   for k in sorted(wanted - given.keys())]
        cluster_of = {rid: i for i, c in enumerate(clusters) for rid in c.member_record_ids}
        for key, d in given.items():
            if key not in wanted:
                continue
            together = len({cluster_of.get(r) for r in key}) == 1
            if d.accepted and not together:
                issues.append(f"link_decisions: {list(key)} is accepted, but the records are in different clusters.")
            elif not d.accepted and together:
                issues.append(f"link_decisions: {list(key)} is rejected, but the records are in one cluster.")
        return issues

    # ------------------------------------------------------------------ step: context
    def _sourced_number_errors(self, run_id: str, label: str, values: list[float], sv) -> list[str]:
        """A sourced number: the quote must be in its source and state one of the values (same rule everywhere)."""
        err = self._quote_error(run_id, sv.source_id, sv.quote, label)
        if err:
            return [err]
        if not sv.is_assumption and not sources.value_in_quote(values, sv.quote):
            return [f"{label}: none of {values} is stated in the quote. Quote the text with the number, or, if the "
                    "value is derived or adjusted, set is_assumption: true and explain the derivation in note."]
        return []

    def _source_errors(self, run_id: str, items: list[tuple[str, str | None]]) -> list[str]:
        return [f"{label}: source {sid} is not in the server cache." for label, sid in items
                if sid and not self.store.source(run_id, sid)]

    @staticmethod
    def _funnel_errors(funnel) -> list[str]:
        """Unique node IDs, parents exist, no cycles."""
        errors, ids = [], [n.node_id for n in funnel]
        errors += [f"funnel: node_id '{i}' is used more than once." for i in sorted({i for i in ids if ids.count(i) > 1})]
        parents = {n.node_id: n.parent_id for n in funnel}
        errors += [f"funnel: node '{n.node_id}' has parent '{n.parent_id}', which is not a node."
                   for n in funnel if n.parent_id is not None and n.parent_id not in parents]
        for start in parents:
            seen, cur = set(), start
            while cur is not None and cur in parents:
                if cur in seen:
                    errors.append(f"funnel: the parents of node '{start}' form a cycle.")
                    break
                seen.add(cur)
                cur = parents[cur]
        if funnel and all(n.parent_id is not None for n in funnel) and not errors:
            errors.append("funnel: no root node (a node with parent_id null).")
        return errors

    def submit_context(self, task_id: str, context: MarketContextIn) -> dict:
        """Save the run's market context (one per run; resubmitting replaces it)."""
        run_id = self._run()
        self._task_for_step(run_id, task_id, "context")
        errors = self._funnel_errors(context.funnel)
        for n in context.funnel:
            errors += self._sourced_number_errors(run_id, f"funnel[{n.node_id}]", [n.value], n)
        g = context.guideline
        errors += self._source_errors(run_id, [("guideline", g.source_id)])
        for i, r in enumerate(g.recommended):
            err = self._quote_error(run_id, r.source_id, r.quote, f"guideline.recommended[{i}]")
            if err:
                errors.append(err)
        for i, d in enumerate(context.standard_of_care):
            errors += self._source_errors(run_id, [(f"standard_of_care[{i}].grls_source_id", d.grls_source_id)])
            if d.price_limit_rub is not None:
                err = self._quote_error(run_id, d.price_source_id, d.price_quote, f"standard_of_care[{i}].price")
                if err:
                    errors.append(err)
                elif not sources.value_in_quote([d.price_limit_rub], d.price_quote):
                    errors.append(f"standard_of_care[{i}].price: {d.price_limit_rub} is not stated in price_quote.")
        errors += self._source_errors(run_id, [("reimbursement", context.reimbursement.source_id)])
        errors += self._handoff_errors(run_id, context.handoff)
        if errors:
            return {"accepted": False, "errors": errors}
        warnings = []
        by_id = {n.node_id: n for n in context.funnel}
        for n in context.funnel:
            parent = by_id.get(n.parent_id) if n.parent_id else None
            if parent and parent.kind == n.kind and n.value > parent.value:
                warnings.append(f"funnel: node '{n.node_id}' ({n.value:g}) is larger than its parent "
                                f"'{parent.node_id}' ({parent.value:g}). Check the numbers or the structure.")
        rid = self.store.add_record(run_id, "context", "CX", task_id, "context", context.model_dump(), replace=True)
        return {"accepted": True, "record_id": rid, "funnel_nodes": len(context.funnel), "warnings": warnings}

    # ------------------------------------------------------------------ step: estimate
    def _market_errors(self, run_id: str, inputs: MarketInputs, not_estimated: bool) -> list[str]:
        errors = []
        values, _, kinds = self._nodes(run_id)
        for name, inp in inputs:
            if inp is None or isinstance(inp, str):
                continue
            if isinstance(inp, PopulationInput):  # a funnel node x share, or a typed value
                if inp.from_node:
                    ref = inp.from_node
                    want = "incidence" if name == "new_patients_per_year" else "prevalence"
                    if ref.node_id not in values:
                        errors.append(f"{name}: node '{ref.node_id}' is not in the market context funnel "
                                      f"(nodes: {sorted(values)}).")
                    elif kinds[ref.node_id] != want:
                        errors.append(f"{name}: node '{ref.node_id}' is of kind '{kinds[ref.node_id]}', "
                                      f"this input needs a '{want}' node.")
                    shares = [v for v in (ref.share_low, ref.share, ref.share_high) if v is not None]
                    errors += self._sourced_number_errors(run_id, f"{name}.from_node (share)", shares, ref)
                else:
                    if not not_estimated and not (inp.no_node_reason or "").strip():
                        errors.append(f"{name}: a typed value needs no_node_reason (why no funnel node of the market "
                                      "context fits), or market_not_estimated_reason if the market can't be "
                                      "estimated. Prefer from_node: {node_id, share}.")
                    v = inp.value
                    errors += self._sourced_number_errors(
                        run_id, f"{name}.value", [x for x in (v.low, v.base, v.high) if x is not None], v)
            else:
                errors += self._sourced_number_errors(
                    run_id, name, [x for x in (inp.low, inp.base, inp.high) if x is not None], inp)
        return errors

    def _market(self, run_id: str, inputs: MarketInputs) -> dict:
        values, labels, _ = self._nodes(run_id)
        return market.compute(inputs, values, labels)

    def submit_market(self, task_id: str, unique_id: str, inputs: MarketInputs,
                      market_not_estimated_reason: str | None = None) -> dict:
        """Save one candidate's market inputs and return the computed scenarios. submit_estimate uses them."""
        run_id = self._run()
        task = self._task_for_step(run_id, task_id, "estimate")
        if unique_id not in task["payload"]["unique_ids"]:
            return {"accepted": False, "errors": [f"{unique_id} is not assigned to {task_id}."]}
        reason = (market_not_estimated_reason or "").strip() or None
        errors = self._market_errors(run_id, inputs, bool(reason))
        if errors:
            return {"accepted": False, "errors": errors}
        computed = self._market(run_id, inputs)
        new_base = computed["populations"]["new_patients_per_year"]["base"]
        zeros = [f for f in MARKET_ZERO_FIELDS
                 if (new_base if f == "new_patients_per_year" else getattr(inputs, f).base) == 0]
        if zeros and not reason:
            errors.append(f"{', '.join(zeros)}: base is 0, so the market is not estimated. Give real values, or "
                          "give market_not_estimated_reason (why the market can't be estimated); the estimate "
                          "must then be 'deprioritize'.")
        if reason and not zeros:
            errors.append("market_not_estimated_reason is only for a market that is not estimated "
                          "(new_patients_per_year, price_rub or packs_per_month at 0). Remove it or set those to 0.")
        if errors:
            return {"accepted": False, "errors": errors}
        self.store.add_record(run_id, "market", "M", task_id, unique_id,
                              {"unique_id": unique_id, "market_inputs": inputs.model_dump(),
                               "market_not_estimated_reason": reason}, replace=True)
        out = {"accepted": True, "market": market.summary(computed)}
        if reason:
            out["note"] = "Market not estimated: the estimate for this candidate must be 'deprioritize'."
        return out

    def _sections(self, run_id: str, unique_id: str) -> dict[str, dict]:
        """Saved estimate sections of a candidate, by section name."""
        return {r["section"]: r for r in self.store.records(run_id, "estimate_section") if r["unique_id"] == unique_id}

    def _section_errors(self, run_id: str, section: str, data) -> list[str]:
        """Checks of one estimate section against the cache. `data` is a section model or the assembled estimate."""
        errors: list[str] = []
        if section == "cohort":
            g = data.guideline_ref
            errors += self._source_errors(run_id, [("guideline_ref", g.source_id if g else None)])
        elif section == "evidence":
            errors += self._evidence_errors(run_id, data.evidence)
            errors += [f"evidence[{i}]: give info_date (the date the information refers to: guideline version, "
                       "statistics year, price registration, publication) or info_date_unknown: true."
                       for i, ev in enumerate(data.evidence) if not ev.info_date and not ev.info_date_unknown]
            errors += self._source_errors(run_id, [(f"development_history[{i}]", h.source_id)
                                                   for i, h in enumerate(data.development_history)])
            for i, h in enumerate(data.development_history):
                src = self.store.source(run_id, h.source_id)
                if src and h.registry_id and not sources.quote_in_text(h.registry_id, src["text"]):
                    errors.append(f"development_history[{i}]: registry_id {h.registry_id} does not appear in "
                                  f"{h.source_id}.")
        elif section == "competition":
            refs = [(f"competitors[{i}]", c.source_id) for i, c in enumerate(data.competitors)]
            refs += [(f"russia_alternatives[{i}]", a.source_id) for i, a in enumerate(data.russia_alternatives)]
            errors += self._source_errors(run_id, refs)
        elif section == "product":
            refs = [("sponsor_russia", data.sponsor_russia.source_id), ("novelty", data.novelty.source_id)]
            refs += [("sponsor_portfolio_russia", sid) for sid in data.sponsor_portfolio_russia.source_ids]
            refs += [("russian_trials", sid) for sid in data.russian_trials.source_ids]
            if data.reimbursement:
                refs.append(("reimbursement", data.reimbursement.source_id))
            errors += self._source_errors(run_id, refs)
            ly = data.launch_year
            if ly:
                err = self._quote_error(run_id, ly.source_id, ly.quote, "launch_year")
                if err:
                    errors.append(err)
                elif not ly.is_assumption and not re.search(rf"(?<!\d){ly.value}(?!\d)", ly.quote):  # exact year
                    errors.append(f"launch_year: {ly.value} is not stated in the quote. Quote the text with the year, "
                                  "or set is_assumption: true and explain in note how the year was derived.")
        elif section == "decision":
            errors += self._handoff_errors(run_id, data.handoff)
            errors += self._watch_errors(data.recommendation, data.revisit_condition)
        return errors

    @staticmethod
    def _watch_errors(recommendation: str, revisit_condition: str) -> list[str]:
        """'watch' means a specific missing piece is expected at a known time: the revisit condition must name the
        event and its date or period (D48)."""
        if recommendation != "watch":
            return []
        text = revisit_condition.lower()
        errors = []
        if not any(w in text for w in WATCH_EVENTS):
            errors.append("recommendation 'watch' needs revisit_condition to name the awaited event (results of a "
                          "trial, a registration decision, a patent expiry, ...).")
        if not WATCH_PERIOD.search(revisit_condition):
            errors.append("recommendation 'watch' needs revisit_condition with a date or period: a year, a month or a "
                          "quarter when the event is expected (e.g. from the trial's completion date in the registry).")
        return errors

    @staticmethod
    def _deprioritize_error(unique_id: str, saved_market: dict | None, recommendation: str) -> list[str]:
        reason = (saved_market or {}).get("market_not_estimated_reason")
        if reason and recommendation != "deprioritize":
            return [f"The market of {unique_id} was not estimated ({reason}), so the recommendation must be "
                    "'deprioritize'. Estimate the market with submit_market or change the recommendation."]
        return []

    def submit_estimate_section(self, task_id: str, unique_id: str, section: str, data: dict) -> dict:
        """Save one section of a candidate's estimate (B8). Resubmitting a section replaces it and un-assembles
        the estimate, so submit_estimate must be called again."""
        run_id = self._run()
        task = self._task_for_step(run_id, task_id, "estimate")
        if unique_id not in task["payload"]["unique_ids"]:
            return {"accepted": False, "errors": [f"{unique_id} is not assigned to {task_id}."]}
        if section not in ESTIMATE_SECTIONS:
            return {"accepted": False, "errors": [f"Unknown section '{section}'. Sections: {list(ESTIMATE_SECTIONS)}."]}
        try:
            model = ESTIMATE_SECTIONS[section].model_validate(data)
        except ValidationError as e:
            return {"accepted": False, "errors": [f"{section}.{'.'.join(str(x) for x in err['loc'])}: {err['msg']}"
                                                  if err["loc"] else f"{section}: {err['msg']}" for err in e.errors()]}
        errors = self._section_errors(run_id, section, model)
        if section == "decision":
            errors += self._deprioritize_error(unique_id, self._by_unique(run_id, "market").get(unique_id),
                                               model.recommendation)
        if errors:
            return {"accepted": False, "errors": errors}
        self.store.add_record(run_id, "estimate_section", "ES", task_id, f"{unique_id}:{section}",
                              {"unique_id": unique_id, "section": section, "data": model.model_dump()}, replace=True)
        unassembled = self.store.supersede(run_id, "estimate", unique_id)
        missing = [s for s in ESTIMATE_SECTIONS if s not in self._sections(run_id, unique_id)]
        out = {"accepted": True, "unique_id": unique_id, "section": section, "sections_missing": missing,
               "next": (f"Submit the missing sections: {missing}." if missing else
                        "All sections saved: call submit_estimate(task_id, unique_id) to assemble and check the "
                        "estimate.")}
        if unassembled:
            out["note"] = "The assembled estimate was replaced by this change: call submit_estimate again."
        candidate = self._candidate_view(run_id, unique_id)
        lint = self._lint(run_id, language.estimate_texts(model.model_dump()), candidate, model.model_dump())
        if lint["count"]:
            out["language_warnings"] = lint
        return out

    def submit_estimate(self, task_id: str, unique_id: str) -> dict:
        """Assemble the saved sections and market inputs of one candidate, check the whole and store the estimate."""
        run_id = self._run()
        task = self._task_for_step(run_id, task_id, "estimate")
        if unique_id not in task["payload"]["unique_ids"]:
            return {"accepted": False, "errors": [f"{unique_id} is not assigned to {task_id}."]}
        saved = self._by_unique(run_id, "market").get(unique_id)
        errors = [] if saved else [f"No market inputs for {unique_id}: call submit_market first."]
        sections = self._sections(run_id, unique_id)
        missing = [s for s in ESTIMATE_SECTIONS if s not in sections]
        if missing:
            errors.append(f"Sections not submitted for {unique_id}: {missing}. Use submit_estimate_section.")
        if errors:
            return {"accepted": False, "errors": errors}
        merged = {"unique_id": unique_id}
        for name in ESTIMATE_SECTIONS:
            merged |= sections[name]["data"]
        estimate = EstimateIn.model_validate(merged)
        for name in ESTIMATE_SECTIONS:
            errors += self._section_errors(run_id, name, estimate)
        errors += self._deprioritize_error(unique_id, saved, estimate.recommendation)
        if errors:
            return {"accepted": False, "errors": errors}
        reason = saved.get("market_not_estimated_reason")
        inputs = MarketInputs.model_validate(saved["market_inputs"])
        data = {**estimate.model_dump(), "market_inputs": inputs.model_dump(), "market_not_estimated_reason": reason}
        if data["reimbursement"] is None:  # default: the run's market context
            ctx = self._context(run_id)
            data["reimbursement"] = ctx["reimbursement"] if ctx else None
            data["reimbursement_from_context"] = True
        data["market"] = self._market(run_id, inputs)
        rid = self.store.add_record(run_id, "estimate", "E", task_id, unique_id, data, replace=True)
        return {"accepted": True, "record_id": rid, "market": market.summary(data["market"])}

    # ------------------------------------------------------------------ step: verify
    def submit_verdict(self, task_id: str, verdict: VerdictIn) -> dict:
        run_id = self._run()
        task = self._task_for_step(run_id, task_id, "verify")
        if verdict.unique_id not in task["payload"]["unique_ids"]:
            return {"accepted": False, "errors": [f"{verdict.unique_id} is not assigned to {task_id}."]}
        estimate = self._by_unique(run_id, "estimate")[verdict.unique_id]
        failed = [c["check"] for c in self.completeness_checks(run_id, estimate,
                                                               self._candidate_view(run_id, verdict.unique_id))
                  if not c["passed"] and c["blocking"]]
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
                "pinned": any(m.get("pinned") for m in members),
                "indications": sorted({m["indication"] for m in members}),
                "phases": sorted({m["phase"] for m in members}),
                "countries": sorted({m["country"] or "GLOBAL" for m in members}),
                "recommendation": e["recommendation"], "main_reason": e["main_reason"], "main_risk": e["main_risk"],
                "novelty": e["novelty"]["novelty_class"], "sponsor_russia": e["sponsor_russia"]["status"],
                f"revenue_year{market.RANKING_YEAR}_base_rub": market.ranking_revenue(e["market"]),
                "market_not_estimated_reason": e.get("market_not_estimated_reason"),
                "assumption_inputs": e["market"]["assumption_inputs"], "data_gaps": len(e["data_gaps"]),
                "verdict": v.get("status"), "verdict_missing": v.get("missing", []),
            })
        return {"candidates": rows, "company_profile": self._company_view(run_id),
                "note": f"Revenue: base scenario, year {market.RANKING_YEAR} after launch (the monthly model's "
                        "uptake ramp is usually over by then)."}

    def submit_release(self, items: list[ReleaseItem]) -> dict:
        run_id = self._run()
        self.store.require_step(run_id, "final")
        estimates = self._by_unique(run_id, "estimate")
        verdicts = self._by_unique(run_id, "verdict")
        errors = []
        incomplete = {i.unique_id for i in items if verdicts.get(i.unique_id, {}).get("status") == "incomplete"}
        if not 1 <= len(items) <= 5:
            errors.append("A release has 1 to 5 candidates (3-5 when enough events exist).")
        ranks = sorted(i.rank for i in items)
        if ranks != list(range(1, len(items) + 1)):
            errors.append("Ranks must be 1..N without gaps or repeats.")
        for it in items:
            if it.unique_id not in estimates:
                errors.append(f"{it.unique_id} has no estimate.")
            elif it.unique_id in incomplete and not it.accept_incomplete_reason:
                errors.append(f"{it.unique_id} has an incomplete dossier: give accept_incomplete_reason "
                              "or pick another candidate.")
            if it.unique_id in incomplete and not it.rank_over_complete_reason and any(
                    o.rank > it.rank and o.unique_id not in incomplete and o.unique_id in estimates for o in items):
                errors.append(f"{it.unique_id} has an incomplete dossier but ranks above a complete one: give "
                              "rank_over_complete_reason (why it matters more) or rank complete dossiers first.")
        if errors:
            return {"accepted": False, "errors": errors}
        self.store.add_records(run_id, "release", "RL", None, [(it.unique_id, it.model_dump()) for it in items],
                               replace="all")
        out = {"accepted": True, "items": len(items), "next": "Call complete_step('final', decision)."}
        if len(incomplete) * 2 > len(items):
            out["warning"] = (f"{len(incomplete)} of {len(items)} released dossiers are incomplete: the release "
                              "starts with a warning paragraph.")
        return out

    def _release_artifact(self, run_id: str, release: list[dict]) -> dict:
        estimates = self._by_unique(run_id, "estimate")
        verdicts = self._by_unique(run_id, "verdict")
        items = []
        for r in sorted(release, key=lambda x: x["rank"]):
            uid = r["unique_id"]
            cand = self._candidate_view(run_id, uid)
            est = estimates.get(uid, {})
            src_ids = {ev["source_id"] for ev in est.get("evidence", [])}
            src_ids |= {h["source_id"] for h in est.get("development_history", [])}
            for key in ("sponsor_russia", "novelty", "reimbursement"):
                if (est.get(key) or {}).get("source_id"):
                    src_ids.add(est[key]["source_id"])
            for key in ("sponsor_portfolio_russia", "russian_trials"):
                src_ids |= set((est.get(key) or {}).get("source_ids", []))
            for rec in cand["records"]:
                src_ids |= {ev["source_id"] for ev in rec["evidence"]}
            items.append({"selection": r, "candidate": cand, "estimate": est, "verdict": verdicts.get(uid),
                          "sources": [self.store.source(run_id, s) | {"text": None} for s in sorted(src_ids)]})
        context = self._context(run_id)
        ctx_sources = []
        if context:
            ids = {n["source_id"] for n in context["funnel"] if n.get("source_id")}
            ids |= {context["guideline"]["source_id"]} - {None}
            ctx_sources = [self.store.source(run_id, s) | {"text": None} for s in sorted(ids)]
        return {"run_id": run_id, "context": context, "context_sources": ctx_sources, "items": items,
                "company_profile": self.store.spec(run_id).get("company_profile")}
