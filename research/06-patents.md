# 06 - Patent and exclusivity data access

Method note: based on search snippets. Access terms and limits should be confirmed on official pages before use.

## Google Patents Public Datasets (BigQuery)
- Tables from IFI CLAIMS plus Google's data: global bibliographic data and US full text. Sources: https://www.ificlaims.com/news/view/blog-posts/public-patent-data-now.htm and https://github.com/google/patents-public-data
- Queried with SQL in BigQuery; can be joined with other datasets.
- Pricing per secondary source (AIPLA): query free up to 1 TB per month, then billed per TB (about $5/TB per that article; check current Google pricing).
- Best fit for large-scale analysis (many candidates, backlog of patents).

## EPO Espacenet / Open Patent Services (OPS)
- OPS is the programmatic access route; Espacenet's web interface does not permit automated queries (per EPO forum).
- Registration required. Governed by the EPO fair use charter (https://epo.org/en/service-support/ordering/fair-use) and OPS terms (https://www.epo.org/service-support/ordering/ops-terms-and-conditions.html).
- Free tier: up to 4 GB per week (per epo.org ordering page as reported in a search snippet; verify). Above that, a paid annual subscription (EUR 2,800 per the snippet; verify).
- Family-related requests about one per second; robotic bulk download capped at about 1 Mbit/s (EPO FAQ as reported; verify).
- A third-party Apify page cites 4M/month and about 30 requests/minute; these do not match the EPO policy and should not be used.
- Use for: family and legal status of EP and PCT families; good coverage for Europe and many other offices.

## Lens.org
- Scholarly API, Patent API and PatSeq bulk downloads; token-based access managed from a user profile. Docs: https://docs.api.lens.org/getting-started.html and https://docs.api.lens.org/support.html
- Rate limits per minute and per month, plus a monthly record cap; HTTP 429 on excess; headers show remaining quota. Exact figures not confirmed.
- Unconfirmed third-party claim: 1,000 requests/day and 1,000 results per query for free non-commercial use. Check Lens terms; commercial use may need a paid tier.
- Institutional access is available through some universities (e.g., KAUST library page).

## Rospatent (Russian Federal Service for IP)
- Patent search platform: searchplatform.rospatent.gov.ru (a third-party Ruby client refers to a "patsearch" API with JWT auth; unofficial).
- No official open-data API specification found in these searches. **Gap.** Next step: search in Russian ("Роспатент открытые данные API", "ФИПС открытые данные") and read the official FIPS data pages.
- EPO notes that FIPS is part of the Rospatent framework and handles official publications; Open Registers legal status information is available through FIPS (per EPO page).

## EAPO (Eurasian Patent Office)
- No API or bulk-access documentation found. A 2024 EAPO news item mentions a regional patent information platform project (CISPATENT) without describing public access. **Gap.** Check eapo.org directly for search and data access. EAPO patents matter for Russia because EAPO covers Russia and other member states, so an EAPO family is often the Russian route.

## WIPO
- WIPO API catalog: https://apicatalog.wipo.int/api/apis/all (lists WIPO APIs; was not reviewed in detail).

## Orange Book and Purple Book (US exclusivity and patent lists)
- Orange Book: tilde-delimited data files with patent and exclusivity fields; file descriptions and appendices as PDFs (https://www.fda.gov/drugs/drug-approvals-and-databases). Relevant for small molecules in the US.
- Purple Book: monthly CSV or XLSX reports, with a patent list published since 2021 (https://purplebooksearch.fda.gov/downloads; FAQ at https://www.accessdata.fda.gov/scripts/purplebooksearch/index.cfm?event=faqs). Relevant for biologics.
- No single combined file exists; join on product identifiers (application numbers, proprietary names) yourself.

## China exclusivity (new regime)
- A 2026 legal update describes a new exclusivity architecture for clinical data in China (https://www.gtlaw.com/de/insights/2026/8/china-on-the-move-china-reprices-clinical-data-part-one-a-new-exclusivity-architecture-takes-effect). Relevant to rights and to the timing of Chinese data. Not analysed in detail; read the full text before relying on it.

## Rights analysis for the dossier (suggested fields)
- Patent families: office, status, expiry (with term extensions where known), claims scope (summary only), owner.
- Exclusivity: US Orange/Purple Book exclusivities; China and Russia data-protection rules (to be sourced).
- Freedom-to-operate: a legal review is needed; the radar can only flag patent presence and expiry, not conclude freedom to operate.
- Mark every rights field with its source and retrieval date; patent status changes often.

## Limitations
- Official limits and terms for Lens, EPO OPS and Rospatent/EAPO should be read directly.
- The radar should not state legal conclusions from patent data; present facts and flag for counsel.
