"""Exact formats of everything agents submit. The server rejects anything that does not match."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

STEPS = ["intake", "search", "dedup", "context", "estimate", "verify", "final"]
COUNTRIES = Literal["US", "JP", "CN"]
# A search slice may also be GLOBAL: trials not tied to US/JP/CN, or with no sites yet (B5).
SLICE_COUNTRIES = Literal["US", "JP", "CN", "GLOBAL"]
DATE_PATTERN = r"^\d{4}(-\d{2}(-\d{2})?)?$"  # YYYY, YYYY-MM or YYYY-MM-DD
EVENT_TYPES = Literal[
    "trial_registered", "recruitment_started", "first_human_data", "interim_results", "final_results",
    "trial_stopped", "submission", "submission_accepted", "approval", "new_indication",
    "rejection", "withdrawal", "other",
]
DATE_KINDS = Literal["first_posted", "actual_start", "status_changed", "results_posted", "presentation",
                     "publication", "submitted", "decision", "announcement", "other"]
# Which date is the event date for each event type (B3). The server refuses any other date_kind.
_RESULTS_DATES = ["results_posted", "presentation", "publication"]
EVENT_DATE_KINDS: dict[str, list[str]] = {
    "trial_registered": ["first_posted"],
    "recruitment_started": ["actual_start"],
    "first_human_data": _RESULTS_DATES,
    "interim_results": _RESULTS_DATES,
    "final_results": _RESULTS_DATES,
    "trial_stopped": ["status_changed"],
    "submission": ["submitted", "announcement"],
    "submission_accepted": ["decision"],
    "approval": ["decision"],
    "new_indication": ["decision"],
    "rejection": ["decision"],
    "withdrawal": ["decision", "announcement"],
    "other": list(DATE_KINDS.__args__),
}
PHASES = Literal["I", "I/II", "II", "II/III", "III", "registration", "approved", "unknown"]


class RunSpec(BaseModel):
    """Input of the run (step 0, intake)."""

    target: str = Field(min_length=3, description="Что ищем: болезнь / терапевтическая область / тип продукта")
    period_from: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    period_to: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    countries: list[COUNTRIES] = Field(min_length=1)
    comments: str = Field(default="", description="Только для главного агента и итогового выбора; "
                          "агентам исследования не передаётся")
    pinned_candidates: list[str] = Field(
        default_factory=list, description="Кандидаты, которых нужно оценить обязательно (названия или номера в "
        "реестрах). Для них сервер создаёт отдельный срез поиска без ограничения по периоду и стране")
    domain: str = "pharma"
    profile: str | None = Field(default=None, description="Профиль запуска из radar.toml (list_profiles); пусто = по умолчанию")
    harness: str | None = Field(default=None, description="Харнесс для сопоставления моделей; пусто = по умолчанию")

    @model_validator(mode="after")
    def _period(self) -> "RunSpec":
        if self.period_from > self.period_to:
            raise ValueError("period_from must be <= period_to")
        return self


class SearchTaskIn(BaseModel):
    """One search agent's slice of the search space."""

    country: SLICE_COUNTRIES = Field(description="Страна среза; GLOBAL - исследования без привязки к US/JP/CN "
                                     "или ещё без центров")
    focus: str = Field(min_length=3, description="Что именно ищет агент в этом срезе")
    period_from: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    period_to: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    sources_hint: list[str] = Field(default_factory=list, description="Реестры и регуляторы для этого среза: ID из реестра источников (sources.md)")


class Evidence(BaseModel):
    claim: str = Field(min_length=5, description="Утверждение (по-русски)")
    source_id: str = Field(description="ID источника из кэша сервера (S-xxxx)")
    quote: str = Field(min_length=10, description="Дословная цитата из источника, подтверждающая утверждение "
                       "(на языке источника)")
    info_date: str | None = Field(default=None, pattern=DATE_PATTERN, description=(
        "Дата, к которой относится информация (YYYY, YYYY-MM или YYYY-MM-DD): версия рекомендации, год статистики, "
        "дата регистрации цены, дата публикации. В оценке обязательна, если в источнике есть дата"))
    info_date_unknown: bool = Field(default=False, description="true, если в источнике нет даты информации "
                                    "(только тогда info_date может быть пустой в оценке)")

    @model_validator(mode="after")
    def _date(self) -> "Evidence":
        if self.info_date and self.info_date_unknown:
            raise ValueError("give info_date or info_date_unknown: true, not both")
        return self


class SourceNote(BaseModel):
    source_id: str = Field(description="ID источника из кэша сервера (S-xxxx)")
    contains: str = Field(min_length=5, description="Что полезного в этом источнике для следующих шагов")


class Handoff(BaseModel):
    """What the next steps' agents should know. Passed on with the record by the server."""

    notes: str = Field(min_length=20, description="Главное, что следующему агенту нужно знать об этой записи")
    useful_sources: list[SourceNote] = Field(
        default_factory=list, description="Источники в кэше, которые стоит читать дальше (не загружать заново)")
    open_questions: list[str] = Field(default_factory=list, description="Что выяснить не удалось")


class TargetRecordIn(BaseModel):
    """A finding of a search agent -> all_targets."""

    drug_name: str = Field(min_length=2)
    drug_codes: list[str] = Field(default_factory=list, description="Коды разработки и другие названия")
    sponsor: str | None = None
    modality: Literal["small_molecule", "biologic", "cell_therapy", "gene_therapy", "other", "unknown"]
    mechanism: str | None = None
    indication: str = Field(min_length=3)
    population: str = Field(min_length=3, description="Когорта: стадия, линия терапии, биомаркеры")
    phase: PHASES
    event_type: EVENT_TYPES
    event_date: str = Field(pattern=DATE_PATTERN, description="Дата события в периоде среза (YYYY, YYYY-MM или "
                            "YYYY-MM-DD). Обязательна: без даты события запись не принимается")
    date_kind: DATE_KINDS = Field(description="Какая это дата; допустимые значения зависят от event_type "
                                  "(таблица в инструкции поиска)")
    publication_date: str | None = Field(default=None, pattern=DATE_PATTERN)
    country: COUNTRIES | None = Field(description="Страна среза. null - только в срезе GLOBAL, тогда нужен "
                                      "country_note")
    country_note: str | None = Field(default=None, description="Обязательно при country = null: почему "
                                     "событие не привязано к стране (например, центров ещё нет)")
    registry: str = Field(description="ClinicalTrials.gov, jRCT, JPRN, ChiCTR, CDE, FDA, PMDA, NMPA, publication, other")
    registry_id: str | None = None
    secondary_ids: list[str] = Field(
        default_factory=list, description="Номера того же исследования в других реестрах (jRCT, ChiCTR, EudraCT, коды "
        "спонсора). Для ClinicalTrials.gov сервер добавляет их сам из записи реестра")
    trial_title: str | None = Field(default=None, description="Название исследования как в реестре (на языке "
                                    "реестра), если запись об исследовании")
    summary: str = Field(min_length=20, description="Что это за кандидат (развёрнутое объяснение)")
    results: str | None = Field(default=None, description="Полученные результаты/эксперименты, если есть")
    line_of_therapy: str | None = Field(default=None, description="Линия терапии")
    biomarkers: str | None = Field(default=None, description="Биомаркеры отбора пациентов")
    comparator: str | None = Field(default=None, description="С чем сравнивают (контрольная группа)")
    study_design: str | None = Field(default=None, description="Дизайн: рандомизация, ослепление, число групп")
    enrollment: int | None = Field(default=None, ge=0, description="Число пациентов")
    primary_endpoints: str | None = Field(default=None, description="Первичные конечные точки")
    trial_status: str | None = Field(default=None, description="Статус исследования (набор, завершено, остановлено)")
    developer_partners: str | None = Field(
        default=None, description="Разработчик, партнёры и лицензиаты по территориям (важно для прав)")
    evidence: list[Evidence] = Field(min_length=1)
    reasoning: str = Field(min_length=10, description="Почему находка относится к цели запуска")
    handoff: Handoff


class LinkDecision(BaseModel):
    """The dedup agent's decision on one link proposal of the server (decision D41)."""

    record_ids: list[str] = Field(min_length=2, description="Записи предложения - как в `link_proposals`")
    accepted: bool = Field(description="true - записи об одном кандидате (в одном кластере); false - разные")
    reason: str = Field(min_length=5, description="Почему принято или отклонено (по-русски)")


class ClusterIn(BaseModel):
    member_record_ids: list[str] = Field(min_length=1)
    canonical_name: str = Field(min_length=2)
    aliases: list[str] = Field(default_factory=list)
    rationale: str = Field(min_length=5, description="Почему эти записи - один кандидат (или почему запись одна)")
    notes_for_estimators: str = Field(default="", description="Что важно знать оценщику о кандидате в целом")


class SourcedValue(BaseModel):
    """A number taken from a source (with a quote that states it) or an explained assumption."""

    is_assumption: bool = Field(description="true, если значение не взято из источника напрямую (оценено или пересчитано)")
    source_id: str | None = Field(default=None, description="Обязателен, если is_assumption = false")
    quote: str | None = Field(default=None, description="Обязательна, если is_assumption = false: дословная "
                              "цитата, в которой стоит само число")
    note: str = Field(default="", description="Обязательно, если is_assumption = true: откуда значение "
                      "и как получено")

    @model_validator(mode="after")
    def _sourced(self) -> "SourcedValue":
        if not self.is_assumption and (not self.source_id or not self.quote):
            raise ValueError("a non-assumption value needs source_id and quote")
        if self.is_assumption and not self.note:
            raise ValueError("an assumption needs a note explaining it")
        return self


class MarketInput(SourcedValue):
    base: float = Field(ge=0)
    low: float | None = Field(default=None, ge=0)
    high: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _check(self) -> "MarketInput":
        lo = self.low if self.low is not None else self.base
        hi = self.high if self.high is not None else self.base
        if not lo <= self.base <= hi:
            raise ValueError("expected low <= base <= high")
        return self


class LaunchYear(SourcedValue):
    value: int = Field(ge=2025, le=2045, description="Год возможного запуска в РФ")


class NodeShare(SourcedValue):
    """A population taken from a funnel node of the market context: value = node value x share.
    The source/assumption fields are about the share."""

    node_id: str = Field(description="node_id узла воронки из контекста рынка")
    share: float = Field(ge=0, le=1, description="Доля узла, подходящая кандидату, 0..1 (1 = весь узел)")
    share_low: float | None = Field(default=None, ge=0, le=1)
    share_high: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def _order(self) -> "NodeShare":
        lo = self.share_low if self.share_low is not None else self.share
        hi = self.share_high if self.share_high is not None else self.share
        if not lo <= self.share <= hi:
            raise ValueError("expected share_low <= share <= share_high")
        return self


class PopulationInput(BaseModel):
    """Either a funnel node x share (preferred), or a typed value when no node fits."""

    from_node: NodeShare | None = Field(default=None, description="Узел воронки контекста × доля (основной способ)")
    value: MarketInput | None = Field(default=None, description="Число напрямую - только если ни один узел "
                                      "воронки не подходит (тогда no_node_reason) или рынок не оценивается")
    no_node_reason: str | None = Field(default=None, description="Обязательно при value: почему ни один узел "
                                       "воронки не подходит")

    @model_validator(mode="after")
    def _one_form(self) -> "PopulationInput":
        if (self.from_node is None) == (self.value is None):
            raise ValueError("give exactly one of from_node (preferred) or value")
        if self.from_node is not None and self.no_node_reason:
            raise ValueError("no_node_reason is only for a typed value")
        return self


class MarketInputs(BaseModel):
    """Inputs of the monthly demand model (market.py). Each input: low/base/high and a source or assumption."""

    new_patients_per_year: PopulationInput = Field(
        description="Новые подходящие пациенты в РФ в год: узел воронки вида incidence × доля")
    prevalent_pool: PopulationInput | None = Field(
        default=None, description="Необязательно: уже болеющие подходящие пациенты (узел вида prevalence × доля); "
        "они начинают лечение в течение примерно года")
    access_share: MarketInput = Field(description="Доля с доступом к терапии, 0..1")
    peak_prescription_share: MarketInput = Field(description="Доля назначений препарата на пике, 0..1")
    months_to_peak: MarketInput = Field(description="Месяцев от запуска до пиковой доли назначений (0 = сразу). "
                                        "Низкий сценарий берёт high (медленнее), высокий - low")
    course_model: Literal["fixed", "continuous"] = Field(
        description="fixed - курс фиксированной длины; continuous - длительная терапия до отмены")
    course_months: MarketInput | None = Field(default=None, description="fixed: длина курса в месяцах")
    median_months_on_therapy: MarketInput | None = Field(
        default=None, description="continuous: медиана месяцев на терапии (половина пациентов прекращает за этот срок)")
    packs_per_month: MarketInput = Field(description="Упаковок в месяц на пациента")
    price_rub: MarketInput = Field(description="Чистая цена упаковки, руб")

    @model_validator(mode="after")
    def _check(self) -> "MarketInputs":
        for name in ("access_share", "peak_prescription_share"):
            v: MarketInput = getattr(self, name)
            for x in (v.low, v.base, v.high):
                if x is not None and x > 1:
                    raise ValueError(f"{name} must be within 0..1")
        if self.course_model == "fixed":
            if self.course_months is None or self.median_months_on_therapy is not None:
                raise ValueError("course_model 'fixed' needs course_months (and no median_months_on_therapy)")
            if min(x for x in (self.course_months.low, self.course_months.base) if x is not None) <= 0:
                raise ValueError("course_months must be > 0")
        else:
            if self.median_months_on_therapy is None or self.course_months is not None:
                raise ValueError("course_model 'continuous' needs median_months_on_therapy (and no course_months)")
            m = self.median_months_on_therapy
            if min(x for x in (m.low, m.base) if x is not None) <= 0:
                raise ValueError("median_months_on_therapy must be > 0")
        return self

    def sourced_inputs(self) -> list[tuple[str, SourcedValue]]:
        """Every input that carries its own source or assumption (populations: the typed value or the share)."""
        out = []
        for name, v in self:
            if isinstance(v, PopulationInput):
                out.append((name, v.from_node or v.value))
            elif isinstance(v, MarketInput):
                out.append((name, v))
        return out


# ---------------------------------------------------------------- market context (step "context", decision D25)
class FunnelNode(SourcedValue):
    """One node of the epidemiology funnel. The source/assumption fields are about the value."""

    node_id: str = Field(pattern=r"^[A-Za-z0-9_\-]{1,40}$", description="Короткий ID узла, например 'prev', "
                         "'diag', 'line2'")
    label: str = Field(min_length=3, description="Что это за пациенты (по-русски)")
    value: float = Field(ge=0, description="Число пациентов в РФ")
    kind: Literal["incidence", "prevalence"] = Field(
        description="incidence - новые пациенты в год; prevalence - все болеющие на дату (пул)")
    parent_id: str | None = Field(default=None, description="node_id родительского узла; null у корня")
    info_date: str | None = Field(default=None, pattern=DATE_PATTERN,
                                  description="Дата или год, к которому относится число. Обязательна у числа из "
                                  "источника")

    @model_validator(mode="after")
    def _dated(self) -> "FunnelNode":
        if not self.is_assumption and not self.info_date:
            raise ValueError(f"node {self.node_id}: a sourced value needs info_date (the year the number refers to)")
        return self


class GuidelineTherapy(BaseModel):
    line: str = Field(min_length=1, description="Линия терапии или этап (по рекомендации)")
    goal: str = Field(min_length=3, description="Цель: лечение, профилактика, поддержка и т.п.")
    therapies: str = Field(min_length=3, description="Рекомендованные препараты или схемы")
    source_id: str
    quote: str = Field(min_length=10, description="Дословная цитата из рекомендации")


class GuidelineRef(BaseModel):
    found: bool = Field(description="false, если действующих клинических рекомендаций нет или их не удалось найти")
    clinrec_id: str | None = Field(default=None, description="ID рекомендации, например '295_4'")
    title: str | None = None
    version: str | None = None
    date: str | None = Field(default=None, pattern=DATE_PATTERN, description="Дата утверждения или публикации")
    source_id: str | None = None
    recommended: list[GuidelineTherapy] = Field(default_factory=list,
                                                description="Рекомендованная терапия по линиям и целям")
    note: str = Field(default="", description="Обязательно при found = false: где искали и что нашли")

    @model_validator(mode="after")
    def _complete(self) -> "GuidelineRef":
        if self.found and not (self.clinrec_id and self.title and self.source_id and self.recommended):
            raise ValueError("a found guideline needs clinrec_id, title, source_id and recommended therapies")
        if not self.found and not self.note:
            raise ValueError("guideline not found: say in note where you searched")
        return self


class StandardOfCareDrug(BaseModel):
    inn: str = Field(min_length=2, description="МНН")
    trade_names: list[str] = Field(default_factory=list)
    role: str = Field(min_length=3, description="Линия терапии и цель, для которых препарат применяют")
    grls_status: Literal["registered", "not_registered", "unknown"]
    grls_source_id: str | None = Field(default=None, description="Обязателен, если статус не unknown")
    price_limit_rub: float | None = Field(default=None, gt=0, description="Предельная цена упаковки, руб без НДС")
    price_pack: str | None = Field(default=None, description="К какой упаковке относится цена")
    price_source_id: str | None = None
    price_quote: str | None = Field(default=None, description="Дословная цитата с ценой")
    note: str = ""

    @model_validator(mode="after")
    def _sourced(self) -> "StandardOfCareDrug":
        if self.grls_status != "unknown" and not self.grls_source_id:
            raise ValueError(f"{self.inn}: grls_status needs grls_source_id (or 'unknown')")
        if self.price_limit_rub is not None and not (self.price_source_id and self.price_quote):
            raise ValueError(f"{self.inn}: price_limit_rub needs price_source_id and price_quote")
        return self


class Reimbursement(BaseModel):
    status: Literal["zhnvlp", "regional", "oms", "self_paid", "unknown"] = Field(
        description="zhnvlp - в перечне ЖНВЛП; regional - региональные программы; oms - за счёт ОМС "
                    "(стационар, КСГ); self_paid - за счёт пациента; unknown - неизвестно")
    note: str = Field(default="", description="Пояснение: какие препараты, какие программы")
    source_id: str | None = Field(default=None, description="Обязателен, если статус не unknown")

    @model_validator(mode="after")
    def _sourced(self) -> "Reimbursement":
        if self.status != "unknown" and not self.source_id:
            raise ValueError("a reimbursement status other than 'unknown' needs source_id")
        return self


class MarketContextIn(BaseModel):
    """Shared market context of the run: one per run, built before the estimates."""

    disease: str = Field(min_length=3, description="Заболевание и когорта, для которых построен контекст")
    funnel: list[FunnelNode] = Field(min_length=1, description="Воронка: от всех болеющих к подходящим по линиям")
    guideline: GuidelineRef
    standard_of_care: list[StandardOfCareDrug] = Field(default_factory=list,
                                                       description="Стандарт лечения в РФ")
    reimbursement: Reimbursement
    data_gaps: list[str] = Field(default_factory=list)
    handoff: Handoff


class Competitor(BaseModel):
    name: str
    drug_class: str | None = Field(default=None, description="Класс препарата-конкурента (механизм)")
    status: str = Field(description="Зарегистрирован / в разработке (фаза) / неизвестно")
    note: str = ""
    source_id: str | None = None


class RussianAlternative(BaseModel):
    name: str
    grls_status: Literal["registered", "not_registered", "unknown"]
    note: str = ""
    source_id: str | None = None


class Cohort(BaseModel):
    disease_state: str = Field(description="Состояние болезни (стадия, метастазы, чувствительность и т.п.)")
    prior_therapy: str = Field(description="Лечение в анамнезе, ответ, прогрессирование")
    criteria: str = Field(description="Биомаркеры и критерии включения")


class TrialHistoryItem(BaseModel):
    """One trial of the candidate's development history (decision D28)."""

    registry_id: str | None = Field(default=None, description="Номер в реестре (NCT..., jRCT..., CTR...)")
    name: str | None = Field(default=None, description="Название исследования, если номера нет")
    phase: PHASES
    status: str = Field(min_length=3, description="Статус: идёт набор, завершено, остановлено и т.п.")
    countries: list[str] = Field(default_factory=list)
    start_date: str | None = Field(default=None, pattern=DATE_PATTERN)
    end_date: str | None = Field(default=None, pattern=DATE_PATTERN, description="Окончание (фактическое или план)")
    results_summary: str | None = Field(default=None, description="Результаты, если есть; иначе null")
    source_id: str

    @model_validator(mode="after")
    def _named(self) -> "TrialHistoryItem":
        if not (self.registry_id or self.name):
            raise ValueError("a development history entry needs registry_id or name")
        return self


class SponsorRussia(BaseModel):
    status: Literal["present", "via_distributor", "limited", "left", "unknown"] = Field(
        description="present - работает в РФ; via_distributor - через дистрибьютора или партнёра; limited - "
                    "ограничил деятельность; left - ушёл; unknown - неизвестно")
    note: str = ""
    source_id: str | None = Field(default=None, description="Обязателен, если статус не unknown")

    @model_validator(mode="after")
    def _sourced(self) -> "SponsorRussia":
        if self.status != "unknown" and not self.source_id:
            raise ValueError("sponsor_russia: a status other than 'unknown' needs source_id")
        return self


class Novelty(BaseModel):
    novelty_class: Literal["first_in_class", "differentiated", "me_too", "unknown"] = Field(
        description="first_in_class - первый в классе; differentiated - отличается внутри класса; me_too - аналог "
                    "существующих; unknown - неизвестно")
    candidate_class: str = Field(min_length=3, description="Класс самого кандидата (механизм, мишень)")
    what_is_new: str = Field(min_length=3, description="Что нового по сравнению с препаратами того же класса")
    source_id: str | None = Field(default=None, description="Обязателен, если не unknown")

    @model_validator(mode="after")
    def _sourced(self) -> "Novelty":
        if self.novelty_class != "unknown" and not self.source_id:
            raise ValueError("novelty: a class other than 'unknown' needs source_id")
        return self


class SourcedText(BaseModel):
    found: bool = Field(description="false - ничего не нашлось (тогда в summary - где искали)")
    summary: str = Field(min_length=5)
    source_ids: list[str] = Field(default_factory=list, description="Обязательны, если found = true")

    @model_validator(mode="after")
    def _sourced(self) -> "SourcedText":
        if self.found and not self.source_ids:
            raise ValueError("found = true needs at least one source_id")
        return self


class GuidelineCite(BaseModel):
    """The clinical guideline a cohort is taken from."""

    clinrec_id: str = Field(min_length=1, description="ID клинической рекомендации, например '295_4'")
    version: str | None = Field(default=None, description="Версия рекомендации")
    source_id: str = Field(description="source_id рекомендации в кэше (из clinrec_read)")


# ---------------------------------------------------------------- estimate sections (B8)
# An estimate is submitted section by section (submit_estimate_section), then assembled (submit_estimate).
class EstimateCohortIn(BaseModel):
    """Section 'cohort': who the candidate is for and how it is used."""

    cohort: Cohort
    regimen: str = Field(description="Как применяют препарат и с чем сравнивают")
    guideline_ref: GuidelineCite | None = Field(
        default=None, description="Клиническая рекомендация, по которой описана когорта; null - если её нет "
        "(тогда пробел в data_gaps)")


class EstimateEvidenceIn(BaseModel):
    """Section 'evidence': clinical data and development history."""

    clinical_evidence: str = Field(description="Эффект и безопасность; дизайн, размер, конечные точки")
    comparability: str = Field(description="Сопоставимы ли группы, конечные точки и сроки наблюдения")
    development_history: list[TrialHistoryItem] = Field(
        min_length=1, description="Все исследования молекулы: фаза, статус, страны, даты, результаты")
    evidence: list[Evidence] = Field(min_length=1, description="Подтверждения ключевых утверждений досье; у каждого "
                                     "info_date или info_date_unknown: true")


class EstimateCompetitionIn(BaseModel):
    """Section 'competition': competitors and Russian alternatives."""

    competitors: list[Competitor] = Field(default_factory=list)
    russia_alternatives: list[RussianAlternative] = Field(default_factory=list)


class EstimateProductIn(BaseModel):
    """Section 'product': sponsor, novelty, reimbursement, Russian trials, rights, launch year."""

    sponsor_russia: SponsorRussia = Field(description="Присутствие разработчика (владельца прав) в РФ")
    sponsor_portfolio_russia: SourcedText = Field(
        description="Зарегистрированные в ГРЛС препараты разработчика той же группы")
    novelty: Novelty
    reimbursement: Reimbursement | None = Field(
        default=None, description="Возмещение для когорты кандидата; пусто - берётся из контекста рынка")
    russian_trials: SourcedText = Field(description="Исследования молекулы в России")
    patents_rights: str = Field(description="Кому принадлежат права, патенты, территория")
    launch_year: LaunchYear | None = Field(
        default=None, description="Год запуска: источник с цитатой, где стоит год, или допущение с объяснением")


class OptionsConsidered(BaseModel):
    """Each business option considered explicitly: one line on why it fits or doesn't."""

    develop: str = Field(min_length=10, description="Собственная разработка: подходит ли и почему (одна строка)")
    license: str = Field(min_length=10, description="Лицензирование: подходит ли и почему (одна строка)")
    manufacture: str = Field(min_length=10, description="Производство: подходит ли и почему (одна строка)")


class EstimateDecisionIn(BaseModel):
    """Section 'decision': recommendation, gaps and the handoff."""

    recommendation: Literal["develop", "license", "manufacture", "watch", "deprioritize"]
    options_considered: OptionsConsidered = Field(
        description="По строке на develop, license, manufacture: какие критерии выполнены, каких нет")
    main_reason: str = Field(min_length=5)
    main_risk: str = Field(min_length=5)
    revisit_condition: str = Field(min_length=5)
    data_gaps: list[str] = Field(default_factory=list)
    reasoning: str = Field(min_length=10)
    handoff: Handoff


ESTIMATE_SECTIONS: dict[str, type[BaseModel]] = {
    "cohort": EstimateCohortIn,
    "evidence": EstimateEvidenceIn,
    "competition": EstimateCompetitionIn,
    "product": EstimateProductIn,
    "decision": EstimateDecisionIn,
}
EstimateSection = Literal["cohort", "evidence", "competition", "product", "decision"]


class EstimateIn(EstimateCohortIn, EstimateEvidenceIn, EstimateCompetitionIn, EstimateProductIn, EstimateDecisionIn):
    """The assembled estimate for one unique target -> estimated_targets: every section plus unique_id.
    Market inputs are saved separately (submit_market)."""

    unique_id: str


class ChecklistItem(BaseModel):
    item: str = Field(description="Пункт чек-листа полноты из brief")
    result: Literal["present", "missing", "unclear"]
    note: str = ""


class VerdictIn(BaseModel):
    """Completeness verdict: is all information present and checkable? Not a re-check of each claim."""

    unique_id: str
    status: Literal["complete", "incomplete"]
    checklist: list[ChecklistItem] = Field(min_length=1)
    missing: list[str] = Field(default_factory=list, description="Чего не хватает, чтобы досье можно было проверить")

    @model_validator(mode="after")
    def _consistency(self) -> "VerdictIn":
        gaps = [c for c in self.checklist if c.result != "present"]
        if gaps and self.status != "incomplete":
            raise ValueError("a checklist item is missing/unclear, so status must be 'incomplete'")
        if self.status == "incomplete" and not self.missing:
            raise ValueError("an incomplete verdict must list what is missing")
        return self


class CompanyProfile(BaseModel):
    """The company's own data (company_profile.toml at the project root, optional). Frozen into the run spec."""

    capabilities: list[str] = Field(default_factory=list, description="Возможности и технологии компании")
    modalities: list[str] = Field(default_factory=list, description="Какие типы препаратов компания может производить")
    budget_rub_min: float | None = Field(default=None, ge=0, description="Бюджет на проект, от (руб.)")
    budget_rub_max: float | None = Field(default=None, ge=0, description="Бюджет на проект, до (руб.)")
    preferred_options: list[Literal["develop", "license", "manufacture"]] = Field(
        default_factory=list, description="Предпочтительные варианты: разработка, лицензирование, производство")
    therapeutic_areas: list[str] = Field(default_factory=list, description="Интересующие терапевтические области")
    notes: str = ""


class ReleaseItem(BaseModel):
    unique_id: str
    rank: int = Field(ge=1)
    selection_rationale: str = Field(min_length=10)
    accept_incomplete_reason: str | None = Field(
        default=None, description="Обязательно, если верификатор признал досье неполным"
    )
    rank_over_complete_reason: str | None = Field(
        default=None, description="Обязательно, если неполное досье стоит выше полного: почему оно важнее")
