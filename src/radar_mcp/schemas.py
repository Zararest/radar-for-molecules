"""Exact formats of everything agents submit. The server rejects anything that does not match."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

STEPS = ["intake", "search", "dedup", "estimate", "verify", "final"]
COUNTRIES = Literal["US", "JP", "CN"]
DATE_PATTERN = r"^\d{4}(-\d{2}(-\d{2})?)?$"  # YYYY, YYYY-MM or YYYY-MM-DD


class RunSpec(BaseModel):
    """Input of the run (step 0, intake)."""

    target: str = Field(min_length=3, description="Что ищем: болезнь / терапевтическая область / тип продукта")
    period_from: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    period_to: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    countries: list[COUNTRIES] = Field(min_length=1)
    comments: str = ""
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

    country: COUNTRIES
    focus: str = Field(min_length=3, description="Что именно ищет агент в этом срезе")
    period_from: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    period_to: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    sources_hint: list[str] = Field(default_factory=list, description="Реестры/регуляторы для этого среза")


class Evidence(BaseModel):
    claim: str = Field(min_length=5, description="Утверждение")
    source_id: str = Field(description="ID источника из кэша сервера (S-xxxx)")
    quote: str = Field(min_length=10, description="Дословная цитата из источника, подтверждающая утверждение")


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
    phase: Literal["I", "I/II", "II", "II/III", "III", "registration", "approved", "unknown"]
    event_type: Literal[
        "trial_registered", "recruitment_started", "first_human_data", "interim_results", "final_results",
        "trial_stopped", "submission", "submission_accepted", "approval", "new_indication",
        "rejection", "withdrawal", "other",
    ]
    event_date: str = Field(pattern=DATE_PATTERN, description="Дата события в периоде среза (YYYY, YYYY-MM или "
                            "YYYY-MM-DD). Обязательна: без даты события запись не принимается")
    publication_date: str | None = Field(default=None, pattern=DATE_PATTERN)
    country: COUNTRIES
    registry: str = Field(description="ClinicalTrials.gov, jRCT, JPRN, ChiCTR, CDE, FDA, PMDA, NMPA, publication, other")
    registry_id: str | None = None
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


class MarketInputs(BaseModel):
    eligible_patients: MarketInput = Field(description="Численность подходящей когорты в РФ в год")
    access_share: MarketInput = Field(description="Доля с доступом к терапии, 0..1")
    prescription_share: MarketInput = Field(description="Доля назначений препарата, 0..1")
    treatment_months: MarketInput = Field(description="Месяцев лечения на пациента в год")
    packs_per_month: MarketInput = Field(description="Упаковок в месяц")
    price_rub: MarketInput = Field(description="Чистая цена упаковки, руб")

    @model_validator(mode="after")
    def _shares(self) -> "MarketInputs":
        for name in ("access_share", "prescription_share"):
            v: MarketInput = getattr(self, name)
            for x in (v.low, v.base, v.high):
                if x is not None and x > 1:
                    raise ValueError(f"{name} must be within 0..1")
        return self


class Competitor(BaseModel):
    name: str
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


class EstimateIn(BaseModel):
    """Estimator output for one unique target -> estimated_targets. Market inputs go separately (submit_market)."""

    unique_id: str
    cohort: Cohort
    regimen: str = Field(description="Как применяют препарат и с чем сравнивают")
    clinical_evidence: str = Field(description="Эффект и безопасность; дизайн, размер, конечные точки")
    comparability: str = Field(description="Сопоставимы ли группы, конечные точки и сроки наблюдения")
    competitors: list[Competitor] = Field(default_factory=list)
    russia_alternatives: list[RussianAlternative] = Field(default_factory=list)
    launch_year: LaunchYear | None = Field(
        default=None, description="Год запуска: источник с цитатой, где стоит год, или допущение с объяснением")
    patents_rights: str = Field(description="Кому принадлежат права, патенты, территория")
    recommendation: Literal["develop", "license", "manufacture", "watch", "deprioritize"]
    main_reason: str = Field(min_length=5)
    main_risk: str = Field(min_length=5)
    revisit_condition: str = Field(min_length=5)
    data_gaps: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(min_length=1)
    reasoning: str = Field(min_length=10)
    handoff: Handoff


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


class ReleaseItem(BaseModel):
    unique_id: str
    rank: int = Field(ge=1)
    selection_rationale: str = Field(min_length=10)
    accept_incomplete_reason: str | None = Field(
        default=None, description="Обязательно, если верификатор признал досье неполным"
    )
