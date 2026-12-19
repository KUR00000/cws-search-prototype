# TS3032 — Build Fact Lookup (Approved Sources Only · `[SIMULATED]`)

## Scope & Simulation Integrity
- **Dataset:** 12-item `[SIMULATED]` practice sample in `simulated_sample/sample_index.db` (`SIM-01`–`SIM-12`) because no live CWS Google Drive folder has been shared yet (blocker sent Dec 11, 2026 in `TS3017`; followed up Dec 19, 2026; awaiting partner response).
- **Selected Approved Sources (`TS3031`):**
  1. `SIM-09` — `SIM_APPROVED_WildSeve_PublicFacts_Summary.md` (`APPROVED`, Source Date: `2024-08-01`, `eligible_for_fact_lookup = 1`, `standard_team`)
  2. `SIM-10` — `SIM_APPROVED_WildShaale_PublicFacts_Summary.md` (`APPROVED`, Source Date: `2024-08-01`, `eligible_for_fact_lookup = 1`, `standard_team`)
- **Strictly Excluded Sample Documents (Never Treated as Fact Sources):**
  1. `SIM-11` — `SIM_DRAFT_OutreachNotes_Unapproved.md` (`UNAPPROVED_DRAFT`, undated working notes, `eligible_for_fact_lookup = 0`)
  2. `SIM-12` — `SIM_RESTRICTED_InternalAdmin_ExecOnly.md` (`UNCLEAR_INTERNAL`, executive-only Drive ACL, `eligible_for_fact_lookup = 0`)

## How `CWSSearchEngine.search_facts()` Guarantees Approved-Only Grounding
1. **Four-Condition SQL Gate (`_load_approved_fact_entries`):**
   Queries `sample_index.db` strictly with:
   `WHERE record_type='document' AND acl_tier IN (caller_acls) AND approval_status='APPROVED' AND eligible_for_fact_lookup=1 AND source_document IS NOT NULL AND source_date IS NOT NULL`
   Unapproved drafts (`SIM-11`) and restricted internal memos (`SIM-12`) never enter the candidate pool across any caller role.
2. **Deterministic Fact Extraction:**
   Extracts verbatim factual bullets from `SIM-09` and `SIM-10` with zero generative guessing.
3. **Entity, Programme & Year Guard + Calibrated 0.82 Threshold (`R-09`):**
   Queries referencing unapproved draft topics (*Wild Surakshe*), restricted memos (*internal admin*), unsupported years (*2026*), or scoring `< 0.82` return explicit:
   `"I do not know — no approved source supports this answer."`
4. **6-Field Structured Data Card (`R-07`, `R-10`):**
   Every supported match returns Metric Value, Programme, Approved Source Document, Page/Section, Source Date & Approval Status, Original Source Link (`local_simulated_path` + `PENDING_DRIVE_ACCESS` / auto-switch to `original_drive_url`), and the mandatory pre-publication human review notice.

## Reproduce Locally (Zero Dependencies)
```bash
python3 test_fact_lookup.py
python3 cws_search_prototype.py --search-facts "How many Wild Seve compensation claims?" --role standard_outreach
python3 cws_search_prototype.py --search-facts "Wild Surakshe outreach summary" --role standard_outreach
python3 cws_search_prototype.py --serve --port 8765
```
