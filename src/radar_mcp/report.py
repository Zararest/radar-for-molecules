"""Deterministic release rendering: fixed Russian template, all content copied from the database."""

from __future__ import annotations

ACTION_RU = {
    "develop": "Собственная разработка",
    "license": "Лицензирование",
    "manufacture": "Производство",
    "watch": "Наблюдать",
    "deprioritize": "Снизить приоритет",
}
PHASE_RU = {
    "I": "I фаза", "I/II": "I/II фаза", "II": "II фаза", "II/III": "II/III фаза", "III": "III фаза",
    "registration": "регистрация", "approved": "одобрен", "unknown": "фаза неизвестна",
}
EVENT_RU = {
    "trial_registered": "регистрация исследования",
    "recruitment_started": "начало набора",
    "first_human_data": "первые данные у людей",
    "interim_results": "промежуточные результаты",
    "final_results": "итоговые результаты",
    "trial_stopped": "остановка исследования",
    "submission": "подача заявки на регистрацию",
    "submission_accepted": "заявка принята к рассмотрению",
    "approval": "одобрение",
    "new_indication": "новое показание",
    "rejection": "отказ в регистрации",
    "withdrawal": "отзыв",
    "other": "другое событие",
}
COUNTRY_RU = {"US": "США", "JP": "Япония", "CN": "Китай"}
MARKET_FIELD_RU = {
    "eligible_patients": "численность когорты",
    "access_share": "доля с доступом к терапии",
    "prescription_share": "доля назначений",
    "treatment_months": "месяцев лечения в год",
    "packs_per_month": "упаковок в месяц",
    "price_rub": "цена упаковки",
}
MARKET_METHOD_RU = (
    "пациенты в когорте × доля с доступом к терапии × доля назначений = получат препарат; "
    "получат препарат × месяцев лечения в год × упаковок в месяц = упаковок в год; "
    "упаковок в год × цена упаковки = выручка в год"
)


def _num(x: float) -> str:
    """Integer in Russian format: 28 800 000."""
    return f"{round(x):,}".replace(",", " ")


def _rub(x: float) -> str:
    return _num(x) + " ₽"


def _date(value: str | None) -> str:
    """ISO date or timestamp (YYYY, YYYY-MM, YYYY-MM-DD[T...]) -> DD.MM.YYYY, MM.YYYY or YYYY."""
    if not value:
        return "—"
    parts = value[:10].split("-")
    return ".".join(reversed(parts))


def _verdict(ver: dict, est: dict) -> str:
    status = ver.get("status")
    if status is None:
        return "нет вердикта"
    if status == "incomplete":
        return "досье неполное"
    if est.get("market_not_estimated_reason"):
        return "досье полное; рынок не оценивался"
    assumed = est["market"]["assumption_inputs"]
    if assumed:
        return f"досье полное; расчёт рынка на допущениях ({len(assumed)} из {len(MARKET_FIELD_RU)} входов)"
    return "досье полное, всё можно проверить по источникам"


def render_release(spec: dict, run_id: str, artifact: dict) -> str:
    lines = [
        f"# Выпуск радара {run_id}",
        "",
        f"- Цель: {spec['target']}",
        f"- Период: {_date(spec['period_from'])} — {_date(spec['period_to'])}",
        f"- Страны: {', '.join(COUNTRY_RU.get(c, c) for c in spec['countries'])}",
        f"- Комментарии: {spec.get('comments') or '—'}",
        "",
    ]
    for item in artifact["items"]:
        sel, cand, est, ver = item["selection"], item["candidate"], item["estimate"], item["verdict"] or {}
        recs = cand["records"]
        phases = sorted({r["phase"] for r in recs})
        countries = sorted({r["country"] for r in recs})
        lines += [
            f"## {sel['rank']}. {cand['canonical_name']} ({cand['unique_id']})",
            "",
            f"- Другие названия: {', '.join(cand['aliases']) or '—'}",
            f"- Показания: {'; '.join(sorted({r['indication'] for r in recs}))}",
            f"- Фазы: {', '.join(PHASE_RU.get(p, p) for p in phases)}; "
            f"страны: {', '.join(COUNTRY_RU.get(c, c) for c in countries)}",
            "- События: " + "; ".join(
                f"{EVENT_RU.get(r['event_type'], r['event_type'])} {_date(r.get('event_date'))} "
                f"({COUNTRY_RU.get(r['country'], r['country'])}"
                + (f", {r['registry_id']}" if r.get("registry_id") else "") + ")"
                for r in recs),
            f"- **Рекомендация: {ACTION_RU[est['recommendation']]}**",
            f"- Главное основание: {est['main_reason']}",
            f"- Главный риск: {est['main_risk']}",
            f"- Условие пересмотра: {est['revisit_condition']}",
            f"- Почему выбран: {sel['selection_rationale']}",
            f"- Полнота: {_verdict(ver, est)}"
            + (f" — не хватает: {'; '.join(ver.get('missing', []))}" if ver.get("missing") else ""),
        ]
        if sel.get("accept_incomplete_reason"):
            lines.append(f"- Почему выбран, несмотря на неполное досье: {sel['accept_incomplete_reason']}")
        lines += [
            "",
            "**Когорта:** " + f"{est['cohort']['disease_state']}; {est['cohort']['prior_therapy']}; {est['cohort']['criteria']}",
            "",
        ]
        if est.get("market_not_estimated_reason"):
            lines += [f"**Рынок РФ:** рынок не оценивался: {est['market_not_estimated_reason']}", ""]
        else:
            m = est["market"]["scenarios"]
            lines += [
                "**Рынок РФ**",
                "",
                f"Расчёт: {MARKET_METHOD_RU}.",
                "",
                "| Сценарий | Пациенты | Упаковок в год | Выручка в год |",
                "|---|---|---|---|",
            ]
            for s, name in (("low", "Низкий"), ("base", "Базовый"), ("high", "Высокий")):
                lines.append(f"| {name} | {_num(m[s]['treated_patients'])} | {_num(m[s]['packs_per_year'])} | "
                             f"{_rub(m[s]['revenue_rub'])} |")
            assumed = [MARKET_FIELD_RU.get(a, a) for a in est["market"]["assumption_inputs"]]
            lines += ["", f"Допущения (не из источников): {', '.join(assumed) or 'нет'}"]
        lines += [
            f"Пробелы в данных: {'; '.join(est['data_gaps']) or 'не указаны'}",
            "",
            "**Источники:**",
            "",
        ]
        for src in item["sources"]:
            lines.append(f"- {src['source_id']}: [{src['title']}]({src['url']}) — загружено {_date(src['fetched_at'])}")
        lines.append("")
    return "\n".join(lines)
