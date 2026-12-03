"""Language lint (F4) with the domain glossary."""

from pathlib import Path

from radar_mcp import language

GLOSSARY = language.load_glossary(Path(__file__).resolve().parents[1] / "domain" / "pharma" / "glossary.md")


def lint(text, names=()):
    return language.lint([("f", text)], language.name_tokens(names), GLOSSARY)


def test_flags_english_abbreviations_latin_words_and_source_ids():
    res = lint("ОВ выше; OS 24 мес, rPFS 12 мес у mCRPC. Prostate cancer, статус recruiting (S-0012).")
    assert res["by_kind"] == {"source_id": 1, "english_abbreviation": 3, "latin_word": 3}
    assert "f: OS (пиши «ОВ»)" in res["examples"]


def test_allows_names_codes_genes_units_and_kept_latin_terms():
    text = ("Кандидат XYZ-101 (Example Bio) против энзалутамида и olaparib; мутации BRCA2, PD-L1, ген ATM; "
            "200 mg; фаза Ib/II; шкала ECOG 0–1; заявка NDA; данные ClinicalTrials.gov")
    assert lint(text, names=["XYZ-101", "Example Bio", "ClinicalTrials.gov"])["count"] == 0


def test_estimate_texts_skip_enums_ids_and_quotes():
    est = {"cohort": {"disease_state": "мКРРПЖ"}, "regimen": "внутрь", "recommendation": "watch",
           "sponsor_russia": {"status": "present", "note": "офис в Москве"},
           "evidence": [{"claim": "II фаза", "quote": "Phase 2 study", "source_id": "S-0001"}],
           "development_history": [{"registry_id": "NCT01234567", "status": "идёт набор", "phase": "II"}]}
    paths = [p for p, _ in language.estimate_texts(est)]
    assert paths == ["cohort.disease_state", "regimen", "evidence[0].claim", "development_history[0].status",
                     "sponsor_russia.note"]
