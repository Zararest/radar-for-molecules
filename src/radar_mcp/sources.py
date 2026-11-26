"""Fetching sources. Every source an agent cites must go through here, so the server holds its text."""

from __future__ import annotations

import json
import re
import unicodedata

import httpx
from bs4 import BeautifulSoup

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


def quote_in_text(quote: str, text: str) -> bool:
    return normalize(quote) in normalize(text)


def fetch_url(url: str) -> tuple[str, str, str]:
    """Return (title, text, content_type). Raises on network/HTTP errors."""
    with httpx.Client(follow_redirects=True, timeout=30, headers={"User-Agent": USER_AGENT}) as client:
        resp = client.get(url)
        resp.raise_for_status()
    ctype = resp.headers.get("content-type", "").split(";")[0].strip()
    if "pdf" in ctype:
        raise ValueError("PDF sources are not supported in the POC")
    if "json" in ctype:
        return url, json.dumps(resp.json(), ensure_ascii=False, indent=1)[:MAX_TEXT], ctype
    if "html" in ctype or "xml" in ctype:
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        title = soup.title.get_text(strip=True) if soup.title else url
        text = re.sub(r"\n\s*\n+", "\n\n", soup.get_text("\n"))
        return title, text[:MAX_TEXT], ctype
    return url, resp.text[:MAX_TEXT], ctype


def ctgov_query(
    condition: str,
    intervention: str,
    country: str | None,
    phases: list[str],
    date_from: str,
    date_to: str,
    max_results: int,
) -> tuple[list[dict], int | None]:
    """Query ClinicalTrials.gov API v2. Returns (raw study JSON objects, total count)."""
    adv = [
        "AREA[InterventionType](DRUG OR BIOLOGICAL OR GENETIC)",
        f"AREA[LastUpdatePostDate]RANGE[{date_from},{date_to}]",
    ]
    if phases:
        adv.append("AREA[Phase](" + " OR ".join(phases) + ")")
    if country:
        adv.append(f'AREA[LocationCountry]"{CTGOV_COUNTRY.get(country, country)}"')
    params = {
        "query.cond": condition,
        "filter.advanced": " AND ".join(adv),
        "pageSize": str(min(max_results, 50)),
        "countTotal": "true",
    }
    if intervention:
        params["query.intr"] = intervention
    with httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT}) as client:
        resp = client.get(CTGOV_API, params=params)
        resp.raise_for_status()
        data = resp.json()
    return data.get("studies", []), data.get("totalCount")


def render_ctgov_study(study: dict) -> tuple[str, str, str]:
    """Return (nct_id, title, readable text) for one study."""
    p = study.get("protocolSection", {})
    ident = p.get("identificationModule", {})
    status = p.get("statusModule", {})
    design = p.get("designModule", {})
    nct = ident.get("nctId", "?")
    lines = [
        f"ClinicalTrials.gov {nct}",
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
