"""Read-only sample index builder for Team X Milestone 4 (TS3023).

Reads simulated_sample/SIMULATED_MANIFEST.json and simulated_sample/record_schema.json,
verifies original sample files non-destructively (pre/post SHA-256 & mtime checks),
enforces Task 1 (TS3019) access, 3-tier rights, DPDP minor-consent, and fact-eligibility
rules, and writes:
  - simulated_sample/sample_index.json
  - simulated_sample/sample_index.db

Strictly read-only with respect to sample files: never moves, copies, renames, or
modifies any source file, and never fabricates live Google Drive URLs.
"""

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from PIL import Image, ExifTags

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SAMPLE_DIR = os.path.join(BASE_DIR, "simulated_sample")
MANIFEST_PATH = os.path.join(SAMPLE_DIR, "SIMULATED_MANIFEST.json")
SCHEMA_PATH = os.path.join(SAMPLE_DIR, "record_schema.json")
INDEX_JSON_PATH = os.path.join(SAMPLE_DIR, "sample_index.json")
INDEX_DB_PATH = os.path.join(SAMPLE_DIR, "sample_index.db")

SAMPLE_SUBFOLDERS = [
    "01_Field_Photos_Wild_Seve",
    "02_Camera_Traps_Nagarahole",
    "03_Wild_Shaale_Schools",
    "04_Approved_Facts_And_Drafts",
]

ROLE_ALLOWED_ACLS = {
    "standard_outreach": ("standard_team",),
    "research_staff": ("standard_team", "restricted_research"),
    "executive": ("standard_team", "restricted_research", "restricted_executive"),
}


def sha256_file(path):
    """Compute SHA-256 hex digest of a file without modifying it."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot_sample_folders():
    """Capture path -> (size, mtime_ns, sha256) across all 4 sample folders."""
    snap = {}
    for folder in SAMPLE_SUBFOLDERS:
        folder_path = os.path.join(SAMPLE_DIR, folder)
        if not os.path.isdir(folder_path):
            continue
        for name in sorted(os.listdir(folder_path)):
            full_path = os.path.join(folder_path, name)
            if os.path.isfile(full_path):
                st = os.stat(full_path)
                rel_path = os.path.relpath(full_path, BASE_DIR)
                snap[rel_path] = {
                    "size_bytes": st.st_size,
                    "mtime_ns": st.st_mtime_ns,
                    "sha256": sha256_file(full_path),
                }
    return snap


def read_image_exif(abs_path):
    """Read IFD0, ExifIFD, and GPS IFD from an image file without modifying it."""
    with Image.open(abs_path) as im:
        exif_obj = im.getexif()
        tags = {}
        for tag_id, val in exif_obj.items():
            tags[ExifTags.TAGS.get(tag_id, str(tag_id))] = str(val)
        exif_ifd = exif_obj.get_ifd(0x8769)
        for tag_id, val in exif_ifd.items():
            tags[ExifTags.TAGS.get(tag_id, str(tag_id))] = str(val)
        gps_ifd = exif_obj.get_ifd(0x8825)
        if gps_ifd:
            tags["_gps_tag_count"] = len(gps_ifd)
        return tags


def extract_doc_section_heading(abs_path):
    """Extract the content section ## heading from a simulated markdown document."""
    h2_headings = []
    with open(abs_path, "r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if stripped.startswith("## "):
                h2_headings.append(stripped[3:].strip())
    if len(h2_headings) >= 2:
        return h2_headings[1]
    if h2_headings:
        return h2_headings[0]
    return None


def normalize_capture_date(manifest_val, exif_tags):
    """Return ISO date (YYYY-MM-DD) when verified in manifest/EXIF, else None."""
    exif_dt = exif_tags.get("DateTimeOriginal")
    if exif_dt:
        # EXIF format YYYY:MM:DD HH:MM:SS
        date_part = exif_dt.split(" ")[0].replace(":", "-")
        return date_part
    if manifest_val:
        # Handle values like '2025-10-22 (camera EXIF)' or '2026-01-18'
        token = str(manifest_val).strip().split(" ")[0]
        if len(token) == 10 and token[4] == "-" and token[7] == "-":
            return token
    return None


def classify_acl_tier(folder_name, access_text):
    """Map folder and access string to enforced ACL tier (fail-closed)."""
    low = (access_text or "").lower()
    if "executive-only" in low or "executive" in low:
        return "restricted_executive"
    if "research sensitive" in low or folder_name == "02_Camera_Traps_Nagarahole":
        return "restricted_research"
    if "standard team access" in low or "locked" in low:
        return "standard_team"
    return "restricted_executive"


def derive_minor_consent(mc_field):
    """Map manifest minor_consent field to schema enum and state."""
    status = (mc_field.get("status") or "").strip()
    val = str(mc_field.get("value") or "")
    low = val.lower()
    if low.startswith("n/a"):
        return "NOT_APPLICABLE", "NOT_APPLICABLE", val
    if status == "Present" and "verified" in low:
        return "VERIFIED", "PRESENT", None
    if "unverified" in low:
        return "UNVERIFIED", "MISSING", f"Locked under DPDP Act 2023: {val}"
    if status == "Unclear" or "not recorded" in low:
        return "UNCLEAR", "UNCLEAR", val or "Minor consent status not recorded"
    return "UNCLEAR", "UNCLEAR", "Ambiguous minor consent status; fail-closed"


def derive_usage_rights(ur_field, minor_consent_status):
    """Enforce TS3019 R-03, R-04, R-05 fail-closed 3-tier image usage rights."""
    status = (ur_field.get("status") or "").strip()
    val = ur_field.get("value")
    low = str(val or "").lower()

    if minor_consent_status in ("UNVERIFIED", "UNCLEAR") and status != "Present":
        # Child/unverified-consent protection stays Tier 1 locked
        return (
            "TIER_1_RESTRICTED",
            None,
            "MISSING" if status == "Missing" else "UNCLEAR",
            f"Defaulted to TIER_1_RESTRICTED ({val or 'missing rights/consent'})",
        )

    if status == "Present" and val:
        if "tier 3" in low or "cc-by" in low or "public cleared" in low:
            return "TIER_3_PUBLIC_CLEARED", val, "PRESENT", None
        if "tier 2" in low or "donor/outreach cleared" in low:
            if minor_consent_status in ("UNVERIFIED", "UNCLEAR"):
                return (
                    "TIER_1_RESTRICTED",
                    None,
                    "UNCLEAR",
                    "Blocked at TIER_1_RESTRICTED due to unverified minor consent",
                )
            return "TIER_2_DONOR_GRANT", val, "PRESENT", None
        return "TIER_1_RESTRICTED", val, "PRESENT", None

    # R-04: Missing or unclear usage rights MUST default to TIER_1_RESTRICTED
    state = "UNCLEAR" if status == "Unclear" else "MISSING"
    return (
        "TIER_1_RESTRICTED",
        None,
        state,
        f"R-04 fail-closed default to TIER_1_RESTRICTED ({val or 'missing rights'})",
    )


def map_manifest_status(raw_status):
    """Map SIMULATED_MANIFEST status strings to schema value_state_conventions."""
    s = (raw_status or "").strip().lower()
    if s == "present":
        return "PRESENT"
    if s == "unclear":
        return "UNCLEAR"
    return "MISSING"


def build_image_record(item, now_utc, abs_path, file_size, file_sha):
    """Construct a strict 24-field schema record for a simulated image item."""
    fields = item["fields"]
    exif_tags = read_image_exif(abs_path)
    field_states = {}
    field_notes = {}

    # Common 10 fields
    access_boundary = item.get("access_level") or "RESTRICTED_UNVERIFIED"
    acl_tier = classify_acl_tier(item["folder"], access_boundary)

    prog_f = fields["programme"]
    if prog_f["status"] == "Present" and prog_f["value"]:
        programme = prog_f["value"]
        field_states["programme"] = "PRESENT"
    else:
        programme = None
        field_states["programme"] = map_manifest_status(prog_f["status"])
        field_notes["programme"] = prog_f.get("value") or "Not stated in file metadata"

    # asset_type
    at_f = fields["asset_type"]
    if at_f["status"] == "Present" and at_f["value"]:
        asset_type = at_f["value"]
        field_states["asset_type"] = "PRESENT"
    else:
        asset_type = None
        field_states["asset_type"] = map_manifest_status(at_f["status"])
        field_notes["asset_type"] = at_f.get("value") or "Asset type missing/unclear"

    # species
    sp_f = fields["species"]
    sp_val_str = str(sp_f.get("value") or "")
    if sp_f["status"] == "Present" and sp_f["value"]:
        species = sp_f["value"]
        field_states["species"] = "PRESENT"
    elif sp_val_str.lower().startswith("n/a"):
        species = None
        field_states["species"] = "NOT_APPLICABLE"
        field_notes["species"] = sp_val_str
    else:
        species = None
        field_states["species"] = map_manifest_status(sp_f["status"])
        field_notes["species"] = sp_f.get("value") or "Species absent in filename/metadata"

    # location
    loc_f = fields["location"]
    if loc_f["status"] == "Present" and loc_f["value"]:
        location = loc_f["value"]
        field_states["location"] = "PRESENT"
    else:
        location = None
        field_states["location"] = map_manifest_status(loc_f["status"])
        field_notes["location"] = loc_f.get("value") or "Location absent; GPS never assumed"

    # capture_date (check manifest + verified EXIF)
    dt_f = fields["date"]
    if dt_f["status"] == "Present":
        capture_date = normalize_capture_date(dt_f.get("value"), exif_tags)
        field_states["capture_date"] = "PRESENT" if capture_date else "MISSING"
    else:
        capture_date = None
        field_states["capture_date"] = map_manifest_status(dt_f["status"])
        field_notes["capture_date"] = dt_f.get("value") or "No capture date in EXIF or filename"

    # photographer
    ph_f = fields["photographer"]
    if ph_f["status"] == "Present" and ph_f["value"]:
        photographer = ph_f["value"]
        field_states["photographer"] = "PRESENT"
    else:
        photographer = None
        field_states["photographer"] = map_manifest_status(ph_f["status"])
        field_notes["photographer"] = ph_f.get("value") or "Photographer credit absent"

    # minor_consent_status & usage_rights
    minor_consent_status, mc_state, mc_note = derive_minor_consent(fields["minor_consent"])
    field_states["minor_consent_status"] = mc_state
    if mc_note:
        field_notes["minor_consent_status"] = mc_note

    ur_tier, ur_detail, ur_detail_state, ur_note = derive_usage_rights(
        fields["usage_rights"], minor_consent_status
    )
    field_states["usage_rights_tier"] = "PRESENT"
    field_states["usage_rights_detail"] = ur_detail_state
    if ur_note:
        field_notes["usage_rights_detail"] = ur_note

    # auto_tags_needs_review (Task 3 placeholder)
    auto_tags_needs_review = None
    field_states["auto_tags_needs_review"] = "NOT_APPLICABLE"
    field_notes["auto_tags_needs_review"] = (
        "Not yet tagged; automated vision/OCR tagging runs in Task 3 (TS3026/TS3029)"
    )

    # Common metadata states
    for common_present in (
        "record_id",
        "is_simulated",
        "record_type",
        "filename",
        "folder_name",
        "local_simulated_path",
        "access_boundary",
        "index_updated_at",
    ):
        field_states[common_present] = "PRESENT"

    field_states["original_drive_url"] = "PENDING_DRIVE_ACCESS"
    field_notes["original_drive_url"] = (
        "Live Google Drive URL unavailable; pending approved CWS Drive sample"
    )

    # Document fields N/A for images
    for doc_field in (
        "source_document",
        "source_date",
        "approval_status",
        "eligible_for_fact_lookup",
        "page_or_section",
    ):
        field_states[doc_field] = "NOT_APPLICABLE"
        field_notes[doc_field] = "Document-only field; not applicable to image records"

    record = {
        "record_id": item["id"],
        "is_simulated": True,
        "record_type": item["category"],
        "filename": item["filename"],
        "folder_name": item["folder"],
        "local_simulated_path": item["local_path"],
        "original_drive_url": None,
        "access_boundary": access_boundary,
        "programme": programme,
        "index_updated_at": now_utc,
        "asset_type": asset_type,
        "species": species,
        "location": location,
        "capture_date": capture_date,
        "photographer": photographer,
        "usage_rights_tier": ur_tier,
        "usage_rights_detail": ur_detail,
        "minor_consent_status": minor_consent_status,
        "auto_tags_needs_review": auto_tags_needs_review,
        "source_document": None,
        "source_date": None,
        "approval_status": None,
        "eligible_for_fact_lookup": None,
        "page_or_section": None,
        "field_states": field_states,
        "field_notes": field_notes,
        "source_verification": {
            "file_exists_on_disk": True,
            "file_size_bytes": file_size,
            "source_sha256": file_sha,
            "exif_observed": exif_tags,
            "original_relocated_or_copied": False,
            "acl_tier": acl_tier,
            "index_disposition": "INDEXED",
            "disposition_note": (
                f"Indexed with {ur_tier}; linked via local_simulated_path "
                "(live Drive URL pending)"
            ),
        },
    }
    return record


def build_document_record(item, now_utc, abs_path, file_size, file_sha):
    """Construct a strict 24-field schema record for a simulated document item."""
    fields = item["fields"]
    field_states = {}
    field_notes = {}

    ab_f = fields["access_boundary"]
    access_boundary = (
        ab_f.get("value")
        if ab_f.get("status") == "Present" and ab_f.get("value")
        else item.get("access_level") or "RESTRICTED_UNVERIFIED"
    )
    acl_tier = classify_acl_tier(item["folder"], access_boundary)

    prog_f = fields["programme"]
    if prog_f["status"] == "Present" and prog_f["value"]:
        programme = prog_f["value"]
        field_states["programme"] = "PRESENT"
    else:
        programme = None
        field_states["programme"] = map_manifest_status(prog_f["status"])
        field_notes["programme"] = prog_f.get("value") or "Unclear mixed working notes"

    sd_doc = fields["source_document"]
    source_document = sd_doc["value"]
    field_states["source_document"] = "PRESENT"

    sd_date = fields["source_date"]
    if sd_date["status"] == "Present" and sd_date["value"]:
        source_date = sd_date["value"]
        field_states["source_date"] = "PRESENT"
    else:
        source_date = None
        field_states["source_date"] = map_manifest_status(sd_date["status"])
        field_notes["source_date"] = sd_date.get("value") or "Undated document"

    ap_f = fields["approval_status"]
    ap_val = str(ap_f.get("value") or "")
    ap_low = ap_val.lower()
    if ap_f["status"] == "Present" and "approved" in ap_low and "unapproved" not in ap_low:
        approval_status = "APPROVED"
        field_states["approval_status"] = "PRESENT"
    elif "unapproved" in ap_low or "draft" in ap_low or ap_f["status"] == "Missing":
        approval_status = "UNAPPROVED_DRAFT"
        field_states["approval_status"] = "MISSING"
        field_notes["approval_status"] = ap_val or "Unapproved draft excluded from fact answers"
    else:
        approval_status = "UNCLEAR_INTERNAL"
        field_states["approval_status"] = "UNCLEAR"
        field_notes["approval_status"] = ap_val or "Internal/unclear approval status"

    # Derived strictly per schema rule: APPROVED AND source_date != None AND non-exec-restricted
    eligible_for_fact_lookup = (
        approval_status == "APPROVED"
        and source_date is not None
        and acl_tier != "restricted_executive"
    )
    field_states["eligible_for_fact_lookup"] = "PRESENT"
    if not eligible_for_fact_lookup:
        field_notes["eligible_for_fact_lookup"] = (
            "Excluded from fact lookup (draft/undated or executive-restricted)"
        )

    section_heading = extract_doc_section_heading(abs_path)
    if section_heading:
        page_or_section = section_heading
        field_states["page_or_section"] = "PRESENT"
    else:
        page_or_section = None
        field_states["page_or_section"] = "MISSING"
        field_notes["page_or_section"] = "No markdown section heading found"

    for common_present in (
        "record_id",
        "is_simulated",
        "record_type",
        "filename",
        "folder_name",
        "local_simulated_path",
        "access_boundary",
        "index_updated_at",
    ):
        field_states[common_present] = "PRESENT"

    field_states["original_drive_url"] = "PENDING_DRIVE_ACCESS"
    field_notes["original_drive_url"] = (
        "Live Google Drive URL unavailable; pending approved CWS Drive sample"
    )

    # Image-only fields N/A for documents
    for img_field in (
        "asset_type",
        "species",
        "location",
        "capture_date",
        "photographer",
        "usage_rights_tier",
        "usage_rights_detail",
        "minor_consent_status",
        "auto_tags_needs_review",
    ):
        field_states[img_field] = "NOT_APPLICABLE"
        field_notes[img_field] = "Image-only field; not applicable to document records"

    disp_note = (
        "Indexed and eligible for cited fact lookup"
        if eligible_for_fact_lookup
        else f"Indexed as non-eligible ({approval_status}, acl={acl_tier}); excluded from fact answers"
    )

    record = {
        "record_id": item["id"],
        "is_simulated": True,
        "record_type": item["category"],
        "filename": item["filename"],
        "folder_name": item["folder"],
        "local_simulated_path": item["local_path"],
        "original_drive_url": None,
        "access_boundary": access_boundary,
        "programme": programme,
        "index_updated_at": now_utc,
        "asset_type": None,
        "species": None,
        "location": None,
        "capture_date": None,
        "photographer": None,
        "usage_rights_tier": None,
        "usage_rights_detail": None,
        "minor_consent_status": None,
        "auto_tags_needs_review": None,
        "source_document": source_document,
        "source_date": source_date,
        "approval_status": approval_status,
        "eligible_for_fact_lookup": eligible_for_fact_lookup,
        "page_or_section": page_or_section,
        "field_states": field_states,
        "field_notes": field_notes,
        "source_verification": {
            "file_exists_on_disk": True,
            "file_size_bytes": file_size,
            "source_sha256": file_sha,
            "exif_observed": None,
            "original_relocated_or_copied": False,
            "acl_tier": acl_tier,
            "index_disposition": "INDEXED",
            "disposition_note": disp_note,
        },
    }
    return record


def write_sqlite_db(db_path, records, schema, manifest, now_utc, non_destructive_ok):
    """Persist indexed records and build run audit log into SQLite."""
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS index_records (
                record_id TEXT PRIMARY KEY,
                is_simulated INTEGER NOT NULL,
                record_type TEXT NOT NULL,
                filename TEXT NOT NULL,
                folder_name TEXT NOT NULL,
                local_simulated_path TEXT,
                original_drive_url TEXT,
                access_boundary TEXT NOT NULL,
                programme TEXT,
                index_updated_at TEXT NOT NULL,
                asset_type TEXT,
                species TEXT,
                location TEXT,
                capture_date TEXT,
                photographer TEXT,
                usage_rights_tier TEXT,
                usage_rights_detail TEXT,
                minor_consent_status TEXT,
                auto_tags_needs_review INTEGER,
                source_document TEXT,
                source_date TEXT,
                approval_status TEXT,
                eligible_for_fact_lookup INTEGER,
                page_or_section TEXT,
                acl_tier TEXT NOT NULL,
                index_disposition TEXT NOT NULL,
                disposition_note TEXT NOT NULL,
                file_exists_on_disk INTEGER NOT NULL,
                file_size_bytes INTEGER NOT NULL,
                source_sha256 TEXT NOT NULL,
                original_relocated_or_copied INTEGER NOT NULL,
                exif_observed_json TEXT,
                field_states_json TEXT NOT NULL,
                field_notes_json TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS index_runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_at_utc TEXT NOT NULL,
                schema_version TEXT NOT NULL,
                dataset_status TEXT NOT NULL,
                total_manifest_items INTEGER NOT NULL,
                indexed_count INTEGER NOT NULL,
                unindexed_count INTEGER NOT NULL,
                non_destructive_verified INTEGER NOT NULL,
                notes TEXT NOT NULL
            )
            """
        )

        # Keep table strictly synchronized with current agreed sample without duplicates
        cur.execute("DELETE FROM index_records")

        for r in records:
            sv = r["source_verification"]
            cur.execute(
                """
                INSERT OR REPLACE INTO index_records (
                    record_id, is_simulated, record_type, filename, folder_name,
                    local_simulated_path, original_drive_url, access_boundary, programme,
                    index_updated_at, asset_type, species, location, capture_date,
                    photographer, usage_rights_tier, usage_rights_detail,
                    minor_consent_status, auto_tags_needs_review, source_document,
                    source_date, approval_status, eligible_for_fact_lookup,
                    page_or_section, acl_tier, index_disposition, disposition_note,
                    file_exists_on_disk, file_size_bytes, source_sha256,
                    original_relocated_or_copied, exif_observed_json,
                    field_states_json, field_notes_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    r["record_id"],
                    1 if r["is_simulated"] else 0,
                    r["record_type"],
                    r["filename"],
                    r["folder_name"],
                    r["local_simulated_path"],
                    r["original_drive_url"],
                    r["access_boundary"],
                    r["programme"],
                    r["index_updated_at"],
                    r["asset_type"],
                    r["species"],
                    r["location"],
                    r["capture_date"],
                    r["photographer"],
                    r["usage_rights_tier"],
                    r["usage_rights_detail"],
                    r["minor_consent_status"],
                    None if r["auto_tags_needs_review"] is None else int(bool(r["auto_tags_needs_review"])),
                    r["source_document"],
                    r["source_date"],
                    r["approval_status"],
                    None if r["eligible_for_fact_lookup"] is None else int(bool(r["eligible_for_fact_lookup"])),
                    r["page_or_section"],
                    sv["acl_tier"],
                    sv["index_disposition"],
                    sv["disposition_note"],
                    1 if sv["file_exists_on_disk"] else 0,
                    sv["file_size_bytes"],
                    sv["source_sha256"],
                    1 if sv["original_relocated_or_copied"] else 0,
                    json.dumps(sv["exif_observed"], ensure_ascii=False) if sv["exif_observed"] is not None else None,
                    json.dumps(r["field_states"], ensure_ascii=False),
                    json.dumps(r["field_notes"], ensure_ascii=False),
                ),
            )

        cur.execute(
            """
            INSERT INTO index_runs (
                run_at_utc, schema_version, dataset_status, total_manifest_items,
                indexed_count, unindexed_count, non_destructive_verified, notes
            ) VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                now_utc,
                schema["schema_version"],
                manifest["dataset_status"],
                len(manifest["items"]),
                len(records),
                0,
                1 if non_destructive_ok else 0,
                "TS3023 initial simulated sample index build; pre/post SHA-256 verified.",
            ),
        )
        conn.commit()
    finally:
        conn.close()


def run_acl_queries(db_path):
    """Run read-only SQLite ACL-scoped preview checks across three user roles."""
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        results = {}
        for role, allowed in ROLE_ALLOWED_ACLS.items():
            placeholders = ",".join("?" for _ in allowed)
            cur.execute(
                f"SELECT record_id, record_type, eligible_for_fact_lookup FROM index_records "
                f"WHERE acl_tier IN ({placeholders}) ORDER BY record_id",
                allowed,
            )
            rows = cur.fetchall()
            results[role] = {
                "allowed_acl_tiers": list(allowed),
                "visible_record_ids": [r[0] for r in rows],
                "visible_count": len(rows),
                "fact_eligible_ids": [r[0] for r in rows if r[1] == "document" and r[2] == 1],
            }
        return results
    finally:
        conn.close()


def run_assertions(records, schema, pre_snap, post_snap, acl_checks):
    """Validate schema compliance, non-destructive preservation, rights, and ACL checks."""
    assert pre_snap == post_snap, "ST-01 FAILED: Sample folder files changed during indexing!"
    assert len(records) == 12, f"Expected 12 records, got {len(records)}"

    schema_fields = [f["name"] for f in schema["fields"]]
    assert len(schema_fields) == 24, f"Expected 24 schema fields, got {len(schema_fields)}"
    valid_states = set(schema["value_state_conventions"].keys())

    for rec in records:
        for fname in schema_fields:
            assert fname in rec, f"{rec['record_id']} missing schema field {fname}"
            assert fname in rec["field_states"], f"{rec['record_id']} missing state for {fname}"
            assert rec["field_states"][fname] in valid_states, (
                f"{rec['record_id']} invalid state {rec['field_states'][fname]} on {fname}"
            )
        assert rec["is_simulated"] is True
        assert rec["original_drive_url"] is None
        assert rec["field_states"]["original_drive_url"] == "PENDING_DRIVE_ACCESS"
        assert rec["source_verification"]["file_exists_on_disk"] is True
        assert rec["source_verification"]["original_relocated_or_copied"] is False

    # Never infer programme from parent folder
    for sid in ("SIM-01", "SIM-03", "SIM-04", "SIM-05", "SIM-07", "SIM-08", "SIM-11"):
        r = next(x for x in records if x["record_id"] == sid)
        assert r["programme"] is None and r["field_states"]["programme"] == "UNCLEAR", (
            f"{sid} programme must be None/UNCLEAR"
        )

    # Check SIM-07 WhatsApp unclear capture date & locked minor consent
    r07 = next(x for x in records if x["record_id"] == "SIM-07")
    assert r07["capture_date"] is None and r07["field_states"]["capture_date"] == "UNCLEAR"
    assert r07["minor_consent_status"] == "UNVERIFIED"
    assert r07["usage_rights_tier"] == "TIER_1_RESTRICTED"

    # Check usage rights tier distribution (6 / 1 / 1)
    imgs = [r for r in records if r["record_type"] == "image"]
    tier_counts = {}
    for im in imgs:
        tier_counts[im["usage_rights_tier"]] = tier_counts.get(im["usage_rights_tier"], 0) + 1
    assert tier_counts == {
        "TIER_1_RESTRICTED": 6,
        "TIER_2_DONOR_GRANT": 1,
        "TIER_3_PUBLIC_CLEARED": 1,
    }, f"Unexpected image tier counts: {tier_counts}"

    # Check fact eligibility counts (2 True, 2 False)
    docs = [r for r in records if r["record_type"] == "document"]
    elig_true = sorted(d["record_id"] for d in docs if d["eligible_for_fact_lookup"] is True)
    elig_false = sorted(d["record_id"] for d in docs if d["eligible_for_fact_lookup"] is False)
    assert elig_true == ["SIM-09", "SIM-10"], f"Unexpected eligible docs: {elig_true}"
    assert elig_false == ["SIM-11", "SIM-12"], f"Unexpected excluded docs: {elig_false}"

    # Check ACL role-scoping
    assert acl_checks["standard_outreach"]["visible_count"] == 9
    assert "SIM-04" not in acl_checks["standard_outreach"]["visible_record_ids"]
    assert "SIM-05" not in acl_checks["standard_outreach"]["visible_record_ids"]
    assert "SIM-12" not in acl_checks["standard_outreach"]["visible_record_ids"]
    assert acl_checks["standard_outreach"]["fact_eligible_ids"] == ["SIM-09", "SIM-10"]

    assert acl_checks["research_staff"]["visible_count"] == 11
    assert "SIM-12" not in acl_checks["research_staff"]["visible_record_ids"]

    assert acl_checks["executive"]["visible_count"] == 12


def main():
    with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        schema = json.load(f)

    pre_snap = snapshot_sample_folders()
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    records = []
    disposition_log = []
    for item in manifest["items"]:
        abs_path = os.path.join(BASE_DIR, item["local_path"])
        if not os.path.isfile(abs_path):
            raise FileNotFoundError(
                f"Expected sample file missing on disk for {item['id']}: {abs_path}"
            )
        file_size = os.path.getsize(abs_path)
        file_sha = sha256_file(abs_path)

        if item["category"] == "image":
            rec = build_image_record(item, now_utc, abs_path, file_size, file_sha)
        elif item["category"] == "document":
            rec = build_document_record(item, now_utc, abs_path, file_size, file_sha)
        else:
            raise ValueError(f"Unsupported category on {item['id']}: {item['category']}")

        records.append(rec)
        sv = rec["source_verification"]
        disposition_log.append(
            {
                "record_id": rec["record_id"],
                "filename": rec["filename"],
                "record_type": rec["record_type"],
                "disposition": sv["index_disposition"],
                "acl_tier": sv["acl_tier"],
                "usage_rights_or_eligibility": (
                    rec["usage_rights_tier"]
                    if rec["record_type"] == "image"
                    else f"eligible_for_fact_lookup={rec['eligible_for_fact_lookup']} ({rec['approval_status']})"
                ),
                "source_link": rec["local_simulated_path"],
                "drive_link_state": rec["field_states"]["original_drive_url"],
                "reason_or_note": sv["disposition_note"],
            }
        )

    post_snap = snapshot_sample_folders()
    non_destructive_ok = pre_snap == post_snap

    # Write SQLite store and run ACL preview queries
    write_sqlite_db(INDEX_DB_PATH, records, schema, manifest, now_utc, non_destructive_ok)
    acl_checks = run_acl_queries(INDEX_DB_PATH)

    # Validate all assertions before writing final JSON artifact
    run_assertions(records, schema, pre_snap, post_snap, acl_checks)

    images = [r for r in records if r["record_type"] == "image"]
    docs = [r for r in records if r["record_type"] == "document"]

    summary_counts = {
        "total_manifest_items": len(manifest["items"]),
        "indexed_count": len(records),
        "unindexed_count": 0,
        "images_count": len(images),
        "documents_count": len(docs),
        "files_verified_on_disk": sum(
            1 for r in records if r["source_verification"]["file_exists_on_disk"]
        ),
        "image_usage_rights_tiers": {
            "TIER_1_RESTRICTED": sum(
                1 for r in images if r["usage_rights_tier"] == "TIER_1_RESTRICTED"
            ),
            "TIER_2_DONOR_GRANT": sum(
                1 for r in images if r["usage_rights_tier"] == "TIER_2_DONOR_GRANT"
            ),
            "TIER_3_PUBLIC_CLEARED": sum(
                1 for r in images if r["usage_rights_tier"] == "TIER_3_PUBLIC_CLEARED"
            ),
        },
        "fact_lookup_eligibility": {
            "eligible_true": sum(1 for r in docs if r["eligible_for_fact_lookup"] is True),
            "eligible_false": sum(1 for r in docs if r["eligible_for_fact_lookup"] is False),
        },
        "acl_tiers": {
            "standard_team": sum(
                1 for r in records if r["source_verification"]["acl_tier"] == "standard_team"
            ),
            "restricted_research": sum(
                1 for r in records if r["source_verification"]["acl_tier"] == "restricted_research"
            ),
            "restricted_executive": sum(
                1 for r in records if r["source_verification"]["acl_tier"] == "restricted_executive"
            ),
        },
    }

    safety_rule_checks = [
        {"rule": "R-01", "status": "VERIFIED", "detail": "Pre/post SHA-256 and mtime across all 12 sample files identical; 0 files copied/moved."},
        {"rule": "R-02", "status": "VERIFIED", "detail": "ACL tiers enforced on index_records; standard_outreach sees 9/12 (SIM-04, SIM-05, SIM-12 hidden)."},
        {"rule": "R-03", "status": "VERIFIED", "detail": "All 8 images carry explicit usage_rights_tier (6 Tier 1, 1 Tier 2, 1 Tier 3)."},
        {"rule": "R-04", "status": "VERIFIED", "detail": "Missing/unclear rights on SIM-01, SIM-03, SIM-04, SIM-07, SIM-08 default fail-closed to TIER_1_RESTRICTED."},
        {"rule": "R-05", "status": "VERIFIED", "detail": "SIM-07 unverified minor consent locked at TIER_1_RESTRICTED (DPDP Act 2023); SIM-02 carries CC-BY 4.0 credit."},
        {"rule": "R-06", "status": "SCHEMA_READY", "detail": "auto_tags_needs_review field present (null / NOT_APPLICABLE until Task 3 automated tagging runs)."},
        {"rule": "R-07", "status": "SCHEMA_READY", "detail": "SIM-09 & SIM-10 store source_document, source_date, page_or_section, and local source path for 6-field Data Cards."},
        {"rule": "R-08", "status": "VERIFIED", "detail": "Undated draft SIM-11 and internal exec memo SIM-12 marked eligible_for_fact_lookup=false."},
        {"rule": "R-09", "status": "SCHEMA_READY", "detail": "Index excludes SIM-11 & SIM-12 from fact lookup; threshold refusal gate (< 0.82) executes in Task 4."},
        {"rule": "R-10", "status": "SCHEMA_READY", "detail": "Human review check enforced downstream at Task 3/4/5 publication & export gates."},
        {"rule": "R-11", "status": "VERIFIED", "detail": "All 12 records carry is_simulated=true and original_drive_url=null (PENDING_DRIVE_ACCESS); zero fake URLs."},
    ]

    output = {
        "index_metadata": {
            "task_ref": "TS3023",
            "title": "Team X CWS Prototype Sample Index ([SIMULATED])",
            "cohort": manifest["cohort"],
            "team": manifest["team"],
            "milestone": manifest["milestone"],
            "schema_version": schema["schema_version"],
            "dataset_status": manifest["dataset_status"],
            "live_drive_status": manifest["live_drive_status"],
            "disclaimer": manifest["disclaimer"],
            "built_at_utc": now_utc,
            "non_destructive_check_passed": non_destructive_ok,
            "sample_files_snapshotted": len(pre_snap),
        },
        "summary_counts": summary_counts,
        "disposition_log": disposition_log,
        "safety_rule_checks": safety_rule_checks,
        "acl_preview_checks": acl_checks,
        "records": records,
    }

    with open(INDEX_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print("PASS: Sample index built and verified.")
    print(f"  JSON: {INDEX_JSON_PATH}")
    print(f"  SQLite: {INDEX_DB_PATH}")
    print(
        f"  Counts: {summary_counts['indexed_count']}/{summary_counts['total_manifest_items']} indexed | "
        f"Non-destructive SHA-256 match: {non_destructive_ok}"
    )
    print(f"  Rights tiers: {summary_counts['image_usage_rights_tiers']}")
    print(f"  Fact eligibility: {summary_counts['fact_lookup_eligibility']}")
    print(
        f"  ACL visibility: standard_outreach={acl_checks['standard_outreach']['visible_count']}, "
        f"research_staff={acl_checks['research_staff']['visible_count']}, "
        f"executive={acl_checks['executive']['visible_count']}"
    )


if __name__ == "__main__":
    main()
