# TS3033 — Show Evidence and Handle Unknowns (`[SIMULATED]`)

## Scope & Simulation Integrity
- **Dataset:** 12-item `[SIMULATED]` practice sample in `simulated_sample/sample_index.db` (`SIM-01`–`SIM-12`) because no live CWS internal Google Drive folder has been shared yet (blocker logged Dec 11, 2026 in `TS3017`; followed up Dec 19, 2026; awaiting partner reply).
- All 12 `[SIMULATED]` originals are hosted in Team X's Practice Google Drive (`TeamX_SIMULATED_CWS_Sample` — **NOT** CWS's internal production Drive; 9 standard-team files viewer-accessible while `02_Camera_Traps_Nagarahole`, `SIM-04`, `SIM-05`, and `SIM-12` remain restricted).

## 3-Part Mandatory Evidence Display Beside Every Fact
Per **TS3033**, **TS3019 (`R-07`, `R-09`)**, and the **B09 Mentor Guide** (*"an answer without a source is a defect"*), every returned fact from `CWSSearchEngine.search_facts()` carries both its 6-field `data_card` and a top-level `evidence` object requiring:
1. **`source_document`** — Non-empty approved filename/ID (e.g., `SIM_APPROVED_WildSeve_PublicFacts_Summary.md`).
2. **`document_date`** — Valid recorded date (rejects empty values and placeholders: `missing`, `unclear`, `unknown`, `none`, `n/a`).
3. **`original_link`** — Valid `https://` link back to the original document (`original_drive_url`).

## Fail-Closed `REFUSED_MISSING_EVIDENCE` Gate
`CWSSearchEngine._missing_evidence_fields(doc)` validates all three fields in both `get_fact_sources()` and `search_facts()`:
- Incomplete approved documents are marked `EXCLUDED` in the source registry (`source_document missing`, `source_date missing/unclear`, or `original_link missing`).
- If a query matches an approved document at or above the calibrated `0.82` threshold, but any required evidence field is missing/invalid, the engine refuses with:
  - `status: "REFUSED_MISSING_EVIDENCE"`
  - `refused: true`
  - `missing_evidence_fields: [...]`
  - `answer: "I do not know — no approved source supports this answer."`

## Two Defects Found & Fixed
1. **Missing Original Link Fallback:** `_load_approved_fact_entries()` and Guard 3 previously checked `source_document`, `source_date`, and local path — allowing an approved document missing `original_drive_url` to still emit a fact. Fixed via `_missing_evidence_fields(doc)` and `REFUSED_MISSING_EVIDENCE` (`EVD-06`–`EVD-08`, `EVD-16`).
2. **`"students"` Synonym Gap-Filling:** The school synonym group previously equated `"students"` with `"schools"`, causing *"How many Wild Shaale students?"* to return *"500+ rural schools"* at 0.99 confidence. Removed `"students"` from the synonym group and added unsupported metric/location terms (`student(s)`, `pupil(s)`, `teacher(s)`, `rupee(s)`, `inr`, `payout`, `amount`, `cost`, `helpline`, `phone`, `email`, `contact`, `director`, `ceo`, `kaziranga`, `corbett`, `sundarbans`, `gir`) to `OUT_OF_SCOPE_SIGNAL_TERMS` (`EVD-09`–`EVD-11`, `EVD-15`).

## Reproduce Locally (Zero Dependencies)
```bash
python3 test_image_retrieval.py                 # 18/18 PASSED
python3 test_fact_lookup.py                     # 12/12 PASSED
python3 test_fact_evidence_and_unknowns.py      # 16/16 PASSED
python3 cws_search_prototype.py --search-facts "How many Wild Seve compensation claims?" --role standard_outreach
python3 cws_search_prototype.py --search-facts "How many Wild Shaale students?" --role standard_outreach
```

## Verification Summary (`16 / 16 PASSED`)
| Test ID | Category | Result |
|---|---|---|
| `EVD-01`–`EVD-05` | Complete 3-part evidence (`source_document`, `document_date`, `original_link`) across `SIM-09` & `SIM-10` | **PASS** |
| `EVD-06`–`EVD-08` | Isolated temp-DB missing `source_date`, `source_document`, and `original_link` → `REFUSED_MISSING_EVIDENCE` | **PASS** |
| `EVD-09`–`EVD-11` | Unsupported metrics & reserve (`Wild Shaale students`, `payout in rupees`, `Kaziranga`) → `REFUSED_UNSUPPORTED` | **PASS** |
| `EVD-12`–`EVD-14` | Unsupported year (`2026`), unapproved draft (`SIM-11`), restricted memo (`SIM-12` both roles) → refused, zero leak | **PASS** |
| `EVD-15`–`EVD-16` | Live HTTP `/api/facts/search` checks on real DB & isolated missing-link temp DB | **PASS** |
