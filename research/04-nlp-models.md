# 04 - Biomedical NLP models, APIs and comparable products

Method note: based on search snippets. Scores are not comparable across papers (different subsets, annotation levels, metrics).

## Biomedical NLP models for PICO and trial-field extraction

### EBM-NLP (dataset)
- 4,993 RCT abstracts annotated with PICO elements via crowdsourcing at two granularity levels (Nye et al., 2018, as cited in later papers). Known issues: crowdsourced labels, complex span boundaries, skewed demographics.
- Re-annotation effort: EBM-NLPmod (name as cited; check the paper).
- Source for the dataset itself: search for "EBM-NLP Nye 2018" to get the original.

### Encoder models (fine-tuned)
- PubMedBERT and BioBERT are common strong encoders for PICO NER on EBM-NLP.
- Reported: fine-tuned PubMedBERT entity-level F1 0.69, token-level F1 0.76 on a 140-abstract EBM-NLP subset (EvidenceOutcomes, arXiv 2506.05380, https://arxiv.org/pdf/2506.05380).
- SciBERT reported as top performer in an earlier comparison (Beltagy et al., 2019, cited in TrialStreamer, https://arxiv.org/pdf/2005.10865). Not directly comparable to the PubMedBERT figure above.
- Cardiology study (BioBERT, PubMedBERT, SciBERT + BiLSTM) framed as multi-label classification, not span extraction; results do not transfer to NER (https://pmc.ncbi.nlm.nih.gov/articles/PMC11833487/ or the JMIR/Bioinformatics cited sources; check).

### Semi-supervised
- FinePICO: combined limited labelled data with unlabelled data; 2,511 abstracts with PICO mentions from four public datasets (arXiv 2412.19346, https://web3.arxiv.org/pdf/2412.19346; verify ID).

### LLM-based extraction
- A 2026 JMIR study reports chain-of-thought prompting achieved average F1 73.9% across population, intervention and outcome on EBM-NLP, alongside fine-tuned and PEFT comparisons (https://www.jmir.org/2026/1/e91215). Check the full paper.
- ClinicalTrialsHub (arXiv 2512.08193): registry-field extraction benchmark; Claude-4.5-Sonnet key F1 0.740, value F1 0.660 on 100 trial pairs. Evaluation code public (per paper).

### Trial-outcome extraction
- EvidenceOutcomes (arXiv 2506.05380): dataset of trial publications with clinically meaningful outcomes. Useful as a training or eval resource; not checked in detail.

## Relevance to this radar
- Most fields the radar needs come from structured registry records (phase, status, dates, enrolment, intervention type, conditions). These need no NLP model.
- NLP is needed for: intervention/comparator naming, eligibility criteria (patient cohort), primary outcome wording, and publication abstracts.
- Recommend: a small held-out set from the team's own sample of records, measured per field, before choosing a model.

## APIs and services

- Google Cloud Healthcare NLP, AWS Comprehend Medical, Azure AI Health: commercial medical NER services. Not researched in these searches; check their terms for data residency. Russia-hosted data and sanctions/data-transfer constraints should be reviewed before sending any data to a foreign API (a legal question; not assessed here).
- Open-source medical NER toolkits (scispaCy, medSpaCy): not researched in these searches.

## Commercial pipeline intelligence (feature benchmarking)

### Citeline Pharmaprojects / Pharmaprojects+
- Tracks the global drug pipeline from discovery to launch; 100,000+ drug profiles including failed and withdrawn assets; analyst-curated.
- Current product features (per Citeline pages): Company Compare, Drug Similarity, and an AI assistant ("Ella") for plain-language pipeline questions.
- Sources: https://citeline.com/products/pharmaprojects/ and https://www.citeline.com/en/resources/citeline-launches-pharmaprojects-plus
- Business development use: Citeline markets it for BD&L, R&D and strategy teams. No scoring model was described in the sources found.

### Evaluate (Evaluate Pharma, part of Citeline)
- Includes NPV-based views (rNPV methodology not found in search). Joint package with Pharmaprojects and Biomedtracker ("Biotech Kickstarter"): https://discover.citeline.com/Better-Together-Biotech-Kickstarter

### Cortellis (Clarivate)
- Only a passing mention in a third-party guide (patent claims and regulatory documents). Not verified. Follow-up search needed on Clarivate's own pages.

### Feature set to benchmark against (suggested, not confirmed for every vendor)
- Pipeline stage per indication and country; deal and partnering history; company profile; similar-drug view; plain-language query; rNPV or peak sales estimates; patent expiry view; licensing availability.
- Note: a free radar will not match analyst-curated coverage. Its differentiator is the Russia-specific demand and registration view and the audit trail.

## Gaps
- No benchmark of commercial NLP APIs on clinical trial text was found.
- Medical NER for Japanese and Chinese text (needed for jRCT, CDE, ChiCTR records) was not researched. Likely needs language-specific models or LLM extraction with translation; test before committing.
- Russian-language clinical text (GRLS, guidelines) not covered.
