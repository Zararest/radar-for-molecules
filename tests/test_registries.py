"""Data tools on recorded responses (tests/fixtures, trimmed real answers; no network)."""

import io
import json
from pathlib import Path

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from radar_mcp import registries, sources
from radar_mcp.config import load_config
from radar_mcp.engine import GateError, Radar
from radar_mcp.schemas import RunSpec, SearchTaskIn

FIX = Path(__file__).parent / "fixtures"
PHRASE = "фреманезумаб 225 мг подкожно ежемесячно"


def _fixture(name):
    text = (FIX / name).read_text(encoding="utf-8")
    return json.loads(text) if name.endswith(".json") else text


def test_clinrec_catalogue_search():
    cat = _fixture("clinrec_catalogue.json")
    found = registries.clinrec_find(cat, "мигрень")
    assert {g["clinrec_id"] for g in found} == {"295_4", "169_2"}
    adult = next(g for g in found if g["clinrec_id"] == "295_4")
    assert adult["age_group"] == "взрослые" and adult["publish_date"] == "2024-10-25"
    assert adult["status"] == "Применяется" and adult["url"].endswith("/view-cr/295_4")
    assert {g["clinrec_id"] for g in registries.clinrec_find(cat, "G43.1")} == {"295_4", "169_2"}
    assert registries.clinrec_find(cat, "рак молочной")[0]["name"].startswith("Рак молочной железы")
    assert registries.clinrec_find(cat, "несуществующая болезнь") == []


def test_clinrec_text_has_sections_and_a_quotable_dose():
    title, text = registries.render_clinrec(_fixture("clinrec_295_4.json"))
    assert title == "Мигрень (КР 295_4, версия 4)"
    assert "Возрастная группа: взрослые" in text
    assert "Исходный документ" not in text  # the raw duplicate is skipped
    headings = [s["heading"] for s in registries.text_sections(text)]
    assert "3. Лечение" in headings and "1.3 Эпидемиология заболевания или состояния" in headings
    assert sources.quote_in_text(PHRASE + " или 675 мг подкожно один раз в три месяца", text)
    treatment = next(s for s in registries.text_sections(text) if s["heading"] == "3. Лечение")
    assert PHRASE in text[treatment["start"]:treatment["end"]]
    assert "<p>" not in text


def test_price_limits_parsing():
    total, rows = registries.parse_price_limits(_fixture("price_limits_rituximab.html"))
    assert total == 30 and len(rows) == 3
    r = rows[0]
    assert r["trade_name"] == "Реддитукс®" and r["inn"] == "Ритуксимаб"
    assert r["ru_number"] == "ЛП-№(015881)-(РГ-RU)"
    assert r["price_limit_rub_no_vat"] == 32104.0 and r["price_registered"] == "2026-10-09"
    assert r["status"] == "Действующее" and r["holder"].startswith("Д-р Редди")
    assert "50.0 мл" in r["form_dosage_pack"]
    text = registries.render_price_limits("ритуксимаб", total, rows)
    quote = "Предельная цена руб. без НДС: 32 104,00"
    assert sources.quote_in_text(quote, text) and sources.value_in_quote([32104], quote)
    assert registries.parse_price_limits(_fixture("price_limits_empty.html")) == (0, [])


def test_price_limits_url():
    assert "q%5Bindex_search%5D" in registries.price_limits_url("ритуксимаб")
    assert "q%5Breg_nr_eq%5D" in registries.price_limits_url("ЛП-№(015881)-(РГ-RU)")


def test_grls_search_parsing():
    total, rows = registries.parse_grls_search(_fixture("grls_search_rituximab.html"))
    assert total == 7 and len(rows) == 7
    assert rows[0]["trade_name"] == "Реддитукс®" and rows[0]["reg_number"] == "ЛП-№(015881)-(РГ-RU)"
    assert rows[0]["holder_country"] == "Индия" and rows[0]["status"] == "Д"
    assert rows[0]["card_url"] == ("https://grls.rosminzdrav.ru/Grls_View_v2.aspx?"
                                   "routingGuid=ff264df4-7f48-4aa6-926d-ad9dec0a4451")


def test_grls_card_parsing():
    card = registries.parse_grls_card(_fixture("grls_card_reddituks.html"))
    assert card["reg_number"] == "ЛП-№(015881)-(РГ-RU)" and card["reg_date"] == "17.07.2026"
    assert card["holder"] == "Д-р Редди'с Лабораторис Лтд" and card["holder_country"] == "Индия"
    assert card["trade_name"] == "Реддитукс®" and card["inn"] == "Ритуксимаб"
    form = card["forms"][0]
    assert form["dosage"] == "10 мг/мл" and form["shelf_life"] == "3 года"
    assert "50 мл - флаконы - пачки картонные - По рецепту" in form["packs"]
    assert card["atc"] == ["L01FA01"] and card["essential_drugs_list"] == "Да"
    text = registries.render_grls_card(card)
    assert sources.quote_in_text("Упаковка: 50 мл - флаконы - пачки картонные", text)
    with pytest.raises(ValueError):
        registries.grls_card("https://example.com/page")


def test_europepmc_parsing():
    result = _fixture("europepmc_fremanezumab.json")["resultList"]["result"][0]
    url, title, text = registries.render_epmc(result)
    assert url == "https://europepmc.org/article/MED/42873441"
    assert title.startswith("Current Evidence on the Use of Calcitonin")
    assert "DOI: 10.1007/s11916-026-01567-4" in text and "Journal: Current pain and headache reports" in text
    assert "Purpose of review\nThis is a narrative review" in text  # HTML headings of the abstract become lines


def _pdf(pages):
    """A tiny PDF with one line of text per page."""
    writer = PdfWriter()
    for line in pages:
        page = writer.add_blank_page(width=300, height=200)
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 20 100 Td ({line}) Tj ET".encode())
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.add_metadata({"/Title": "Cancer register report"})
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_pdf_text_keeps_page_markers():
    title, text = sources.pdf_text(_pdf(["Incidence 12.5 per 100000", "Mortality 4.1 per 100000"]))
    assert title == "Cancer register report"
    assert text.index("[стр. 1]") < text.index("Incidence 12.5") < text.index("[стр. 2]") < text.index("Mortality")


def test_ctgov_secondary_ids():
    study = {"protocolSection": {"identificationModule": {"nctId": "NCT07832266", "briefTitle": "T",
             "secondaryIdInfos": [{"id": "NCI-2026-06933", "type": "OTHER", "domain": "NCI-Clinical Trials Registry"},
                                  {"id": "2025-000123-45", "type": "EUDRACT_NUMBER"}]}}}
    assert sources.ctgov_secondary_ids(study) == ["NCI-2026-06933 (OTHER, NCI-Clinical Trials Registry)",
                                                  "2025-000123-45 (EUDRACT_NUMBER)"]
    assert "Secondary IDs: NCI-2026-06933" in sources.render_ctgov_study(study)[2]


# ----------------------------------------------------------------- engine wiring (network replaced)
@pytest.fixture
def radar(tmp_path):
    domain = tmp_path / "domain" / "pharma"
    domain.mkdir(parents=True)
    (domain / "common.md").write_text("common rules", encoding="utf-8")
    config = load_config(Path(__file__).resolve().parents[1] / "radar.toml")
    r = Radar(tmp_path / "runs", tmp_path / "domain", config)
    r.start_run(RunSpec(target="migraine", period_from="2026-09-01", period_to="2026-11-25", countries=["US"]))
    return r


def test_tools_are_gated_by_step(radar, monkeypatch):
    (task,) = radar.create_tasks("search", [SearchTaskIn(country="US", focus="ctgov")])["task_ids"]
    with pytest.raises(GateError, match="not available at step 'search'"):
        radar.clinrec_read(task, "295_4")
    with pytest.raises(GateError, match="not available at step 'search'"):
        radar.price_limits(task, "ритуксимаб")
    with pytest.raises(GateError, match="needs `intervention`"):
        radar.ctgov_search(task, all_trials_of_drug=True)
    epmc = _fixture("europepmc_fremanezumab.json")
    monkeypatch.setattr(registries, "epmc_search", lambda q, n: (epmc["hitCount"], epmc["resultList"]["result"]))
    pubs = radar.pubs_search(task, "fremanezumab chronic migraine")
    assert pubs["returned"] == 3
    src = radar.store.source(radar.store.active_run(), pubs["publications"][0]["source_id"])
    assert src["kind"] == "publication" and "Abstract: Purpose of review" in src["text"]


def test_clinrec_read_toc_and_section(radar, monkeypatch):
    monkeypatch.setattr(registries, "clinrec_document",
                        lambda cid: registries.render_clinrec(_fixture("clinrec_295_4.json")))
    run_id = radar.store.active_run()
    monkeypatch.setattr(radar, "_task_with_tool", lambda run, task, tool: {"step": "estimate"})
    toc = radar.clinrec_read("T-x", "295_4")
    assert "3. Лечение" in [s["heading"] for s in toc["sections"]]
    assert toc["header"].startswith("Клинические рекомендации: Мигрень")
    part = radar.clinrec_read("T-x", "295_4", section="лечение")
    assert part["source_id"] == toc["source_id"] and PHRASE in part["text"]
    src = radar.store.source(run_id, toc["source_id"])
    assert src["url"] == "https://cr.minzdrav.gov.ru/view-cr/295_4" and src["kind"] == "clinrec"
    with pytest.raises(GateError, match="No section heading"):
        radar.clinrec_read("T-x", "295_4", section="нет такого раздела")


# ----------------------------------------------------------------- procurement and patents (C2)
def test_procurement_parsing():
    total, rows = registries.parse_procurement(_fixture("zakupki_talazoparib.html"))
    assert total == 645 and len(rows) == 3
    first, _, third = rows
    assert first["law"] == "44-ФЗ" and first["method"] == "Электронный аукцион"
    assert first["number"] == "0194200000526006075" and first["initial_price_rub"] == 2499123.39
    assert first["customer_role"].startswith("Организация, осуществляющая")
    assert first["url"].startswith("https://zakupki.gov.ru/epz/order/notice/") and first["posted"] == "25.11.2026"
    assert third["law"] == "223-ФЗ" and third["customer_role"] == "Заказчик" and "Талазопариб" in third["subject"]
    assert third["url"].startswith("https://zakupki.gov.ru/223/")
    text = registries.render_procurement("талазопариб", total, rows)
    assert "Найдено: 645 записей" in text and "Начальная цена: 10 026 489,90 ₽" in text
    assert "searchString=" in registries.procurement_url("талазопариб")


def test_patent_parsing():
    html = (FIX / "fips_2611400.html").read_bytes().decode("cp1251")
    p = registries.parse_patent(html)
    assert p["number"] == "2 611 400" and p["kind"] == "C2"
    assert p["title"] == "Ранозаживляющий гель для наружного применения"
    assert p["status"].startswith("не действует") and p["application"] == "2015115143"
    assert p["term_start"] == "2015-04-23" and p["published"] == "2017-02-21"
    assert p["term_end_estimate"] == "2035-04-23" and not p["extended_until"]
    assert "ЗАО ВИТЦ" in p["holders"] and "таурин" in p["abstract"]
    text = registries.render_patent(p, registries.html_to_text(html))
    assert sources.quote_in_text("(24) Дата начала отсчета срока действия патента: 2015-04-23", text)
    assert registries.patent_url("RU 2 611 400 C2").endswith("DocNumber=2611400&TypeFile=html")
    with pytest.raises(ValueError, match="5-8 digits"):
        registries.patent_url("12")
    extended = html.replace("Пошлина:", "Срок действия патента продлен до 23.04.2038. Пошлина:")
    assert registries.parse_patent(extended)["extended_until"] == "2038-04-23"
    assert "term_end_estimate" not in registries.parse_patent(extended)


def test_procurement_and_patent_tools_cache_sources(radar, monkeypatch):
    total, rows = registries.parse_procurement(_fixture("zakupki_talazoparib.html"))
    monkeypatch.setattr(registries, "procurement_search", lambda q: ("https://zakupki.gov.ru/x?q=1", total, rows))
    html = (FIX / "fips_2611400.html").read_bytes().decode("cp1251")
    p = registries.parse_patent(html)
    monkeypatch.setattr(registries, "patent_read", lambda n: (registries.patent_url(n), p,
                                                             registries.render_patent(p, "text")))
    (task,) = radar.create_tasks("search", [SearchTaskIn(country="US", focus="ctgov")])["task_ids"]
    with pytest.raises(GateError, match="not available at step 'search'"):
        radar.procurement_search(task, "талазопариб")
    monkeypatch.setattr(radar, "_task_with_tool", lambda run, task, tool: {"step": "estimate"})
    res = radar.procurement_search("T-x", "талазопариб")
    run_id = radar.store.active_run()
    assert res["total_found"] == 645 and radar.store.source(run_id, res["source_id"])["kind"] == "procurement"
    pat = radar.patent_read("T-x", "2611400")
    assert pat["term_end_estimate"] == "2035-04-23" and "assumption" in pat["note"]
    assert radar.patent_read("T-x", "2611400")["source_id"] == pat["source_id"]


# ----------------------------------------------------------------- browser fetch (C4)
def test_fetch_source_dispatches_browser_hosts(tmp_path):
    root = Path(__file__).resolve().parents[1]
    config = load_config(root / "radar.toml")
    calls = []

    def fake_browser(url):
        calls.append(url)
        return "ChiCTR", "Registration number: ChiCTR2600000001. " * 5, "text/html"

    def make(browser):
        r = Radar(tmp_path / f"runs-{bool(browser)}", root / "domain", config, browser=browser)
        r.start_run(RunSpec(target="migraine", period_from="2026-09-01", period_to="2026-11-25", countries=["US"]))
        return r

    without = make(None)
    without.browser = None  # as if Playwright were not installed
    with pytest.raises(GateError, match="needs the browser backend") as e:
        without.fetch_source("https://www.chictr.org.cn/showproj.html?proj=1")
    assert "radar-mcp[browser]" in str(e.value)
    log = (without.store.run_dir(without.store.active_run()) / "log.jsonl").read_text(encoding="utf-8")
    assert '"source_skipped"' in log and "T-CHICTR" in log

    with_browser = make(fake_browser)
    res = with_browser.fetch_source("https://www.chictr.org.cn/showproj.html?proj=1")
    assert calls == ["https://www.chictr.org.cn/showproj.html?proj=1"] and res["title"] == "ChiCTR"
    # Hosts that are not 'browser' in the registry never go through the browser
    import radar_mcp.sources as src_mod
    original = src_mod.fetch_url
    src_mod.fetch_url = lambda url: ("Page", "plain http page text " * 10, "text/html")
    try:
        with_browser.fetch_source("https://www.pmda.go.jp/page")
    finally:
        src_mod.fetch_url = original
    assert len(calls) == 1
    assert sources.browser_backend() is None or callable(sources.browser_backend())
