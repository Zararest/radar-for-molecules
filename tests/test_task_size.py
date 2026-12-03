"""Size budget of task answers (W10): every get_task, get_reference part and get_item answer of a realistic run
(6 candidates, 9 search records, a market context) stays within TASK_SIZE_BUDGET characters, measured as the MCP
server serializes a tool result (JSON, indent 2)."""

from pathlib import Path

import pydantic_core
import pytest

from radar_mcp.config import load_config
from radar_mcp.engine import TASK_SIZE_BUDGET, Radar
from radar_mcp.schemas import (
    ESTIMATE_SECTIONS, ClusterIn, EstimateIn, LinkDecision, MarketContextIn, MarketInputs, RunSpec, SearchTaskIn,
    TargetRecordIn, VerdictIn,
)

ROOT = Path(__file__).resolve().parents[1]
OPTIONS = ("develop", "license", "manufacture")
LOREM = ("Пероральный ингибитор, который исследуют у пациентов после прогрессирования на предшествующей терапии; "
         "дизайн рандомизированный, открытый, с контрольной группой стандартной терапии и первичной конечной точкой "
         "выживаемость без прогрессирования. ")


def size(obj) -> int:
    return len(pydantic_core.to_json(obj, fallback=str, indent=2).decode())


def _ctgov_text(nct: str, drug: str) -> str:
    return (f"ClinicalTrials.gov {nct}\nSecondary IDs: {drug}-201 (OTHER, sponsor)\nTitle: Study of {drug} in metastatic "
            f"prostate cancer\nPhases: PHASE2\nLast update posted: 2026-10-01\nFirst posted: 2026-10-01\n"
            f"Sponsor: Example Bio\n" + "Eligibility: adults with progressive disease. " * 40)


def _record(sid: str, nct: str, drug: str, country: str, n: int) -> TargetRecordIn:
    return TargetRecordIn.model_validate(dict(
        drug_name=drug, drug_codes=[drug, f"{drug}-X"], sponsor="Example Bio", modality="small_molecule",
        mechanism="ингибитор PARP", indication="метастатический кастрационно-резистентный рак предстательной железы",
        population="мКРРПЖ после терапии ингибиторами андрогенового сигнала, без отбора по биомаркерам",
        phase="II", event_type="trial_registered", event_date="2026-10-01", date_kind="first_posted",
        country=country, registry="ClinicalTrials.gov", registry_id=nct, trial_title=f"Study of {drug} in mCRPC {n}",
        summary=LOREM * 3, results=LOREM, line_of_therapy="вторая линия", biomarkers="нет",
        comparator="энзалутамид или абиратерон", study_design=LOREM, enrollment=420,
        primary_endpoints="рВБП", trial_status="идёт набор", developer_partners="Example Bio, права во всех странах",
        evidence=[{"claim": "Исследование II фазы", "source_id": sid, "quote": "Phases: PHASE2"},
                  {"claim": "Дата регистрации", "source_id": sid, "quote": "First posted: 2026-10-01"}],
        reasoning=LOREM,
        handoff={"notes": LOREM * 2, "useful_sources": [{"source_id": sid, "contains": "дизайн и критерии"}],
                 "open_questions": ["Есть ли результаты I фазы?", "Кто партнёр в Азии?"]},
    ))


CONTEXT_TEXT = ("Эпидемиология. В 2025 году выявлено 41000 новых случаев; на учёте 260000 пациентов; метастатическая "
                "стадия у 9800 пациентов; кастрационная резистентность у 4100 пациентов в год.\n"
                "Лечение. Пациентам рекомендуется назначение препарата ABC.\nПредельная цена руб. без НДС: 40000,00")


def _context(sid: str) -> MarketContextIn:
    node = lambda nid, label, value, kind, parent, quote: {  # noqa: E731
        "node_id": nid, "label": label, "value": value, "kind": kind, "parent_id": parent, "is_assumption": False,
        "source_id": sid, "quote": quote, "info_date": "2025"}
    funnel = [node("inc", "Новые случаи рака предстательной железы в год", 41000, "incidence", None,
                   "выявлено 41000 новых случаев"),
              node("prev", "Пациенты на учёте", 260000, "prevalence", None, "на учёте 260000 пациентов"),
              node("met", "Метастатическая стадия при выявлении", 9800, "incidence", "inc",
                   "метастатическая стадия у 9800 пациентов"),
              node("crpc", "Кастрационная резистентность в год", 4100, "incidence", "met",
                   "кастрационная резистентность у 4100 пациентов")]
    funnel += [{"node_id": f"l{i}", "label": f"Линия терапии {i}: пациенты, получающие лечение", "value": 4100 / i,
                "kind": "incidence", "parent_id": "crpc", "is_assumption": True, "note": LOREM} for i in range(1, 5)]
    therapy = {"line": "2", "goal": "лечение", "therapies": "ABC", "source_id": sid,
               "quote": "Пациентам рекомендуется назначение препарата ABC"}
    drug = {"inn": "ABC", "trade_names": ["Абецин"], "role": "вторая линия, лечение", "grls_status": "registered",
            "grls_source_id": sid, "price_limit_rub": 40000, "price_pack": "таблетки 160 мг №112",
            "price_source_id": sid, "price_quote": "Предельная цена руб. без НДС: 40000,00", "note": LOREM}
    return MarketContextIn.model_validate(dict(
        disease="мКРРПЖ", funnel=funnel,
        guideline={"found": True, "clinrec_id": "12_3", "title": "Рак предстательной железы", "version": "3",
                   "date": "2025-01-01", "source_id": sid, "recommended": [therapy] * 6},
        standard_of_care=[drug] * 5, reimbursement={"status": "zhnvlp", "note": LOREM, "source_id": sid},
        data_gaps=[LOREM] * 3, handoff={"notes": LOREM * 2}))


def _assumed(base):
    return {"base": base, "is_assumption": True, "note": LOREM}


MARKET = {"new_patients_per_year": {"from_node": {"node_id": "crpc", "share": 0.3, "is_assumption": True,
                                                  "note": LOREM}},
          "access_share": _assumed(0.6), "peak_prescription_share": _assumed(0.2), "months_to_peak": _assumed(12),
          "course_model": "fixed", "course_months": _assumed(6), "packs_per_month": _assumed(1),
          "price_rub": _assumed(40000)}


def _estimate(uid: str, sid: str, nct: str) -> EstimateIn:
    return EstimateIn.model_validate(dict(
        unique_id=uid,
        cohort={"disease_state": LOREM, "prior_therapy": LOREM, "criteria": LOREM}, regimen=LOREM,
        clinical_evidence=LOREM * 2, comparability=LOREM,
        development_history=[{"registry_id": nct, "phase": "II", "status": "идёт набор", "countries": ["US"],
                              "start_date": "2026-10", "source_id": sid, "results_summary": LOREM}] * 4,
        evidence=[{"claim": LOREM, "source_id": sid, "quote": "Phases: PHASE2", "info_date": "2026-10-01"}] * 6,
        competitors=[{"name": "ABC", "drug_class": "антиандроген", "status": "зарегистрирован", "note": LOREM,
                      "source_id": sid}] * 4,
        russia_alternatives=[{"name": "ABC", "grls_status": "registered", "note": LOREM, "source_id": sid}] * 3,
        sponsor_russia={"status": "unknown", "note": LOREM},
        sponsor_portfolio_russia={"found": False, "summary": LOREM},
        novelty={"novelty_class": "unknown", "candidate_class": "ингибитор PARP", "what_is_new": LOREM},
        russian_trials={"found": False, "summary": LOREM}, patents_rights=LOREM,
        recommendation="watch", main_reason=LOREM, main_risk=LOREM,
        revisit_condition="Результаты II фазы: окончание по реестру - III квартал 2027; затем решение о регистрации.",
        options_considered={k: "Не подходит: эффективность не показана, ранняя фаза без отличий от конкурентов; "
                               "права у разработчика, сведений о лицензировании нет." for k in OPTIONS},
        data_gaps=[LOREM] * 5, reasoning=LOREM * 3, handoff={"notes": LOREM * 2},
    ))


@pytest.fixture(scope="module")
def sizes(tmp_path_factory):
    """Run the whole workflow on the real domain instructions and measure every task answer."""
    tmp = tmp_path_factory.mktemp("size")
    radar = Radar(tmp / "runs", ROOT / "domain", load_config(ROOT / "radar.toml"))
    radar.start_run(RunSpec(target="рак предстательной железы", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US", "JP", "CN"], profile="economy"))
    run_id = radar.store.active_run()
    out: dict[str, int] = {}

    def measure(label, obj):
        out[label] = max(out.get(label, 0), size(obj))

    def references(task_id, step):
        for part in radar.get_task(task_id, "model")["reference"]:
            measure(f"{step} get_reference {part}", radar.get_reference(task_id, part))

    slices = radar.create_tasks("search", [SearchTaskIn(country=c, focus="исследования и регистрация")
                                           for c in ("US", "JP", "CN")])["task_ids"]
    drugs = [f"DRUG-{i}" for i in range(1, 7)]
    n = 0
    for t, country in zip(slices, ("US", "JP", "CN")):
        for k in range(3):
            drug = drugs[(0, 1, 2, 3, 4, 5, 0, 2, 4)[n]]
            nct = f"NCT0{n:07d}"
            sid = radar.store.add_source(run_id, f"https://clinicaltrials.gov/study/{nct}", drug, "ctgov",
                                         _ctgov_text(nct, drug))
            res = radar.add_target_record(t, _record(sid, nct, drug, country, n))
            assert res["accepted"], res
            n += 1
        measure("search get_task", radar.get_task(t, "sonnet"))
        references(t, "search")
        radar.complete_task(t, "slice done, all records")
    assert radar.complete_step("search", "Search finished in all three countries.")["passed"]

    (t_dd,) = radar.create_tasks("dedup")["task_ids"]
    task = radar.get_task(t_dd, "haiku")
    measure("dedup get_task", task)
    references(t_dd, "dedup")
    records = radar.store.records(run_id, "target")
    by_drug: dict[str, list[str]] = {}
    for r in records:
        by_drug.setdefault(r["drug_name"], []).append(r["record_id"])
    clusters = [ClusterIn(member_record_ids=ids, canonical_name=d, rationale="один препарат")
                for d, ids in by_drug.items()]
    cluster_of = {rid: d for d, ids in by_drug.items() for rid in ids}
    decisions = [LinkDecision(record_ids=p["record_ids"], reason="решение теста",
                              accepted=len({cluster_of[r] for r in p["record_ids"]}) == 1)
                 for p in task["input"]["link_proposals"]]
    assert radar.submit_clusters(t_dd, clusters, decisions)["accepted"]
    radar.complete_task(t_dd, "grouped into candidates")
    assert radar.complete_step("dedup", "Records grouped into candidates.")["passed"]
    assert len(clusters) == 6

    (t_cx,) = radar.create_tasks("context")["task_ids"]
    measure("context get_task", radar.get_task(t_cx, "sonnet"))
    references(t_cx, "context")
    csid = radar.store.add_source(run_id, "https://cr.minzdrav.gov.ru/view-cr/12_3", "КР", "clinrec", CONTEXT_TEXT)
    assert radar.submit_context(t_cx, _context(csid))["accepted"]
    radar.complete_task(t_cx, "context built from the guideline")
    assert radar.complete_step("context", "Market context built.")["passed"]

    est_tasks = radar.create_tasks("estimate")["task_ids"]
    for t in est_tasks:
        task = radar.get_task(t, "sonnet")
        measure("estimate get_task", task)
        references(t, "estimate")
        for item in task["input"]["items"]:
            uid = item["unique_id"]
            measure("estimate get_item", radar.get_item(t, uid))
            rec = next(r for r in records if r["drug_name"] == item["name"])
            sid = rec["evidence"][0]["source_id"]
            assert radar.submit_market(t, uid, MarketInputs.model_validate(MARKET))["accepted"]
            data = _estimate(uid, sid, rec["registry_id"]).model_dump()
            for name, model in ESTIMATE_SECTIONS.items():
                res = radar.submit_estimate_section(t, uid, name, {k: data[k] for k in model.model_fields})
                assert res["accepted"], res
            assert radar.submit_estimate(t, uid)["accepted"]
        radar.complete_task(t, "estimated every candidate")
    assert radar.complete_step("estimate", "All candidates estimated.")["passed"]

    for t in radar.create_tasks("verify")["task_ids"]:
        task = radar.get_task(t, "haiku")
        measure("verify get_task", task)
        references(t, "verify")
        for item in task["input"]["items"]:
            measure("verify get_item", radar.get_item(t, item["unique_id"]))
    return out


def test_every_task_answer_fits_the_budget(sizes):
    print("\n" + "\n".join(f"{k}: {v}" for k, v in sorted(sizes.items())))
    for step in ("search", "dedup", "context", "estimate", "verify"):
        assert f"{step} get_task" in sizes
    over = {k: v for k, v in sizes.items() if v > TASK_SIZE_BUDGET}
    assert not over, over
