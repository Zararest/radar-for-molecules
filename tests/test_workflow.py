"""End-to-end run through the engine with a fake cached source (no network)."""

import json

import pytest

from radar_mcp.engine import GateError, Radar
from radar_mcp.schemas import (
    ClusterIn, EstimateIn, ReleaseItem, RunSpec, SearchTaskIn, TargetRecordIn, VerdictIn,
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
    return Radar(tmp_path / "runs", tmp_path / "domain")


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
    )
    data.update(over)
    return TargetRecordIn.model_validate(data)


def _estimate(uid, source_id):
    return EstimateIn.model_validate(dict(
        unique_id=uid,
        cohort={"disease_state": "mCRPC", "prior_therapy": "after ARPI", "criteria": "none"},
        regimen="oral daily", clinical_evidence="phase 2 ongoing", comparability="no comparator yet",
        market_inputs={"eligible_patients": _inp(1000), "access_share": _inp(0.6), "prescription_share": _inp(0.2),
                       "treatment_months": _inp(6), "packs_per_month": _inp(1), "price_rub": _inp(40000)},
        patents_rights="unknown", recommendation="watch", main_reason="early data only",
        main_risk="phase 2 may fail", revisit_condition="phase 2 readout",
        evidence=[{"claim": "Phase 2", "source_id": source_id, "quote": "Phases: PHASE2"}],
        reasoning="test estimate reasoning",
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
    assert task["input"]["candidates"][0]["unique_id"] == "U-001"
    res = radar.submit_estimate(t_es, _estimate("U-001", sid))
    assert res["market"]["scenarios"]["base"]["revenue_rub"] == 28_800_000
    assert radar.submit_estimate(t_es, _estimate("U-999", sid))["accepted"] is False
    radar.complete_task(t_es, "Estimated U-001")
    assert radar.complete_step("estimate", "All unique targets estimated (1 of 1).")["passed"]

    # Verify: verifier does not see the estimator's reasoning; auto checks pass
    (t_vf,) = radar.create_tasks("verify")["task_ids"]
    item = radar.get_task(t_vf)["input"]["items"][0]
    assert "reasoning" not in item["estimate"]
    assert all(c["passed"] for c in item["automatic_checks"])
    with pytest.raises(ValueError):
        VerdictIn(unique_id="U-001", status="confirmed",
                  checks=[{"target": "phase", "result": "contradicted"}])
    radar.submit_verdict(t_vf, VerdictIn(unique_id="U-001", status="flagged", issues=["price is an assumption"],
                                         checks=[{"target": "phase", "result": "reproduced", "source_id": sid,
                                                  "quote": "Phases: PHASE2"},
                                                 {"target": "price", "result": "not_reproduced"}]))
    radar.complete_task(t_vf, "Verified U-001")
    assert radar.complete_step("verify", "One target verified, flagged for assumed price.")["passed"]

    # Final: flagged candidate needs an explicit reason
    assert radar.submit_release([ReleaseItem(unique_id="U-001", rank=1,
                                             selection_rationale="only candidate")])["accepted"] is False
    assert radar.submit_release([ReleaseItem(unique_id="U-001", rank=1, selection_rationale="only candidate",
                                             accept_flag_reason="POC test")])["accepted"]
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
