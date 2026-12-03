"""MCP binding: exposes the engine as tools and logs every call to the run log."""

from __future__ import annotations

import functools
import json
import os
import sys
import time
import traceback
from pathlib import Path

from mcp.server.mcpserver import Context, MCPServer

from . import adapters
from .config import load_config
from .engine import NOT_COUNTED_TOOLS, GateError, Radar
from .schemas import ClusterIn, EstimateIn, MarketInputs, ReleaseItem, RunSpec, SearchTaskIn, TargetRecordIn, VerdictIn

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUNS_DIR = Path(os.environ.get("RADAR_RUNS_DIR", PROJECT_ROOT / "runs"))
DOMAIN_DIR = Path(os.environ.get("RADAR_DOMAIN_DIR", PROJECT_ROOT / "domain"))
CONFIG_PATH = Path(os.environ.get("RADAR_CONFIG", PROJECT_ROOT / "radar.toml"))

mcp = MCPServer("radar")
radar = Radar(RUNS_DIR, DOMAIN_DIR, load_config(CONFIG_PATH), PROJECT_ROOT)


def _short(obj, limit: int = 3000) -> str:
    text = json.dumps(obj, ensure_ascii=False, default=lambda o: o.model_dump() if hasattr(o, "model_dump") else str(o))
    return text if len(text) <= limit else text[:limit] + f"...(+{len(text) - limit} chars)"


def logged(fn):
    """Count research calls per task, then log the call (arguments, outcome, duration) to log.jsonl."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        started = time.monotonic()
        try:
            if kwargs.get("task_id") and fn.__name__ not in NOT_COUNTED_TOOLS:
                radar.count_call(kwargs["task_id"])
            result = fn(*args, **kwargs)
            ok = not (isinstance(result, dict) and result.get("accepted") is False)
        except GateError as e:
            result, ok = {"error": str(e)}, False
        except Exception as e:  # surfaced to the agent and logged, never swallowed silently
            result, ok = {"error": f"{type(e).__name__}: {e}"}, False
            radar.store.log(radar.store.active_run(), {"event": "tool_exception", "tool": fn.__name__,
                                                        "trace": traceback.format_exc()[-2000:]})
        radar.store.log(radar.store.active_run(), {
            "event": "tool_call", "tool": fn.__name__, "task_id": kwargs.get("task_id"), "ok": ok,
            "seconds": round(time.monotonic() - started, 2),
            "args": _short({k: v for k, v in kwargs.items() if k != "ctx"}), "result": _short(result),
        })
        return result

    return wrapper


def tool(fn):
    return mcp.tool()(logged(fn))


# ----------------------------------------------------------------- main worker
def _client_name(ctx: Context) -> str | None:
    """The MCP client's name from the initialize handshake (clientInfo), if the client sent one."""
    try:
        params = ctx.session.client_params
        return params.client_info.name if params else None
    except Exception:  # no session (direct call) or an SDK change: the name is optional
        return None


@tool
def start_run(spec: RunSpec, ctx: Context) -> dict:
    """[main worker] Start a new run from the validated input (target, period, countries, comments, profile,
    harness). Completes the intake step and opens the search step.
    First checks the harness's subagent files: if they had to be (re)generated, the run does not start and the
    result has restart_required: true. Restart the session, then call start_run again."""
    return radar.start_run(spec, client=_client_name(ctx))


@tool
def prepare_harness(harness: str, profile: str | None = None) -> dict:
    """[main worker / setup] Generate the subagent files for a harness (e.g. codex) from adapters/agents/ and
    radar.toml. restart_required: true means files were written and the session must be restarted."""
    return radar.prepare_harness(harness, profile)


@tool
def list_profiles() -> dict:
    """[main worker] Run profiles from radar.toml: per step, max agents, work per agent, model tier, effort
    Show the descriptions to the user when choosing a profile."""
    return radar.list_profiles()


@tool
def run_status() -> dict:
    """[main worker] Current step, step decisions, task statuses and counts. Contains no record contents."""
    return radar.status()


@tool
def create_tasks(step: str, tasks: list[SearchTaskIn] | None = None) -> dict:
    """[main worker] Create agent tasks for the current step, within the run profile's limits.
    search: pass `tasks` (one search slice per agent, at most max_agents; every country covered).
    dedup / estimate / verify: tasks are created automatically.
    Returns task_ids and `spawn`: the agent, model and effort to spawn each subagent with."""
    return radar.create_tasks(step, tasks)


@tool
def complete_step(step: str, decision: str) -> dict:
    """[main worker] Close the current step. Runs the gate checks; on success freezes the step artifact
    and opens the next step. `decision` = what was done at this step and why (logged)."""
    return radar.complete_step(step, decision)


@tool
def get_final_candidates() -> dict:
    """[main worker, final step] Compact table of estimated and verified candidates for selection."""
    return radar.get_final_candidates()


@tool
def submit_release(items: list[ReleaseItem]) -> dict:
    """[main worker, final step] Submit the selected candidates (1-5, ranked) with a rationale for each."""
    return radar.submit_release(items)


# ----------------------------------------------------------------- subagents
@tool
def get_task(task_id: str, agent_model: str) -> dict:
    """[subagent] Get your task: instructions (brief), input data, exact output schema and allowed tools.
    Call this first. agent_model = the name or ID of the model you run on, as you know it."""
    return radar.get_task(task_id, agent_model)


@tool
def get_item(task_id: str, unique_id: str) -> dict:
    """[estimate, verify] Full data for one candidate of your task: found records with their handoff notes,
    and for verify also the estimate and the automatic completeness checks."""
    return radar.get_item(task_id, unique_id)


@tool
def complete_task(task_id: str, summary: str) -> dict:
    """[subagent] Mark your task as finished. `summary` = what you did, what you could not do, and why."""
    return radar.complete_task(task_id, summary)


@tool
def ctgov_search(task_id: str, condition: str, intervention: str = "",
                 phases: list[str] | None = None, max_results: int = 20) -> dict:
    """[search] Search ClinicalTrials.gov within your slice (country and period are taken from the task).
    phases: values like EARLY_PHASE1, PHASE1, PHASE2, PHASE3. Every returned study is cached as a source."""
    return radar.ctgov_search(task_id, condition, intervention, phases, max_results)


@tool
def fetch_source(task_id: str, url: str) -> dict:
    """Download a web page into the server's source cache and get its source_id.
    Only cached sources can be cited."""
    return radar.fetch_source(url)


@tool
def read_source(task_id: str, source_id: str, start: int = 0, length: int = 6000) -> dict:
    """Read part of a cached source's text."""
    return radar.read_source(source_id, start, length)


@tool
def find_in_source(task_id: str, source_id: str, keyword: str, context_chars: int = 300) -> dict:
    """Find a keyword in a cached source and return snippets around it (use them for exact quotes)."""
    return radar.find_in_source(source_id, keyword, context_chars)


@tool
def add_target_record(task_id: str, record: TargetRecordIn) -> dict:
    """[search] Add one finding to all_targets. It is validated against the schema; every quote must
    appear in its cached source. On rejection, fix the listed errors and resubmit."""
    return radar.add_target_record(task_id, record)


@tool
def get_records(task_id: str, record_ids: list[str]) -> dict:
    """Get full target records by ID (available after the search step)."""
    return radar.get_records(record_ids)


@tool
def submit_clusters(task_id: str, clusters: list[ClusterIn]) -> dict:
    """[dedup] Submit the grouping of ALL target records: every record in exactly one cluster.
    A cluster with several records = one candidate. Resubmitting replaces the previous grouping."""
    return radar.submit_clusters(task_id, clusters)


@tool
def submit_market(task_id: str, unique_id: str, inputs: MarketInputs,
                  market_not_estimated_reason: str | None = None) -> dict:
    """[estimate] Save the market inputs of one candidate and return the demand/revenue calculation
    (low/base/high). A sourced value must be stated in its quote. Resubmitting replaces the inputs.
    eligible_patients, price_rub or packs_per_month at 0 is refused unless market_not_estimated_reason says why
    the market can't be estimated; the estimate must then be 'deprioritize'."""
    return radar.submit_market(task_id, unique_id, inputs, market_not_estimated_reason)


@tool
def submit_estimate(task_id: str, estimate: EstimateIn) -> dict:
    """[estimate] Submit the estimate for one unique target (call submit_market for it first).
    The server computes the market numbers from the saved inputs. Resubmitting replaces the estimate."""
    return radar.submit_estimate(task_id, estimate)


@tool
def submit_verdict(task_id: str, verdict: VerdictIn) -> dict:
    """[verify] Submit the completeness verdict for one candidate: is all information present and checkable?
    Any checklist item missing/unclear, or a failed automatic check, requires status 'incomplete'."""
    return radar.submit_verdict(task_id, verdict)


def main() -> None:
    """Default: the stdio MCP server. `radar-mcp adapters --harness <name> [--check]` generates adapter files."""
    if len(sys.argv) > 1 and sys.argv[1] == "adapters":
        sys.exit(adapters.cli(sys.argv[2:], PROJECT_ROOT, CONFIG_PATH))
    mcp.run()


if __name__ == "__main__":
    main()
