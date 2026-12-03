"""Live smoke check of the data tools against the real sites. Prints OK/FAIL per check. Not part of pytest.

Usage: .venv/bin/python scripts/check_sources.py
"""

from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from radar_mcp import registries, sources  # noqa: E402

PDF_URL = "https://www.w3.org/WAI/ER/tests/xhtml/testfiles/resources/pdf/dummy.pdf"


def check_clinrec_search():
    found = registries.clinrec_find(registries.clinrec_catalogue(), "мигрень")
    assert any(g["clinrec_id"].startswith("295_") for g in found), found
    return f"{len(found)} guidelines for 'мигрень': " + ", ".join(g["clinrec_id"] for g in found)


def check_clinrec_read():
    title, text = registries.clinrec_document("295_4")
    assert sources.quote_in_text("фреманезумаб 225 мг подкожно ежемесячно", text)
    return f"{title}: {len(text)} chars, {len(registries.text_sections(text))} sections, dose phrase found"


def check_price_limits():
    url, total, rows = registries.price_limits("ритуксимаб")
    assert rows and all(r["price_limit_rub_no_vat"] for r in rows), rows[:1]
    r = rows[0]
    return f"{total} rows; e.g. {r['trade_name']} {r['ru_number']}: {r['price_limit_text']} руб. без НДС"


def check_grls_search():
    url, total, rows = registries.grls_search("ритуксимаб")
    assert rows and rows[0]["card_url"], rows
    check_grls_search.card_url = rows[0]["card_url"]
    return f"{total} registrations; first: {rows[0]['trade_name']} {rows[0]['reg_number']}"


def check_grls_card():
    url = getattr(check_grls_search, "card_url", None)
    assert url, "no card URL (grls_search failed)"
    card = registries.grls_card(url)
    assert card["reg_number"] and card["forms"], card
    packs = sum(len(f["packs"]) for f in card["forms"])
    return f"{card['trade_name']} ({card['holder']}, {card['holder_country']}): {len(card['forms'])} forms, {packs} packs"


def check_pubs_search():
    hits, results = registries.epmc_search("fremanezumab chronic migraine", 3)
    assert results, hits
    url, title, text = registries.render_epmc(results[0])
    return f"{hits} hits; first: {title[:70]} ({url})"


def check_ctgov_all_trials():
    studies, total = sources.ctgov_query("", "fremanezumab", None, [], None, None, 50, sort="StudyFirstPostDate")
    assert studies, total
    with_ids = sum(1 for s in studies if sources.ctgov_secondary_ids(s))
    return f"{total} trials of fremanezumab, {with_ids} of {len(studies)} returned with secondary IDs"


def check_procurement_search():
    url, total, rows = registries.procurement_search("талазопариб")
    assert total and rows and rows[0]["number"] and rows[0]["initial_price_text"], (total, rows[:1])
    r = rows[0]
    return f"{total} purchases; newest: {r['law']} № {r['number']} {r['initial_price_text']} ({r['customer'][:50]})"


def check_patent_read():
    url, p, text = registries.patent_read("2611400")
    assert p["title"] and p["term_start"] and p["holders"], p
    return f"RU {p['number']}: {p['title'][:50]} - {p['status'][:40]}; {len(text)} chars"


def check_browser_backend():
    fetch = sources.browser_backend()
    if fetch is None:
        return "skipped: Playwright is not installed (optional extra radar-mcp[browser])"
    title, text, _ = fetch("https://www.chictr.org.cn/searchproj.html")
    assert len(text.strip()) > 200, text[:200]
    return f"ChiCTR search page through the browser: {len(text)} chars, title {title[:50]}"


def check_pdf():
    title, text, ctype = sources.fetch_url(PDF_URL)
    assert ctype == "application/pdf" and "[стр. 1]" in text, (ctype, text[:200])
    return f"{len(text)} chars from {PDF_URL}"


CHECKS = [check_clinrec_search, check_clinrec_read, check_price_limits, check_grls_search, check_grls_card,
          check_pubs_search, check_ctgov_all_trials, check_procurement_search, check_patent_read,
          check_browser_backend, check_pdf]


def main() -> int:
    failed = 0
    for check in CHECKS:
        name = check.__name__.removeprefix("check_")
        started = time.monotonic()
        try:
            detail = check()
            print(f"OK    {name:18} {time.monotonic() - started:5.1f}s  {detail}")
        except Exception as e:
            failed += 1
            print(f"FAIL  {name:18} {time.monotonic() - started:5.1f}s  {type(e).__name__}: {e}")
            print("      " + traceback.format_exc().strip().splitlines()[-2].strip())
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
