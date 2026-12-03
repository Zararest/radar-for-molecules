"""End-to-end run through the engine with a fake cached source (no network)."""

import json
from pathlib import Path

import pytest

from radar_mcp.config import load_config
from radar_mcp.engine import GateError, Radar
from radar_mcp.schemas import (
    ESTIMATE_SECTIONS, ClusterIn, EstimateIn, LinkDecision, MarketContextIn, MarketInputs, ReleaseItem, RunSpec, SearchTaskIn, TargetRecordIn,
    VerdictIn,
)

SOURCE_TEXT = (
    "ClinicalTrials.gov NCT01234567\nTitle: Study of XYZ-101 in metastatic castration-resistant prostate cancer\n"
    "Phases: PHASE2\nLast update posted: 2026-10-01\nSponsor: Example Bio"
)
CONTEXT_TEXT = (
    "Эпидемиология. В 2025 году выявлено 1000 новых случаев; всего на учёте 5 000 пациентов.\n"
    "Лечение. Пациентам после первой линии рекомендуется назначение препарата ABC.\n"
    "Препарат ABC включён в перечень ЖНВЛП. Предельная цена руб. без НДС: 40000,00"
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
        event_type="trial_registered", event_date="2026-10-01", date_kind="first_posted", country="US",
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


MARKET = {"new_patients_per_year": {"from_node": {"node_id": "inc", "share": 1.0, "is_assumption": True,
                                                  "note": "all new patients fit the candidate's cohort"}},
          "access_share": _inp(0.6), "peak_prescription_share": _inp(0.2), "months_to_peak": _inp(0),
          "course_model": "fixed", "course_months": _inp(6), "packs_per_month": _inp(1), "price_rub": _inp(40000)}


def _context_data(sid, **over):
    data = dict(
        disease="mCRPC after first line",
        funnel=[
            {"node_id": "prev", "label": "Все пациенты на учёте", "value": 5000, "kind": "prevalence",
             "is_assumption": False, "source_id": sid, "quote": "всего на учёте 5 000 пациентов", "info_date": "2025"},
            {"node_id": "inc", "label": "Новые случаи в год", "value": 1000, "kind": "incidence",
             "is_assumption": False, "source_id": sid, "quote": "выявлено 1000 новых случаев", "info_date": "2025"},
            {"node_id": "inc2", "label": "Новые случаи, вторая линия", "value": 400, "kind": "incidence",
             "parent_id": "inc", "is_assumption": True, "note": "40 % reach the second line (assumption)"},
        ],
        guideline={"found": True, "clinrec_id": "1_1", "title": "Рак предстательной железы", "version": "1",
                   "date": "2025-01-01", "source_id": sid,
                   "recommended": [{"line": "2", "goal": "лечение", "therapies": "ABC", "source_id": sid,
                                    "quote": "рекомендуется назначение препарата ABC"}]},
        standard_of_care=[{"inn": "ABC", "role": "2 линия, лечение", "grls_status": "registered",
                           "grls_source_id": sid, "price_limit_rub": 40000, "price_source_id": sid,
                           "price_quote": "Предельная цена руб. без НДС: 40000,00"}],
        reimbursement={"status": "zhnvlp", "note": "ABC в перечне ЖНВЛП", "source_id": sid},
        handoff={"notes": "Funnel from the guideline's epidemiology section; second line share is assumed."},
    )
    data.update(over)
    return MarketContextIn.model_validate(data)


def _build_context(radar):
    """Run the context step with a cached guideline source. Returns the source_id."""
    run_id = radar.store.active_run()
    sid = radar.store.add_source(run_id, "https://cr.minzdrav.gov.ru/view-cr/1_1", "КР", "clinrec", CONTEXT_TEXT)
    (t,) = radar.create_tasks("context")["task_ids"]
    res = radar.submit_context(t, _context_data(sid))
    assert res["accepted"], res
    radar.complete_task(t, "context built from the guideline")
    assert radar.complete_step("context", "Market context built from the guideline.")["passed"]
    return sid


def _estimate(uid, source_id):
    return EstimateIn.model_validate(dict(
        unique_id=uid,
        cohort={"disease_state": "mCRPC", "prior_therapy": "after ARPI", "criteria": "no biomarker selection"},
        regimen="oral daily", clinical_evidence="phase 2 ongoing", comparability="no comparator yet",
        development_history=[{"registry_id": "NCT01234567", "phase": "II", "status": "recruiting",
                              "countries": ["US"], "start_date": "2026-10", "source_id": source_id}],
        patents_rights="unknown", recommendation="watch", main_reason="early data only",
        sponsor_russia={"status": "unknown", "note": "no data"},
        sponsor_portfolio_russia={"found": False, "summary": "searched ГРЛС by sponsor name, nothing found"},
        novelty={"novelty_class": "unknown", "candidate_class": "oral small molecule", "what_is_new": "unknown"},
        russian_trials={"found": False, "summary": "no Russian sites in the registry record"},
        main_risk="phase 2 may fail", revisit_condition="результаты II фазы, окончание по реестру - 2027",
        options_considered={"develop": "нет: класс не подтверждён", "license": "нет: эффективность не показана",
                            "manufacture": "нет: препарат не зарегистрирован"},
        evidence=[{"claim": "Phase 2", "source_id": source_id, "quote": "Phases: PHASE2", "info_date": "2026-10-01"}],
        reasoning="test estimate reasoning",
        data_gaps=["all market inputs are assumptions"],
        handoff={"notes": "Every market input is an assumption; check Russian epidemiology first."},
    ))


def _submit_estimate(radar, task_id, est: EstimateIn) -> dict:
    """Submit an estimate section by section, then assemble it (B8). Returns the first refusal or the result."""
    data = est.model_dump()
    for name, model in ESTIMATE_SECTIONS.items():
        res = radar.submit_estimate_section(task_id, est.unique_id, name, {k: data[k] for k in model.model_fields})
        if not res["accepted"]:
            return res
    return radar.submit_estimate(task_id, est.unique_id)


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
    bad_kind = radar.add_target_record(t_us, _record(sid, event_type="recruitment_started"))  # first_posted
    assert bad_kind["accepted"] is False and "date_kind" in bad_kind["errors"][0]
    r2 = radar.add_target_record(t_us, _record(sid, event_type="recruitment_started", date_kind="actual_start"))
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
    # The pre-step proposed a link (same registry ID): it must be decided, and the grouping must follow it
    task = radar.get_task(t_dd, "haiku")
    (proposal,) = task["input"]["link_proposals"]
    assert proposal["record_ids"] == sorted([r1["record_id"], r2["record_id"]])
    assert "NCT01234567" in proposal["reasons"][0]
    both = [ClusterIn(member_record_ids=[r1["record_id"], r2["record_id"]], canonical_name="XYZ-101",
                      rationale="same drug, same trial")]
    undecided = radar.submit_clusters(t_dd, both)
    assert undecided["accepted"] is False and "no decision for the link proposal" in undecided["errors"][0]
    rejected = radar.submit_clusters(t_dd, both, [LinkDecision(record_ids=proposal["record_ids"], accepted=False,
                                                               reason="разные исследования")])
    assert "is rejected, but the records are in one cluster" in rejected["errors"][0]
    ok = radar.submit_clusters(t_dd, both, [LinkDecision(record_ids=proposal["record_ids"], accepted=True,
                                                         reason="одно исследование, общий номер")])
    assert ok == {"accepted": True, "unique_targets": 1, "merged_clusters": 1}
    radar.complete_task(t_dd, "Merged two events of one trial")
    assert radar.complete_step("dedup", "Two events of the same trial merged into one target.")["passed"]

    # Context: one task, gate needs a submitted context
    with pytest.raises(GateError):
        radar.create_tasks("estimate")
    _build_context(radar)

    # Estimate: server computes the market
    (t_es,) = radar.create_tasks("estimate")["task_ids"]
    task = radar.get_task(t_es, "claude-sonnet-4-6")
    assert "warnings" not in task and "run_comments" not in task["input"]
    assert task["input"]["items"] == [{"unique_id": "U-001", "name": "XYZ-101"}]
    assert [n["node_id"] for n in task["input"]["market_context"]["funnel"]] == ["prev", "inc", "inc2"]
    item = radar.get_item(t_es, "U-001")
    assert radar.get_reference(t_es, "context")["content"]["guideline"]["clinrec_id"] == "1_1"
    assert task["input"]["company_profile"] == "профиль компании не задан"
    assert {"context", "schema:cohort", "schema:market"} <= set(task["reference"])
    assert item["candidate"]["records"][0]["handoff"]["useful_sources"][0]["source_id"] == sid
    assert item["sources_from_search"][0]["source_id"] == sid
    with pytest.raises(GateError):
        radar.get_item(t_es, "U-999")
    assert _submit_estimate(radar, t_es, _estimate("U-001", sid))["accepted"] is False  # market inputs first
    assert radar.submit_market(t_es, "U-001", MarketInputs.model_validate(MARKET))["accepted"]
    res = _submit_estimate(radar, t_es, _estimate("U-001", sid))
    assert res["market"]["scenarios"]["base"]["years"][2]["revenue_rub"] == 28_800_000
    assert "monthly" not in res["market"]["scenarios"]["base"]
    assert _submit_estimate(radar, t_es, _estimate("U-999", sid))["accepted"] is False
    radar.complete_task(t_es, "Estimated U-001")
    assert radar.complete_step("estimate", "All unique targets estimated (1 of 1).")["passed"]

    # Verify = completeness: verifier doesn't see the estimator's reasoning; automatic checks pass
    (t_vf,) = radar.create_tasks("verify")["task_ids"]
    item = radar.get_item(t_vf, "U-001")
    assert "reasoning" not in item["estimate"]
    assert all(c["passed"] for c in item["automatic_checks"] if c["blocking"]), item["automatic_checks"]
    lang = next(c for c in item["automatic_checks"] if c["check"].startswith("language"))
    assert lang["blocking"] is False and lang["passed"] is False  # the test data is English
    assert lang["detail"]["by_kind"]["latin_word"] > 0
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

    # Final: ranking revenue is the base scenario in year 3
    row = radar.get_final_candidates()["candidates"][0]
    assert row["revenue_year3_base_rub"] == 28_800_000 and row["pinned"] is False

    # Final: an incomplete dossier needs an explicit reason
    assert radar.submit_release([ReleaseItem(unique_id="U-001", rank=1,
                                             selection_rationale="only candidate")])["accepted"] is False
    assert radar.submit_release([ReleaseItem(unique_id="U-001", rank=1, selection_rationale="only candidate",
                                             accept_incomplete_reason="POC test")])["accepted"]
    final = radar.complete_step("final", "Released the single candidate for the test.")
    assert final["passed"] and final["next_step"] == "done"

    run_dir = radar.store.run_dir(radar.store.active_run())
    for name in ("run_spec.json", "all_targets.json", "unique_targets.json", "market_context.json",
                 "estimated_targets.json",
                 "verified_targets.json", "release.json", "release.md"):
        assert (run_dir / "artifacts" / name).exists(), name
    md = (run_dir / "artifacts" / "release.md").read_text(encoding="utf-8")
    assert "XYZ-101" in md and "28 800 000 ₽" in md
    # Russian template (F1): labels, integers, dates, no raw formula
    assert "| Базовый | 1 | 120 | 570 | 570 | 22 800 000 ₽ |" in md
    assert "| Базовый | 3 | 120 | 720 | 720 | 28 800 000 ₽ |" in md
    assert "узел «inc: Новые случаи в год» 1 000 × доля 1 = 1 000" in md
    assert "Клинические рекомендации: Рак предстательной железы (ID 1_1" in md
    assert "Возмещение: перечень ЖНВЛП" in md and "История разработки" in md and "Новизна: неизвестно" in md
    assert "США" in md and "Япония" in md and "II фаза" in md and "регистрация исследования 01.10.2026" in md
    assert "Период: 01.09.2026 — 25.11.2026" in md and "досье неполное" in md
    assert "новые пациенты в год" in md and "new_patients" not in md
    assert "- Рассмотренные варианты:" in md and "  - Лицензирование: нет: эффективность не показана" in md
    steps = [json.loads(line) for line in (run_dir / "log.jsonl").read_text().splitlines()]
    assert [s["step"] for s in steps if s["event"] == "step_completed"] == [
        "intake", "search", "dedup", "context", "estimate", "verify", "final"]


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
    task = radar.get_task(task_id, "sonnet")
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
    _build_context(radar)
    (t,) = radar.create_tasks("estimate")["task_ids"]
    est = _estimate("U-001", sid).model_copy(update={"data_gaps": []})  # assumptions but no gaps listed
    radar.submit_market(t, "U-001", MarketInputs.model_validate(MARKET))
    _submit_estimate(radar, t, est)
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
    radar.store.add_record(run_id, "context", "CX", None, "context",
                           _context_data(radar.store.add_source(run_id, "https://cr.minzdrav.gov.ru/view-cr/1_1", "КР",
                                                                "clinrec", CONTEXT_TEXT)).model_dump())
    # Run 2: the page text had a line break inside "18,1%"
    sid = radar.store.add_source(run_id, "https://example.org/stats", "stats", "web",
                                 "Всего выявлено 59 405 случаев, 1\n8,1% пациентов получили диагноз на IV стадии.")

    def market(**over):
        return MarketInputs.model_validate({**MARKET, **over})

    def sourced(value, quote):
        return {"base": value, "is_assumption": False, "source_id": sid, "quote": quote}

    res = radar.submit_market(t, "U-001", market(access_share=sourced(0.181, "8,1% пациентов")))
    assert res["accepted"] is False and "is stated in the quote" in res["errors"][0]
    assert radar.submit_market(t, "U-001", market(access_share=sourced(0.181, "18,1% пациентов")))["accepted"]

    def typed(v):
        return {"value": v, "no_node_reason": "no funnel node for this cohort"}

    assert radar.submit_market(t, "U-001", market(
        new_patients_per_year=typed(sourced(59405, "выявлено 59 405 случаев"))))["accepted"]
    derived = sourced(10752, "выявлено 59 405 случаев")  # 59 405 x 18.1 %: derived, so an assumption
    assert radar.submit_market(t, "U-001", market(new_patients_per_year=typed(derived)))["accepted"] is False


def test_numbers_in_quote():
    from radar_mcp.sources import value_in_quote
    assert value_in_quote([40000], "цена 40 000 ₽ за упаковку")
    assert value_in_quote([1_200_000], "около 1,2 млн пациентов")
    assert value_in_quote([59405], "59,405 new cases")
    assert value_in_quote([0.2], "20%")
    assert not value_in_quote([0.181], "8,1%")


def _to_estimate(radar, **spec):
    """Run search and dedup with one record; return (source_id, estimate task_id)."""
    radar.start_run(RunSpec(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US"], **spec))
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
    _build_context(radar)
    (t,) = radar.create_tasks("estimate")["task_ids"]
    return sid, t


def test_watch_needs_an_awaited_event_and_a_date(radar):
    sid, t = _to_estimate(radar)
    assert radar.submit_market(t, "U-001", MarketInputs.model_validate(MARKET))["accepted"]
    decision = {k: v for k, v in _estimate("U-001", sid).model_dump().items()
                if k in ESTIMATE_SECTIONS["decision"].model_fields}
    for vague, expected in (("наблюдать, данных мало", ("awaited event", "date or period")),
                            ("результаты II фазы", ("date or period",)),
                            ("пересмотреть в 2027", ("awaited event",))):
        res = radar.submit_estimate_section(t, "U-001", "decision", {**decision, "revisit_condition": vague})
        assert res["accepted"] is False and len(res["errors"]) == len(expected), (vague, res)
        assert all(e in " ".join(res["errors"]) for e in expected)
    for ok in ("результаты II фазы, окончание по реестру - III квартал 2027", "решение FDA о регистрации в марте",
               "данные промежуточного анализа, 2028"):
        assert radar.submit_estimate_section(t, "U-001", "decision", {**decision, "revisit_condition": ok})[
            "accepted"], ok
    # Other recommendations don't need a date; options_considered is required for every recommendation
    lic = {**decision, "recommendation": "license", "revisit_condition": "если права уже проданы"}
    assert radar.submit_estimate_section(t, "U-001", "decision", lic)["accepted"]
    res = radar.submit_estimate_section(t, "U-001", "decision", {k: v for k, v in lic.items()
                                                                  if k != "options_considered"})
    assert res["accepted"] is False and "options_considered" in res["errors"][0]


def test_record_ids_do_not_collide_after_replacement(radar):
    # B1: IDs were COUNT(*)+1, so replacing the 2nd of 3 estimates produced an existing ID.
    radar.start_run(RunSpec(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US"]))
    run_id = radar.store.active_run()
    for uid in ("U-001", "U-002", "U-003"):
        radar.store.add_record(run_id, "estimate", "E", None, uid, {"unique_id": uid, "v": 1}, replace=True)
    rid = radar.store.add_record(run_id, "estimate", "E", None, "U-002", {"unique_id": "U-002", "v": 2},
                                 replace=True)
    assert rid == "E-0004"
    current = radar.store.records(run_id, "estimate")
    assert [(r["unique_id"], r["v"]) for r in current] == [("U-001", 1), ("U-003", 1), ("U-002", 2)]
    old = radar.store.db.execute("SELECT superseded_at FROM records WHERE run_id=? AND record_id='E-0002'",
                                 (run_id,)).fetchone()
    assert old["superseded_at"]  # kept, marked superseded


def test_resubmitted_clusters_supersede_the_old_grouping(radar):
    sid, _ = _to_estimate(radar)
    run_id = radar.store.active_run()
    rows = radar.store.db.execute("SELECT COUNT(*) c FROM records WHERE run_id=? AND kind='cluster'",
                                  (run_id,)).fetchone()
    assert rows["c"] == 1 and len(radar.store.records(run_id, "cluster")) == 1


def test_event_date_is_required():
    from pydantic import ValidationError
    with pytest.raises(ValidationError, match="event_date"):
        _record("S-0001", event_date=None)


def test_zero_market_needs_reason_and_deprioritize(radar):
    sid, t = _to_estimate(radar)
    zero = MarketInputs.model_validate({**MARKET, "new_patients_per_year": {"value": _inp(0)}})
    res = radar.submit_market(t, "U-001", zero)
    assert res["accepted"] is False and "market_not_estimated_reason" in res["errors"][0]
    full = MarketInputs.model_validate(MARKET)
    assert radar.submit_market(t, "U-001", full, "no data")["accepted"] is False  # reason without zeros
    assert radar.submit_market(t, "U-001", zero, "Нет данных о численности когорты в РФ")["accepted"]
    res = _submit_estimate(radar, t, _estimate("U-001", sid))  # 'watch'
    assert res["accepted"] is False and "deprioritize" in res["errors"][0]
    est = _estimate("U-001", sid).model_copy(update={"recommendation": "deprioritize"})
    assert _submit_estimate(radar, t, est)["accepted"]
    radar.complete_task(t, "estimated U-001")
    radar.complete_step("estimate", "Estimated the single candidate.")
    (t,) = radar.create_tasks("verify")["task_ids"]
    radar.submit_verdict(t, VerdictIn(unique_id="U-001", status="complete",
                                      checklist=[{"item": "all", "result": "present"}]))
    radar.complete_task(t, "checked U-001")
    radar.complete_step("verify", "One dossier checked, complete.")
    assert radar.get_final_candidates()["candidates"][0]["market_not_estimated_reason"]
    radar.submit_release([ReleaseItem(unique_id="U-001", rank=1, selection_rationale="only candidate")])
    radar.complete_step("final", "Released the single candidate for the test.")
    md = (radar.store.run_dir(radar.store.active_run()) / "artifacts" / "release.md").read_text(encoding="utf-8")
    assert "рынок не оценивался: Нет данных о численности когорты в РФ" in md
    assert "| Базовый |" not in md and "досье полное; рынок не оценивался" in md


def test_launch_year_is_sourced_or_explained(radar):
    sid, t = _to_estimate(radar)
    radar.submit_market(t, "U-001", MarketInputs.model_validate(MARKET))

    def with_year(ly):
        return EstimateIn.model_validate({**_estimate("U-001", sid).model_dump(), "launch_year": ly})

    with pytest.raises(ValueError):  # an assumption needs a note
        with_year({"value": 2030, "is_assumption": True})

    res = _submit_estimate(radar, t, with_year({"value": 2030, "is_assumption": False, "source_id": sid,
                                              "quote": "Last update posted: 2026-10-01"}))
    assert res["accepted"] is False and "launch_year" in res["errors"][0]
    assert _submit_estimate(radar, t, with_year({"value": 2026, "is_assumption": False, "source_id": sid,
                                               "quote": "Last update posted: 2026-10-01"}))["accepted"]
    assert _submit_estimate(radar, t, with_year({"value": 2031, "is_assumption": True,
                                               "note": "phase 2 ends 2027 + 4 years"}))["accepted"]


def test_model_mismatch_warns_or_stops(radar):
    sid, t = _to_estimate(radar)
    res = radar.get_task(t, "gpt-6.2-sol")  # profile 'test' expects sonnet for estimate
    assert "Model mismatch" in res["warnings"][0]
    run_id = radar.store.active_run()
    log = (radar.store.run_dir(run_id) / "log.jsonl").read_text(encoding="utf-8")
    assert '"event": "model_mismatch"' in log
    spec = radar.store.spec(run_id)
    spec["guard"]["on_model_mismatch"] = "stop"
    radar.store.db.execute("UPDATE runs SET spec=? WHERE run_id=?", (json.dumps(spec), run_id))
    with pytest.raises(GateError, match="Model mismatch"):
        radar.get_task(t, "gpt-6.2-sol")
    assert "warnings" not in radar.get_task(t, "claude-sonnet-4-6")


def test_smoke_profile(radar):
    smoke = radar.config.profiles["smoke"]
    assert all(smoke.step(s).max_agents == 1 and smoke.step(s).tier == "small"
               for s in ("search", "dedup", "estimate", "verify"))
    assert smoke.search.max_records_per_agent == 1
    assert smoke.estimate.candidates_per_agent == 1 and smoke.verify.candidates_per_agent == 1


def test_spending_guard_stops_the_run(radar):
    radar.config.profiles["test"].max_research_calls_per_task = 5
    radar.start_run(RunSpec(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US"]))
    run_id = radar.store.active_run()
    (t,) = radar.create_tasks("search", [SearchTaskIn(country="US", focus="trials")])["task_ids"]
    for _ in range(5):
        radar.count_call(t)  # counted, never refused below the guard
    with pytest.raises(GateError, match="stopped by the spending guard"):
        radar.count_call(t)
    assert radar.store.task(run_id, t)["tool_calls"] == 6
    with pytest.raises(GateError, match="stopped"):
        radar.get_task(t, "sonnet")
    with pytest.raises(GateError, match="stopped"):
        radar.complete_step("search", "Trying to continue a stopped run.")
    status = radar.status()
    assert "max_research_calls_per_task" in status["stopped_reason"]


def test_run_time_guard(radar):
    radar.start_run(RunSpec(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US"]))
    run_id = radar.store.active_run()
    radar.store.db.execute("UPDATE runs SET created_at='2026-01-01T00:00:00+00:00' WHERE run_id=?", (run_id,))
    with pytest.raises(GateError, match="max_run_minutes"):
        radar.create_tasks("search", [SearchTaskIn(country="US", focus="trials")])
    assert radar.status()["stopped_reason"]


# ---------------------------------------------------------------- phase 3: context, model inputs, new fields


def _to_context(radar):
    """Run search and dedup with one record; return (guideline source_id, context task_id)."""
    radar.start_run(RunSpec(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US"], comments="company makes only oral drugs"))
    run_id = radar.store.active_run()
    (t,) = radar.create_tasks("search", [SearchTaskIn(country="US", focus="trials")])["task_ids"]
    sid = radar.store.add_source(run_id, "https://clinicaltrials.gov/study/NCT01234567", "XYZ-101", "ctgov",
                                 SOURCE_TEXT)
    rid = radar.add_target_record(t, _record(sid, line_of_therapy="2"))["record_id"]
    radar.complete_task(t, "one record found")
    radar.complete_step("search", "Search done for the test candidate.")
    (t,) = radar.create_tasks("dedup")["task_ids"]
    radar.submit_clusters(t, [ClusterIn(member_record_ids=[rid], canonical_name="XYZ-101", rationale="single")])
    radar.complete_task(t, "one cluster made")
    radar.complete_step("dedup", "Single record, single candidate.")
    csid = radar.store.add_source(run_id, "https://cr.minzdrav.gov.ru/view-cr/1_1", "КР", "clinrec", CONTEXT_TEXT)
    res = radar.create_tasks("context")
    assert res["spawn"] == {"agent": "radar-context", "model": "sonnet", "tier": "medium", "effort": "medium"}
    return csid, res["task_ids"][0]


def test_context_step_validates_quotes_and_funnel(radar):
    sid, t = _to_context(radar)
    task = radar.get_task(t, "sonnet")
    assert task["input"]["candidates"] == [{"name": "XYZ-101", "indications": ["mCRPC"],
                                            "populations": ["metastatic castration-resistant"],
                                            "lines_of_therapy": ["2"]}]
    assert "run_comments" not in task["input"] and "submit_context" in task["allowed_tools"]
    # Gate and complete_task need a submitted context
    assert radar.complete_task(t, "nothing submitted yet")["completed"] is False
    assert radar.complete_step("context", "Context step without a context.")["passed"] is False

    good = _context_data(sid).model_dump()

    def submit(**over):
        return radar.submit_context(t, MarketContextIn.model_validate({**good, **over}))

    funnel = good["funnel"]
    res = submit(funnel=funnel + [{**funnel[2], "parent_id": "nope"}])
    assert res["accepted"] is False
    assert any("used more than once" in e for e in res["errors"]) and any("not a node" in e for e in res["errors"])
    cycle = [{**funnel[0], "parent_id": "inc"}, {**funnel[1], "parent_id": "prev"}]
    assert any("cycle" in e for e in submit(funnel=cycle)["errors"])
    wrong_number = [{**funnel[1], "value": 1200}]  # the quote says 1000
    assert "is stated in the quote" in submit(funnel=wrong_number)["errors"][0]
    with pytest.raises(ValueError, match="info_date"):
        MarketContextIn.model_validate({**good, "funnel": [{**funnel[1], "info_date": None}]})
    bad_rec = {**good["guideline"], "recommended": [{**good["guideline"]["recommended"][0], "quote": "не из КР текст"}]}
    assert "not found" in submit(guideline=bad_rec)["errors"][0]
    bad_price = [{**good["standard_of_care"][0], "price_limit_rub": 45000}]
    assert "price" in submit(standard_of_care=bad_price)["errors"][0]
    with pytest.raises(ValueError, match="source_id"):
        MarketContextIn.model_validate({**good, "reimbursement": {"status": "oms"}})
    bigger_child = [funnel[1], {**funnel[2], "value": 2000}]
    res = submit(funnel=bigger_child)
    assert res["accepted"] and "larger than its parent" in res["warnings"][0]
    assert submit()["accepted"]  # resubmitting replaces
    radar.complete_task(t, "context built")
    assert radar.complete_step("context", "Market context built from the guideline.")["passed"]
    art = radar.store.run_dir(radar.store.active_run()) / "artifacts" / "market_context.json"
    assert json.loads(art.read_text(encoding="utf-8"))["context"]["guideline"]["clinrec_id"] == "1_1"
    assert radar.status()["counts"]["context_funnel_nodes"] == 3


def test_market_populations_come_from_funnel_nodes(radar):
    sid, t = _to_estimate(radar)

    def submit(**over):
        return radar.submit_market(t, "U-001", MarketInputs.model_validate({**MARKET, **over}))

    def node(node_id, share=0.5, **kw):
        return {"from_node": {"node_id": node_id, "share": share, "is_assumption": True, "note": "x", **kw}}

    assert "not in the market context funnel" in submit(new_patients_per_year=node("zzz"))["errors"][0]
    assert "needs a 'incidence' node" in submit(new_patients_per_year=node("prev"))["errors"][0]
    assert "needs a 'prevalence' node" in submit(prevalent_pool=node("inc"))["errors"][0]
    typed = {"value": _inp(900)}
    assert "no_node_reason" in submit(new_patients_per_year=typed)["errors"][0]
    assert submit(new_patients_per_year={**typed, "no_node_reason": "the cohort is narrower than any node"})["accepted"]
    sourced_share = node("inc2", share=0.4, is_assumption=False, source_id=sid, quote="Phases: PHASE2")
    assert "is stated in the quote" in submit(new_patients_per_year=sourced_share)["errors"][0]

    res = submit(new_patients_per_year=node("inc2"), prevalent_pool=node("prev", share=0.1))
    assert res["accepted"]
    pops = res["market"]["populations"]
    assert pops["new_patients_per_year"]["base"] == 200 and pops["new_patients_per_year"]["node_value"] == 400
    assert pops["prevalent_pool"]["base"] == 500
    assert _submit_estimate(radar, t, _estimate("U-001", sid))["accepted"]
    radar.complete_task(t, "estimated U-001")
    radar.complete_step("estimate", "Estimated the single candidate.")
    (t,) = radar.create_tasks("verify")["task_ids"]
    item = radar.get_item(t, "U-001")
    checks = {c["check"]: c["passed"] for c in item["automatic_checks"]}
    assert checks["market numbers match the script"]
    assert radar.get_reference(t, "context")["content"]["funnel"][0]["node_id"] == "prev"
    assert "monthly" not in item["estimate"]["market"]["scenarios"]["base"]


def test_development_history_and_russia_fields(radar):
    sid, t = _to_estimate(radar)
    radar.submit_market(t, "U-001", MarketInputs.model_validate(MARKET))
    base = _estimate("U-001", sid).model_dump()

    def submit(**over):
        return _submit_estimate(radar, t, EstimateIn.model_validate({**base, **over}))

    with pytest.raises(ValueError):  # the section is required
        EstimateIn.model_validate({**base, "development_history": []})
    wrong_id = [{**base["development_history"][0], "registry_id": "NCT09999999"}]
    assert "does not appear" in submit(development_history=wrong_id)["errors"][0]
    with pytest.raises(ValueError, match="source_id"):
        EstimateIn.model_validate({**base, "sponsor_russia": {"status": "left"}})
    with pytest.raises(ValueError, match="source_id"):
        EstimateIn.model_validate({**base, "novelty": {"novelty_class": "me_too", "candidate_class": "PARP",
                                                       "what_is_new": "nothing"}})
    with pytest.raises(ValueError, match="source_id"):
        EstimateIn.model_validate({**base, "russian_trials": {"found": True, "summary": "one trial in Moscow"}})
    uncached = {"status": "left", "note": "left in 2022", "source_id": "S-0999"}
    assert "not in the server cache" in submit(sponsor_russia=uncached)["errors"][0]
    ok = submit(sponsor_russia={"status": "present", "note": "office in Moscow", "source_id": sid},
                novelty={"novelty_class": "differentiated", "candidate_class": "oral AR degrader",
                         "what_is_new": "oral form", "source_id": sid})
    assert ok["accepted"]
    est = radar.store.records(radar.store.active_run(), "estimate")[-1]
    assert est["reimbursement"]["status"] == "zhnvlp" and est["reimbursement_from_context"]  # default: context
    radar.complete_task(t, "estimated U-001")
    radar.complete_step("estimate", "Estimated the single candidate.")
    (t,) = radar.create_tasks("verify")["task_ids"]
    radar.submit_verdict(t, VerdictIn(unique_id="U-001", status="complete",
                                      checklist=[{"item": "all", "result": "present"}]))
    radar.complete_task(t, "checked U-001")
    radar.complete_step("verify", "One dossier checked, complete.")
    radar.submit_release([ReleaseItem(unique_id="U-001", rank=1, selection_rationale="only candidate")])
    radar.complete_step("final", "Released the single candidate for the test.")
    md = (radar.store.run_dir(radar.store.active_run()) / "artifacts" / "release.md").read_text(encoding="utf-8")
    assert "Разработчик в РФ: работает в РФ — office in Moscow" in md
    assert "Новизна: отличается внутри класса; класс: oral AR degrader" in md
    assert "Возмещение: перечень ЖНВЛП — ABC в перечне ЖНВЛП (из контекста рынка)" in md
    assert "  - NCT01234567: II фаза, recruiting, США, с 10.2026" in md


def test_pinned_candidates_get_their_own_slice(radar):
    radar.start_run(RunSpec(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US"], comments="evaluate XYZ-101", pinned_candidates=["XYZ-101"]))
    run_id = radar.store.active_run()
    # 3 slices = the profile's max_agents; the pinned slice is extra
    res = radar.create_tasks("search", [SearchTaskIn(country="US", focus=f"slice {i}") for i in range(2)]
                             + [SearchTaskIn(country="GLOBAL", focus="no sites yet")])
    t_us, _, t_gl, t_pin = res["task_ids"]
    assert "pinned" in res["warnings"][0]
    pin_task = radar.get_task(t_pin, "sonnet")
    assert pin_task["input"]["slice"]["pinned"] is True and pin_task["input"]["slice"]["pinned_candidates"] == ["XYZ-101"]
    assert "run_comments" not in pin_task["input"] and "evaluate" not in json.dumps(pin_task["input"])
    sid = radar.store.add_source(run_id, "https://clinicaltrials.gov/study/NCT01234567", "XYZ-101", "ctgov",
                                 SOURCE_TEXT)
    # Pinned: no period check, but only the pinned candidates
    old = radar.add_target_record(t_pin, _record(sid, event_date="2024-05-01", country=None,
                                                 country_note="global trial"))
    assert old["accepted"], old
    other = radar.add_target_record(t_pin, _record(sid, drug_name="ABC-9", drug_codes=[], registry_id=None))
    assert other["accepted"] is False and "pinned" in other["errors"][0]
    # GLOBAL slice: country may be null with a note; the period still applies
    no_note = radar.add_target_record(t_gl, _record(sid, country=None))
    assert no_note["accepted"] is False and "country_note" in no_note["errors"][0]
    assert radar.add_target_record(t_gl, _record(sid, country=None, event_date="2024-01-01",
                                                 country_note="no sites"))["accepted"] is False
    assert radar.add_target_record(t_gl, _record(sid, country=None, country_note="no sites yet"))["accepted"]
    # A country slice still needs its own country
    assert radar.add_target_record(t_us, _record(sid, country=None, country_note="x"))["accepted"] is False
    recs = radar.store.records(run_id, "target")
    assert [r["pinned"] for r in recs] == [True, False]
    for t in res["task_ids"]:
        radar.complete_task(t, "slice finished")
    assert radar.complete_step("search", "Search done, pinned candidate found.")["passed"]


def test_global_slice_does_not_cover_a_run_country(radar):
    radar.start_run(RunSpec(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US"]))
    run_id = radar.store.active_run()
    (t,) = radar.create_tasks("search", [SearchTaskIn(country="GLOBAL", focus="no sites yet")])["task_ids"]
    sid = radar.store.add_source(run_id, "https://clinicaltrials.gov/study/NCT01234567", "XYZ-101", "ctgov",
                                 SOURCE_TEXT)
    assert radar.add_target_record(t, _record(sid))["accepted"]  # a GLOBAL record may name a country
    radar.complete_task(t, "slice finished")
    gate = radar.complete_step("search", "Only a GLOBAL slice was searched.")
    assert gate["passed"] is False and "Country US has no search slice." in gate["issues"]


def test_date_kind_must_fit_event_type():
    from radar_mcp.schemas import DATE_KINDS, EVENT_DATE_KINDS, EVENT_TYPES
    assert set(EVENT_DATE_KINDS) == set(EVENT_TYPES.__args__)
    assert set(EVENT_DATE_KINDS["other"]) == set(DATE_KINDS.__args__)
    assert EVENT_DATE_KINDS["trial_stopped"] == ["status_changed"]
    assert EVENT_DATE_KINDS["approval"] == ["decision"]
    from pydantic import ValidationError
    with pytest.raises(ValidationError, match="date_kind"):
        _record("S-0001", date_kind=None)


# ---------------------------------------------------------------- phase 4: sectioned estimate, info dates, language
def test_estimate_is_submitted_by_sections(radar):
    sid, t = _to_estimate(radar)
    radar.submit_market(t, "U-001", MarketInputs.model_validate(MARKET))
    data = _estimate("U-001", sid).model_dump()

    def section(name, **over):
        return radar.submit_estimate_section(t, "U-001", name, {**{k: data[k] for k in ESTIMATE_SECTIONS[name]
                                                                    .model_fields}, **over})

    assert "Unknown section" in radar.submit_estimate_section(t, "U-001", "market", {})["errors"][0]
    bad = radar.submit_estimate_section(t, "U-001", "cohort", {"cohort": data["cohort"]})
    assert bad["accepted"] is False and bad["errors"] == ["cohort.regimen: Field required"]
    undated = [{**data["evidence"][0], "info_date": None}]
    res = section("evidence", evidence=undated)
    assert res["accepted"] is False and "info_date" in res["errors"][0]
    res = section("evidence", evidence=[{**undated[0], "info_date_unknown": True}])
    assert res["accepted"] and res["sections_missing"] == ["cohort", "competition", "product", "decision"]
    assert "Sections not submitted" in radar.submit_estimate(t, "U-001")["errors"][0]
    assert section("cohort", guideline_ref={"clinrec_id": "1_1", "source_id": "S-0999"})["accepted"] is False
    for name in ("cohort", "competition", "product"):
        assert section(name)["accepted"]
    res = section("decision")
    assert res["accepted"] and res["sections_missing"] == [] and "submit_estimate" in res["next"]
    assert radar.get_item(t, "U-001")["estimate_sections_saved"] == sorted(ESTIMATE_SECTIONS)
    assert radar.submit_estimate(t, "U-001")["accepted"]
    # Resubmitting a section replaces it and un-assembles the estimate
    res = section("decision", main_reason="ранние данные, нужна II фаза")
    assert res["accepted"] and "submit_estimate again" in res["note"]
    assert radar.complete_task(t, "estimated U-001")["completed"] is False
    assert radar.submit_estimate(t, "U-001")["accepted"]
    est = radar.store.records(radar.store.active_run(), "estimate")[-1]
    assert est["main_reason"] == "ранние данные, нужна II фаза" and est["evidence"][0]["info_date_unknown"]
    assert radar.complete_task(t, "estimated U-001")["completed"]


def test_language_warnings_are_returned_not_refused(radar):
    sid, t = _to_estimate(radar)
    assert radar.store.records(radar.store.active_run(), "target")[0]["indication"] == "mCRPC"  # English: accepted
    radar.submit_market(t, "U-001", MarketInputs.model_validate(MARKET))
    data = _estimate("U-001", sid).model_dump()
    res = radar.submit_estimate_section(t, "U-001", "cohort", {"cohort": data["cohort"], "regimen": "oral daily"})
    assert res["accepted"] and res["language_warnings"]["by_kind"]["latin_word"] >= 2


def test_search_record_language_warning(radar):
    radar.start_run(RunSpec(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US"]))
    (t,) = radar.create_tasks("search", [SearchTaskIn(country="US", focus="trials")])["task_ids"]
    sid = radar.store.add_source(radar.store.active_run(), "https://clinicaltrials.gov/study/NCT01234567",
                                 "XYZ-101", "ctgov", SOURCE_TEXT)
    res = radar.add_target_record(t, _record(sid))
    assert res["accepted"] and "metastatic" in " ".join(res["language_warnings"]["examples"])
    ru = radar.add_target_record(t, _record(sid, indication="рак предстательной железы",
                                            population="метастатический, кастрационно-резистентный"))
    assert ru["accepted"] and "language_warnings" not in ru
