import pytest
from pydantic import ValidationError

from radar_mcp.market import compute, ranking_revenue, simulate, yearly
from radar_mcp.schemas import MarketInputs


def _inp(base, **kw):
    return {"base": base, "is_assumption": True, "note": "test", **kw}


def _inputs(**over):
    data = dict(
        new_patients_per_year={"value": _inp(1000), "no_node_reason": "test"},
        access_share=_inp(0.6), peak_prescription_share=_inp(0.2), months_to_peak=_inp(0),
        course_model="fixed", course_months=_inp(6), packs_per_month=_inp(1), price_rub=_inp(40000),
    )
    data.update(over)
    return MarketInputs.model_validate(data)


def test_fixed_course_steady_state_reproduces_the_annual_formula():
    # 1000 patients x 60 % access x 20 % share = 120 a year; 6-month course x 1 pack -> 720 packs, 28.8 M RUB a year
    years = compute(_inputs())["scenarios"]["base"]["years"]
    for y in (2, 3):
        assert years[y - 1] == {"year": y, "new_patients": 120.0, "patient_months": 720.0, "packs": 720.0,
                                "revenue_rub": 28_800_000.0}
    # Year 1 is lower: patients accumulate over the first course (10 a month, on therapy 10, 20, ... 60)
    assert years[0]["packs"] == 570.0 and years[0]["revenue_rub"] == 22_800_000.0


def test_ramp_lowers_the_first_year():
    flat = compute(_inputs())["scenarios"]["base"]["years"]
    ramp = compute(_inputs(months_to_peak=_inp(12)))["scenarios"]["base"]["years"]
    assert ramp[0]["new_patients"] == 65.0  # 120 x (1 + 2 + ... + 12) / 144
    assert ramp[0]["revenue_rub"] < flat[0]["revenue_rub"] and ramp[2]["revenue_rub"] == flat[2]["revenue_rub"]


def test_continuous_therapy_retention():
    rows = simulate(1200, 0, 1, 1, 0, "continuous", 6, 1, 1, horizon=120)
    keep = 0.5 ** (1 / 6)
    assert rows[1]["continuing"] == pytest.approx(100 * keep)
    # steady state: new / (1 - retention)
    assert rows[-1]["on_therapy"] == pytest.approx(100 / (1 - keep), rel=1e-6)
    # a patient who started in month 1 is still on therapy with probability 1/2 after 6 more months
    single = simulate(12, 0, 1, 1, 0, "continuous", 6, 1, 1, horizon=7)
    assert single[6]["on_therapy"] - sum(r["new"] * keep ** (7 - r["month"]) for r in single[1:]) == \
        pytest.approx(0.5)


def test_prevalent_pool_adds_starts_early():
    base = yearly(simulate(1000, 0, 0.6, 0.2, 0, "fixed", 6, 1, 40000))
    pool = yearly(simulate(1000, 2000, 0.6, 0.2, 0, "fixed", 6, 1, 40000))
    assert pool[0]["new_patients"] > base[0]["new_patients"]
    # the pool is drawn down by 1/12 a month: after 12 months (1 - 1/12)^12 of it is left
    assert pool[0]["new_patients"] - base[0]["new_patients"] == pytest.approx(2000 * (1 - (11 / 12) ** 12) * 0.12, abs=0.01)


def test_population_from_funnel_node():
    inputs = _inputs(new_patients_per_year={"from_node": {
        "node_id": "inc", "share": 0.5, "share_low": 0.25, "share_high": 1.0, "is_assumption": True, "note": "x"}})
    m = compute(inputs, {"inc": 2000}, {"inc": "Новые случаи"})
    assert m["populations"]["new_patients_per_year"] == {
        "node_id": "inc", "node_label": "Новые случаи", "node_value": 2000,
        "share": {"low": 0.25, "base": 0.5, "high": 1.0}, "low": 500.0, "base": 1000.0, "high": 2000.0}
    assert ranking_revenue(m) == 28_800_000.0


def test_low_high_scenarios_use_their_values():
    inputs = _inputs(peak_prescription_share=_inp(0.2, low=0.1, high=0.3), price_rub=_inp(40000, low=30000, high=50000),
                     months_to_peak=_inp(6, low=0, high=12))
    s = compute(inputs)["scenarios"]
    assert s["low"]["years"][2]["revenue_rub"] == pytest.approx(1000 * 0.6 * 0.1 * 6 * 30000)
    assert s["high"]["years"][2]["revenue_rub"] == pytest.approx(1000 * 0.6 * 0.3 * 6 * 50000)
    # low takes the slower ramp (months_to_peak high), high the faster one
    assert s["low"]["monthly"][0]["new"] == pytest.approx(1000 / 12 * 0.6 * 0.1 / 12, abs=0.005)  # stored rounded
    assert s["high"]["monthly"][0]["new"] == pytest.approx(1000 / 12 * 0.6 * 0.3, abs=0.005)
    assert len(s["base"]["monthly"]) == 36


def test_course_model_needs_its_duration():
    with pytest.raises(ValidationError, match="course_months"):
        _inputs(course_model="fixed", course_months=None)
    with pytest.raises(ValidationError, match="median_months_on_therapy"):
        _inputs(course_model="continuous")
    m = compute(_inputs(course_model="continuous", course_months=None, median_months_on_therapy=_inp(12)))
    assert m["course_model"] == "continuous" and m["input_count"] == 7


def test_population_needs_exactly_one_form():
    with pytest.raises(ValidationError, match="exactly one"):
        _inputs(new_patients_per_year={})
    with pytest.raises(ValidationError, match="exactly one"):
        _inputs(new_patients_per_year={"value": _inp(1), "from_node": {"node_id": "a", "share": 1,
                                                                       "is_assumption": True, "note": "x"}})


def test_share_above_one_rejected():
    with pytest.raises(ValidationError):
        _inputs(access_share=_inp(1.5))


def test_sourced_value_needs_quote():
    with pytest.raises(ValidationError):
        _inputs(price_rub={"base": 1000, "is_assumption": False, "source_id": "S-0001"})
