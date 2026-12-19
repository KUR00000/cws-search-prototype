# Team X Sample Index — Teammate Setup, Add & Refresh Runbook (`TS3024`)

> **`[SIMULATED]` PRACTICE DATASET NOTICE:** As of December 14, 2026, live Google Drive access and CWS-approved sample files remain pending. Follow `T89M4` and Task 1 (`TS3019`) safety rules at all times:
> - **Never** move, copy, or rename original files inside `simulated_sample/01..04/`.
> - **Never** fill missing or uncertain fields by guessing, and **never** copy a folder name into `programme`.
> - **Never** fabricate Google Drive URLs (`original_drive_url` must remain `null` with state `PENDING_DRIVE_ACCESS` until CWS shares real Drive access).

---

## 1. Setup & Prerequisites (Portable — Any OS)

1. **Verify Python 3.9+ is installed:**
   ```bash
   python3 --version        # Linux / macOS (Windows PowerShell/CMD: py -3 --version)
   ```
2. **Open a terminal in the Team X project root** (the folder containing `refresh_sample_index.py` and `simulated_sample/`):
   ```bash
   cd path/to/teamx-cws-prototype
   ```
   Expected layout:
   ```text
   ./
   ├── refresh_sample_index.py
   └── simulated_sample/
       ├── SIMULATED_MANIFEST.json
       ├── record_schema.json
       ├── sample_index.json
       ├── sample_index.db
       ├── 01_Field_Photos_Wild_Seve/
       ├── 02_Camera_Traps_Nagarahole/
       ├── 03_Wild_Shaale_Schools/
       └── 04_Approved_Facts_And_Drafts/
   ```
3. **Optional — install Pillow for EXIF tag verification:**
   ```bash
   python3 -m pip install pillow
   ```
   *(If Pillow is not installed, `refresh_sample_index.py` still runs using Python 3's built-in standard library alone and reads verified dates/credits from the manifest.)*
4. **Sanity-check CLI flags & baseline index without modifying anything:**
   ```bash
   python3 refresh_sample_index.py --help
   python3 refresh_sample_index.py --dry-run
   ```

---

## 2. How Records Are Matched (Duplicate Prevention)

`refresh_sample_index.py` prevents duplicates using a two-layer deterministic check:

1. **Primary Match Key — `record_id`:**
   - Every item is keyed by its unique `record_id` (`SIM-01`, `SIM-02`, ...), which is the `PRIMARY KEY` in `simulated_sample/sample_index.db` (`index_records.record_id`).
   - When an existing `record_id` appears in `SIMULATED_MANIFEST.json`, the refresh tool updates that row in place (`ON CONFLICT(record_id) DO UPDATE`) rather than appending a second row.
2. **Secondary Collision Guard — Normalized `local_simulated_path`:**
   - Normalized POSIX lowercase paths (e.g., `simulated_sample/01_field_photos_wild_seve/sim_img_4471.jpg`) are tracked across the manifest and existing index.
   - If a **new** `record_id` points to a source file path already owned by another `record_id`, insertion is **blocked** (`CONFLICT_DUPLICATE_SOURCE_PATH`) so two records never point to the same file.
3. **Future Live Google Drive Migration (`google_drive_file_id`):**
   - Once CWS provides read-only Drive OAuth access, the primary match key upgrades cleanly to Google Drive's immutable `file.id` (`google_drive_file_id`), preserving matches even if a CWS file is renamed or moved inside Drive.

---

## 3. What Happens When Source Details Change

| Scenario | How Detected | Index Action (`sample_index.json` + `sample_index.db`) |
| :--- | :--- | :--- |
| **New record added** | New `record_id` and unowned `local_simulated_path` | Classified **`ADDED`**; inserted with 24 schema fields, SHA-256, EXIF/heading check, and new `index_updated_at`. |
| **Source file edited** | Same `record_id`, changed `source_sha256`, `file_size_bytes`, `exif_observed`, or `page_or_section` | Classified **`UPDATED`**; updated in place, exact per-field `before -> after` diff logged, `index_updated_at` bumped. |
| **Metadata or rights edited** | Same `record_id`, changed manifest metadata, `access_boundary`, or rights tier | Classified **`UPDATED`**; re-runs `R-04`/DPDP checks, updates row in place, preserves `record_id`, logs field diffs. |
| **Unchanged record** | All 23 non-timestamp fields, states, notes, ACL tier, EXIF, and SHA-256 match | Classified **`UNCHANGED`**; **zero writes** to SQLite row, **existing `index_updated_at` preserved verbatim**. |
| **Duplicate source path** | Different `record_id` points to an already-indexed `local_simulated_path` | Classified **`CONFLICT_DUPLICATE_SOURCE_PATH`**; insertion blocked cleanly so 0 duplicates are created. |
| **Source file missing on disk** | File absent at `local_simulated_path` | Classified **`SKIPPED_MISSING_SOURCE`**; existing index record (if any) is preserved rather than crashed/deleted. |
| **Removed from manifest** | `record_id` exists in index but omitted from manifest | Preserved and flagged **`STALE_NOT_IN_MANIFEST`** so history is never silently destroyed. |
| **Unknown/blank access or unverified minor consent** | Missing/unrecognized `access_level` or `minor_consent` unverified/unclear | **Fail-closed:** `acl_tier` defaults to `restricted_unverified` (hidden from queries); images lock to `TIER_1_RESTRICTED`. |

---

## 4. Step-by-Step Instructions for Teammates (Portable Commands)

> **Tip:** Always run commands from the project root containing `refresh_sample_index.py`, and preview changes with `--dry-run` first.

### Step A — Check Current Index Status Safely (`--dry-run`)
Preview what a refresh would change without modifying any JSON, SQLite, or manifest files:
```bash
python3 refresh_sample_index.py --dry-run
```
Expected result on an unchanged index:
```text
[DRY-RUN] total=12 | added=0 | updated=0 | unchanged=12 | conflicts=0 | skipped=0 | duplicates=0 | non_destructive=True
```

### Step B — Add a New Sample Record (Without Moving Originals)
1. **Place or confirm the original sample file in its folder** (e.g., `simulated_sample/01_Field_Photos_Wild_Seve/SIM_WS_...jpg` or `simulated_sample/04_Approved_Facts_And_Drafts/SIM_APPROVED_...md`). Never copy or move existing files.
2. **Create a single-item JSON file** (`new_item.json`) following the template below. Leave unknown values as `"status": "Missing", "value": null` or `"status": "Unclear"` — never guess:
   ```json
   {
     "id": "SIM-13",
     "category": "image",
     "filename": "SIM_WS_2026-12-14_Bandipur_SlothBear_NoRights.jpg",
     "folder": "01_Field_Photos_Wild_Seve",
     "local_path": "simulated_sample/01_Field_Photos_Wild_Seve/SIM_WS_2026-12-14_Bandipur_SlothBear_NoRights.jpg",
     "drive_url_status": "Pending approved CWS Drive sample",
     "access_level": "Standard Team Access",
     "fields": {
       "programme": {"status": "Present", "value": "Wild Seve"},
       "species": {"status": "Present", "value": "Sloth Bear (Melursus ursinus)"},
       "location": {"status": "Present", "value": "Bandipur"},
       "date": {"status": "Present", "value": "2026-12-14"},
       "photographer": {"status": "Missing", "value": null},
       "asset_type": {"status": "Present", "value": "Photograph"},
       "usage_rights": {"status": "Missing", "value": "Missing - Tier 1 Not Cleared for External Use"},
       "minor_consent": {"status": "Missing", "value": "N/A - wildlife subject"},
       "original_link": {"status": "Missing", "value": "Pending approved CWS Drive URL"}
     },
     "notes": "Simulated new item test with missing photographer and usage rights."
   }
   ```
3. **Preview first with `--dry-run`, then apply:**
   ```bash
   python3 refresh_sample_index.py --apply-item new_item.json --dry-run
   python3 refresh_sample_index.py --apply-item new_item.json
   ```
   *(Alternatively, add the item inside `simulated_sample/SIMULATED_MANIFEST.json` under `"items"` and run `python3 refresh_sample_index.py`.)*

### Step C — Refresh an Existing Record After File or Metadata Changes
1. **If a source file changed on disk** (e.g., an approved `.md` document was edited or an image's EXIF changed), simply run:
   ```bash
   python3 refresh_sample_index.py --dry-run
   python3 refresh_sample_index.py
   ```
   The tool automatically detects the changed `source_sha256`, `file_size_bytes`, EXIF, or markdown section heading and refreshes that record in place.
2. **If confirmed metadata/rights changed** (e.g., CWS confirmed photographer credit or CC-BY 4.0 rights), update the matching item JSON and run `--apply-item updated_item.json` (or update that entry in `SIMULATED_MANIFEST.json` and run `python3 refresh_sample_index.py`).

### Step D — Verify Zero Duplicates & Non-Destructive Status
Run `--dry-run` immediately after applying changes:
```bash
python3 refresh_sample_index.py --dry-run
```
Confirm stdout reports **`added=0 | updated=0 | conflicts=0 | duplicates=0 | non_destructive=True`**, and verify SQLite uniqueness:
```bash
python3 -c "import sqlite3; c=sqlite3.connect('simulated_sample/sample_index.db'); print('rows=', c.execute('SELECT COUNT(*) FROM index_records').fetchone()[0], 'unique_ids=', c.execute('SELECT COUNT(DISTINCT record_id) FROM index_records').fetchone()[0])"
```
