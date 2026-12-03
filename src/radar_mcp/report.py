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
COUNTRY_RU = {"US": "США", "JP": "Япония", "CN": "Китай", "GLOBAL": "без привязки к стране", None: "без страны"}
MARKET_FIELD_RU = {
    "new_patients_per_year": "новые пациенты в год",
    "prevalent_pool": "уже болеющие пациенты",
    "access_share": "доля с доступом к терапии",
    "peak_prescription_share": "доля назначений на пике",
    "months_to_peak": "месяцев до пика",
    "course_months": "длина курса",
    "median_months_on_therapy": "медиана месяцев на терапии",
    "packs_per_month": "упаковок в месяц",
    "price_rub": "цена упаковки",
}
MARKET_METHOD_RU = (
    "помесячная модель на 36 месяцев: каждый месяц новые пациенты (новые случаи за месяц и часть уже болеющих) "
    "× доля с доступом × доля назначений (растёт до пика); на терапии - новые и продолжающие лечение; "
    "упаковки = пациенты на терапии × упаковок в месяц; выручка = упаковки × цена"
)
COURSE_RU = {"fixed": "курс фиксированной длины", "continuous": "длительная терапия"}
SPONSOR_RU = {"present": "работает в РФ", "via_distributor": "через дистрибьютора или партнёра",
              "limited": "ограничил деятельность", "left": "ушёл из РФ", "unknown": "неизвестно"}
NOVELTY_RU = {"first_in_class": "первый в классе", "differentiated": "отличается внутри класса",
              "me_too": "аналог существующих", "unknown": "неизвестно"}
REIMBURSEMENT_RU = {"zhnvlp": "перечень ЖНВЛП", "regional": "региональные программы", "oms": "ОМС",
                    "self_paid": "за счёт пациента", "unknown": "неизвестно"}
KIND_RU = {"incidence": "новых в год", "prevalence": "всего болеющих"}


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
        return f"досье полное; расчёт рынка на допущениях ({len(assumed)} из {est['market']['input_count']} входов)"
    return "досье полное, всё можно проверить по источникам"


def _sourced(label: str, value: dict | None, names: dict) -> str:
    if not value:
        return f"- {label}: —"
    note = f" — {value['note']}" if value.get("note") else ""
    return f"- {label}: {names.get(value['status'], value['status'])}{note}"


def _context_lines(ctx: dict | None) -> list[str]:
    if not ctx:
        return []
    g = ctx["guideline"]
    lines = ["## Контекст рынка РФ", "", f"- Заболевание: {ctx['disease']}"]
    if g["found"]:
        lines.append(f"- Клинические рекомендации: {g['title']} (ID {g['clinrec_id']}, версия {g.get('version') or '—'}, "
                     f"{_date(g.get('date'))})")
    else:
        lines.append(f"- Клинические рекомендации: не найдены — {g['note']}")
    lines.append(f"- Возмещение: {REIMBURSEMENT_RU.get(ctx['reimbursement']['status'])}"
                 + (f" — {ctx['reimbursement']['note']}" if ctx['reimbursement'].get("note") else ""))
    lines += ["", "| Узел воронки | Пациентов | Что считается | Основание |", "|---|---|---|---|"]
    for n in ctx["funnel"]:
        basis = "допущение" if n["is_assumption"] else f"{n['source_id']}, {_date(n.get('info_date'))}"
        lines.append(f"| {n['node_id']}: {n['label']} | {_num(n['value'])} | {KIND_RU[n['kind']]} | {basis} |")
    return lines + [""]


def _market_lines(est: dict) -> list[str]:
    if est.get("market_not_estimated_reason"):
        return [f"**Рынок РФ:** рынок не оценивался: {est['market_not_estimated_reason']}", ""]
    m = est["market"]
    lines = ["**Рынок РФ**", "", f"Расчёт: {MARKET_METHOD_RU} ({COURSE_RU[m['course_model']]}).", ""]
    for name, d in m.get("populations", {}).items():
        label = MARKET_FIELD_RU.get(name, name)
        if d.get("typed"):
            lines.append(f"- {label}: {_num(d['base'])} (число задано напрямую: {d.get('no_node_reason') or '—'})")
        else:
            lines.append(f"- {label}: узел «{d['node_id']}: {d.get('node_label') or ''}» {_num(d['node_value'])} × "
                         f"доля {d['share']['base']:g} = {_num(d['base'])}")
    lines += ["", "| Сценарий | Год | Новые пациенты | Пациенто-месяцы | Упаковки | Выручка |",
              "|---|---|---|---|---|---|"]
    for s, name in (("low", "Низкий"), ("base", "Базовый"), ("high", "Высокий")):
        for y in m["scenarios"][s]["years"]:
            lines.append(f"| {name} | {y['year']} | {_num(y['new_patients'])} | {_num(y['patient_months'])} | "
                         f"{_num(y['packs'])} | {_rub(y['revenue_rub'])} |")
    assumed = [MARKET_FIELD_RU.get(a, a) for a in m["assumption_inputs"]]
    return lines + ["", f"Допущения (не из источников): {', '.join(assumed) or 'нет'}"]


def _history_lines(est: dict) -> list[str]:
    out = []
    for h in est.get("development_history", []):
        start, end = h.get("start_date"), h.get("end_date")
        span = f"{_date(start)} — {_date(end)}" if end else (f"с {_date(start)}" if start else "даты не указаны")
        where = ", ".join(COUNTRY_RU.get(c, c) for c in h.get("countries", [])) or "страны не указаны"
        res = f"; результаты: {h['results_summary']}" if h.get("results_summary") else ""
        out.append(f"  - {h.get('registry_id') or h.get('name')}: {PHASE_RU.get(h['phase'], h['phase'])}, "
                   f"{h['status']}, {where}, {span}{res}")
    return out


def _options_lines(est: dict) -> list[str]:
    """The options considered, one compact line each (absent in estimates made before D48)."""
    opts = est.get("options_considered") or {}
    lines = [f"  - {ACTION_RU[k]}: {opts[k]}" for k in ("develop", "license", "manufacture") if opts.get(k)]
    return ["- Рассмотренные варианты:", *lines] if lines else []


def render_release(spec: dict, run_id: str, artifact: dict) -> str:
    lines = [
        f"# Выпуск радара {run_id}",
        "",
        f"- Цель: {spec['target']}",
        f"- Период: {_date(spec['period_from'])} — {_date(spec['period_to'])}",
        f"- Страны: {', '.join(COUNTRY_RU.get(c, c) for c in spec['countries'])}",
        f"- Комментарии: {spec.get('comments') or '—'}",
        f"- Обязательные кандидаты: {', '.join(spec.get('pinned_candidates') or []) or '—'}",
        f"- Профиль компании: {'задан' if spec.get('company_profile') else 'не задан'}",
        "",
    ]
    incomplete = [i for i in artifact["items"] if (i["verdict"] or {}).get("status") == "incomplete"]
    if len(incomplete) * 2 > len(artifact["items"]):
        lines += [f"> **Внимание: досье {len(incomplete)} из {len(artifact['items'])} кандидатов неполные.** "
                  "Выводы по ним предварительные: прежде чем принимать решение, восполните пробелы, перечисленные "
                  "у каждого кандидата в строке «Полнота».", ""]
    lines += _context_lines(artifact.get("context"))
    if artifact.get("context_sources"):
        lines += ["Источники контекста:", ""]
        lines += [f"- {src['source_id']}: [{src['title']}]({src['url']}) — загружено {_date(src['fetched_at'])}"
                  for src in artifact["context_sources"]]
        lines.append("")
    for item in artifact["items"]:
        sel, cand, est, ver = item["selection"], item["candidate"], item["estimate"], item["verdict"] or {}
        recs = cand["records"]
        phases = sorted({r["phase"] for r in recs})
        countries = sorted({COUNTRY_RU.get(r["country"], r["country"]) for r in recs})
        lines += [
            f"## {sel['rank']}. {cand['canonical_name']} ({cand['unique_id']})",
            "",
        ]
        if ver.get("status") == "incomplete":
            lines += [f"> **Досье неполное.** Не хватает: {'; '.join(ver.get('missing', [])) or '—'}", ""]
        lines += [
            f"- Другие названия: {', '.join(cand['aliases']) or '—'}",
            f"- Показания: {'; '.join(sorted({r['indication'] for r in recs}))}",
            f"- Фазы: {', '.join(PHASE_RU.get(p, p) for p in phases)}; "
            f"страны: {', '.join(countries)}",
            "- События: " + "; ".join(
                f"{EVENT_RU.get(r['event_type'], r['event_type'])} {_date(r.get('event_date'))} "
                f"({COUNTRY_RU.get(r['country'], r['country'])}"
                + (f", {r['registry_id']}" if r.get("registry_id") else "") + ")"
                for r in recs),
            f"- **Рекомендация: {ACTION_RU[est['recommendation']]}**",
            f"- Главное основание: {est['main_reason']}",
            f"- Главный риск: {est['main_risk']}",
            f"- Условие пересмотра: {est['revisit_condition']}",
            *_options_lines(est),
            f"- Почему выбран: {sel['selection_rationale']}",
            f"- Полнота: {_verdict(ver, est)}"
            + (f" — не хватает: {'; '.join(ver.get('missing', []))}" if ver.get("missing") else ""),
        ]
        if sel.get("accept_incomplete_reason"):
            lines.append(f"- Почему выбран, несмотря на неполное досье: {sel['accept_incomplete_reason']}")
        if sel.get("rank_over_complete_reason"):
            lines.append(f"- Почему стоит выше кандидатов с полным досье: {sel['rank_over_complete_reason']}")
        nov = est.get("novelty") or {}
        lines += [
            f"- Новизна: {NOVELTY_RU.get(nov.get('novelty_class'), '—')}; класс: {nov.get('candidate_class', '—')}; "
            f"что нового: {nov.get('what_is_new', '—')}",
            _sourced("Разработчик в РФ", est.get("sponsor_russia"), SPONSOR_RU),
            f"- Портфель разработчика в РФ: {(est.get('sponsor_portfolio_russia') or {}).get('summary', '—')}",
            _sourced("Возмещение", est.get("reimbursement"), REIMBURSEMENT_RU)
            + (" (из контекста рынка)" if est.get("reimbursement_from_context") else ""),
            f"- Исследования в РФ: {(est.get('russian_trials') or {}).get('summary', '—')}",
            "- История разработки:",
            *_history_lines(est),
        ]
        g = est.get("guideline_ref")
        lines += [
            "",
            "**Когорта:** " + f"{est['cohort']['disease_state']}; {est['cohort']['prior_therapy']}; {est['cohort']['criteria']}"
            + (f" (по КР {g['clinrec_id']}, версия {g.get('version') or '—'})" if g else ""),
            "",
        ]
        lines += _market_lines(est)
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
