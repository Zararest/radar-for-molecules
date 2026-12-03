"""Fetching sources. Every source an agent cites must go through here, so the server holds its text."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import unicodedata

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader

USER_AGENT = "radar-poc/0.1 (research prototype)"
MAX_TEXT = 400_000
CTGOV_API = "https://clinicaltrials.gov/api/v2/studies"
CTGOV_COUNTRY = {"US": "United States", "JP": "Japan", "CN": "China"}


def normalize(text: str) -> str:
    """Normalization used for quote matching: case, whitespace, quotes and dashes."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"[‘’“”«»\"']", "", text)
    text = re.sub(r"[‐-―]", "-", text)
    return re.sub(r"\s+", " ", text).strip()


def _join_split_numbers(text: str) -> str:
    # HTML-to-text conversion can put a line break inside a number ("1\n8,1%"); run 2 showed this.
    return re.sub(r"(\d)[ \t]*\n\s*(?=\d)", r"\1", text)


def quote_in_text(quote: str, text: str) -> bool:
    if normalize(quote) in normalize(text):
        return True
    return normalize(_join_split_numbers(quote)) in normalize(_join_split_numbers(text))


_NUMBER = re.compile(r"\d+(?:[   ]\d{3})*(?:[.,]\d+)?")
_SCALE = {"тыс": 1e3, "thousand": 1e3, "млн": 1e6, "million": 1e6, "млрд": 1e9, "billion": 1e9}


def numbers_in(text: str) -> list[float]:
    """Every number a text may state, with readings for '59,405' (thousands or decimal), '%' and 'млн'."""
    text = _join_split_numbers(unicodedata.normalize("NFKC", text))
    out = []
    for m in _NUMBER.finditer(text):
        raw = re.sub(r"[   ]", "", m.group())
        readings = {float(raw.replace(",", "."))}
        if re.fullmatch(r"\d{1,3}(,\d{3})+", raw):
            readings.add(float(raw.replace(",", "")))
        tail = text[m.end():m.end() + 10].lower().lstrip()
        for word, k in _SCALE.items():
            if tail.startswith(word):
                readings |= {r * k for r in readings}
        out += [x for r in readings for x in (r, r / 100)]  # "18,1%" or "18,1 per 100" -> 0.181
    return out


def value_in_quote(values: list[float], quote: str) -> bool:
    """True if any of the values is stated in the quote (0.5 % tolerance for rounding)."""
    found = numbers_in(quote)
    return any(abs(n - v) <= 0.005 * abs(v) + 1e-9 for v in values for n in found)


def fetch_url(url: str) -> tuple[str, str, str]:
    """Return (title, text, content_type). Raises on network/HTTP errors."""
    with httpx.Client(follow_redirects=True, timeout=30, headers={"User-Agent": USER_AGENT}) as client:
        resp = client.get(url)
        resp.raise_for_status()
    ctype = resp.headers.get("content-type", "").split(";")[0].strip()
    if "pdf" in ctype or resp.content[:5] == b"%PDF-":
        title, text = pdf_text(resp.content)
        return title or url, text, "application/pdf"
    if "json" in ctype:
        return url, json.dumps(resp.json(), ensure_ascii=False, indent=1)[:MAX_TEXT], ctype
    if "html" in ctype or "xml" in ctype:
        title, text = html_text(resp.text, url)
        return title, text, ctype
    return url, resp.text[:MAX_TEXT], ctype


def html_text(html: str, url: str) -> tuple[str, str]:
    """(title, text) of an HTML page, as fetch_url renders it."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    title = soup.title.get_text(strip=True) if soup.title else url
    text = re.sub(r"\n\s*\n+", "\n\n", soup.get_text("\n"))
    return title or url, text[:MAX_TEXT]


# ----------------------------------------------------------------- optional browser backend (C4)
BROWSER_INSTALL = "pip install 'radar-mcp[browser]' && playwright install chromium"


def browser_backend():
    """A fetch function that renders pages in headless Chromium, or None when Playwright is not installed.
    Used only for registry entries with access "browser" (sites that block plain HTTP)."""
    if importlib.util.find_spec("playwright") is None:
        return None
    return playwright_fetch


def playwright_fetch(url: str) -> tuple[str, str, str]:
    """(title, text, content_type) of a page rendered in headless Chromium. Raises on navigation errors."""
    from playwright.sync_api import sync_playwright  # optional dependency

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            page = browser.new_page(user_agent=f"Mozilla/5.0 {USER_AGENT}")
            page.goto(url, wait_until="networkidle", timeout=60_000)
            html = page.content()
        finally:
            browser.close()
    title, text = html_text(html, url)
    return title, text, "text/html"


def pdf_text(data: bytes) -> tuple[str, str]:
    """(title, text) of a PDF. Each page starts with a '[стр. N]' marker so quotes can cite pages."""
    reader = PdfReader(io.BytesIO(data))
    title = str((reader.metadata or {}).get("/Title") or "").strip()
    parts, size = [], 0
    for n, page in enumerate(reader.pages, start=1):
        part = f"[стр. {n}]\n{(page.extract_text() or '').strip()}\n"
        parts.append(part)
        size += len(part)
        if size >= MAX_TEXT:
            break
    return title, "\n".join(parts)[:MAX_TEXT]


def ctgov_query(
    condition: str,
    intervention: str,
    country: str | None,
    phases: list[str],
    date_from: str | None,
    date_to: str | None,
    max_results: int,
    sort: str | None = None,
) -> tuple[list[dict], int | None]:
    """Query ClinicalTrials.gov API v2. Returns (raw study JSON objects, total count).
    date_from=None: no date filter (all trials of a drug)."""
    adv = ["AREA[InterventionType](DRUG OR BIOLOGICAL OR GENETIC)"]
    if date_from:
        adv.append(f"AREA[LastUpdatePostDate]RANGE[{date_from},{date_to}]")
    if phases:
        adv.append("AREA[Phase](" + " OR ".join(phases) + ")")
    if country:
        adv.append(f'AREA[LocationCountry]"{CTGOV_COUNTRY.get(country, country)}"')
    params = {
        "filter.advanced": " AND ".join(adv),
        "pageSize": str(min(max_results, 100)),
        "countTotal": "true",
    }
    if condition:
        params["query.cond"] = condition
    if intervention:
        params["query.intr"] = intervention
    if sort:
        params["sort"] = sort
    with httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT}) as client:
        resp = client.get(CTGOV_API, params=params)
        resp.raise_for_status()
        data = resp.json()
    return data.get("studies", []), data.get("totalCount")


def ctgov_secondary_ids(study: dict) -> list[str]:
    """Other registry IDs of a study (EudraCT, jRCT, ChiCTR, sponsor codes), for cross-registry dedup."""
    infos = study.get("protocolSection", {}).get("identificationModule", {}).get("secondaryIdInfos", [])
    return [" ".join(x for x in (i.get("id", ""), f"({i.get('type', '')}"
                                 + (f", {i['domain']}" if i.get("domain") else "") + ")") if x) for i in infos]


def render_ctgov_study(study: dict) -> tuple[str, str, str]:
    """Return (nct_id, title, readable text) for one study."""
    p = study.get("protocolSection", {})
    ident = p.get("identificationModule", {})
    status = p.get("statusModule", {})
    design = p.get("designModule", {})
    nct = ident.get("nctId", "?")
    lines = [
        f"ClinicalTrials.gov {nct}",
        f"Secondary IDs: {'; '.join(ctgov_secondary_ids(study))}",
        f"Title: {ident.get('briefTitle', '')}",
        f"Official title: {ident.get('officialTitle', '')}",
        f"Sponsor: {p.get('sponsorCollaboratorsModule', {}).get('leadSponsor', {}).get('name', '')}",
        f"Conditions: {', '.join(p.get('conditionsModule', {}).get('conditions', []))}",
        f"Phases: {', '.join(design.get('phases', []))}",
        f"Overall status: {status.get('overallStatus', '')}",
        f"Why stopped: {status.get('whyStopped', '')}",
        f"Start date: {status.get('startDateStruct', {}).get('date', '')}",
        f"First posted: {status.get('studyFirstPostDateStruct', {}).get('date', '')}",
        f"Last update posted: {status.get('lastUpdatePostDateStruct', {}).get('date', '')}",
        f"Results first posted: {status.get('resultsFirstPostDateStruct', {}).get('date', '')}",
        f"Enrollment: {design.get('enrollmentInfo', {}).get('count', '')}",
        f"Has results: {'yes' if study.get('hasResults') else 'no'}",
    ]
    for iv in p.get("armsInterventionsModule", {}).get("interventions", []):
        lines.append(f"Intervention: {iv.get('type', '')}: {iv.get('name', '')}"
                     f" (other names: {', '.join(iv.get('otherNames', []))}) - {iv.get('description', '')}")
    for arm in p.get("armsInterventionsModule", {}).get("armGroups", []):
        lines.append(f"Arm: {arm.get('label', '')} [{arm.get('type', '')}] - {arm.get('description', '')}")
    for out in p.get("outcomesModule", {}).get("primaryOutcomes", []):
        lines.append(f"Primary outcome: {out.get('measure', '')} ({out.get('timeFrame', '')})")
    countries = sorted({loc.get("country", "") for loc in p.get("contactsLocationsModule", {}).get("locations", [])})
    lines.append(f"Location countries: {', '.join(c for c in countries if c)}")
    lines.append(f"Brief summary: {p.get('descriptionModule', {}).get('briefSummary', '')}")
    lines.append(f"Eligibility: {p.get('eligibilityModule', {}).get('eligibilityCriteria', '')}")
    return nct, ident.get("briefTitle", nct), "\n".join(lines)
