"""Deterministic Russian demand/revenue calculation (case slide 8)."""

from __future__ import annotations

from .schemas import MarketInputs

FORMULA = (
    "treated = eligible_patients * access_share * prescription_share; "
    "packs = treated * treatment_months * packs_per_month; "
    "revenue_rub = packs * price_rub"
)


def _pick(inp, scenario: str) -> float:
    value = getattr(inp, scenario)
    return inp.base if value is None else value


def compute(inputs: MarketInputs) -> dict:
    scenarios = {}
    for s in ("low", "base", "high"):
        treated = (
            _pick(inputs.eligible_patients, s)
            * _pick(inputs.access_share, s)
            * _pick(inputs.prescription_share, s)
        )
        packs = treated * _pick(inputs.treatment_months, s) * _pick(inputs.packs_per_month, s)
        revenue = packs * _pick(inputs.price_rub, s)
        scenarios[s] = {
            "treated_patients": round(treated, 2),
            "packs_per_year": round(packs, 2),
            "revenue_rub": round(revenue, 2),
        }
    assumptions = [
        name for name, inp in inputs if inp.is_assumption  # type: ignore[union-attr]
    ]
    return {"formula": FORMULA, "scenarios": scenarios, "assumption_inputs": assumptions}
