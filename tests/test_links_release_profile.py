"""Cross-registry link proposals (D5), the final ranking rule (D8), the company profile (D9) and the smoke run
required per harness (A4)."""

import pytest
from test_workflow import (  # noqa: F401  (radar is a fixture)
    MARKET, SOURCE_TEXT, _estimate, _record, _submit_estimate, _to_estimate, radar,
)

from radar_mcp import links
from radar_mcp.engine import GateError
from radar_mcp.schemas import MarketInputs, ReleaseItem, RunSpec, SearchTaskIn

SPEC = dict(target="prostate cancer", period_from="2026-09-01", period_to="2026-11-25", countries=["US"])


# ---------------------------------------------------------------- D5
def _rec(rid, **kw):
    base = {"record_id": rid, "drug_name": "x", "drug_codes": [], "registry": "ClinicalTrials.gov",
            "registry_id": None, "secondary_ids": [], "trial_title": None, "sponsor": None, "event_date": None}
    return base | kw


def test_link_proposals():
    records = [
        _rec("TR-0001", drug_codes=["ABC-123"], registry_id="NCT01234567", secondary_ids=["jRCT2031230001"],
             trial_title="A Phase 2 Study of ABC-123 in Metastatic Prostate Cancer", sponsor="Example Bio"),
        _rec("TR-0002", drug_name="abcnib", registry="jRCT", registry_id="jRCT-2031230001"),
        _rec("TR-0003", registry="ChiCTR", registry_id="ChiCTR2600000001", sponsor="Example Bio",
             trial_title="A phase II study of ABC-123 in metastatic prostate cancer."),
        _rec("TR-0004", registry_id="NCT07654321", sponsor="Example Bio",
             trial_title="A Phase 2 Study of DEF-456 in Metastatic Prostate Cancer"),
        _rec("TR-0005", drug_codes=["abc 123"], registry="publication"),
    ]
    found = {tuple(p["record_ids"]): p["reasons"] for p in links.proposals(records)}
    assert "номер в реестре: JRCT2031230001" in found[("TR-0001", "TR-0002")][0]
    assert "похожие названия" in found[("TR-0001", "TR-0003")][0] and "тот же спонсор" in found[("TR-0001", "TR-0003")][0]
    assert "код препарата: ABC123" in found[("TR-0001", "TR-0005")][0]
    # Same registry, titles differing by the drug only: not proposed (one registry = one record per trial)
    assert ("TR-0001", "TR-0004") not in found
    assert links.norm_id("jRCT-2031230001 (OTHER, jRCT)") == "JRCT2031230001"


def test_secondary_ids_come_from_the_cited_registry_record(radar):
    radar.start_run(RunSpec(**SPEC))
    run_id = radar.store.active_run()
    (t,) = radar.create_tasks("search", [SearchTaskIn(country="US", focus="trials")])["task_ids"]
    text = SOURCE_TEXT.replace("Title:", "Secondary IDs: jRCT2031230001 (OTHER, jRCT); EXB-201 (OTHER)\nTitle:")
    sid = radar.store.add_source(run_id, "https://clinicaltrials.gov/study/NCT01234567", "XYZ-101", "ctgov", text)
    rid = radar.add_target_record(t, _record(sid, secondary_ids=["EXB 201"]))["record_id"]
    (rec,) = radar.store.records(run_id, "target")
    assert rec["record_id"] == rid and rec["secondary_ids"] == ["EXB 201", "jRCT2031230001"]


# ---------------------------------------------------------------- D8
def _to_final(radar):
    """One estimated candidate, copied into three (U-001 incomplete, U-002 complete, U-003 incomplete)."""
    sid, t = _to_estimate(radar)
    assert radar.submit_market(t, "U-001", MarketInputs.model_validate(MARKET))["accepted"]
    assert _submit_estimate(radar, t, _estimate("U-001", sid))["accepted"]
    run_id = radar.store.active_run()
    (cluster,) = radar.store.records(run_id, "cluster")
    (est,) = radar.store.records(run_id, "estimate")
    for uid in ("U-002", "U-003"):
        radar.store.add_record(run_id, "cluster", "C", None, uid, {**cluster, "unique_id": uid})
        radar.store.add_record(run_id, "estimate", "E", None, uid, {**est, "unique_id": uid})
    for uid, status in (("U-001", "incomplete"), ("U-002", "complete"), ("U-003", "incomplete")):
        radar.store.add_record(run_id, "verdict", "V", None, uid, {
            "unique_id": uid, "status": status, "checklist": [{"item": "x", "result": "present"}],
            "missing": ["нет цены"] if status == "incomplete" else []})
    radar.store.db.execute("UPDATE runs SET current_step='final' WHERE run_id=?", (run_id,))
    return run_id


def test_incomplete_dossier_ranks_above_a_complete_one_only_with_a_reason(radar):
    run_id = _to_final(radar)
    first = ReleaseItem(unique_id="U-001", rank=1, selection_rationale="главный кандидат запуска",
                        accept_incomplete_reason="пробел только в цене")
    second = ReleaseItem(unique_id="U-002", rank=2, selection_rationale="полное досье, меньше рынок")
    res = radar.submit_release([first, second])
    assert res["accepted"] is False and "ranks above a complete one" in res["errors"][0]
    first.rank_over_complete_reason = "выручка втрое выше, пробел закрывается запросом цены"
    res = radar.submit_release([first, second])
    assert res["accepted"] and "warning" not in res
    # Complete first, then incomplete ones: no extra reason needed; 2 of 3 incomplete -> warning
    items = [ReleaseItem(unique_id="U-002", rank=1, selection_rationale="полное досье, лучший кандидат"),
             ReleaseItem(unique_id="U-001", rank=2, selection_rationale="второй по выручке",
                         accept_incomplete_reason="пробел только в цене"),
             ReleaseItem(unique_id="U-003", rank=3, selection_rationale="третий по выручке",
                         accept_incomplete_reason="пробел только в цене")]
    res = radar.submit_release(items)
    assert res["accepted"] and "2 of 3" in res["warning"]
    assert radar.complete_step("final", "Released three candidates, two incomplete.")["passed"]
    md = (radar.store.run_dir(run_id) / "artifacts" / "release.md").read_text(encoding="utf-8")
    assert md.index("**Внимание: досье 2 из 3 кандидатов неполные.**") < md.index("## 1.")
    section = md.split("## 2.", 1)[1]
    assert section.split("\n", 3)[2].startswith("> **Досье неполное.** Не хватает: нет цены")
    assert "> **Досье неполное.**" not in md.split("## 1.", 1)[1].split("## 2.", 1)[0]


# ---------------------------------------------------------------- D9
def test_company_profile_is_frozen_into_the_run(tmp_path):
    from pathlib import Path

    from radar_mcp.config import load_config
    from radar_mcp.engine import Radar
    root = Path(__file__).resolve().parents[1]
    profile = tmp_path / "company_profile.toml"
    profile.write_text('capabilities = ["синтез малых молекул"]\nmodalities = ["small_molecule"]\n'
                       'budget_rub_max = 500000000\npreferred_options = ["license", "manufacture"]\n'
                       'therapeutic_areas = ["онкология"]\n', encoding="utf-8")
    r = Radar(tmp_path / "runs", root / "domain", load_config(root / "radar.toml"), company_profile=profile)
    start = r.start_run(RunSpec(**SPEC))
    assert start["company_profile"] == "frozen into the run spec"
    spec = r.store.spec(start["run_id"])
    assert spec["company_profile"]["preferred_options"] == ["license", "manufacture"]
    profile.write_text('preferred_options = ["buy"]\n', encoding="utf-8")
    assert r.store.spec(start["run_id"])["company_profile"]["budget_rub_max"] == 5e8  # frozen copy
    with pytest.raises(GateError, match="company_profile.toml is not valid"):
        r.start_run(RunSpec(**SPEC))
    profile.unlink()
    assert "not set" in r.start_run(RunSpec(**SPEC))["company_profile"]


def test_company_profile_reaches_estimate_and_final(radar, tmp_path):
    path = tmp_path / "profile.toml"
    path.write_text('therapeutic_areas = ["онкология"]\nnotes = "только пероральные формы"\n', encoding="utf-8")
    radar.company_profile_path = path
    _, t = _to_estimate(radar)
    assert radar.get_task(t, "sonnet")["input"]["company_profile"]["notes"] == "только пероральные формы"
    example = (__import__("pathlib").Path(__file__).resolve().parents[1] / "company_profile.example.toml")
    import tomllib

    from radar_mcp.schemas import CompanyProfile
    CompanyProfile.model_validate(tomllib.loads(example.read_text(encoding="utf-8")))


# ---------------------------------------------------------------- A4
def test_non_smoke_profiles_need_a_smoke_run_on_the_harness(radar):
    assert radar.config.requires_smoke("codex") and not radar.config.requires_smoke("claude")
    assert radar.config.requires_smoke("other-harness")
    with pytest.raises(GateError, match="has no smoke run yet"):
        radar.start_run(RunSpec(**SPEC, harness="codex", profile="test"))
    radar.start_run(RunSpec(**SPEC, profile="test"))  # claude: not required
    _to_estimate(radar, harness="codex", profile="smoke")  # reaches the estimate step
    assert radar.store.smoke_passed("codex")["run_id"] == radar.store.active_run()
    assert radar.start_run(RunSpec(**SPEC, harness="codex", profile="test"))["profile"] == "test"
