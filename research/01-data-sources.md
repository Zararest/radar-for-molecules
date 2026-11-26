# 01 - Data sources: access methods, formats, limits

Method note: findings come from web search snippets (not full page reads) unless stated. Every limit or policy figure below must be re-checked on the official page before the harness relies on it. "Unverified" means only secondary sources were found.

## Registries (USA)

### ClinicalTrials.gov
- API v2 (current). Official docs: https://clinicaltrials.gov/data-api/about-api and https://clinicaltrials.gov/data-api/api (cited by third-party guides; page contents not read).
- Supports JSON and CSV output; `fields` parameter limits payload; `pageSize` with page tokens for pagination.
- Rate limit: third-party guides cite about 50 requests/minute per IP. Other sources say no formal limit is published. **Unverified; check official docs.** Recommended practice in the sources: bounded concurrency, exponential backoff.
- Bulk: the legacy API page (https://classic.clinicaltrials.gov/api/) describes a zip download of all study records. Confirm the current bulk location on the v2 docs.
- Secondary guide: https://intuitionlabs.ai/pdfs/clinicaltrials-gov-api-v2-pipeline.pdf (not checked against the official docs).

### openFDA and Drugs@FDA
- Drugs@FDA endpoint base: `https://api.fda.gov/drug/drugsfda.json` (How-to: https://open.fda.gov/apis/drug/drugsfda/how-to-use-the-endpoint/; reference: https://open.fda.gov/apis/drug/drugsfda/).
- Limits (unofficial sources, unverified): without key about 240 requests/minute per IP and about 1,000/day per IP; with a free key about 240/minute and about 120,000/day per key. HTTP 429 on excess; back off and read rate-limit headers.
- Pagination cap: a third-party scraper reports `skip` capped at 26,000.
- UNII data: https://open.fda.gov/data/unii (see file 02).

### Purple Book (biologics)
- Downloads page: https://purplebooksearch.fda.gov/downloads. Monthly full-content reports in CSV or XLSX. Updated monthly (CASRAI guide: https://casrai.org/guides/purple-book).
- Patent list is published in the Purple Book (FAQ: https://www.accessdata.fda.gov/scripts/purplebooksearch/index.cfm?event=faqs). Publishing started 180 days after enactment (June 25, 2021).
- User guide: https://purplebooksearch.fda.gov/userguide

### Orange Book (small molecules, patents and exclusivity)
- Data files: compressed ZIP, unzips to three tilde-delimited (~) ASCII files; field descriptions and appendices are separate PDFs (FDA Drug Approvals and Databases: https://www.fda.gov/drugs/drug-approvals-and-databases).
- Orange Book and Purple Book are separate downloads. No single file combines them; a join is needed for patent/exclusivity views across both.

### WHO ICTRP (aggregator of many national registries)
- Portal: https://trialsearch.who.int (info: https://www.who.int/clinical-trials-registry-platform/the-ictrp-search-portal).
- Free: searching the portal and exporting search results (XML export confirmed in search tips).
- Real-time XML web service for approved partners; described as for research purposes, with cost on request (https://www.who.int/clinical-trials-registry-platform/the-ictrp-search-portal/ictrp-search-portal-web-service).
- Weekly full-data files (CSV) via a SharePoint folder that needs an access request form; an annual fee applies to identified institutions by type and size. **Commercial and promotional use is prohibited** under the WHO terms, and WHO name/emblem cannot be used. This is a serious constraint for a commercial pharma radar; obtain written terms before using ICTRP data commercially.
- Weekly update cadence per the data page (https://www.who.int/ictrp/data).

## Registries (Japan)

### jRCT (Japan Registry of Clinical Trials)
- Site: https://jrct.mhlw.go.jp (English: https://jrct.mhlw.go.jp/en-top).
- No public API found. Site terms prohibit downloading data via automatic programming beyond personal use. **Do not build a scraper without legal review.**
- English search offers free-word search only.
- Recent issues noted on the site: defects confirmed after the revised law took effect May 31, 2025; a change to registration number issuance was planned for March 2026.
- Alternatives: NIPH Clinical Research Portal (https://rctportal.niph.go.jp/en/siteinfo) cross-searches jRCT, UMIN-CTR, JAPIC, JMACCT; its data is submitted to WHO ICTRP, so ICTRP is a possible route (subject to the ICTRP terms above).

### PMDA / MHLW approvals
- PMDA "Okusuri" search: https://www.pmda.go.jp/okusuri_search/
- PMDA states that automated crawling or bulk download by scripts is not permitted and may be restricted. **Do not automate without permission.**
- Approval information is published as PDFs (monthly "New Drugs Approved" lists; a "List of Approved Products" covering April 2015 to November 2025 is listed on the English site). Review reports: https://www.pmda.go.jp/english/review-services/reviews/approved-information/drugs/0001.html
- PMDA does not disclose products under review (applications pending). Pipeline signals for Japan therefore come from the registries and company disclosures, not PMDA.
- No developer API found.

## Registries (China)

### CDE (Center for Drug Evaluation) and ChiCTR
- CDE drug trial registration platform (per one review: "Drug Clinical Trial Registration and Information Disclosure Platform"). Exact URL not confirmed in search (chinadrugtrials.org.cn was the expected host; **unverified**).
- ChiCTR is a WHO-network primary registry: https://who.int/clinical-trials-registry-platform/network/primary-registries/chinese-clinical-trial-registry-(chictr)
- A pilot CDE database launched in 2012 reportedly listed 13,504 registered trials as of early 2020, sortable by drug category and domestic/multi-regional (older analysis; figure unverified).
- CDE publicly shows approval-pipeline fields for drugs under review: acceptance number, drug name, drug type, application type, registration category, company name, accepted date, status (source: legal guide https://www.gtlaw.com/de/insights/2026/8/china-on-the-move-china-reprices-clinical-data-part-one-a-new-exclusivity-architecture-takes-effect). This is a potentially high-value early signal for Chinese candidates.
- No search result confirmed a bulk download or API, nor the terms on scraping. **Treat CDE and ChiCTR as manual-review or ICTRP-mediated sources until the terms are read directly.**
- A 2026 article reports a new China data-exclusivity regime; relevant to rights/exclusivity analysis (see file 06).

### NMPA
- No access method was found in the searches. Gap; needs a dedicated search (Chinese-language queries recommended).

## Russia

### GRLS (State Register of Medicines)
- No official download or API found in search. A third-party guide describes a registry at grls.rosminzdrav.ru/GRLS.aspx (described as a device register by that guide, which conflicts with the medicines register; **unverified**).
- Gap: needs a Russian-language search (e.g., "ГРЛС открытые данные", "реестр лекарственных средств выгрузка") and a check of Roszdravnadzor / Minzdrav sites.

### Other Russian sources not yet researched
- Clinical guidelines (Minzdrav recommendations), public procurement (zakupki.gov.ru), and the Russian trial registry: not covered by these searches.

## Aggregators and bibliographic sources

### ChEMBL
- Licence: CC BY-SA per ChEMBL's licensing page (https://chembl.github.io/public-popular-chemistry-databases-and). Downloadable; REST API exists.

### PubChem
- Public domain per a 2026 overview (https://dev.to/kent-tokyo/cheminformatics-databases-in-2026-pubchem-chembl-regulatory-inventories-and-api-access-4e98). An older 2012 table had no clear licence; sources conflict, so verify at https://pubchem.ncbi.nlm.nih.gov.
- REST API and FTP / PUG bulk downloads.

### Open Targets
- CC0 per a Bioconductor vignette; GraphQL API (secondary source; verify at https://platform.opentargets.org).

### DrugBank
- API docs exist (https://docs.drugbankplus.com/v1/). Licensing not found in search. DrugBank is usually more restrictive; **verify before any use**.

### OpenAlex
- Complete dataset under CC0 (per docs: https://docs.openalex.org/).
- Current docs describe a credit-based system: no key gives very small daily allowance for testing; free key about $1/day; 100 requests/second cap for all users; /rate-limit endpoint for usage (https://developers.openalex.org/api-reference/rate-limits/check-rate-limit-status.md).
- Conflict: a CASRAI news item says all requests require a key from early 2026. Check current docs.

### Europe PMC
- Forum post (Dec 2024) says the REST API is free, rate limited per IP, commercial use allowed, content under copyright (see https://europepmc.org/copyright). The forum cites about 10 requests/second; **unverified**. Official REST documentation was not read.
- Thread: https://groups.google.com/a/ebi.ac.uk/g/epmc-webservices/c/cZLnV1JhCj8

## Limitations of this file
- Most limits are from forum posts, blogs or skill pages. Before the harness goes live, read each official page and record the date and version in the source registry (see file 03).
- Terms-of-use questions (jRCT, PMDA, WHO ICTRP commercial use, CDE scraping) need legal review, not only technical checks.
