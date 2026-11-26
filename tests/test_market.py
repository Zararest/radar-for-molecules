import pytest
from pydantic import ValidationError

from radar_mcp.market import compute
from radar_mcp.schemas import MarketInputs


def _inp(base, **kw):
    return {"base": base, "is_assumption": True, "note": "test", **kw}


def test_case_example_from_presentation():
    # Slide 8: 1000 patients, 60% access, 20% prescribed, 6 months x 1 pack, 40 000 RUB -> 120 / 720 / 28.8M
    inputs = MarketInputs(
        eligible_patients=_inp(1000), access_share=_inp(0.6), prescription_share=_inp(0.2),
        treatment_months=_inp(6), packs_per_month=_inp(1), price_rub=_inp(40000),
    )
    base = compute(inputs)["scenarios"]["base"]
    assert base == {"treated_patients": 120.0, "packs_per_year": 720.0, "revenue_rub": 28_800_000.0}


def test_low_high_scenarios_use_their_values():
    inputs = MarketInputs(
        eligible_patients=_inp(1000), access_share=_inp(0.6), prescription_share=_inp(0.2, low=0.1, high=0.3),
        treatment_months=_inp(6), packs_per_month=_inp(1), price_rub=_inp(40000, low=30000, high=50000),
    )
    s = compute(inputs)["scenarios"]
    assert s["low"]["revenue_rub"] == 1000 * 0.6 * 0.1 * 6 * 30000
    assert s["high"]["revenue_rub"] == 1000 * 0.6 * 0.3 * 6 * 50000


def test_share_above_one_rejected():
    with pytest.raises(ValidationError):
        MarketInputs(
            eligible_patients=_inp(1), access_share=_inp(1.5), prescription_share=_inp(0.2),
            treatment_months=_inp(6), packs_per_month=_inp(1), price_rub=_inp(1),
        )


def test_sourced_value_needs_quote():
    with pytest.raises(ValidationError):
        MarketInputs(
            eligible_patients={"base": 1000, "is_assumption": False, "source_id": "S-0001"},
            access_share=_inp(0.6), prescription_share=_inp(0.2),
            treatment_months=_inp(6), packs_per_month=_inp(1), price_rub=_inp(1),
        )
