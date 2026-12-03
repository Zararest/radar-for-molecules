"""What the server checks, per step, in the agents' words (Russian). The "Что проверяет сервер" section of every
domain instruction file is generated from this list (domain_docs.py), so the instructions don't drift from the code.

`keys` are fragments of the refusal messages in engine.py and schemas.py. A test extracts every refusal message
from the agent-facing code and requires each to contain a key of some entry here, and every key to occur in the code.
Rows without keys describe checks with no message of our own (schema validation by pydantic).
"""

from __future__ import annotations

from typing import NamedTuple


class Check(NamedTuple):
    steps: tuple[str, ...]   # "common" = every agent step
    keys: tuple[str, ...]
    check: str               # what is checked
    fix: str                 # what to do when refused


CHECKS: list[Check] = [
    # ---------------------------------------------------------------- every agent
    Check(("common",), (),
          "Данные соответствуют схеме `get_reference(task_id, \"schema\")`: обязательные поля, типы, допустимые значения",
          "Прочитай `errors`: там путь к полю и причина. Исправь поле и отправь снова."),
    Check(("common",), ("is not in the server cache",),
          "Каждый `source_id` (в `evidence`, `handoff.useful_sources` и других полях) есть в кэше сервера",
          "Загрузи источник через `fetch_source` или инструмент источника и ссылайся на полученный `source_id`."),
    Check(("common",), ("the quote was not found",),
          "Цитата (`quote`) дословно есть в тексте источника",
          "Скопируй текст из источника через `find_in_source`. Не пересказывай и не переводи цитату."),
    Check(("common",), ("Unknown source",),
          "`read_source` и `find_in_source` получают `source_id` из кэша",
          "Возьми `source_id` из ответа инструмента, который загрузил источник."),
    Check(("common",), ("is not available at step", "belongs to step"),
          "Инструмент разрешён на шаге задачи, `task_id` - твой",
          "Используй только `allowed_tools` из `get_task` и свой `task_id`."),
    Check(("common",), ("is not an item of task", "is not assigned to"),
          "Кандидат входит в твою задачу",
          "Работай только с `unique_id` из `input.items`."),
    Check(("common",), ("Pass agent_model", "refuses tasks on a mismatch", "Logged; continue the task"),
          "`agent_model` передан; модель совпадает с моделью шага (при несовпадении - предупреждение или отказ, "
          "как задано в профиле)",
          "Передай название своей модели. Если задача отклонена из-за модели - заверши работу и сообщи об этом в "
          "последнем сообщении."),
    Check(("common",), ("was stopped by the spending guard",),
          "Запуск не остановлен ограничителем расходов",
          "Сразу заверши работу и сообщи об этом в последнем сообщении."),
    Check(("common",), ("The page returned almost no text",),
          "`fetch_source`: страница содержит текст",
          "Страница заблокирована или рисуется JavaScript. Посмотри статус источника в реестре, найди другой "
          "источник и отметь пробел."),
    Check(("common",), ("needs the browser backend",),
          "`fetch_source`: сайты с доступом `browser` в реестре загружаются только браузерным модулем сервера; без "
          "него запрос отклоняется (сервер отмечает источник как пропущенный)",
          "Найди замену (другой реестр, ClinicalTrials.gov, сообщения компании) и отметь пробел."),
    Check(("common",), ("Unknown reference part",),
          "`get_reference`: часть из списка `reference` в ответе `get_task`",
          "Возьми название части из `reference`."),
    Check(("common",), ("Write a summary",),
          "`complete_task`: итог задачи не короче 10 символов",
          "Напиши, что сделано, что не получилось и почему."),

    # ---------------------------------------------------------------- search
    Check(("search",), ("outside the slice period",),
          "`event_date` лежит в периоде среза (кроме среза обязательных кандидатов)",
          "Найди событие, которое произошло в периоде, или не записывай исследование."),
    Check(("search",), ("does not fit event_type",),
          "`date_kind` подходит к `event_type` (таблица «Какая дата - дата события»)",
          "Возьми дату нужного вида и укажи её `date_kind`."),
    Check(("search",), ("country must be", "country is null: explain"),
          "`country` совпадает со страной среза; в срезе GLOBAL `null` - только с `country_note`",
          "Исправь страну или объясни в `country_note`, почему событие не привязано к стране."),
    Check(("search",), ("only for the pinned candidates",),
          "В срезе обязательных кандидатов название, код или номер записи совпадает с одним из списка",
          "Записывай в этот срез только кандидатов из `slice.pinned_candidates`."),
    Check(("search",), ("registry_id must look like NCT", "does not appear in any cited source"),
          "`registry_id`: для ClinicalTrials.gov - NCT и 8 цифр; номер есть в тексте цитируемого источника",
          "Исправь номер или добавь в `evidence` источник, в котором он стоит."),
    Check(("search",), ("already has the maximum of",),
          "Записей не больше `max_records`",
          "Не добавляй записи сверх лимита; в итоге задачи напиши, что осталось за лимитом."),
    Check(("search", "estimate"), ("all_trials_of_drug needs",),
          "`ctgov_search` с `all_trials_of_drug=true` получает название или код препарата в `intervention`",
          "Передай название или код препарата."),

    # ---------------------------------------------------------------- dedup
    Check(("dedup",), ("is not in any cluster", "is in {} clusters", "is not a known target record",
                       "No clusters submitted"),
          "Каждая запись ровно в одном кластере; номера записей существуют; разбиение отправлено",
          "Добавь пропущенные записи, убери повторы и неизвестные номера, отправь всё разбиение заново."),
    Check(("dedup",), ("is not a link proposal", "is decided more than once", "no decision for the link proposal"),
          "`link_decisions`: ровно одно решение на каждое предложение связи из `input.link_proposals`",
          "Добавь решения для всех предложений, убери лишние и повторы."),
    Check(("dedup",), ("is accepted, but the records", "is rejected, but the records"),
          "Разбиение следует решениям: принятые связи - в одном кластере, отклонённые - в разных",
          "Исправь кластеры или решение по связи."),
    Check(("dedup",), ("get_records is available after",),
          "`get_records` работает после шага поиска", "Вызывай его только в своей задаче удаления повторов."),

    # ---------------------------------------------------------------- context
    Check(("context",), ("used more than once", "which is not a node", "form a cycle", "no root node"),
          "Воронка - дерево: `node_id` уникальны, родители существуют, нет циклов, есть корень (`parent_id: null`)",
          "Исправь `node_id` и `parent_id`."),
    Check(("context",), ("needs info_date (the year",),
          "У числа воронки из источника есть `info_date`",
          "Укажи год или дату, к которой относится число."),
    Check(("context",), ("is larger than its parent",),
          "Предупреждение: дочерний узел больше родителя того же вида",
          "Проверь числа и структуру воронки; если всё верно - объясни в `note`."),
    Check(("context",), ("a found guideline needs", "guideline not found: say in note"),
          "Найденная рекомендация - с `clinrec_id`, `title`, `source_id` и рекомендованной терапией; ненайденная - "
          "с `note`",
          "Заполни поля рекомендации или напиши в `note`, где искал."),
    Check(("context",), ("grls_status needs grls_source_id", "price_limit_rub needs price_source_id",
                         "is not stated in price_quote"),
          "Стандарт лечения: статус ГРЛС - с источником; предельная цена - с источником и цитатой, в которой "
          "стоит эта цена",
          "Добавь источник или поставь `unknown` / `null`; цитируй строку с ценой из `price_limits`."),
    Check(("context",), ("No market context submitted",),
          "Контекст отправлен до `complete_task`", "Отправь контекст через `submit_context`."),
    Check(("context", "estimate"), ("needs source_id and quote", "needs a note explaining it"),
          "Число из источника - с `source_id` и `quote`; допущение - с объяснением в `note`",
          "Добавь источник и цитату или поставь `is_assumption: true` и объясни расчёт в `note`."),
    Check(("context", "estimate"), ("is stated in the quote",),
          "Число из источника (или одно из low / base / high) стоит в его цитате; доли можно процентами",
          "Цитируй текст с самим числом. Пересчитанное число - допущение: `is_assumption: true` и расчёт в "
          "`note`."),
    Check(("context", "estimate"), ("a reimbursement status other than",),
          "Статус возмещения, кроме `unknown`, - с `source_id`",
          "Добавь источник или поставь `unknown`."),
    Check(("context", "estimate"), ("No section heading contains",),
          "`clinrec_read` с `section`: такой заголовок есть в рекомендации",
          "Возьми часть заголовка из оглавления (вызов без `section`)."),

    # ---------------------------------------------------------------- estimate
    Check(("estimate",), ("Unknown section", "Sections not submitted", "call submit_market first"),
          "`submit_estimate` собирает оценку, только когда сохранены все пять разделов и входы рынка",
          "Отправь недостающие разделы (`submit_estimate_section`) и входы рынка (`submit_market`), затем снова "
          "`submit_estimate`."),
    Check(("estimate",), ("give info_date (the date", "give info_date or info_date_unknown"),
          "У каждого `evidence` оценки есть `info_date` или `info_date_unknown: true` (не оба сразу)",
          "Укажи дату, к которой относится информация (версия КР, год статистики, дата цены, дата публикации); "
          "если в источнике даты нет - `info_date_unknown: true`."),
    Check(("estimate",), ("is not in the market context funnel", "this input needs a", "give exactly one of from_node",
                          "a typed value needs no_node_reason", "no_node_reason is only for"),
          "Численность пациентов - узел воронки контекста × доля: узел существует; новые пациенты - из узла "
          "`incidence`, пул - из узла `prevalence`; число напрямую - только с `no_node_reason`",
          "Выбери подходящий узел из `market_context.funnel` или объясни в `no_node_reason`, почему ни один не "
          "подходит."),
    Check(("estimate",), ("low <= base <= high", "share_low <= share", "must be within 0..1",
                          "course_model 'fixed' needs", "course_model 'continuous' needs", "must be > 0"),
          "Входы рынка: low ≤ base ≤ high; доли от 0 до 1; `fixed` - с `course_months`, `continuous` - с "
          "`median_months_on_therapy`, оба больше 0",
          "Исправь значения входов."),
    Check(("estimate",), ("base is 0, so the market is not estimated", "market_not_estimated_reason is only for",
                          "must be 'deprioritize'"),
          "Ноль новых пациентов, цены или упаковок - только с `market_not_estimated_reason`; тогда рекомендация - "
          "`deprioritize`",
          "Дай реальные значения или причину, по которой рынок нельзя оценить, и рекомендацию `deprioritize`."),
    Check(("estimate",), ("does not appear in {}.", "needs registry_id or name"),
          "История разработки: у каждого исследования есть `registry_id` или `name`; номер стоит в тексте "
          "источника",
          "Исправь номер или сошлись на источник, в котором он есть."),
    Check(("estimate",), ("launch_year: {} is not stated",),
          "Год запуска из источника стоит в цитате", "Цитируй текст с годом или сделай его допущением с `note`."),
    Check(("estimate",), ("recommendation 'watch' needs",),
          "`watch` - только с `revisit_condition`, где названо ожидаемое событие (результаты исследования, решение о "
          "регистрации, истечение патента) и срок: год, месяц или квартал",
          "Назови событие и когда его ждать (например, «результаты II фазы, III квартал 2027» - по дате окончания "
          "в реестре) или выбери рекомендацию по критериям."),
    Check(("estimate",), ("sponsor_russia: a status other than", "novelty: a class other than",
                          "found = true needs at least one source_id"),
          "Разработчик в РФ, новизна, портфель и исследования в РФ: любое значение, кроме `unknown` / "
          "`found: false`, - с источником",
          "Добавь источник или поставь `unknown` / `found: false` и напиши, где искал."),

    # ---------------------------------------------------------------- verify
    Check(("verify",), ("Automatic checks failed",),
          "Если не прошла блокирующая автоматическая проверка (`blocking: true`), вердикт - `incomplete`",
          "Поставь `incomplete` и перечисли пробелы в `missing`."),
    Check(("verify",), ("checklist item is missing/unclear", "an incomplete verdict must list"),
          "Пункт чек-листа `missing` или `unclear` - вердикт `incomplete`; у `incomplete` заполнен `missing`",
          "Согласуй вердикт с чек-листом и перечисли, что добавить."),

    # ---------------------------------------------------------------- final (main agent)
    Check(("final",), ("A release has 1 to 5", "Ranks must be 1..N", "has no estimate"),
          "В выпуске от 1 до 5 кандидатов с оценкой; ранги 1..N без пропусков и повторов",
          "Исправь список и ранги."),
    Check(("final",), ("has an incomplete dossier",),
          "Кандидат с неполным досье - только с `accept_incomplete_reason`",
          "Объясни выбор или возьми другого кандидата."),
    Check(("final",), ("ranks above a complete one",),
          "Неполное досье выше полного - только с `rank_over_complete_reason`",
          "Объясни, почему кандидат важнее кандидатов с полным досье, или поставь полные досье выше."),
]


def for_step(step: str) -> list[Check]:
    return [c for c in CHECKS if step in c.steps]


def render(step: str) -> str:
    """The 'Что проверяет сервер' table of a step."""
    lines = ["| Проверка | Что делать при отказе |", "|---|---|"]
    lines += [f"| {c.check} | {c.fix} |" for c in for_step(step)]
    return "\n".join(lines)
