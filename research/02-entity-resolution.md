# 02 - Entity resolution: drug names, codes and trial deduplication

Method note: based on search snippets. No single validated benchmark for cross-registry trial deduplication was found.

## Identifier and synonym resources

### FDA UNII / GSRS
- Unique Ingredient Identifier, managed in the Global Substance Registration System (GSRS). Developed by FDA, NCATS and EMA. Overview: https://www.fda.gov/substance-registration-system-unique-ingredient-identifier-unii
- Downloads: "UNIIs, Preferred Substance Names, and their Identified Synonyms" file (https://www.fda.gov/industry/structured-product-labeling/uniis-preferred-substance-names-and-their-identified-synonyms); archive on precisionFDA (https://precision.fda.gov/uniisearch).
- openFDA UNII data: https://open.fda.gov/data/unii
- REST API: NCATS GSRS at gsrs.ncats.nih.gov/api/v1/ (an R client, `rgsrs`, wraps it: https://cran.r-project.org/web/packages/rgsrs/index.html). Unverified current status of the API.
- Questions: FDA-SRS@fda.hhs.gov.
- Use: strongest source for mapping INN/USAN-style names and codes to a stable substance identifier, including for biologics and some cell-based products (coverage for cell therapies is likely weaker; unverified).

### RxNorm
- Not covered by search results. Known US normalization resource for drug names (NLM). **Gap: needs verification of the RxNorm API and licence.**

### WHO INN list
- Not covered by search results. Known as the international non-proprietary name source. **Gap.**

### ChEMBL, PubChem, DrugBank synonyms
- Cross-references for small molecules and some biologics. PubChem aggregates from many sources so conflicting values are common (secondary source). See file 01 for licence notes.
- UniChem is the standard tool for mapping compound identifiers across ChEMBL, PubChem, DrugBank and others (mentioned in a secondary source; verify at https://www.ebi.ac.uk/unichem/).

## Practical normalization pipeline (as described in the sources)

Based on the 2025 one-million-trial study (arXiv 2505.16097, https://arxiv.org/pdf/2505.16097), which normalizes drug names in layers:
1. Map names to RxNorm first (local and remote resources).
2. If that fails, resolve to DrugBank IDs by exact matching.
3. Then synonym expansion, brand-name resolution, and fuzzy matching by character edit distance.
4. Unmatched names are kept as a separate outcome, not forced into a match.

For this project the same layering is sensible, with UNII and ChEMBL/UniChem added as parallel resolvers. Keep unmatched names visible (the case requires "missing / conflicting data visible").

## Trial-level linkage (same trial in several registries)

- **Probabilistic record linkage (Fellegi-Sunter style):** score several identifiers and attributes (sponsor, sites, investigators, dates, drug name, condition) by how well each predicts a match, then combine into a match probability. Standard method; the source is a patent on the approach, so the underlying method is well known in the record-linkage literature (search gave no academic citation).
- **Cross-registry identifiers:** many trials carry a cross-reference to another registry (e.g., an NCT number inside a Japanese or Chinese record, or ICTRP's secondary IDs). Use explicit IDs first, then fuzzy matching.
- **Linked-data precedent:** LinkedCT (https://www.alphaxiv.org/abs/0908.0567) linked trial interventions to DrugBank drugs (23,493 links) using generic and brand-name expansion. Example in its text: "Campath" and "alemtuzumab" are linked.
- **Ontology-grounded resolution:** one recent paper reports that grounding conditions and interventions in ontologies (MONDO, EFO, HPO) reduces false merges compared with string similarity alone. Relevant for the condition axis; the paper is not cited here in full, so verify before relying on it.

## Error trade-offs to design for
- **False split:** the same candidate appears as several nodes (duplicate trials counted twice in a count-based market view).
- **False merge:** two different candidates merged (a wrong dossier). This is usually more harmful for a recommendation than a split. Set a conservative merge threshold and route borderline pairs to human review.

## Gaps
- No validated benchmark comparing these methods was found.
- Russian-side naming (GRLS, Russian brand names, transliteration of INNs into Cyrillic) is not covered; needs a dedicated pass.
- Development codes (e.g., company codes like "XYZ-123") are not resolved by any of the resources above. They need an internal alias table built from company press releases, publications and trial records, with each alias carrying a source link and confidence.

## Suggested data model notes (descriptive only, no code)
- Keep a separate "candidate" entity above "trial", "registry record" and "name". A candidate has many names, codes and trials.
- Store each alias with: source, date observed, method used to link it, confidence, and whether a human confirmed it.
