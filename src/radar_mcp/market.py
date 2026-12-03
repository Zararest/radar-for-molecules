"""Deterministic Russian demand/revenue model: new and continuing patients month by month (decision D27).

Each month:
  share(m)    = peak_prescription_share * min(1, m / months_to_peak)        (linear uptake ramp; 0 = at peak)
  from_pool   = pool / 12; pool -= from_pool                                  (prevalent backlog starts over ~a year)
  new(m)      = (new_patients_per_year / 12 + from_pool) * access_share * share(m)
  fixed course:      on therapy(m) = new patients of the last course_months months
  continuous course: on therapy(m) = on therapy(m-1) * 0.5 ** (1 / median_months_on_therapy) + new(m)
  packs(m)    = on therapy(m) * packs_per_month;  revenue = packs * price_rub
With a fixed course and no ramp or pool, the steady state equals the old annual formula
(eligible x access x share x course months x packs x price).
"""

from __future__ import annotations

import math

from .schemas import MarketInputs, MarketInput, PopulationInput

HORIZON_MONTHS = 36
SCENARIOS = ("low", "base", "high")
# The revenue the final step ranks by: base scenario, year 3 (the ramp is usually over by then).
RANKING_YEAR = 3
MODEL = (
    "monthly: new = (new_patients_per_year / 12 + prevalent_pool drawn down by 1/12 a month) * access_share * "
    "peak_prescription_share * min(1, month / months_to_peak); on_therapy = new patients of the last "
    "course_months months (fixed) or on_therapy(prev) * 0.5^(1/median_months_on_therapy) + new (continuous); "
    "packs = on_therapy * packs_per_month; revenue = packs * price_rub"
)


def _pick(inp: MarketInput, scenario: str) -> float:
    value = getattr(inp, scenario)
    return inp.base if value is None else value


def population(inp: PopulationInput | None, nodes: dict[str, float], scenario: str) -> float:
    """Patients for a scenario: funnel node value x share, or the typed value."""
    if inp is None:
        return 0.0
    if inp.value is not None:
        return _pick(inp.value, scenario)
    ref = inp.from_node
    share = {"low": ref.share_low, "base": ref.share, "high": ref.share_high}[scenario]
    return nodes[ref.node_id] * (ref.share if share is None else share)


def simulate(new_per_year: float, pool: float, access: float, peak_share: float, months_to_peak: float,
             course_model: str, months: float, packs_per_month: float, price: float,
             horizon: int = HORIZON_MONTHS) -> list[dict]:
    """Monthly series. `months` = course length (fixed) or median months on therapy (continuous)."""
    rows, starts, on = [], [], 0.0
    keep = 0.5 ** (1 / months) if course_model == "continuous" else 0.0
    whole, frac = int(math.floor(months)), months - math.floor(months)
    for m in range(1, horizon + 1):
        share = peak_share * min(1.0, m / months_to_peak) if months_to_peak > 0 else peak_share
        from_pool = pool / 12
        pool -= from_pool
        new = (new_per_year / 12 + from_pool) * access * share
        starts.append(new)
        if course_model == "continuous":
            continuing = on * keep
            on = continuing + new
        else:  # patients who started within the last `months` months (a fractional last month counts partly)
            recent = starts[-whole:] if whole else []
            on = sum(recent) + (frac * starts[-whole - 1] if frac and len(starts) > whole else 0.0)
            continuing = on - new
        rows.append({"month": m, "new": new, "continuing": continuing, "on_therapy": on,
                     "packs": on * packs_per_month})
    for r in rows:
        r["revenue_rub"] = r["packs"] * price
    return rows


def yearly(rows: list[dict]) -> list[dict]:
    out = []
    for y in range(len(rows) // 12):
        yr = rows[y * 12:(y + 1) * 12]
        out.append({"year": y + 1,
                    "new_patients": round(sum(r["new"] for r in yr), 2),
                    "patient_months": round(sum(r["on_therapy"] for r in yr), 2),
                    "packs": round(sum(r["packs"] for r in yr), 2),
                    "revenue_rub": round(sum(r["revenue_rub"] for r in yr), 2)})
    return out


def derivations(inputs: MarketInputs, nodes: dict[str, float], labels: dict[str, str] | None = None) -> dict:
    """How each population was obtained, for the record (node value x share = patients)."""
    out = {}
    for name in ("new_patients_per_year", "prevalent_pool"):
        inp: PopulationInput | None = getattr(inputs, name)
        if inp is None:
            continue
        if inp.from_node is None:
            out[name] = {"typed": True, "no_node_reason": inp.no_node_reason,
                         **{s: population(inp, nodes, s) for s in SCENARIOS}}
            continue
        ref = inp.from_node
        out[name] = {"node_id": ref.node_id, "node_label": (labels or {}).get(ref.node_id),
                     "node_value": nodes[ref.node_id],
                     "share": {"low": ref.share_low, "base": ref.share, "high": ref.share_high},
                     **{s: round(population(inp, nodes, s), 2) for s in SCENARIOS}}
    return out


def compute(inputs: MarketInputs, nodes: dict[str, float] | None = None, labels: dict[str, str] | None = None) -> dict:
    """All three scenarios. Low = every input at its low (months_to_peak at its high: slower uptake), high = the
    reverse. `nodes`: funnel node values of the run's market context, by node_id."""
    nodes = nodes or {}
    course = inputs.course_months if inputs.course_model == "fixed" else inputs.median_months_on_therapy
    scenarios = {}
    for s in SCENARIOS:
        ramp = {"low": "high", "base": "base", "high": "low"}[s]
        rows = simulate(
            population(inputs.new_patients_per_year, nodes, s), population(inputs.prevalent_pool, nodes, s),
            _pick(inputs.access_share, s), _pick(inputs.peak_prescription_share, s),
            _pick(inputs.months_to_peak, ramp), inputs.course_model, _pick(course, s),
            _pick(inputs.packs_per_month, s), _pick(inputs.price_rub, s))
        scenarios[s] = {
            "years": yearly(rows),
            "monthly": [{k: (v if k == "month" else round(v, 2)) for k, v in r.items()} for r in rows],
        }
    sourced = inputs.sourced_inputs()
    return {"model": MODEL, "course_model": inputs.course_model, "horizon_months": HORIZON_MONTHS,
            "scenarios": scenarios, "populations": derivations(inputs, nodes, labels),
            "input_count": len(sourced), "assumption_inputs": [n for n, v in sourced if v.is_assumption]}


def summary(market: dict) -> dict:
    """The market without the monthly series, for tool responses (the series stays in the record)."""
    return {**market, "scenarios": {s: {"years": v["years"]} for s, v in market["scenarios"].items()}}


def ranking_revenue(market: dict, scenario: str = "base") -> float:
    return market["scenarios"][scenario]["years"][RANKING_YEAR - 1]["revenue_rub"]
