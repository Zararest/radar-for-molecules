"""Deterministic release rendering: fixed template, all content copied from the database."""

from __future__ import annotations

ACTION_RU = {
    "develop": "Собственная разработка",
    "license": "Лицензирование",
    "manufacture": "Производство",
    "watch": "Наблюдать",
    "deprioritize": "Снизить приоритет",
}
VERDICT_RU = {"complete": "досье полное, всё можно проверить", "incomplete": "досье неполное", None: "нет вердикта"}


def _rub(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ") + " ₽"


def render_release(spec: dict, run_id: str, artifact: dict) -> str:
    lines = [
        f"# Выпуск радара {run_id}",
        "",
        f"- Цель: {spec['target']}",
        f"- Период: {spec['period_from']} — {spec['period_to']}",
        f"- Страны: {', '.join(spec['countries'])}",
        f"- Комментарии: {spec.get('comments') or '—'}",
        "",
    ]
    for item in artifact["items"]:
        sel, cand, est, ver = item["selection"], item["candidate"], item["estimate"], item["verdict"] or {}
        recs = cand["records"]
        m = est["market"]["scenarios"]
        lines += [
            f"## {sel['rank']}. {cand['canonical_name']} ({cand['unique_id']})",
            "",
            f"- Другие названия: {', '.join(cand['aliases']) or '—'}",
            f"- Показания: {'; '.join(sorted({r['indication'] for r in recs}))}",
            f"- Фазы: {', '.join(sorted({r['phase'] for r in recs}))}; страны: {', '.join(sorted({r['country'] for r in recs}))}",
            f"- **Рекомендация: {ACTION_RU[est['recommendation']]}**",
            f"- Главное основание: {est['main_reason']}",
            f"- Главный риск: {est['main_risk']}",
            f"- Условие пересмотра: {est['revisit_condition']}",
            f"- Почему выбран: {sel['selection_rationale']}",
            f"- Полнота: {VERDICT_RU.get(ver.get('status'))}"
            + (f" — не хватает: {'; '.join(ver.get('missing', []))}" if ver.get("missing") else ""),
        ]
        if sel.get("accept_incomplete_reason"):
            lines.append(f"- Почему выбран, несмотря на неполное досье: {sel['accept_incomplete_reason']}")
        lines += [
            "",
            "**Когорта:** " + f"{est['cohort']['disease_state']}; {est['cohort']['prior_therapy']}; {est['cohort']['criteria']}",
            "",
            f"**Рынок РФ** ({est['market']['formula']}):",
            "",
            "| Сценарий | Пациенты | Упаковки/год | Выручка/год |",
            "|---|---|---|---|",
        ]
        for s, name in (("low", "Низкий"), ("base", "Базовый"), ("high", "Высокий")):
            lines.append(f"| {name} | {m[s]['treated_patients']} | {m[s]['packs_per_year']} | {_rub(m[s]['revenue_rub'])} |")
        lines += [
            "",
            f"Допущения (не из источников): {', '.join(est['market']['assumption_inputs']) or 'нет'}",
            f"Пробелы в данных: {'; '.join(est['data_gaps']) or 'не указаны'}",
            "",
            "**Источники:**",
            "",
        ]
        for src in item["sources"]:
            lines.append(f"- {src['source_id']}: [{src['title']}]({src['url']}) — загружено {src['fetched_at']}")
        lines.append("")
    return "\n".join(lines)
