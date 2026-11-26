# Research index: radar for molecules

Compiled from web search snippets (not full page reads) on 2026-11-25. Limits, licences and terms marked "unverified" must be checked on official pages before the harness relies on them.

- [01-data-sources.md](/Users/azor/projects/radar-for-molecules/research/01-data-sources.md): access methods, formats, limits and terms for ClinicalTrials.gov, openFDA/Drugs@FDA, Purple/Orange Book, WHO ICTRP, jRCT, PMDA, CDE/ChiCTR, GRLS, ChEMBL, PubChem, Open Targets, DrugBank, OpenAlex, Europe PMC.
- [02-entity-resolution.md](/Users/azor/projects/radar-for-molecules/research/02-entity-resolution.md): UNII/GSRS, RxNorm and INN gaps, layered name normalization, trial-level linkage methods and error trade-offs.
- [03-harness-design.md](/Users/azor/projects/radar-for-molecules/research/03-harness-design.md): deterministic pipeline with bounded LLM steps, framework comparison (Instructor, Pydantic AI, LangGraph, DSPy), grounding, evaluation and published LLM-on-trial-data examples.
- [04-nlp-models.md](/Users/azor/projects/radar-for-molecules/research/04-nlp-models.md): PICO/NER models and EBM-NLP results, LLM extraction results, commercial pipeline intelligence (Citeline, Evaluate, Cortellis) and feature benchmarks.
- [05-prioritization-market-sizing.md](/Users/azor/projects/radar-for-molecules/research/05-prioritization-market-sizing.md): patient-based funnel to revenue, low/base/high scenarios, asset scoring approaches (rNPV, weighted scoring), Russian data gaps.
- [06-patents.md](/Users/azor/projects/radar-for-molecules/research/06-patents.md): Google Patents on BigQuery, EPO OPS, Lens.org, Rospatent and EAPO gaps, Orange/Purple Book exclusivity, China exclusivity regime.

## Biggest gaps to research next
1. NMPA and Russian-language sources: GRLS, Rospatent open data, EAPO access, Russian epidemiology and procurement data.
2. Legal review of terms: jRCT (no automated download), PMDA (no crawling), WHO ICTRP (commercial use prohibited), CDE (scraping terms unknown).
3. RxNorm API and WHO INN list (not covered by searches).
4. Official rate-limit and licence pages for ClinicalTrials.gov, Lens, EPO OPS, Europe PMC, DrugBank.
