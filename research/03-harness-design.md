# 03 - Harness design: deterministic pipeline with LLM steps

Method note: framework comparisons are from vendor and blog sources, not controlled benchmarks. Treat the recommendations as a starting point.

## Core recommendation: deterministic pipeline, LLM only inside bounded steps

- Orchestration should be explicit: fixed stages, explicit state, retries and checkpoints, not a free-running agent. The sources describe LLM agent loops as hard to audit and reproduce; a fixed graph is easier to audit.
- Each LLM call should be a typed extraction or classification with a schema and a source reference, not an open-ended task.
- Validated output (schema) does not make the pipeline deterministic. Determinism comes from explicit routing, state, and fixed inputs (Pydantic AI comparison and LangGraph guidance, search summaries).

## Frameworks (secondary comparisons)

| Tool | Role | Notes from sources |
|---|---|---|
| Instructor | Typed LLM output via Pydantic, with retries | Thin layer; works across many providers; simplest for one call returning a typed object. https://dev.to/ayinedjimi-consultants/pydantic-ai-vs-langchain-vs-instructor-structured-llm-outputs-compared-13dg |
| Pydantic AI | Typed agents and dependencies | V1 reached Sept 2025 (per source); optional graph add-on; typed dependencies allow mock LLM clients in tests. https://zenml.io/blog/pydantic-ai-vs-langgraph |
| LangGraph | Explicit workflow graph, checkpoints, human interrupts | Good for run survival and review gates; overkill for simple linear jobs. https://www.respan.ai/market-map/compare/instructor-vs-langgraph |
| DSPy | Compiles prompts against a metric | Useful only when you have a labelled eval set and want prompt optimization. https://toolhalla.ai/compare/instructor-vs-dspy |
| BAML | Typed prompt language | Alternative to Instructor. https://www.glukhov.org/post/2025/12/baml-vs-instruct-for-structured-output-llm-in-python/ |

Suggested combination from the sources: Instructor (or Pydantic AI) for typed extraction at each node, LangGraph (or plain code) for orchestration, DSPy only if a metric-based optimization is worth the cost.

Note: framework choice is a design decision for the team; these are options, not a recommendation to adopt any one.

## Stage design (for the radar)

1. **Ingest** (deterministic): pull registry records by date window; store raw payload, download date, and a content hash. No LLM.
2. **Normalize** (deterministic + fuzzy): parse fields into a fixed schema (see file 02 for names). No LLM needed for most fields.
3. **Extract** (LLM, bounded): for free-text fields (intervention description, outcomes, eligibility, publications), extract typed fields with a schema and a quote span pointing to the source text.
4. **Link** (deterministic + human review): entity resolution (file 02).
5. **Score and rank** (deterministic formulas, editable weights; see file 05).
6. **Dossier drafting** (LLM, grounded): each dossier section generated only from linked facts, with citation IDs. Missing facts are stated as "not found", not filled.
7. **Verify** (deterministic + LLM check): every number in a dossier must trace to a fact with a source; a second model or rule check flags untraceable claims.

## Grounding, citations and provenance

- Store three dates per fact: event date, publication date, and download (retrieval) date, as the case requires.
- Quote-span grounding: the extraction must return the source sentence used; a check verifies the quote appears in the source text. This is a simple, testable guard against hallucinated values.
- Flag assumptions explicitly (e.g., a default prevalence) and make them editable with versioned values.

## Evaluation and hallucination checks

- Build a small gold set of trial pairs (registry record + hand-extracted fields). The ClinicalTrialsHub benchmark (below) used 100 PubMed–ClinicalTrials.gov pairs and reports key- and value-level F1.
- Reported result (arXiv 2512.08193, https://arxiv.org/pdf/2512.08193): Claude-4.5-Sonnet key-level F1 0.740, value-level F1 0.660 on registry-field extraction. Other frontier models were compared in the same paper. Snippet-level figures; read the full paper before quoting.
- Measure per field, not only overall. Track: extraction accuracy, quote-grounding rate, entity-link precision/recall, and dossier claim traceability rate.
- Re-run the gold set on every model or prompt change (regression).

## Published examples of LLMs on trial data (snippets only)

- ClinicalTrialsHub (arXiv 2512.08193; also EACL 2026 demo): benchmarks LLMs on registry field extraction, public evaluation code.
- TrialPanorama (arXiv 2505.16097, https://arxiv.org/pdf/2505.16097): unified database from ClinicalTrials.gov, ICTRP, CHiCTR; combines rules with LLM extraction. Accuracy not captured in the snippets.
- Protocol extraction with RAG (arXiv 2602.00052, https://arxiv.org/html/2602.00052v1): RAG vs standalone LLM comparison; figures not captured.
- ChatCT (Cambridge Core): GPT-4 RAG drafting of registry entries from IRB protocols; a pilot with 29 protocols.
- Meta-analysis extraction (secondary citations in a Cambridge Core paper): GPT-4 about 82% on trial characteristics; Claude about 70–75% on binary outcome data. These come from other studies; unverified here.

## Deterministic vs free agent: what to choose

- Choose deterministic for: ingest, normalize, link, score, release assembly, audit log.
- Allow LLM for: field extraction from free text, synonym suggestions (reviewed), dossier narrative drafting, and contradiction flagging.
- Do not let an agent choose its own data sources or run open-ended web searches in production; the source list is fixed and versioned.

## Snapshots and re-runs

- Each run has an ID, a date window, a source-version list, model and prompt versions, and writes an immutable snapshot. Re-runs over a past window should reproduce the same snapshot when inputs are unchanged.

## Limitations
- No independent benchmark compared frameworks; the table reflects vendor and blog claims.
- Model accuracy figures are from specific papers and specific prompts; they do not transfer automatically to this project's registries (especially Japanese and Chinese records, which may be in Japanese or Chinese).
