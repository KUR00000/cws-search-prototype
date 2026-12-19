# Find Anything CWS Has — Search Prototype (Team X · Milestone 4)

Read-only Google Drive search overlay prototype built for the **Centre for Wildlife Studies (CWS)** under ASIP Cohort **Find Anything CWS Has** (`T89M4`).

> **[SIMULATED PRACTICE SAMPLE NOTICE]:** No live CWS Google Drive folder has been shared with Team X yet (blocker logged Dec 11, 2026 in `TS3017` and followed up Dec 19, 2026). All 12 records in `simulated_sample/` (`SIM-01`–`SIM-12`) are clearly watermarked `[SIMULATED]` practice files with zero fabricated Drive URLs.

## Baseline Modules (`main` — Tasks 1–3)
- `simulated_sample/` — 12 `[SIMULATED]` items (8 watermarked photos + 4 markdown documents) and `sample_index.db`
- `refresh_sample_index.py` — Repeatable non-destructive add & refresh step (`TS3024`)
- `cws_search_prototype.py` — Plain-word image search, DB-derived filters, dual-mode source links, and 3-tier usage rights (`TS3027`–`TS3028`)
- `test_image_retrieval.py` — 18/18 automated image retrieval & per-card source-link verification (`TS3029`)

## Task 4 Grounded Fact Lookup (`TS3031`–`TS3032`)
- `CWSSearchEngine.get_fact_sources()` & `CWSSearchEngine.search_facts()` in `cws_search_prototype.py`
- Queries **only** `APPROVED`, dated, `eligible_for_fact_lookup=1`, caller-authorized documents (`SIM-09`, `SIM-10`); strictly excludes unapproved drafts (`SIM-11`) and restricted files (`SIM-12`).
- Verified 12/12 passing in `test_fact_lookup.py` (`python3 test_fact_lookup.py`).
