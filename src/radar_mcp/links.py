"""Cross-registry link proposals for the dedup step (D5): a deterministic pre-step proposes which search records
may describe the same trial or drug; the dedup agent accepts or rejects each proposal with a reason."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

TITLE_THRESHOLD = 0.85
MIN_ID_LENGTH = 4


def norm_id(value: str) -> str:
    """'jRCT-2031230001 (OTHER, jRCT)' -> 'JRCT2031230001'. Only the identifier, before any '(' remark."""
    value = value.split("(", 1)[0]
    return re.sub(r"[^0-9A-Za-z]", "", unicodedata.normalize("NFKC", value)).upper()


def norm_title(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _ids(rec: dict) -> dict[str, str]:
    """Normalised identifier -> kind ('registry ID' or 'drug code') of a record."""
    out = {}
    for value in rec.get("drug_codes") or []:
        n = norm_id(value)
        if len(n) >= MIN_ID_LENGTH:
            out[n] = "код препарата"
    for value in [rec.get("registry_id") or "", *(rec.get("secondary_ids") or [])]:
        n = norm_id(value)
        if len(n) >= MIN_ID_LENGTH:
            out[n] = "номер в реестре"
    return out


def title_similarity(a: str | None, b: str | None) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, norm_title(a), norm_title(b)).ratio()


def proposals(records: list[dict]) -> list[dict]:
    """Pairwise link proposals with their reasons:
    (a) a shared registry ID, secondary ID or drug code;
    (b) records of different registries whose trial titles are at least TITLE_THRESHOLD similar, with the same
        sponsor or the same event date."""
    ids = {r["record_id"]: _ids(r) for r in records}
    out = []
    for i, a in enumerate(records):
        for b in records[i + 1:]:
            reasons = []
            shared = sorted(set(ids[a["record_id"]]) & set(ids[b["record_id"]]))
            for n in shared:
                reasons.append(f"общий {ids[a['record_id']][n]}: {n}")
            # Titles only across registries: one registry has one record per trial, and same-sponsor titles there
            # often differ only by the drug name.
            cross = norm_title(a.get("registry") or "") != norm_title(b.get("registry") or "")
            sim = title_similarity(a.get("trial_title"), b.get("trial_title")) if cross else 0.0
            if sim >= TITLE_THRESHOLD:
                same_sponsor = bool(a.get("sponsor")) and norm_title(a["sponsor"]) == norm_title(b.get("sponsor") or "")
                same_date = bool(a.get("event_date")) and a.get("event_date") == b.get("event_date")
                if same_sponsor or same_date:
                    what = "тот же спонсор" if same_sponsor else "та же дата события"
                    reasons.append(f"похожие названия исследований ({sim:.2f}) и {what}")
            if reasons:
                out.append({"record_ids": sorted([a["record_id"], b["record_id"]]), "reasons": reasons})
    return out


def decision_key(record_ids: list[str]) -> tuple[str, ...]:
    return tuple(sorted(record_ids))
