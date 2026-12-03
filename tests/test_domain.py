"""Domain instructions: source registry (C1), generated parts, fixed structure (E1), server-check list,
glossary (F3) and the repository blocklist (E2)."""

import ast
import re
import subprocess
from pathlib import Path

import pytest

from radar_mcp import checks, domain_docs, language, source_registry
from radar_mcp.store import GateError

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = ROOT / "domain" / "pharma"
SRC = ROOT / "src" / "radar_mcp"


# ---------------------------------------------------------------- source registry
def test_registry_covers_every_required_source():
    sources = source_registry.load(DOMAIN / "sources.toml")
    names = " ".join(f"{s.id} {s.name}" for s in sources)
    for needle in ("ClinicalTrials.gov", "FDA", "Drugs@FDA", "Purple Book", "DailyMed", "jRCT", "JPRN", "MHLW",
                   "PMDA", "CDE", "ChiCTR", "NMPA", "ГРЛС: поиск", "ГРЛС: карточка", "предельные", "Клинические",
                   "Росстат", "ЕМИСС", "Раковый регистр", "Госзакупки", "Роспатент", "ЕАПВ", "Europe PMC"):
        assert needle in names, needle
    by_id = {s.id: s for s in sources}
    assert by_id["RU-KR"].status == "works" and by_id["T-CDE"].status == "blocked"
    assert all(s.notes.strip() for s in sources)


def test_registry_subsets_and_url_matching():
    sources = source_registry.load(DOMAIN / "sources.toml")
    jp = {s["id"] for s in source_registry.for_task(sources, "search", "JP")}
    assert {"T-CTG", "T-JRCT", "R-PMDA", "PUB-EPMC"} <= jp and not jp & {"R-FDA", "T-CDE", "RU-KR"}
    assert {s["id"] for s in source_registry.for_task(sources, "search", "GLOBAL")} >= {"R-FDA", "T-CDE"}
    context = {s["id"] for s in source_registry.for_task(sources, "context")}
    assert "RU-PRICES" in context and "T-CTG" not in context
    assert source_registry.for_task(sources, "dedup") == []
    assert len(source_registry.for_task(sources, "estimate")) == len(sources)
    match = lambda url: source_registry.match_url(sources, url)  # noqa: E731
    assert match("https://grls.rosminzdrav.ru/Grls_View_v2.aspx?routingGuid=x") == "RU-GRLS-CARD"
    assert match("https://grls.rosminzdrav.ru/GRLS.aspx?MnnR=x") == "RU-GRLS-SEARCH"
    assert match("https://www.ebi.ac.uk/europepmc/webservices/rest/search") == "PUB-EPMC"
    assert match("https://clinicaltrials.gov/study/NCT01234567") == "T-CTG"
    assert match("https://example.org/page") is None


def test_generated_domain_parts_are_current():
    assert domain_docs.stale(DOMAIN) == []


# ---------------------------------------------------------------- instruction structure (E1)
SECTIONS = ["Цель", "Вход и выход", "Порядок работы", "Правила", "Источники", "Поля", "Что проверяет сервер",
            "Пояснения"]
OPTIONAL = {"Пояснения"}


def test_every_instruction_file_has_the_fixed_structure():
    for name in domain_docs.STEP_FILES:
        text = (DOMAIN / name).read_text(encoding="utf-8")
        found = re.findall(r"^## (.+)$", text, flags=re.M)
        assert [h for h in found if h in SECTIONS] == found, (name, found)  # no other top-level sections
        assert [s for s in SECTIONS if s in found] == found, (name, "order")
        assert set(SECTIONS) - OPTIONAL <= set(found), (name, set(SECTIONS) - set(found))
        rules = text.split("## Правила", 1)[1].split("\n## ", 1)[0]
        numbered = re.findall(r"^\d+\. (.*)$", rules, flags=re.M)  # top-level rules (sub-lists are indented)
        assert numbered, name
        unmarked = [r for r in numbered if not r.startswith(("**Обязательно", "**Желательно", "**Можно"))]
        assert not unmarked, (name, unmarked)


def test_agent_roles_keep_only_the_bootstrap():
    for path in (ROOT / "instructions" / "agents").glob("*.md"):
        body = path.read_text(encoding="utf-8").split("---\n", 2)[2]
        assert "get_task" in body and "Последнее сообщение" in body
        assert len(body.strip().splitlines()) <= 5, path.name  # the procedure lives in domain/


# ---------------------------------------------------------------- server checks
def _template(node) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
    if isinstance(node, ast.BinOp):
        return (_template(node.left) or "{}") + (_template(node.right) or "{}")
    return None


# Agent-facing code of engine.py that refuses or warns (main-agent methods are left out).
REFUSING = {"_run", "_task_for_step", "_task_with_tool", "_quote_error", "_handoff_errors", "_evidence_errors",
            "_model_check", "get_item", "get_reference", "_link_issues", "complete_task", "ctgov_search", "clinrec_read", "fetch_source",
            "read_source", "find_in_source", "add_target_record", "get_records", "submit_clusters",
            "_partition_issues", "_sourced_number_errors", "_source_errors", "_funnel_errors", "submit_context",
            "_market_errors", "submit_market", "_section_errors", "_watch_errors", "_deprioritize_error", "submit_estimate_section",
            "submit_estimate", "submit_verdict", "submit_release"}


def _messages() -> list[str]:
    """Refusal and warning message templates of the agent-facing code and the schema validators."""
    out = []
    for path, only in ((SRC / "engine.py", REFUSING), (SRC / "schemas.py", None)):
        for fn in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(fn, ast.FunctionDef) or (only is not None and fn.name not in only):
                continue
            if fn.name == "_period":  # RunSpec: main agent
                continue
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and n.args and getattr(n.func, "attr", getattr(n.func, "id", "")) in (
                        "GateError", "ValueError", "append"):
                    out.append(_template(n.args[0]))
                elif isinstance(n, ast.Return) and n.value is not None:
                    out.append(_template(n.value))
                elif isinstance(n, ast.ListComp):
                    out.append(_template(n.elt))
                elif isinstance(n, ast.List):
                    out += [_template(e) for e in n.elts]
    return sorted({m for m in out if m and len(m) > 15})


def test_every_server_message_is_described_for_agents():
    messages = _messages()
    keys = [k for c in checks.CHECKS for k in c.keys]
    assert len(messages) > 50
    undocumented = [m for m in messages if not any(k in m for k in keys)]
    assert not undocumented, undocumented
    stale = [k for k in keys if not any(k in m for m in messages)]
    assert not stale, stale


def test_every_step_has_server_checks():
    for step in domain_docs.STEP_FILES.values():
        assert checks.for_step(step), step


# ---------------------------------------------------------------- glossary
def test_glossary_is_parsable_and_covers_the_core_terms():
    g = language.load_glossary(DOMAIN / "glossary.md")
    assert len(g.entries) >= 40
    for en, ru in (("OS", "ОВ"), ("PFS", "ВБП"), ("rPFS", "рВБП"), ("ORR", "ЧОО"), ("mHSPC", "мГЧРПЖ"),
                   ("mCRPC", "мКРРПЖ"), ("ADT", "АДТ"), ("PSMA", "ПСМА"), ("MA", "РУ"), ("INN", "МНН")):
        assert g.ru_abbr[en] == ru
    assert {"ecog", "nda", "brca1/2"} <= g.kept_latin
    assert g.ru_abbr["ADR"] == "НР" and g.ru_abbr["AE"] == "НЯ"


def test_glossary_gives_the_context_of_ambiguous_terms():
    ru = {e["en"]: e["ru"] for e in language.load_glossary(DOMAIN / "glossary.md").entries}
    assert "побочное действие" in ru["adverse event"] and "в результатах исследования" in ru["adverse event"]
    assert "побочное действие" in ru["adverse drug reaction"]
    assert "категория ответа" in ru["stable disease"] and "стабильное течение" in ru["stable disease"]
    assert "категория ответа" in ru["progressive disease"] and "прогрессирующее течение" in ru["progressive disease"]
    assert ru["randomized"].startswith("рандомизированное") and "не «случайное»" in ru["randomized"]
    for en in ("open-label", "double-blind", "placebo-controlled", "arm", "response", "label", "indication",
               "enrollment", "approval"):
        assert "(" in ru[en] or " - " in ru[en], en


def test_brief_and_reference_parts(tmp_path):
    from radar_mcp.config import load_config
    from radar_mcp.engine import Radar
    from radar_mcp.schemas import RunSpec, SearchTaskIn
    radar = Radar(tmp_path / "runs", ROOT / "domain", load_config(ROOT / "radar.toml"))
    radar.start_run(RunSpec(target="рак предстательной железы", period_from="2026-09-01", period_to="2026-11-25",
                            countries=["US"]))
    (t,) = radar.create_tasks("search", [SearchTaskIn(country="US", focus="trials")])["task_ids"]
    task = radar.get_task(t, "sonnet")
    brief = task["brief"]
    assert "## Порядок работы" in brief and "## Правила" in brief and "# Глоссарий" not in brief
    assert "## Поля" not in brief and "## Что проверяет сервер" not in brief
    assert {"glossary", "sources", "fields", "schema", "server_checks", "explanations"} == set(task["reference"])
    assert "# Глоссарий" in radar.get_reference(t, "glossary")["content"]
    sources = radar.get_reference(t, "sources")["content"]
    ids = {s["id"] for s in sources["registry"]}
    assert "T-CTG" in ids and "R-FDA" in ids and "R-PMDA" not in ids and all(s["notes"] for s in sources["registry"])
    assert "Что взять" in sources["how_to_use"] or "|" in sources["how_to_use"]
    assert "`event_date`" in radar.get_reference(t, "fields")["content"]
    assert "date_kind" in radar.get_reference(t, "schema")["content"]["properties"]
    assert "Цитата" in radar.get_reference(t, "server_checks")["content"]
    with pytest.raises(GateError, match="Unknown reference part"):
        radar.get_reference(t, "context")


# ---------------------------------------------------------------- repository hygiene (E2)
BLOCKLIST = ["слайд", "кейс", "презентац", "Изварино", "Izvarino", "ChatGPT"]


def test_tracked_files_have_no_blocked_words():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    files += subprocess.run(["git", "ls-files", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True,
                            text=True, check=True).stdout.split()
    hits = []
    for name in files:
        path = ROOT / name
        if path.resolve() == Path(__file__).resolve() or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8").lower()
        except UnicodeDecodeError:
            continue
        hits += [f"{name}: {w}" for w in BLOCKLIST if w.lower() in text]
    assert not hits, hits
