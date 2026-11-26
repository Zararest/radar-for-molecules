# 05 - Candidate prioritization and patient-based market sizing

Method note: sources here are mostly industry vendor pages (MarketsandMarkets, IQVIA, Clarivate). No peer-reviewed methodology was found in the searches. Formulas below are standard industry practice described in those sources, plus generic reasoning clearly marked as such.

## Patient-based forecasting funnel

Industry standard (MarketsandMarkets, https://www.marketsandmarkets.com/patient-based-forecasting.asp; IQVIA, https://www.iqvia.com/blogs/2022/02/bridging-the-divide-between-demand--and-patient-based-forecasting; Clarivate, https://clarivate.com/life-sciences-healthcare/blog/forecasting-target-markets-using-epidemiology-data/):

1. Total prevalence and incidence of the target condition in Russia.
2. Diagnosed prevalent cases (share diagnosed).
3. Diagnosed and drug-treated cases (share treated with any therapy, then with the relevant class).
4. Eligible patients for the candidate (line of therapy, biomarker, stage, age, from the trial's inclusion criteria).
5. Expected share on the candidate (market share assumption, by scenario).
6. Persistence and compliance (treatment duration, adherence).
7. Packs and price: packs per patient-year, price per pack (Russian price after registration and reimbursement, unverified source needed).
8. Revenue = patients x compliance x packs x price, per year and scenario.

Methods listed by Clarivate: incidence-to-prevalence and prevalence-to-incidence conversion, survival models, extrapolation. Validation approach: compare with public sources and with published sales or treatment data.

### Scenarios (low / base / high)
- The case requires low/base/high. Each assumption (diagnosis rate, eligible share, market share, price, uptake year) gets its own low/base/high value, with a source or a flag "assumption". Do not output a single number without the scenario spread.

### Data needed for Russia (not yet sourced)
- Prevalence and incidence: Russian epidemiological statistics (Rosstat, national clinical registries) and published Russian studies. **Not researched in these searches.**
- Treatment rates: Russian federal benefit (regional benefit) data; public procurement data (zakupki.gov.ru) for volumes and prices. **Not researched.**
- GRLS (state register) for registration status and presence of generics or biosimilars. Access route unverified (file 01).

## Candidate prioritization (asset scoring)

The sources found do not describe a validated public scoring model. Common approaches in pharma BD (general knowledge, not from a cited source here):

- **Risk-adjusted NPV (rNPV):** probability of technical and regulatory success per phase, multiplied by a commercial NPV. Phase-transition probabilities need a cited base (industry benchmark studies; search not done).
- **Multi-criteria scoring:** weighted criteria such as stage, evidence strength, unmet need, Russian market size, patent freedom, manufacturability, competitor density, and licensing availability. Weights should be editable and versioned, as the case requires.
- **Comparability to Russian standard of care:** whether the candidate's pivotal trial population and comparator match Russian guidelines.

Recommendation for the harness: keep the scoring as a transparent weighted model with explicit inputs, each with a source or an "assumption" flag, and show the score breakdown in the dossier. Avoid a single opaque number.

## Ranking output
- Release of 3–5 candidates after ranking, with each dossier carrying the recommendation: develop, in-license, manufacture, or monitor.
- Thresholds for each recommendation should be explicit and editable (for example, minimum patient count, minimum evidence level, no blocking patent).

## Limitations
- No academic source for scoring weights was found.
- Phase-transition probabilities, price assumptions and Russian epidemiology are not sourced here; they are the largest uncertainty and need dedicated research.
- Commercial sources (Citeline, Evaluate) offer rNPV and peak-sales views but their methods were not found (see file 04).
