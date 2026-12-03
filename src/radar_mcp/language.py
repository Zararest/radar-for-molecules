"""Glossary (domain/<domain>/glossary.md) and the language lint of Russian free text.

The lint is a warning, not a refusal: it flags Latin words in Russian fields and English abbreviations where the
glossary has a Russian one, so false positives can be measured before anything is enforced.
Allowed in Latin: drug names and codes (the candidate's, competitors', standard of care), sponsors, source names,
tokens with digits (codes, genes, registry IDs), all-capital abbreviations (genes, biomarkers, organisations),
units, INN-like drug names, and what the glossary itself keeps in Latin in its Russian column.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

LATIN = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-'’/.][A-Za-z0-9]+)*")
SOURCE_ID = re.compile(r"(?<![\w-])S-\d{4}(?![\w-])")
ROMAN = re.compile(r"[IVX]+[ab]?(?:/[IVX]+[ab]?)*")  # trial phases: Ib/II, IIa
UNITS = {"mg", "mcg", "ug", "kg", "ml", "dl", "iu", "mmol", "nmol", "umol", "mm", "cm", "ng", "pg", "kda", "mg/m2",
         "mg/kg", "mg/ml"}
# Endings of international nonproprietary names: a Latin drug name is allowed as written in the source.
INN_STEMS = ("mab", "nib", "parib", "lisib", "ciclib", "lutamide", "terone", "relix", "tide", "cept", "gliflozin",
             "gliptin", "vir", "statin", "tecan", "taxel", "platin", "rubicin", "mustine", "zomib", "degib",
             "kinra", "leucel", "dronate", "azole", "olol", "pril", "sartan", "triptan", "gepant",
             "lukast", "setron", "prazole", "dipine", "afil", "relin", "rsen", "siran", "tinib", "zumab", "ximab")
MAX_EXAMPLES = 10


@dataclass
class Glossary:
    entries: list[dict] = field(default_factory=list)
    ru_abbr: dict[str, str] = field(default_factory=dict)   # English abbreviation -> Russian abbreviation
    kept_latin: set[str] = field(default_factory=set)       # Latin tokens of the Russian columns (lower case)


def _cell(text: str) -> str:
    text = text.strip()
    return "" if text in ("—", "-", "") else text


def load_glossary(path: Path) -> Glossary:
    """Parse the glossary table: | English | Англ. сокр. | Русский термин | Рус. сокр. |"""
    g = Glossary()
    if not path.exists():
        return g
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = [c for c in line.strip().strip("|").split("|")]
        if not line.startswith("|") or len(cells) != 4 or set(cells[0].strip()) <= {"-"} or cells[0].strip() == "English":
            continue
        en, en_abbr, ru, ru_abbr = (_cell(c) for c in cells)
        g.entries.append({"en": en, "en_abbr": en_abbr, "ru": ru, "ru_abbr": ru_abbr})
        if en_abbr and ru_abbr:
            g.ru_abbr[en_abbr] = ru_abbr
        g.kept_latin |= {t.lower() for t in LATIN.findall(f"{ru} {ru_abbr}")}
    return g


def name_tokens(names) -> set[str]:
    """Lower-case Latin tokens of names (drug names, codes, sponsors, source names) allowed in Russian text."""
    out = set()
    for n in names:
        if n:
            out |= {t.lower() for t in LATIN.findall(str(n))}
    return out


def _allowed_latin(tok: str, allowed: set[str], glossary: Glossary) -> bool:
    low = tok.lower()
    return (len(tok) < 2 or any(c.isdigit() for c in tok) or bool(ROMAN.fullmatch(tok))
            or low in allowed or low in glossary.kept_latin or low in UNITS
            or (tok.isupper() and len(tok) <= 8)
            or any(low.endswith(s) and len(low) > len(s) + 2 for s in INN_STEMS))


def lint_text(text: str, allowed: set[str], glossary: Glossary) -> list[dict]:
    issues = [{"kind": "source_id", "token": m.group(), "hint": "номер источника - в evidence, не в тексте"}
              for m in SOURCE_ID.finditer(text)]
    for tok in LATIN.findall(SOURCE_ID.sub(" ", text)):
        if tok in glossary.ru_abbr:
            issues.append({"kind": "english_abbreviation", "token": tok, "hint": f"пиши «{glossary.ru_abbr[tok]}»"})
        elif not _allowed_latin(tok, allowed, glossary):
            issues.append({"kind": "latin_word", "token": tok, "hint": "переведи на русский (см. глоссарий)"})
    return issues


def lint(fields: list[tuple[str, str]], allowed: set[str], glossary: Glossary) -> dict:
    """Lint (path, text) pairs. Returns counts by kind and up to MAX_EXAMPLES examples."""
    found = []
    for path, text in fields:
        found += [{"field": path, **i} for i in lint_text(text, allowed, glossary)]
    by_kind: dict[str, int] = {}
    for i in found:
        by_kind[i["kind"]] = by_kind.get(i["kind"], 0) + 1
    return {"count": len(found), "by_kind": by_kind,
            "examples": [f"{i['field']}: {i['token']} ({i['hint']})" for i in found[:MAX_EXAMPLES]]}


def _dict(value) -> dict:
    """A nested object, or {} (older runs stored some fields in other shapes)."""
    return value if isinstance(value, dict) else {}


def _add(out: list, path: str, value) -> None:
    if isinstance(value, str) and value.strip():
        out.append((path, value))


def record_texts(rec: dict) -> list[tuple[str, str]]:
    """Russian free text of a search record: indication and population (the original wording stays in quotes)."""
    out: list[tuple[str, str]] = []
    rid = rec.get("record_id", "record")
    for k in ("indication", "population"):
        _add(out, f"{rid}.{k}", rec.get(k))
    return out


def estimate_texts(e: dict) -> list[tuple[str, str]]:
    """Russian free text of an estimate (or of its sections): no enums, names, IDs or quotes."""
    out: list[tuple[str, str]] = []
    for k, v in _dict(e.get("cohort")).items():
        _add(out, f"cohort.{k}", v)
    for k in ("regimen", "clinical_evidence", "comparability", "patents_rights", "main_reason", "main_risk",
              "revisit_condition", "reasoning"):
        _add(out, k, e.get(k))
    for i, v in enumerate(e.get("data_gaps") or []):
        _add(out, f"data_gaps[{i}]", v)
    h = _dict(e.get("handoff"))
    _add(out, "handoff.notes", h.get("notes"))
    for i, v in enumerate(h.get("open_questions") or []):
        _add(out, f"handoff.open_questions[{i}]", v)
    for i, ev in enumerate(e.get("evidence") or []):
        _add(out, f"evidence[{i}].claim", ev.get("claim"))
    for i, d in enumerate(e.get("development_history") or []):
        _add(out, f"development_history[{i}].status", d.get("status"))
        _add(out, f"development_history[{i}].results_summary", d.get("results_summary"))
    for i, c in enumerate(e.get("competitors") or []):
        for k in ("drug_class", "status", "note"):
            _add(out, f"competitors[{i}].{k}", c.get(k))
    for i, a in enumerate(e.get("russia_alternatives") or []):
        _add(out, f"russia_alternatives[{i}].note", a.get("note"))
    for k, v in _dict(e.get("options_considered")).items():
        _add(out, f"options_considered.{k}", v)
    for k in ("candidate_class", "what_is_new"):
        _add(out, f"novelty.{k}", _dict(e.get("novelty")).get(k))
    _add(out, "sponsor_russia.note", _dict(e.get("sponsor_russia")).get("note"))
    for k in ("sponsor_portfolio_russia", "russian_trials"):
        _add(out, f"{k}.summary", _dict(e.get(k)).get("summary"))
    if not e.get("reimbursement_from_context"):
        _add(out, "reimbursement.note", _dict(e.get("reimbursement")).get("note"))
    _add(out, "launch_year.note", _dict(e.get("launch_year")).get("note"))
    return out


def context_texts(c: dict) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    _add(out, "disease", c.get("disease"))
    for n in c.get("funnel") or []:
        _add(out, f"funnel[{n.get('node_id')}].label", n.get("label"))
        _add(out, f"funnel[{n.get('node_id')}].note", n.get("note"))
    g = c.get("guideline") or {}
    _add(out, "guideline.note", g.get("note"))
    for i, r in enumerate(g.get("recommended") or []):
        for k in ("line", "goal", "therapies"):
            _add(out, f"guideline.recommended[{i}].{k}", r.get(k))
    for i, d in enumerate(c.get("standard_of_care") or []):
        for k in ("role", "note"):
            _add(out, f"standard_of_care[{i}].{k}", d.get(k))
    _add(out, "reimbursement.note", (c.get("reimbursement") or {}).get("note"))
    for i, v in enumerate(c.get("data_gaps") or []):
        _add(out, f"data_gaps[{i}]", v)
    h = c.get("handoff") or {}
    _add(out, "handoff.notes", h.get("notes"))
    for i, v in enumerate(h.get("open_questions") or []):
        _add(out, f"handoff.open_questions[{i}]", v)
    return out


def allowed_for(candidate: dict | None = None, estimate: dict | None = None, context: dict | None = None,
                source_names=()) -> set[str]:
    """Latin tokens allowed in a candidate's texts: its names, codes and sponsors, the estimate's competitor names,
    the context's standard of care, and source names."""
    names = list(source_names)
    if candidate:
        names += [candidate.get("canonical_name"), *candidate.get("aliases", [])]
        for r in candidate.get("records", []):
            names += [r.get("drug_name"), *r.get("drug_codes", []), r.get("sponsor"), r.get("developer_partners"),
                      r.get("registry")]
    if estimate:
        names += [c.get("name") for c in estimate.get("competitors") or []]
        names += [a.get("name") for a in estimate.get("russia_alternatives") or []]
    if context:
        for d in context.get("standard_of_care") or []:
            names += [d.get("inn"), *d.get("trade_names", [])]
    return name_tokens(names)


def lint_run(targets: list[dict], clusters: list[dict], estimates: dict[str, dict], context: dict | None,
             source_names, glossary: Glossary) -> dict:
    """Lint of a run's current records: per candidate (its search records' indication and population plus its
    estimate) and the market context. `estimates` by unique_id."""
    by_id = {t["record_id"]: t for t in targets}
    out: dict = {"candidates": {}, "context": None}
    for c in clusters:
        cand = {**c, "records": [by_id[r] for r in c["member_record_ids"] if r in by_id]}
        est = estimates.get(c["unique_id"])
        texts = [x for r in cand["records"] for x in record_texts(r)] + (estimate_texts(est) if est else [])
        out["candidates"][c["unique_id"]] = lint(texts, allowed_for(cand, est, context, source_names), glossary)
    if context:
        out["context"] = lint(context_texts(context), allowed_for(context=context, source_names=source_names),
                              glossary)
    return out
