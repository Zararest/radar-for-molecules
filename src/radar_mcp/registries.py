"""Deterministic data tools for registries reachable with plain HTTP: Russian clinical guidelines, the price
limits register, ГРЛС, Europe PMC. Network calls are thin; parsing and rendering are pure functions (tested on
recorded responses). Every rendered text keeps the site's own labels so that quotes can be checked against it."""

from __future__ import annotations

import re
import ssl
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import certifi
import httpx
from bs4 import BeautifulSoup

from .sources import MAX_TEXT, USER_AGENT

CR_API = "https://apicr.minzdrav.gov.ru/api.ashx"
CR_PAGE = "https://cr.minzdrav.gov.ru/view-cr/{id}"
CR_AGE = {1: "взрослые", 2: "дети", 3: "взрослые и дети"}
CATALOGUE_TTL = 24 * 3600
PL_URL = "https://pots.minzdrav.gov.ru/public_price_limits"
GRLS_URL = "https://grls.rosminzdrav.ru/GRLS.aspx"
GRLS_CARD_HOSTS = ("grls.rosminzdrav.ru", "grls.minzdrav.gov.ru")
EPMC_API = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
MSK = timezone(timedelta(hours=3))
RU_MONTHS = {"янв": 1, "фев": 2, "мар": 3, "апр": 4, "мая": 5, "май": 5, "июн": 6, "июл": 7, "авг": 8,
             "сен": 9, "окт": 10, "ноя": 11, "дек": 12}

_catalogue: dict = {"at": 0.0, "items": None}


def _tls() -> ssl.SSLContext:
    """Certificate check against both the system trust store and certifi's bundle: some Russian state sites
    (zakupki.gov.ru) use a national root CA that is in the system store of machines that trust it, not in certifi."""
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(certifi.where())
    return ctx


def _client() -> httpx.Client:
    return httpx.Client(follow_redirects=True, timeout=90, headers={"User-Agent": USER_AGENT}, verify=_tls())


def _get(url: str, params: dict | None = None) -> httpx.Response:
    with _client() as client:
        resp = client.get(url, params=params)
        resp.raise_for_status()
    return resp


def html_to_text(html: str) -> str:
    """HTML fragment to plain text: one line per paragraph, list item or table row; cells joined by ' | '."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "img"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for cell in soup.find_all(["td", "th"]):
        cell.append(" | ")
    for tag in soup.find_all(["p", "div", "li", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6"]):
        tag.insert(0, "\n")
        tag.append("\n")
    text = re.sub(r"[ \t\xa0]+", " ", soup.get_text(""))
    text = re.sub(r" ?\| *\n", "\n", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{2,}", "\n", text).strip()


def _value(node) -> str:
    """Text of a node; for form fields (the ГРЛС card shows values in inputs) the field's value."""
    if node is None:
        return ""
    if node.name == "input":
        return (node.get("value") or "").strip()
    return re.sub(r"\s+", " ", node.get_text(" ")).strip()


# ----------------------------------------------------------------- clinical guidelines (КР)
def _ms_date(raw: str | None) -> str:
    m = re.search(r"\d+", raw or "")
    return datetime.fromtimestamp(int(m.group()) / 1000, MSK).date().isoformat() if m else ""


def clinrec_catalogue() -> list[dict]:
    """The guideline catalogue, cached per server process for a day."""
    if _catalogue["items"] is None or time.time() - _catalogue["at"] > CATALOGUE_TTL:
        _catalogue["items"] = _get(CR_API, {"op": "GetJsonClinrecs"}).json()
        _catalogue["at"] = time.time()
    return _catalogue["items"]


def clinrec_find(catalogue: list[dict], query: str, limit: int = 20) -> list[dict]:
    """Guidelines whose name contains every word of the query, or whose ICD-10 codes start with the query.
    Applied guidelines first, then the newest."""
    q = query.strip()
    icd = re.fullmatch(r"[A-Za-z]\d{2}(\.\d+)?", q)
    words = [w for w in q.lower().split() if w]
    hits = []
    for item in catalogue:
        if icd:
            ok = any(code.upper().startswith(q.upper()) for code in item.get("Mkb") or [])
        else:
            ok = bool(words) and all(w in item.get("name", "").lower() for w in words)
        if ok:
            hits.append(item)
    hits.sort(key=lambda x: _ms_date(x.get("publish_date")), reverse=True)
    hits.sort(key=lambda x: x.get("apply_status") != "Применяется")
    return [{"clinrec_id": x["id"], "name": x.get("name", "").strip(), "version": x.get("version"),
             "publish_date": _ms_date(x.get("publish_date")), "age_group": CR_AGE.get(x.get("age"), ""),
             "status": x.get("apply_status", ""), "icd10": (x.get("Mkb") or [])[:12],
             "url": CR_PAGE.format(id=x["id"])} for x in hits[:limit]]


def render_clinrec(doc: dict) -> tuple[str, str]:
    """(title, text) of a full guideline from GetClinrec2. Sections become '## <heading>' lines."""
    age = ", ".join(a for a, flag in (("взрослые", doc.get("adult")), ("дети", doc.get("child"))) if flag)
    lines = [
        f"Клинические рекомендации: {doc.get('name', '').strip()}",
        f"ID: {doc.get('id')}; версия: {doc.get('version')}",
        f"МКБ-10: {(doc.get('mkb') or '').strip()}",
        f"Дата публикации: {(doc.get('publish_date') or '')[:10]}",
        f"Статус: {doc.get('apply_status', '')}",
        f"Возрастная группа: {age}",
        f"Одобрены научно-практическим советом: {'да' if doc.get('NPC_approved') else 'нет'}",
    ]
    for sec in (doc.get("obj") or {}).get("sections", []):
        if sec.get("donotsearch"):  # the raw source document (a duplicate of all sections) and the title page
            continue
        lines += ["", f"## {sec.get('title', '').strip()}", html_to_text(sec.get("content") or "")]
    title = f"{doc.get('name', '').strip()} (КР {doc.get('id')}, версия {doc.get('version')})"
    text = "\n".join(lines)
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + "\n[текст обрезан]"
    return title, text


def clinrec_document(clinrec_id: str) -> tuple[str, str]:
    if not re.fullmatch(r"\d+_\d+", clinrec_id):
        raise ValueError(f"clinrec_id looks like '295_4' (code_version), got '{clinrec_id}'.")
    doc = _get(CR_API, {"op": "GetClinrec2", "id": clinrec_id, "ssid": ""}).json()
    if not isinstance(doc, dict) or not doc.get("obj"):
        raise ValueError(f"No guideline text for {clinrec_id}.")
    return render_clinrec(doc)


def text_sections(text: str) -> list[dict]:
    """'## ' headings of a rendered guideline with their positions in the text."""
    marks = list(re.finditer(r"^## (.+)$", text, flags=re.MULTILINE))
    return [{"heading": m.group(1).strip(), "start": m.start(),
             "end": marks[i + 1].start() if i + 1 < len(marks) else len(text)} for i, m in enumerate(marks)]


# ----------------------------------------------------------------- price limits (ЖНВЛП)
def ru_date(raw: str) -> str:
    """'09 окт. 2026' -> '2026-10-09' ('' if not a date)."""
    m = re.match(r"(\d{1,2})\s+([а-яё]+)\.?\s+(\d{4})", raw.strip().lower())
    month = RU_MONTHS.get(m.group(2)[:3]) if m else None
    return f"{m.group(3)}-{month:02d}-{int(m.group(1)):02d}" if month else ""


def ru_number(raw: str) -> float | None:
    raw = re.sub(r"[\s\xa0]", "", raw).replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def price_limits_url(query: str) -> str:
    q = query.strip()
    key = "q[reg_nr_eq]" if re.match(r"(ЛП|ЛСР|Р N|П N|РК-ЛС)", q) else "q[index_search]"
    return f"{PL_URL}?{urlencode({key: q, 'per_page': 100})}"


_PL_FIELDS = {
    "Номер реестровой записи": "registry_record",
    "Лекарственная форма, дозировка, упаковка (полная)": "form_dosage_pack",
    "МНН": "inn",
    "Владелец РУ/производитель/упаковщик/Выпускающий контроль": "holder_and_manufacturers",
    "Предельная цена руб. без НДС": "price_limit_text",
    "Дата регистрации цены": "price_registered_text",
    "Номер РУ": "ru_number",
    "Номер решения": "decision_number",
    "Дата вступления в силу": "effective_date_text",
}


def parse_price_limits(html: str) -> tuple[int, list[dict]]:
    """(total found, rows) of a price limits search page."""
    soup = BeautifulSoup(html, "html.parser")
    total = 0
    for li in soup.find_all("li", class_="page-total-item"):
        m = re.search(r"Найдено:\s*(\d+)", li.get_text(" "))
        if m:
            total = int(m.group(1))
            break
    rows = []
    for tr in soup.find_all("tr", class_="mz-register-row"):
        name = tr.find("div", class_="font_lato_bold")
        row = {"trade_name": _value(name)}
        for head in tr.find_all(class_="table_input_header"):
            key = _PL_FIELDS.get(_value(head).rstrip(":").strip())
            val = head.find_next_sibling(class_="table_input_value")
            if not key or val is None:
                continue
            badge = val.find(attrs={"data-original-title": True})
            if badge is not None:
                row["status"] = badge["data-original-title"]
                badge.decompose()
            row[key] = _value(val)
        row["holder"] = row.get("holder_and_manufacturers", "").split(";")[0].strip()
        row["price_limit_rub_no_vat"] = ru_number(row.get("price_limit_text", ""))
        row["price_registered"] = ru_date(row.get("price_registered_text", ""))
        row["effective_date"] = ru_date(row.get("effective_date_text", ""))
        rows.append(row)
    return total, rows


def render_price_limits(query: str, total: int, rows: list[dict]) -> str:
    lines = [f"Государственный реестр предельных отпускных цен. Поиск: «{query}». Найдено: {total}"]
    if not rows:
        lines.append("Записей не найдено.")
    for r in rows:
        status = f" ({r['status']})" if r.get("status") else ""
        lines += [
            "---",
            f"Торговое наименование: {r.get('trade_name', '')}",
            f"МНН: {r.get('inn', '')}",
            f"Лекарственная форма, дозировка, упаковка (полная): {r.get('form_dosage_pack', '')}",
            f"Владелец РУ/производитель/упаковщик/Выпускающий контроль: {r.get('holder_and_manufacturers', '')}",
            f"Номер РУ: {r.get('ru_number', '')}",
            f"Предельная цена руб. без НДС: {r.get('price_limit_text', '')}",
            f"Дата регистрации цены: {r.get('price_registered_text', '')}{status}",
            f"Номер решения: {r.get('decision_number', '')}",
            f"Дата вступления в силу: {r.get('effective_date_text', '')}",
            f"Номер реестровой записи: {r.get('registry_record', '')}",
        ]
    return "\n".join(lines)


def price_limits(query: str) -> tuple[str, int, list[dict]]:
    """(url, total, rows). Network."""
    url = price_limits_url(query)
    total, rows = parse_price_limits(_get(url).text)
    return url, total, rows


# ----------------------------------------------------------------- ГРЛС
def parse_grls_search(html: str) -> tuple[int, list[dict]]:
    """(total found, rows) of a ГРЛС search result page (table ctl00_plate_gr)."""
    soup = BeautifulSoup(html, "html.parser")
    m = re.search(r"Найдено:\s*(\d+)", soup.get_text(" "))
    table = soup.find(id="ctl00_plate_gr")
    rows = []
    if table is not None:
        keys = ["n", "trade_name", "inn", "form", "holder", "holder_country", "reg_number", "reg_date",
                "valid_until", "reissue_date", "status", "decision_date"]
        for tr in table.find_all("tr"):
            g = re.search(r"det\('([0-9a-fA-F-]{36})',\s*(\d)", tr.get("onclick", ""))
            if not g:
                continue
            cells = [_value(td) for td in tr.find_all("td")]
            row = dict(zip(keys, cells))
            row.pop("n", None)
            page = "Grls_viewFS_v2.aspx" if g.group(2) == "1" else "Grls_View_v2.aspx"
            row["card_url"] = f"https://grls.rosminzdrav.ru/{page}?routingGuid={g.group(1)}"
            rows.append(row)
    return (int(m.group(1)) if m else len(rows)), rows


def render_grls_search(query: str, total: int, rows: list[dict]) -> str:
    lines = [f"ГРЛС, поиск: «{query}». Найдено: {total}"]
    for r in rows:
        lines.append(" | ".join([r.get("trade_name", ""), r.get("inn", ""), r.get("form", ""), r.get("holder", ""),
                                 r.get("holder_country", ""), r.get("reg_number", ""),
                                 f"рег. {r.get('reg_date', '')}", f"состояние {r.get('status', '')}",
                                 r.get("card_url", "")]))
    return "\n".join(lines)


def grls_search(query: str, page_size: int = 50) -> tuple[str, int, list[dict]]:
    """Search ГРЛС by INN, then by trade name if nothing was found (an ASP.NET form post). Network.
    Returns (canonical url of the search, total, rows)."""
    with _client() as client:
        for field, url_key in (("ctl00$plate$txtMNN", "MnnR"), ("ctl00$plate$txtTorg", "TradeNmR")):
            page = client.get(GRLS_URL)
            page.raise_for_status()
            soup = BeautifulSoup(page.text, "html.parser")
            form = {i["name"]: i.get("value", "") for i in soup.find_all("input", type="hidden") if i.get("name")}
            form.update({field: query, "ctl00$plate$isFS": "0", "ctl00$plate$txtRecordOnPageCount": str(page_size),
                         "ctl00$plate$bSeek": "Найти"})
            resp = client.post(str(page.url), data=form)
            resp.raise_for_status()
            total, rows = parse_grls_search(resp.text)
            if rows:
                break
    return f"{GRLS_URL}?{urlencode({url_key: query})}", total, rows


def _table_rows(table) -> list[list[str]]:
    if table is None:
        return []
    return [[_value(td) for td in tr.find_all("td")] for tr in table.find_all("tr") if tr.find("td")]


def parse_grls_card(html: str) -> dict:
    """Fields of a ГРЛС registration card (Grls_View_v2.aspx)."""
    soup = BeautifulSoup(html, "html.parser")

    def field(id_: str) -> str:
        return _value(soup.find(id=f"ctl00_plate_{id_}"))

    forms: list[dict] = []
    drugforms = soup.find(id="ctl00_plate_drugforms")
    for tr in drugforms.find_all("tr", class_="hi_sys") if drugforms else []:
        tds = tr.find_all("td")
        packs = [_value(li) for li in tr.find_all("li")]
        if packs and forms:
            forms[-1]["packs"] += packs
        elif len(tds) >= 4:
            forms.append({"form": _value(tds[0]), "dosage": _value(tds[1]), "shelf_life": _value(tds[2]),
                          "storage": _value(tds[3]), "packs": []})
        elif len(tds) == 2 and forms:  # a second shelf life / storage line of the same form
            forms[-1]["shelf_life"] += f"; {_value(tds[0])}"
            forms[-1]["storage"] += f"; {_value(tds[1])}"
    manufacturing = [{"stage": r[1], "organization": r[2], "country": r[4]}
                     for r in _table_rows(soup.find(id="ctl00_plate_gr_mnf")) if len(r) >= 5]
    atc = [r[0] for r in _table_rows(soup.find(id="ctl00_plate_grATC")) if r and r[0]]
    ftg = [r[0] for r in _table_rows(soup.find(id="ctl00_plate_grFTG")) if r and r[0]]
    return {
        "reg_number": field("RegNr"), "reg_date": field("RegDate"), "decision_date": field("txtResDate"),
        "circulation_until": field("txtCirculationPeriod"), "holder": field("MnfClNmR"),
        "holder_country": field("CountryClR"), "trade_name": field("TradeNmR"), "inn": field("Innr"),
        "forms": forms, "manufacturing": manufacturing, "atc": atc, "pharmacotherapeutic_group": ftg,
        "essential_drugs_list": field("txtNecessary"),
    }


def render_grls_card(card: dict) -> str:
    lines = [
        "ГРЛС: регистрационное удостоверение лекарственного препарата",
        f"Номер РУ: {card['reg_number']}",
        f"Дата регистрации: {card['reg_date']}",
        f"Дата решения: {card['decision_date']}",
        f"Разрешён ввод в гражданский оборот до: {card['circulation_until']}",
        f"Держатель или владелец РУ: {card['holder']}",
        f"Страна держателя: {card['holder_country']}",
        f"Торговое наименование: {card['trade_name']}",
        f"МНН или группировочное наименование: {card['inn']}",
    ]
    for f in card["forms"]:
        lines.append(f"Лекарственная форма: {f['form']}; дозировка: {f['dosage']}; срок годности: {f['shelf_life']}; "
                     f"условия хранения: {f['storage']}")
        lines += [f"Упаковка: {p}" for p in f["packs"]]
    lines += [f"Стадия производства: {m['stage']} - {m['organization']} ({m['country']})" for m in card["manufacturing"]]
    lines += [f"Код АТХ: {a}" for a in card["atc"]]
    lines += [f"Фармакотерапевтическая группа: {g}" for g in card["pharmacotherapeutic_group"]]
    lines.append(f"Наличие лекарственного препарата в перечне ЖНВЛП: {card['essential_drugs_list']}")
    return "\n".join(lines)


def grls_card(url: str) -> dict:
    """Fetch and parse a card. Network."""
    if not (any(h in url for h in GRLS_CARD_HOSTS) and "routingGuid=" in url):
        raise ValueError("Expected a ГРЛС card link: https://grls.rosminzdrav.ru/Grls_View_v2.aspx?routingGuid=...")
    card = parse_grls_card(_get(url).text)
    if not card["reg_number"] and not card["trade_name"]:
        raise ValueError("The card page has no registration data (wrong routingGuid?).")
    return card


# ----------------------------------------------------------------- Europe PMC
def render_epmc(result: dict) -> tuple[str, str, str]:
    """(url, title, text) of one Europe PMC search result (resultType=core)."""
    src, rid = result.get("source", "MED"), result.get("id", "")
    journal = (result.get("journalInfo") or {}).get("journal", {}).get("title", "")
    types = ", ".join((result.get("pubTypeList") or {}).get("pubType", []))
    abstract = html_to_text(result.get("abstractText") or "") or "(no abstract)"
    title = html_to_text(result.get("title") or "")
    text = "\n".join([
        f"Europe PMC {src}/{rid}",
        f"Title: {title}",
        f"Authors: {result.get('authorString', '')}",
        f"Journal: {journal}",
        f"Year: {result.get('pubYear', '')}; first published: {result.get('firstPublicationDate', '')}",
        f"DOI: {result.get('doi', '')}; PMID: {result.get('pmid', '')}; PMCID: {result.get('pmcid', '')}",
        f"Publication types: {types}",
        f"Abstract: {abstract}",
    ])
    return f"https://europepmc.org/article/{src}/{rid}", title, text


def epmc_search(query: str, limit: int) -> tuple[int, list[dict]]:
    """(hit count, raw results). Network."""
    data = _get(EPMC_API, {"query": query, "format": "json", "resultType": "core",
                           "pageSize": str(max(1, min(limit, 25)))}).json()
    return data.get("hitCount", 0), data.get("resultList", {}).get("result", [])


# ----------------------------------------------------------------- procurement (zakupki.gov.ru)
PROC_URL = "https://zakupki.gov.ru/epz/order/extendedsearch/results.html"
PROC_BASE = "https://zakupki.gov.ru"


def procurement_url(query: str, per_page: int = 50) -> str:
    """Search of the unified procurement system (44-ФЗ and 223-ФЗ), newest updates first."""
    return f"{PROC_URL}?{urlencode({'searchString': query.strip(), 'morphology': 'on', 'sortBy': 'UPDATE_DATE', 'sortDirection': 'false', 'recordsPerPage': f'_{per_page}'})}"


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def parse_procurement(html: str) -> tuple[int, list[dict]]:
    """(total found, purchases) of a zakupki.gov.ru search results page."""
    soup = BeautifulSoup(html, "html.parser")
    total_node = soup.find(class_="search-results__total")
    m = re.search(r"(\d[\d\s\xa0]*)", total_node.get_text(" ") if total_node else "")
    rows = []
    for block in soup.find_all(class_="search-registry-entry-block"):
        head = block.find(class_="registry-entry__header-top__title")
        law_method = _clean(head.get_text(" ")) if head else ""
        law, _, method = law_method.partition(" ")
        number = block.find(class_="registry-entry__header-mid__number")
        link = number.find("a") if number else None
        status = block.find(class_="registry-entry__header-mid__title")
        row = {"law": law, "method": method.strip(), "number": _clean(number.get_text(" ")).lstrip("№ ").strip()
               if number else "", "status": _clean(status.get_text(" ")) if status else "",
               "url": (PROC_BASE + link["href"] if link["href"].startswith("/") else link["href"])
               if link and link.get("href") else "",
               "subject": "", "customer": ""}
        for b in block.find_all(class_="registry-entry__body-block"):
            title = _clean(b.find(class_="registry-entry__body-title").get_text(" ")) if b.find(
                class_="registry-entry__body-title") else ""
            value = b.find(class_=["registry-entry__body-value", "registry-entry__body-href"])
            value = _clean(value.get_text(" ")) if value else ""
            if title.startswith("Объект закупки"):
                row["subject"] = value
            elif title.startswith(("Заказчик", "Организация, осуществляющая")):
                row["customer"] = value
                row["customer_role"] = title
        price = block.find(class_="price-block__value")
        row["initial_price_text"] = _clean(price.get_text(" ")) if price else ""
        row["initial_price_rub"] = ru_number(row["initial_price_text"].replace("₽", ""))
        titles = block.find_all(class_="data-block__title")
        for t in titles:
            val = t.find_next_sibling(class_="data-block__value")
            key = {"Размещено": "posted", "Обновлено": "updated",
                   "Окончание подачи заявок": "deadline"}.get(_clean(t.get_text(" ")))
            if key and val is not None:
                row[key] = _clean(val.get_text(" "))
        rows.append(row)
    total = int(re.sub(r"\D", "", m.group(1))) if m else len(rows)
    return total, rows


def render_procurement(query: str, total: int, rows: list[dict]) -> str:
    lines = [f"Единая информационная система в сфере закупок. Поиск: «{query}». Найдено: {total} записей"]
    if not rows:
        lines.append("Закупок не найдено.")
    for r in rows:
        lines += [
            "---",
            f"{r['law']} {r['method']}",
            f"№ {r['number']} - {r['status']}",
            f"Объект закупки: {r['subject']}",
            f"{r.get('customer_role') or 'Заказчик'}: {r['customer']}",
            f"Начальная цена: {r['initial_price_text']}",
            f"Размещено: {r.get('posted', '')}; Обновлено: {r.get('updated', '')}; "
            f"Окончание подачи заявок: {r.get('deadline', '')}",
            f"Ссылка: {r['url']}",
        ]
    return "\n".join(lines)


def procurement_search(query: str) -> tuple[str, int, list[dict]]:
    """(url, total, rows). Network."""
    url = procurement_url(query)
    total, rows = parse_procurement(_get(url).text)
    return url, total, rows


# ----------------------------------------------------------------- Rospatent (new.fips.ru)
FIPS_URL = "https://new.fips.ru/registers-doc-view/fips_servlet?DB=RUPAT&DocNumber={n}&TypeFile=html"
PATENT_TERM_YEARS = 20


def patent_url(number: str) -> str:
    core = re.sub(r"\s+[A-ZА-Я]\d?\s*$", "", number.strip().upper())  # drop a kind code such as 'C2'
    digits = re.sub(r"\D", "", core)
    if not 5 <= len(digits) <= 8:
        raise ValueError(f"A Russian patent number has 5-8 digits (e.g. 2611400 or RU 2 611 400), got '{number}'.")
    return FIPS_URL.format(n=digits)


def _dmy(raw: str) -> str:
    """'23.04.2015' -> '2015-04-23' ('' if none)."""
    m = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", raw or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else ""


def parse_patent(html: str) -> dict:
    """Bibliographic fields of a patent page of the Rospatent register. The expiry is stated only when the
    page gives it (extension); otherwise `term_end_estimate` = start of the term + 20 years."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    number = soup.find(id="top4")
    kind = soup.find(id="top6")
    title = soup.find(id="B542")
    status, fee = "", ""
    for tr in soup.select("table.Status tr"):
        cells = tr.find_all("td")
        if len(cells) >= 2:
            label, value = _clean(cells[0].get_text(" ")), _clean(cells[1].get_text(" "))
            if label.startswith("Статус"):
                status = value
            elif label.startswith("Пошлина"):
                fee = value
    bib = soup.find(id="bib")
    bib_text = _clean(bib.get_text(" ")) if bib else ""

    def after(label: str) -> str:
        m = re.search(re.escape(label) + r"\s*:?\s*([^()]*?)(?=\s*\(\d{2}\)|\s*Дата |\s*Приоритет|\s*Адрес|$)",
                      bib_text)
        return m.group(1).strip(" ,") if m else ""

    holder = re.search(r"\(73\) Патентообладатель\(и\):\s*(.+?)(?=\s*\(\d{2}\)|$)", bib_text)
    authors = re.search(r"\(72\) Автор\(ы\):\s*(.+?)(?=\s*\(73\)|$)", bib_text)
    application = re.search(r"\(21\)\(22\) Заявка:\s*(\d+)\s*,\s*(\d{2}\.\d{2}\.\d{4})", bib_text)
    start = _dmy(after("(24) Дата начала отсчета срока действия патента"))
    extended = re.search(r"продл[её]н[^.]*?до\s*(\d{2}\.\d{2}\.\d{4})", soup.get_text(" "), flags=re.I)
    abstract = soup.find(id="Abs")
    out = {
        "number": _clean(number.get_text(" ")) if number else "", "kind": _clean(kind.get_text(" ")) if kind else "",
        "title": _clean(title.get_text(" ")).removeprefix("(54)").strip() if title else "",
        "status": status, "fee": fee,
        "application": application.group(1) if application else "",
        "application_date": _dmy(application.group(2)) if application else "",
        "term_start": start, "registered": _dmy(after("Дата регистрации")),
        "published": _dmy(after("(45) Опубликовано")),
        "holders": holder.group(1).strip() if holder else "",
        "authors": authors.group(1).strip() if authors else "",
        "extended_until": _dmy(extended.group(1)) if extended else "",
        "abstract": _clean(abstract.get_text(" ")).removeprefix("(57) Реферат:").strip() if abstract else "",
    }
    if start and not out["extended_until"]:
        y, rest = start.split("-", 1)
        out["term_end_estimate"] = f"{int(y) + PATENT_TERM_YEARS}-{rest}"
    return out


def render_patent(p: dict, page_text: str) -> str:
    lines = [
        f"Роспатент: патент RU {p['number']} {p['kind']}",
        f"(54) Название: {p['title']}",
        f"Статус: {p['status']}",
        f"Пошлина: {p['fee']}",
        f"(21)(22) Заявка: {p['application']}, {p['application_date']}",
        f"(24) Дата начала отсчета срока действия патента: {p['term_start']}",
        f"Дата регистрации: {p['registered']}",
        f"(45) Опубликовано: {p['published']}",
        f"(73) Патентообладатель(и): {p['holders']}",
        f"(72) Автор(ы): {p['authors']}",
    ]
    if p["extended_until"]:
        lines.append(f"Срок действия продлён до: {p['extended_until']}")
    lines += ["", "Текст страницы реестра:", page_text]
    text = "\n".join(lines)
    return text[:MAX_TEXT]


def patent_read(number: str) -> tuple[str, dict, str]:
    """(url, parsed fields, text to cache). Network. The page is in windows-1251."""
    url = patent_url(number)
    resp = _get(url)
    html = resp.content.decode("cp1251", errors="replace")
    p = parse_patent(html)
    if not p["number"] and not p["title"]:
        raise ValueError(f"No patent document for {number} in the Rospatent register.")
    return url, p, render_patent(p, html_to_text(html.split("<body", 1)[-1]))
