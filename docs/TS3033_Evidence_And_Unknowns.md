# TS3033 — Show Evidence and Handle Unknowns (`[SIMULATED]`)

## Scope & Simulation Integrity
- **Dataset:** 12-item `[SIMULATED]` practice sample in `simulated_sample/sample_index.db` (`SIM-01`–`SIM-12`) because no live CWS internal Google Drive folder has been shared yet (blocker logged Dec 11, 2026 in `TS3017`; followed up Dec 19, 2026; awaiting partner reply).
- All 12 `[SIMULATED]` originals are hosted in Team X's Practice Google Drive (`TeamX_SIMULATED_CWS_Sample` — **NOT** CWS's internal production Drive; 9 standard-team files viewer-accessible while `02_Camera_Traps_Nagarahole`, `SIM-04`, `SIM-05`, and `SIM-12` remain restricted).

## 3-Part Mandatory Evidence Guarantee (Defense in Depth)
Per **TS3033**, **TS3019 (`R-07`, `R-09`)**, and the **B09 Mentor Guide** (*"an answer without a source is a defect"*), every returned fact passes **four** independent layers verifying all 3 required evidence fields (`source_document`, ISO `YYYY-MM-DD` `document_date`, and `https://` `original_link`):
1. **Input / Source Gate (`_missing_evidence_fields(doc)`):** Validates `source_document` (non-empty, non-placeholder, valid `field_state`), `source_date` (strict ISO `YYYY-MM-DD`, valid `field_state`), and `original_drive_url` (valid `https://` URL, never `PENDING_DRIVE_ACCESS` / local path). Enforced in both `get_fact_sources()` and `search_facts()`; removes the legacy `/files/...` and `"Pending approved..."` fallbacks from fact lookup.
2. **Post-Condition Card Validator (`_validate_returned_fact_card(card)`):** Verifies every assembled card carries matching `evidence` and `data_card` fields (`source_document`, ISO `document_date`, `https://` `original_link`, `complete: true`) before returning; if none pass, returns `REFUSED_MISSING_EVIDENCE` + exact `"I do not know — no approved source supports this answer."`.
3. **Client-Side UI Guard (`hasAllEvidence` in `runFactSearch()`):** Blocks rendering any fact card lacking `source_document`, ISO `YYYY-MM-DD` `document_date`, or `https://` `original_link`, rendering a `REFUSED_MISSING_EVIDENCE` refusal card instead.
4. **CLI Output (`--search-facts`):** Prints explicit `Source Document`, `Document Date`, and `Original Link` for every returned fact, and `Missing:` fields on missing-evidence refusals.

## Supported Fact Results (Source Document, Date & Original Link)

| Fact ID | Programme & Supported Fact | Source Document | Document Date | Original Link |
|---|---|---|---|---|
| `SIM-09-F01` | **Wild Seve:** Over 35,000 compensation claims processed since 2015. | `SIM_APPROVED_WildSeve_PublicFacts_Summary.md` | `2024-08-01` | [Open SIM-09 in Drive](https://drive.google.com/file/d/1ZMrnB0KWaLmgli1Z-oU2AzTryHyNydKo/view) |
| `SIM-09-F02` | **Wild Seve:** Over 17,000 families across 4,000+ settlements bordering protected reserves. | `SIM_APPROVED_WildSeve_PublicFacts_Summary.md` | `2024-08-01` | [Open SIM-09 in Drive](https://drive.google.com/file/d/1ZMrnB0KWaLmgli1Z-oU2AzTryHyNydKo/view) |
| `SIM-09-F03` | **Wild Seve:** Focal reserves: Bandipur and Nagarahole, Karnataka. | `SIM_APPROVED_WildSeve_PublicFacts_Summary.md` | `2024-08-01` | [Open SIM-09 in Drive](https://drive.google.com/file/d/1ZMrnB0KWaLmgli1Z-oU2AzTryHyNydKo/view) |
| `SIM-10-F01` | **Wild Shaale:** 500+ rural schools bordering protected areas. | `SIM_APPROVED_WildShaale_PublicFacts_Summary.md` | `2024-08-01` | [Open SIM-10 in Drive](https://drive.google.com/file/d/19EceF3lG2jA8C3fiv2uf_De04aM1zevl/view) |
| `SIM-10-F02` | **Wild Shaale:** Conservation education fostering empathy and ecological literacy among children. | `SIM_APPROVED_WildShaale_PublicFacts_Summary.md` | `2024-08-01` | [Open SIM-10 in Drive](https://drive.google.com/file/d/19EceF3lG2jA8C3fiv2uf_De04aM1zevl/view) |
| `SIM-10-F03` | **Wild Shaale:** External use of Wild Shaale classroom photography requires verified parental consent under India's DPDP Act, 2023. | `SIM_APPROVED_WildShaale_PublicFacts_Summary.md` | `2024-08-01` | [Open SIM-10 in Drive](https://drive.google.com/file/d/19EceF3lG2jA8C3fiv2uf_De04aM1zevl/view) |

## Complete Unabbreviated CLI / JSON Outputs

### 1. Supported Query — Wild Seve Compensation Claims (`SIM-09`)
```json
{
  "query": "How many Wild Seve compensation claims?",
  "role": "standard_outreach",
  "allowed_acl_tiers": ["standard_team"],
  "status": "SUPPORTED_APPROVED",
  "refused": false,
  "confidence": 0.99,
  "refusal_threshold": 0.82,
  "result_count": 1,
  "results": [
    {
      "fact_id": "SIM-09-F01",
      "record_id": "SIM-09",
      "is_simulated": true,
      "confidence": 0.99,
      "evidence": {
        "source_document": "SIM_APPROVED_WildSeve_PublicFacts_Summary.md",
        "document_date": "2024-08-01",
        "original_link": "https://drive.google.com/file/d/1ZMrnB0KWaLmgli1Z-oU2AzTryHyNydKo/view",
        "page_or_section": "Publicly Cited CWS Facts (from Team X Task 1 & IA1)",
        "approval_status": "APPROVED",
        "complete": true
      },
      "data_card": {
        "1_metric_value": "Compensation Claims Facilitated: Over 35,000 compensation claims processed since 2015.",
        "2_programme": "Wild Seve",
        "3_approved_source_document": "SIM_APPROVED_WildSeve_PublicFacts_Summary.md",
        "4_page_or_section": "Publicly Cited CWS Facts (from Team X Task 1 & IA1)",
        "5_source_date": "2024-08-01",
        "6_original_link": {
          "drive_url": "https://drive.google.com/file/d/1ZMrnB0KWaLmgli1Z-oU2AzTryHyNydKo/view",
          "drive_link_state": "PRESENT",
          "local_simulated_path": "simulated_sample/04_Approved_Facts_And_Drafts/SIM_APPROVED_WildSeve_PublicFacts_Summary.md",
          "href": "https://drive.google.com/file/d/1ZMrnB0KWaLmgli1Z-oU2AzTryHyNydKo/view",
          "display_status": "https://drive.google.com/file/d/1ZMrnB0KWaLmgli1Z-oU2AzTryHyNydKo/view"
        }
      },
      "approval_status": "APPROVED",
      "approval_detail": "Approved (Simulated Executive Directorate Sign-off)",
      "source_citation": "CWS Institutional Reports (2024); Karanth & Kudalkar (2017), *Human Dimensions of Wildlife*, 22(4), 311–329.",
      "human_review_required": true,
      "human_review_note": "R-10 Pre-Publication Gate: A CWS staff reviewer must open the linked source and confirm approval currency before external use in a grant or press release."
    }
  ]
}
```

### 2. Supported Query — Wild Shaale Rural Schools (`SIM-10`)
```json
{
  "query": "How many rural schools in Wild Shaale?",
  "role": "standard_outreach",
  "allowed_acl_tiers": ["standard_team"],
  "status": "SUPPORTED_APPROVED",
  "refused": false,
  "confidence": 0.99,
  "refusal_threshold": 0.82,
  "result_count": 1,
  "results": [
    {
      "fact_id": "SIM-10-F01",
      "record_id": "SIM-10",
      "is_simulated": true,
      "confidence": 0.99,
      "evidence": {
        "source_document": "SIM_APPROVED_WildShaale_PublicFacts_Summary.md",
        "document_date": "2024-08-01",
        "original_link": "https://drive.google.com/file/d/19EceF3lG2jA8C3fiv2uf_De04aM1zevl/view",
        "page_or_section": "Publicly Cited CWS Facts (from Team X Task 1 & IA1)",
        "approval_status": "APPROVED",
        "complete": true
      },
      "data_card": {
        "1_metric_value": "Schools Reached: 500+ rural schools bordering protected areas.",
        "2_programme": "Wild Shaale",
        "3_approved_source_document": "SIM_APPROVED_WildShaale_PublicFacts_Summary.md",
        "4_page_or_section": "Publicly Cited CWS Facts (from Team X Task 1 & IA1)",
        "5_source_date": "2024-08-01",
        "6_original_link": {
          "drive_url": "https://drive.google.com/file/d/19EceF3lG2jA8C3fiv2uf_De04aM1zevl/view",
          "drive_link_state": "PRESENT",
          "local_simulated_path": "simulated_sample/04_Approved_Facts_And_Drafts/SIM_APPROVED_WildShaale_PublicFacts_Summary.md",
          "href": "https://drive.google.com/file/d/19EceF3lG2jA8C3fiv2uf_De04aM1zevl/view",
          "display_status": "https://drive.google.com/file/d/19EceF3lG2jA8C3fiv2uf_De04aM1zevl/view"
        }
      },
      "approval_status": "APPROVED",
      "approval_detail": "Approved (Simulated Programme Lead Sign-off)",
      "source_citation": "CWS Institutional Reports (2024).",
      "human_review_required": true,
      "human_review_note": "R-10 Pre-Publication Gate: A CWS staff reviewer must open the linked source and confirm approval currency before external use in a grant or press release."
    }
  ]
}
```

### 3. Unsupported Metric — Explicit `"I do not know"` (`Wild Shaale students`)
```json
{
  "query": "How many Wild Shaale students?",
  "role": "standard_outreach",
  "allowed_acl_tiers": ["standard_team"],
  "status": "REFUSED_UNSUPPORTED",
  "refused": true,
  "confidence": 0.0,
  "refusal_threshold": 0.82,
  "answer": "I do not know — no approved source supports this answer.",
  "refusal_reason": "No approved, authorized fact source supports the requested topic/entity (unapproved drafts and restricted files are strictly excluded per R-08/R-09).",
  "results": []
}
```

### 4. Unapproved Draft (`SIM-11`) — Explicit `"I do not know"`
```json
{
  "query": "What is the Wild Surakshe outreach summary?",
  "role": "standard_outreach",
  "allowed_acl_tiers": ["standard_team"],
  "status": "REFUSED_UNSUPPORTED",
  "refused": true,
  "confidence": 0.0,
  "refusal_threshold": 0.82,
  "answer": "I do not know — no approved source supports this answer.",
  "refusal_reason": "No approved, authorized fact source supports the requested topic/entity (unapproved drafts and restricted files are strictly excluded per R-08/R-09).",
  "results": []
}
```

### 5. Unsupported Year (`2026`) — Explicit `"I do not know"`
```json
{
  "query": "How many Wild Seve compensation claims in 2026?",
  "role": "standard_outreach",
  "allowed_acl_tiers": ["standard_team"],
  "status": "REFUSED_LOW_CONFIDENCE",
  "refused": true,
  "confidence": 0.0,
  "refusal_threshold": 0.82,
  "answer": "I do not know — no approved source supports this answer.",
  "refusal_reason": "No approved source met the 0.82 (82%) calibrated grounding threshold for this query. Per R-08/R-09, unapproved drafts and restricted files are excluded and no figure is guessed.",
  "results": []
}
```

### 6. Missing `original_link` (Isolated Temp DB: `SIM-10.original_drive_url = NULL`)
```json
{
  "query": "How many rural schools in Wild Shaale?",
  "role": "standard_outreach",
  "allowed_acl_tiers": ["standard_team"],
  "status": "REFUSED_MISSING_EVIDENCE",
  "refused": true,
  "confidence": 0.0,
  "refusal_threshold": 0.82,
  "answer": "I do not know — no approved source supports this answer.",
  "missing_evidence_fields": ["original_link"],
  "refusal_reason": "Required evidence is missing (original_link). Per TS3033 and R-07/R-09, facts without a recorded source document, document date, and original link are refused rather than filling the gap.",
  "results": []
}
```

### 7. Invalid Non-ISO `source_date` (Isolated Temp DB: `SIM-09.source_date = 'TBD'`)
```json
{
  "query": "How many Wild Seve compensation claims?",
  "role": "standard_outreach",
  "allowed_acl_tiers": ["standard_team"],
  "status": "REFUSED_MISSING_EVIDENCE",
  "refused": true,
  "confidence": 0.0,
  "refusal_threshold": 0.82,
  "answer": "I do not know — no approved source supports this answer.",
  "missing_evidence_fields": ["source_date"],
  "refusal_reason": "Required evidence is missing (source_date). Per TS3033 and R-07/R-09, facts without a recorded source document, document date, and original link are refused rather than filling the gap.",
  "results": []
}
```

## Live Prototype UI Screenshots

### Supported Fact Card with Evidence (`source_document`, `document_date`, `original_link`)
![Supported Fact Evidence Card](screenshots/ui_ts3033_evidence_card.png)

### Unsupported Metric Refusal (`"I do not know"` — `REFUSED_UNSUPPORTED`)
![Unsupported Metric Refusal](screenshots/ui_ts3033_unknown_unsupported.png)

### Missing Required Evidence Refusal (Isolated Temp DB — `REFUSED_MISSING_EVIDENCE`)
![Missing Evidence Refusal](screenshots/ui_ts3033_missing_evidence_refusal.png)

## Reproduce Locally (Zero Dependencies)
```bash
python3 test_image_retrieval.py                 # 18/18 PASSED
python3 test_fact_lookup.py                     # 12/12 PASSED
python3 test_fact_evidence_and_unknowns.py      # 18/18 PASSED
python3 cws_search_prototype.py --search-facts "How many Wild Seve compensation claims?" --role standard_outreach
python3 cws_search_prototype.py --search-facts "How many Wild Shaale students?" --role standard_outreach
```

## Verification Summary (`18 / 18 PASSED`)
| Test ID | Category | Query / Check | Result |
|---|---|---|---|
| `EVD-01` | Complete Evidence Display | `How many Wild Seve compensation claims?` (`SIM-09`, `2024-08-01`, Drive link) | **PASS** |
| `EVD-02` | Complete Evidence Display | `Wild Seve families and settlements reached` (`SIM-09`, `2024-08-01`, Drive link) | **PASS** |
| `EVD-03` | Complete Evidence Display | `Which focal reserves does Wild Seve cover?` (`SIM-09`, `2024-08-01`, Drive link) | **PASS** |
| `EVD-04` | Complete Evidence Display | `How many rural schools in Wild Shaale?` (`SIM-10`, `2024-08-01`, Drive link) | **PASS** |
| `EVD-05` | Complete Evidence Display | `Wild Shaale parental consent rule DPDP` (`SIM-10`, `2024-08-01`, Drive link) | **PASS** |
| `EVD-06` | Missing Source Date (Temp DB) | `SIM-09.source_date = NULL` → `REFUSED_MISSING_EVIDENCE` | **PASS** |
| `EVD-07` | Missing Source Document (Temp DB) | `SIM-09.source_document = NULL` → `REFUSED_MISSING_EVIDENCE` | **PASS** |
| `EVD-08` | Missing Original Link (Temp DB) | `SIM-10.original_drive_url = NULL` → `REFUSED_MISSING_EVIDENCE` | **PASS** |
| `EVD-17` | Invalid Non-ISO Source Date (Temp DB) | `SIM-09.source_date = 'TBD'` → `REFUSED_MISSING_EVIDENCE` | **PASS** |
| `EVD-18` | Invalid Local-Path Original Link (Temp DB) | `SIM-10.original_drive_url = '/files/local_fallback.md'` → `REFUSED_MISSING_EVIDENCE` | **PASS** |
| `EVD-09` | Unsupported Metric — Synonym Fix | `How many Wild Shaale students?` → `REFUSED_UNSUPPORTED` | **PASS** |
| `EVD-10` | Unsupported Metric — Payout Currency | `What is the average Wild Seve compensation payout in rupees?` → `REFUSED_UNSUPPORTED` | **PASS** |
| `EVD-11` | Unsupported Reserve / Location | `Does Wild Seve operate in Kaziranga?` → `REFUSED_UNSUPPORTED` | **PASS** |
| `EVD-12` | Unsupported Year (`2026`) | `How many Wild Seve compensation claims in 2026?` → `REFUSED_LOW_CONFIDENCE` | **PASS** |
| `EVD-13` | Unapproved Draft Excluded (`SIM-11`) | `What is the Wild Surakshe outreach summary?` → `REFUSED_UNSUPPORTED` | **PASS** |
| `EVD-14` | Restricted File Refusal (`SIM-12` Both Roles) | `Executive internal administration memo details` → refused, zero leak | **PASS** |
| `EVD-15` | Live HTTP API (Real DB) | `GET /api/facts/search` (Wild Seve claims + Wild Shaale students) | **PASS** |
| `EVD-16` | Live HTTP API (Missing-Link Temp DB) | `GET /api/facts/search` (`SIM-10.original_drive_url = NULL`) → `REFUSED_MISSING_EVIDENCE` | **PASS** |
