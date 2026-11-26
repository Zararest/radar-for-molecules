"""End-to-end run through the engine with a fake cached source (no network)."""

import json
from pathlib import Path

import pytest

from radar_mcp.config import load_config
from radar_mcp.engine import GateError, Radar
from radar_mcp.schemas import (
    ClusterIn, EstimateIn, MarketInputs, ReleaseItem, RunSpec, SearchTaskIn, TargetRecordIn, VerdictIn,
)

SOURCE_TEXT = (
    "ClinicalTrials.gov NCT01234567\nTitle: Study of XYZ-101 in metastatic castration-resistant prostate cancer\n"
    "Phases: PHASE2\nLast update posted: 2026-10-01\nSponsor: Example Bio"
)


def _inp(base):
    return {"base": base, "is_assumption": True, "note": "test assumption"}


@pytest.fixture
def radar(tmp_path):
    domain = tmp_path / "domain" / "pharma"
    domain.mkdir(parents=True)
    (domain / "common.md").write_text("common rules", encoding="utf-8")
    (domain / "search.md").write_text("search rules", encoding="utf-8")
    config = load_config(Path(__file__).resolve().parents[1] / "radar.toml")
    return Radar(tmp_path / "runs", tmp_path / "domain", config)


def _record(source_id, **over):
    data = dict(
        drug_name="XYZ-101", drug_codes=["XYZ-101"], sponsor="Example Bio", modality="small_molecule",
        indication="mCRPC", population="metastatic castration-resistant", phase="II",
        event_type="trial_registered", event_date="2026-10-01", country="US",
        registry="ClinicalTrials.gov", registry_id="NCT01234567",
        summary="Oral small molecule tested in mCRPC after prior therapy.",
        evidence=[{"claim": "Phase 2 study in mCRPC", "source_id": source_id,
                   "quote": "XYZ-101 in metastatic castration-resistant prostate cancer"}],
        reasoning="Matches the run target (prostate cancer).",
        handoff={"notes": "Phase 2 trial record; results not yet posted.",
                 "useful_sources": [{"source_id": source_id, "contains": "trial design and arms"}]},
    )
    data.update(over)
    return TargetRecordIn.model_validate(data)


MARKET = {"eligible_patients": _inp(1000), "access_share": _inp(0.6), "prescription_share": _inp(0.2),
          "treatment_months": _inp(6), "packs_per_month": _inp(1), "price_rub": _inp(40000)}


def _estimate(uid, source_id):
    return EstimateIn.model_validate(dict(
        unique_id=uid,
        cohort={"disease_state": "mCRPC", "prior_therapy": "after ARPI", "criteria": "no biomarker selection"},
        regimen="oral daily", clinical_evidence="phase 2 ongoing", comparability="no comparator yet",
        patents_rights="unknown", recommendation="watch", main_reason="early data only",
        main_risk="phase 2 may fail", revisit_condition="phase 2 readout",
        evidence=[{"claim": "Phase 2", "source_id": source_id, "quote": "Phases: PHASE2"}],
        reasoning="test estimate reasoning",
        data_gaps=["all market inputs are assumptions"],
        handoff={"notes": "Every market input is an assumption; check Russian epidemiology first."},
    ))


def test_full_run_and_gates(radar):
    radar.start_run(RunSpec(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US", "JP"]))
    # Steps must run in order
    with pytest.raises(GateError):
        radar.create_tasks("dedup")

    t_us, t_jp = radar.create_tasks("search", [SearchTaskIn(country="US", focus="ctgov"),
                                               SearchTaskIn(country="JP", focus="jrct")])["task_ids"]
    sid = radar.store.add_source(radar.store.active_run(), "https://clinicaltrials.gov/study/NCT01234567",
                                 "XYZ-101", "ctgov", SOURCE_TEXT)

    # Script checks reject bad records
    bad_quote = _record(sid, evidence=[{"claim": "x" * 6, "source_id": sid, "quote": "this text is not there"}])
    assert radar.add_target_record(t_us, bad_quote)["accepted"] is False
    assert radar.add_target_record(t_us, _record(sid, event_date="2026-01-01"))["accepted"] is False
    assert radar.add_target_record(t_us, _record(sid, registry_id="NCT07654321"))["accepted"] is False
    assert radar.add_target_record(t_us, _record(sid, country="JP"))["accepted"] is False

    r1 = radar.add_target_record(t_us, _record(sid))
    r2 = radar.add_target_record(t_us, _record(sid, event_type="recruitment_started"))
    assert r1["accepted"] and r2["accepted"]

    # Gate fails while a task is open
    gate = radar.complete_step("search", "Search finished for both countries, JP empty.")
    assert gate["passed"] is False and any(t_jp in i for i in gate["issues"])
    radar.complete_task(t_us, "Found 2 events for XYZ-101")
    radar.complete_task(t_jp, "No events found in JP for the period")
    assert radar.complete_step("search", "Search finished for both countries, JP empty.")["passed"]

    # Dedup: partition must cover every record exactly once
    (t_dd,) = radar.create_tasks("dedup")["task_ids"]
    assert radar.submit_clusters(t_dd, [ClusterIn(member_record_ids=[r1["record_id"]], canonical_name="XYZ-101",
                                                  rationale="only one")])["accepted"] is False
    ok = radar.submit_clusters(t_dd, [ClusterIn(member_record_ids=[r1["record_id"], r2["record_id"]],
                                                canonical_name="XYZ-101", rationale="same drug, same trial")])
    assert ok == {"accepted": True, "unique_targets": 1, "merged_clusters": 1}
    radar.complete_task(t_dd, "Merged two events of one trial")
    assert radar.complete_step("dedup", "Two events of the same trial merged into one target.")["passed"]

    # Estimate: server computes the market
    (t_es,) = radar.create_tasks("estimate")["task_ids"]
    task = radar.get_task(t_es)
    assert task["input"]["items"] == [{"unique_id": "U-001", "name": "XYZ-101"}]
    item = radar.get_item(t_es, "U-001")
    assert item["candidate"]["records"][0]["handoff"]["useful_sources"][0]["source_id"] == sid
    assert item["sources_from_search"][0]["source_id"] == sid
    with pytest.raises(GateError):
        radar.get_item(t_es, "U-999")
    assert radar.submit_estimate(t_es, _estimate("U-001", sid))["accepted"] is False  # market inputs first
    assert radar.submit_market(t_es, "U-001", MarketInputs.model_validate(MARKET))["accepted"]
    res = radar.submit_estimate(t_es, _estimate("U-001", sid))
    assert res["market"]["scenarios"]["base"]["revenue_rub"] == 28_800_000
    assert radar.submit_estimate(t_es, _estimate("U-999", sid))["accepted"] is False
    radar.complete_task(t_es, "Estimated U-001")
    assert radar.complete_step("estimate", "All unique targets estimated (1 of 1).")["passed"]

    # Verify = completeness: verifier doesn't see the estimator's reasoning; automatic checks pass
    (t_vf,) = radar.create_tasks("verify")["task_ids"]
    item = radar.get_item(t_vf, "U-001")
    assert "reasoning" not in item["estimate"]
    assert all(c["passed"] for c in item["automatic_checks"]), item["automatic_checks"]
    with pytest.raises(ValueError):  # a missing item can't be 'complete'
        VerdictIn(unique_id="U-001", status="complete", checklist=[{"item": "cohort", "result": "missing"}])
    with pytest.raises(ValueError):  # 'incomplete' must say what is missing
        VerdictIn(unique_id="U-001", status="incomplete", checklist=[{"item": "cohort", "result": "unclear"}])
    radar.submit_verdict(t_vf, VerdictIn(unique_id="U-001", status="incomplete",
                                         checklist=[{"item": "candidate identified", "result": "present"},
                                                    {"item": "price source", "result": "missing"}],
                                         missing=["price per pack has no source"]))
    radar.complete_task(t_vf, "Checked U-001")
    assert radar.complete_step("verify", "One dossier checked: incomplete, price has no source.")["passed"]

    # Final: an incomplete dossier needs an explicit reason
    assert radar.submit_release([ReleaseItem(unique_id="U-001", rank=1,
                                             selection_rationale="only candidate")])["accepted"] is False
    assert radar.submit_release([ReleaseItem(unique_id="U-001", rank=1, selection_rationale="only candidate",
                                             accept_incomplete_reason="POC test")])["accepted"]
    final = radar.complete_step("final", "Released the single candidate for the test.")
    assert final["passed"] and final["next_step"] == "done"

    run_dir = radar.store.run_dir(radar.store.active_run())
    for name in ("run_spec.json", "all_targets.json", "unique_targets.json", "estimated_targets.json",
                 "verified_targets.json", "release.json", "release.md"):
        assert (run_dir / "artifacts" / name).exists(), name
    md = (run_dir / "artifacts" / "release.md").read_text(encoding="utf-8")
    assert "XYZ-101" in md and "28 800 000 ₽" in md
    steps = [json.loads(line) for line in (run_dir / "log.jsonl").read_text().splitlines()]
    assert [s["step"] for s in steps if s["event"] == "step_completed"] == [
        "intake", "search", "dedup", "estimate", "verify", "final"]


def test_profile_limits_and_call_counting(radar):
    start = radar.start_run(RunSpec(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25",
                                    countries=["US"], profile="test"))
    assert start["profile"] == "test" and start["search_limits"]["max_agents"] == 3

    # More slices than the profile's max_agents are refused
    with pytest.raises(GateError):
        radar.create_tasks("search", [SearchTaskIn(country="US", focus=f"slice {i}") for i in range(4)])

    res = radar.create_tasks("search", [SearchTaskIn(country="US", focus="trials")])
    assert res["spawn"] == {"agent": "radar-search", "model": "sonnet", "tier": "medium", "effort": "medium"}
    (task_id,) = res["task_ids"]
    task = radar.get_task(task_id)
    assert task["max_records"] == 2 and "budget" not in task

    # Records per agent come from the profile (2 in 'test')
    sid = radar.store.add_source(radar.store.active_run(), "https://clinicaltrials.gov/study/NCT01234567",
                                 "XYZ-101", "ctgov", SOURCE_TEXT)
    assert radar.add_target_record(task_id, _record(sid))["accepted"]
    assert radar.add_target_record(task_id, _record(sid))["accepted"]
    assert radar.add_target_record(task_id, _record(sid))["accepted"] is False

    # Research calls are counted for the report, never refused
    for _ in range(100):
        radar.count_call(task_id)
    assert radar.store.task(radar.store.active_run(), task_id)["tool_calls"] == 100


def test_unknown_profile_and_too_few_search_agents(radar):
    with pytest.raises(GateError, match="Unknown profile"):
        radar.start_run(RunSpec(target="x" * 5, period_from="2026-09-01", period_to="2026-11-25",
                                countries=["US"], profile="nope"))
    radar.config.profiles["test"].search.max_agents = 1
    with pytest.raises(GateError, match="countries"):
        radar.start_run(RunSpec(target="x" * 5, period_from="2026-09-01", period_to="2026-11-25",
                                countries=["US", "JP"], profile="test"))


def test_estimate_tasks_respect_max_agents(radar):
    limits = radar.config.profiles["test"].estimate
    limits.max_agents, limits.candidates_per_agent = 2, 2
    radar.start_run(RunSpec(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US"]))
    run_id = radar.store.active_run()
    # Simulate a finished dedup with 5 candidates
    for i in range(1, 6):
        radar.store.add_record(run_id, "cluster", "C", None, f"U-00{i}",
                               {"unique_id": f"U-00{i}", "member_record_ids": [], "canonical_name": "x",
                                "aliases": [], "rationale": "test"})
    radar.store.db.execute("UPDATE runs SET current_step='estimate' WHERE run_id=?", (run_id,))
    res = radar.create_tasks("estimate")
    assert len(res["task_ids"]) == 2 and res["warnings"]  # 5 candidates over 2 agents -> 3 per agent
    assert res["spawn"]["model"] == "sonnet"


def test_only_research_calls_are_counted():
    from radar_mcp.engine import NOT_COUNTED_TOOLS
    assert {"add_target_record", "submit_clusters", "submit_market", "submit_estimate", "submit_verdict",
            "get_task", "get_item", "complete_task"} <= NOT_COUNTED_TOOLS


def test_complete_verdict_refused_when_automatic_check_fails(radar):
    radar.start_run(RunSpec(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US"]))
    run_id = radar.store.active_run()
    (t,) = radar.create_tasks("search", [SearchTaskIn(country="US", focus="trials")])["task_ids"]
    sid = radar.store.add_source(run_id, "https://clinicaltrials.gov/study/NCT01234567", "XYZ-101", "ctgov",
                                 SOURCE_TEXT)
    rid = radar.add_target_record(t, _record(sid))["record_id"]
    radar.complete_task(t, "one record found")
    radar.complete_step("search", "Search done for the test candidate.")
    (t,) = radar.create_tasks("dedup")["task_ids"]
    radar.submit_clusters(t, [ClusterIn(member_record_ids=[rid], canonical_name="XYZ-101", rationale="single")])
    radar.complete_task(t, "one cluster made")
    radar.complete_step("dedup", "Single record, single candidate.")
    (t,) = radar.create_tasks("estimate")["task_ids"]
    est = _estimate("U-001", sid).model_copy(update={"data_gaps": []})  # assumptions but no gaps listed
    radar.submit_market(t, "U-001", MarketInputs.model_validate(MARKET))
    radar.submit_estimate(t, est)
    radar.complete_task(t, "estimated U-001")
    radar.complete_step("estimate", "Estimated the single candidate.")
    (t,) = radar.create_tasks("verify")["task_ids"]
    checks = {c["check"]: c["passed"] for c in radar.get_item(t, "U-001")["automatic_checks"]}
    assert checks["assumptions are reflected in data_gaps"] is False
    res = radar.submit_verdict(t, VerdictIn(unique_id="U-001", status="complete",
                                            checklist=[{"item": "all", "result": "present"}]))
    assert res["accepted"] is False


def test_market_value_must_be_stated_in_its_quote(radar):
    radar.start_run(RunSpec(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US"]))
    run_id = radar.store.active_run()
    radar.store.add_record(run_id, "cluster", "C", None, "U-001",
                           {"unique_id": "U-001", "member_record_ids": [], "canonical_name": "x",
                            "aliases": [], "rationale": "test"})
    radar.store.db.execute("UPDATE runs SET current_step='estimate' WHERE run_id=?", (run_id,))
    (t,) = radar.create_tasks("estimate")["task_ids"]
    # Run 2: the page text had a line break inside "18,1%"
    sid = radar.store.add_source(run_id, "https://example.org/stats", "stats", "web",
                                 "Всего выявлено 59 405 случаев, 1\n8,1% пациентов получили диагноз на IV стадии.")

    def market(**over):
        return MarketInputs.model_validate({**MARKET, **over})

    def sourced(value, quote):
        return {"base": value, "is_assumption": False, "source_id": sid, "quote": quote}

    res = radar.submit_market(t, "U-001", market(access_share=sourced(0.181, "8,1% пациентов")))
    assert res["accepted"] is False and "none of low/base/high" in res["errors"][0]
    assert radar.submit_market(t, "U-001", market(access_share=sourced(0.181, "18,1% пациентов")))["accepted"]
    assert radar.submit_market(t, "U-001", market(eligible_patients=sourced(59405, "выявлено 59 405 случаев")))[
        "accepted"]
    derived = sourced(10752, "выявлено 59 405 случаев")  # 59 405 x 18.1 %: derived, so an assumption
    assert radar.submit_market(t, "U-001", market(eligible_patients=derived))["accepted"] is False


def test_numbers_in_quote():
    from radar_mcp.sources import value_in_quote
    assert value_in_quote([40000], "цена 40 000 ₽ за упаковку")
    assert value_in_quote([1_200_000], "около 1,2 млн пациентов")
    assert value_in_quote([59405], "59,405 new cases")
    assert value_in_quote([0.2], "20%")
    assert not value_in_quote([0.181], "8,1%")
