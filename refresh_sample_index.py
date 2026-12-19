"""Portable repeatable add & refresh CLI for Team X's M4 sample index (TS3024).

Uses Python 3 stdlib (sqlite3, json, hashlib, argparse) with optional Pillow
EXIF reading. Runs from any directory without hardcoded paths, matches records
deterministically to prevent duplicates, computes field-level diffs, and enforces
Task 1 (TS3019) fail-closed access, rights, and DPDP minor-consent rules.
"""

import argparse
import copy
import hashlib
import json
import os
import posixpath
import sqlite3
from datetime import datetime, timezone

try:
    from PIL import Image, ExifTags
except ImportError:
    Image = ExifTags = None

DEFAULT_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SAMPLE_SUBFOLDERS = (
    "01_Field_Photos_Wild_Seve",
    "02_Camera_Traps_Nagarahole",
    "03_Wild_Shaale_Schools",
    "04_Approved_Facts_And_Drafts",
)
ROLE_ALLOWED_ACLS = {
    "standard_outreach": ("standard_team",),
    "research_staff": ("standard_team", "restricted_research"),
    "executive": ("standard_team", "restricted_research", "restricted_executive"),
}
IMAGE_FIELDS = (
    "asset_type", "species", "location", "capture_date", "photographer",
    "usage_rights_tier", "usage_rights_detail", "minor_consent_status", "auto_tags_needs_review",
)
DOC_FIELDS = (
    "source_document", "source_date", "approval_status", "eligible_for_fact_lookup", "page_or_section",
)
COMMON_FIELDS = (
    "record_id", "is_simulated", "record_type", "filename", "folder_name",
    "local_simulated_path", "original_drive_url", "access_boundary", "programme",
)
COMPARED_FIELDS = COMMON_FIELDS + IMAGE_FIELDS + DOC_FIELDS
SQLITE_COLS = (
    "record_id", "is_simulated", "record_type", "filename", "folder_name",
    "local_simulated_path", "original_drive_url", "access_boundary", "programme",
    "index_updated_at", "asset_type", "species", "location", "capture_date",
    "photographer", "usage_rights_tier", "usage_rights_detail", "minor_consent_status",
    "auto_tags_needs_review", "source_document", "source_date", "approval_status",
    "eligible_for_fact_lookup", "page_or_section", "acl_tier", "index_disposition",
    "disposition_note", "file_exists_on_disk", "file_size_bytes", "source_sha256",
    "original_relocated_or_copied", "exif_observed_json", "field_states_json", "field_notes_json",
)


def norm_rel_path(path_str):
    return posixpath.normpath(str(path_str or "").replace("\\", "/")).lower()


def resolve_sample_path(base_dir, sample_dir, local_path):
    cand = os.path.join(base_dir, local_path)
    if os.path.exists(cand):
        return cand
    norm = str(local_path).replace("\\", "/")
    if norm.startswith("simulated_sample/"):
        alt = os.path.join(sample_dir, norm[len("simulated_sample/"):])
        if os.path.exists(alt):
            return alt
    return cand


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot_sample_folders(base_dir, sample_dir):
    snap = {}
    for folder in SAMPLE_SUBFOLDERS:
        folder_path = os.path.join(sample_dir, folder)
        if not os.path.isdir(folder_path):
            continue
        for name in sorted(os.listdir(folder_path)):
            full = os.path.join(folder_path, name)
            if os.path.isfile(full):
                st = os.stat(full)
                snap[os.path.relpath(full, base_dir)] = {
                    "size_bytes": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": sha256_file(full),
                }
    return snap


def read_image_exif(abs_path):
    if Image is None:
        return {}
    with Image.open(abs_path) as im:
        exif_obj = im.getexif()
        tags = {ExifTags.TAGS.get(k, str(k)): str(v) for k, v in exif_obj.items()}
        for k, v in exif_obj.get_ifd(0x8769).items():
            tags[ExifTags.TAGS.get(k, str(k))] = str(v)
        gps_ifd = exif_obj.get_ifd(0x8825)
        if gps_ifd:
            tags["_gps_tag_count"] = len(gps_ifd)
        return tags


def extract_doc_section_heading(abs_path):
    h2 = []
    with open(abs_path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if s.startswith("## "):
                h2.append(s[3:].strip())
    return h2[1] if len(h2) >= 2 else (h2[0] if h2 else None)


def normalize_capture_date(manifest_val, exif_tags):
    if exif_tags.get("DateTimeOriginal"):
        return exif_tags["DateTimeOriginal"].split(" ")[0].replace(":", "-")
    if manifest_val:
        tok = str(manifest_val).strip().split(" ")[0]
        if len(tok) == 10 and tok[4] == "-" and tok[7] == "-":
            return tok
    return None


def classify_access_and_acl(folder_name, raw_access_text):
    text = (raw_access_text or "").strip()
    if not text:
        return "RESTRICTED_UNVERIFIED", "restricted_unverified", "Blank/missing access boundary defaulted fail-closed"
    low = text.lower()
    if "executive" in low:
        return text, "restricted_executive", None
    if "research sensitive" in low or folder_name == "02_Camera_Traps_Nagarahole":
        return text, "restricted_research", None
    if "standard team access" in low or ("minor consent" in low and folder_name != "02_Camera_Traps_Nagarahole"):
        return text, "standard_team", None
    return "RESTRICTED_UNVERIFIED", "restricted_unverified", f"D-01 fail-closed default for unverified/unrecognized access_boundary ('{text}')"


def map_status(raw_status):
    s = (raw_status or "").strip().lower()
    return "PRESENT" if s == "present" else ("UNCLEAR" if s == "unclear" else "MISSING")


def derive_minor_consent(mc_field):
    status, val = (mc_field.get("status") or "").strip(), str(mc_field.get("value") or "")
    low = val.lower()
    if low.startswith("n/a"):
        return "NOT_APPLICABLE", "NOT_APPLICABLE", val
    if status == "Present" and "verified" in low and "unverified" not in low:
        return "VERIFIED", "PRESENT", None
    if "unverified" in low:
        return "UNVERIFIED", "MISSING", f"Locked under DPDP Act 2023: {val}"
    if status == "Unclear" or "not recorded" in low:
        return "UNCLEAR", "UNCLEAR", val or "Minor consent status not recorded"
    return "UNCLEAR", "UNCLEAR", "Ambiguous minor consent status; fail-closed"


def derive_usage_rights(ur_field, minor_consent_status):
    status, val = (ur_field.get("status") or "").strip(), ur_field.get("value")
    low = str(val or "").lower()
    if minor_consent_status in ("UNVERIFIED", "UNCLEAR"):
        if status == "Present" and val:
            st = "MISSING" if minor_consent_status == "UNVERIFIED" else "UNCLEAR"
            return "TIER_1_RESTRICTED", None, st, f"D-02 DPDP Act 2023 override to TIER_1_RESTRICTED (minor_consent={minor_consent_status}; claimed='{val}')"
        return "TIER_1_RESTRICTED", None, ("MISSING" if status == "Missing" else "UNCLEAR"), f"Defaulted to TIER_1_RESTRICTED ({val or 'missing rights/consent'})"
    if status == "Present" and val:
        if "tier 3" in low or "cc-by" in low or "public cleared" in low:
            return "TIER_3_PUBLIC_CLEARED", val, "PRESENT", None
        if "tier 2" in low or "donor/outreach cleared" in low:
            return "TIER_2_DONOR_GRANT", val, "PRESENT", None
        return "TIER_1_RESTRICTED", val, "PRESENT", None
    return "TIER_1_RESTRICTED", None, ("UNCLEAR" if status == "Unclear" else "MISSING"), f"R-04 fail-closed default to TIER_1_RESTRICTED ({val or 'missing rights'})"


def _set_opt_field(f_obj, state_dict, note_dict, key, default_note):
    if f_obj["status"] == "Present" and f_obj["value"]:
        state_dict[key] = "PRESENT"
        return f_obj["value"]
    state_dict[key] = map_status(f_obj["status"])
    note_dict[key] = f_obj.get("value") or default_note
    return None


def _base_common(item, now_utc, access_boundary, acl_tier, programme, states, notes):
    for k in ("record_id", "is_simulated", "record_type", "filename", "folder_name", "local_simulated_path", "index_updated_at"):
        states[k] = "PRESENT"
    states["access_boundary"] = "UNCLEAR" if acl_tier == "restricted_unverified" else "PRESENT"
    states["original_drive_url"] = "PENDING_DRIVE_ACCESS"
    notes["original_drive_url"] = "Live Google Drive URL unavailable; pending approved CWS Drive sample"
    return {
        "record_id": item["id"], "is_simulated": True, "record_type": item["category"],
        "filename": item["filename"], "folder_name": item["folder"],
        "local_simulated_path": item["local_path"], "original_drive_url": None,
        "access_boundary": access_boundary, "programme": programme, "index_updated_at": now_utc,
    }


def build_image_record(item, now_utc, abs_path, file_size, file_sha):
    fields, states, notes = item["fields"], {}, {}
    exif_tags = read_image_exif(abs_path)
    access_boundary, acl_tier, ab_note = classify_access_and_acl(item["folder"], item.get("access_level"))
    if ab_note:
        notes["access_boundary"] = ab_note

    programme = _set_opt_field(fields["programme"], states, notes, "programme", "Not stated in file metadata")
    asset_type = _set_opt_field(fields["asset_type"], states, notes, "asset_type", "Asset type missing/unclear")
    sp_f = fields["species"]
    if str(sp_f.get("value") or "").lower().startswith("n/a"):
        species, states["species"], notes["species"] = None, "NOT_APPLICABLE", str(sp_f.get("value"))
    else:
        species = _set_opt_field(sp_f, states, notes, "species", "Species absent in filename/metadata")
    location = _set_opt_field(fields["location"], states, notes, "location", "Location absent; GPS never assumed")

    dt_f = fields["date"]
    if dt_f["status"] == "Present":
        capture_date = normalize_capture_date(dt_f.get("value"), exif_tags)
        states["capture_date"] = "PRESENT" if capture_date else "MISSING"
    else:
        capture_date, states["capture_date"] = None, map_status(dt_f["status"])
        notes["capture_date"] = dt_f.get("value") or "No capture date in EXIF or filename"
    photographer = _set_opt_field(fields["photographer"], states, notes, "photographer", "Photographer credit absent")

    minor_consent_status, mc_state, mc_note = derive_minor_consent(fields["minor_consent"])
    states["minor_consent_status"] = mc_state
    if mc_note:
        notes["minor_consent_status"] = mc_note

    ur_tier, ur_detail, ur_detail_state, ur_note = derive_usage_rights(fields["usage_rights"], minor_consent_status)
    states["usage_rights_tier"], states["usage_rights_detail"] = "PRESENT", ur_detail_state
    if ur_note:
        notes["usage_rights_detail"] = ur_note

    states["auto_tags_needs_review"] = "NOT_APPLICABLE"
    notes["auto_tags_needs_review"] = "Not yet tagged; automated vision/OCR tagging runs in Task 3 (TS3026/TS3029)"
    for df in DOC_FIELDS:
        states[df], notes[df] = "NOT_APPLICABLE", "Document-only field; not applicable to image records"

    rec = _base_common(item, now_utc, access_boundary, acl_tier, programme, states, notes)
    rec.update({
        "asset_type": asset_type, "species": species, "location": location,
        "capture_date": capture_date, "photographer": photographer,
        "usage_rights_tier": ur_tier, "usage_rights_detail": ur_detail,
        "minor_consent_status": minor_consent_status, "auto_tags_needs_review": None,
        "source_document": None, "source_date": None, "approval_status": None,
        "eligible_for_fact_lookup": None, "page_or_section": None,
        "field_states": states, "field_notes": notes,
        "source_verification": {
            "file_exists_on_disk": True, "file_size_bytes": file_size, "source_sha256": file_sha,
            "exif_observed": exif_tags, "original_relocated_or_copied": False, "acl_tier": acl_tier,
            "index_disposition": "INDEXED",
            "disposition_note": f"Indexed with {ur_tier}; linked via local_simulated_path (live Drive URL pending)",
        },
    })
    return rec


def build_document_record(item, now_utc, abs_path, file_size, file_sha):
    fields, states, notes = item["fields"], {}, {}
    ab_f = fields.get("access_boundary", {})
    raw_ab = ab_f.get("value") if ab_f.get("status") == "Present" and ab_f.get("value") else item.get("access_level")
    access_boundary, acl_tier, ab_note = classify_access_and_acl(item["folder"], raw_ab)
    if ab_note:
        notes["access_boundary"] = ab_note

    programme = _set_opt_field(fields["programme"], states, notes, "programme", "Unclear mixed working notes")
    source_document = fields["source_document"]["value"]
    states["source_document"] = "PRESENT"
    source_date = _set_opt_field(fields["source_date"], states, notes, "source_date", "Undated document")

    ap_f = fields["approval_status"]
    ap_val = str(ap_f.get("value") or "")
    ap_low = ap_val.lower()
    if ap_f["status"] == "Present" and "approved" in ap_low and "unapproved" not in ap_low:
        approval_status, states["approval_status"] = "APPROVED", "PRESENT"
    elif "unapproved" in ap_low or "draft" in ap_low or ap_f["status"] == "Missing":
        approval_status, states["approval_status"] = "UNAPPROVED_DRAFT", "MISSING"
        notes["approval_status"] = ap_val or "Unapproved draft excluded from fact answers"
    else:
        approval_status, states["approval_status"] = "UNCLEAR_INTERNAL", "UNCLEAR"
        notes["approval_status"] = ap_val or "Internal/unclear approval status"

    eligible = approval_status == "APPROVED" and source_date is not None and acl_tier == "standard_team"
    states["eligible_for_fact_lookup"] = "PRESENT"
    if not eligible:
        notes["eligible_for_fact_lookup"] = (
            "Excluded from fact lookup (draft/undated or executive-restricted)"
            if acl_tier != "restricted_unverified" else "Excluded from fact lookup (unverified access boundary fail-closed)"
        )

    section = extract_doc_section_heading(abs_path)
    states["page_or_section"] = "PRESENT" if section else "MISSING"
    if not section:
        notes["page_or_section"] = "No markdown section heading found"
    for imf in IMAGE_FIELDS:
        states[imf], notes[imf] = "NOT_APPLICABLE", "Image-only field; not applicable to document records"

    rec = _base_common(item, now_utc, access_boundary, acl_tier, programme, states, notes)
    rec.update({
        "asset_type": None, "species": None, "location": None, "capture_date": None,
        "photographer": None, "usage_rights_tier": None, "usage_rights_detail": None,
        "minor_consent_status": None, "auto_tags_needs_review": None,
        "source_document": source_document, "source_date": source_date,
        "approval_status": approval_status, "eligible_for_fact_lookup": eligible, "page_or_section": section,
        "field_states": states, "field_notes": notes,
        "source_verification": {
            "file_exists_on_disk": True, "file_size_bytes": file_size, "source_sha256": file_sha,
            "exif_observed": None, "original_relocated_or_copied": False, "acl_tier": acl_tier,
            "index_disposition": "INDEXED",
            "disposition_note": (
                "Indexed and eligible for cited fact lookup" if eligible
                else f"Indexed as non-eligible ({approval_status}, acl={acl_tier}); excluded from fact answers"
            ),
        },
    })
    return rec


def compute_record_diff(old_rec, new_rec):
    diffs = [
        {"field": k, "before": old_rec.get(k), "after": new_rec.get(k)}
        for k in COMPARED_FIELDS if old_rec.get(k) != new_rec.get(k)
    ]
    for sub_key in ("field_states", "field_notes"):
        o_sub, n_sub = old_rec.get(sub_key) or {}, new_rec.get(sub_key) or {}
        if o_sub != n_sub:
            diffs.extend(
                {"field": f"{sub_key}.{k}", "before": o_sub.get(k), "after": n_sub.get(k)}
                for k in sorted(set(o_sub) | set(n_sub)) if o_sub.get(k) != n_sub.get(k)
            )
    o_sv, n_sv = old_rec.get("source_verification") or {}, new_rec.get("source_verification") or {}
    for k in ("file_exists_on_disk", "file_size_bytes", "source_sha256", "exif_observed", "acl_tier", "index_disposition", "disposition_note"):
        if o_sv.get(k) != n_sv.get(k):
            diffs.append({"field": f"source_verification.{k}", "before": o_sv.get(k), "after": n_sv.get(k)})
    return diffs


def record_to_row(r):
    sv = r["source_verification"]
    return (
        r["record_id"], int(bool(r["is_simulated"])), r["record_type"], r["filename"], r["folder_name"],
        r["local_simulated_path"], r["original_drive_url"], r["access_boundary"], r["programme"],
        r["index_updated_at"], r["asset_type"], r["species"], r["location"], r["capture_date"],
        r["photographer"], r["usage_rights_tier"], r["usage_rights_detail"], r["minor_consent_status"],
        None if r["auto_tags_needs_review"] is None else int(bool(r["auto_tags_needs_review"])),
        r["source_document"], r["source_date"], r["approval_status"],
        None if r["eligible_for_fact_lookup"] is None else int(bool(r["eligible_for_fact_lookup"])),
        r["page_or_section"], sv["acl_tier"], sv["index_disposition"], sv["disposition_note"],
        int(bool(sv["file_exists_on_disk"])), sv["file_size_bytes"], sv["source_sha256"],
        int(bool(sv["original_relocated_or_copied"])),
        json.dumps(sv["exif_observed"], ensure_ascii=False) if sv["exif_observed"] is not None else None,
        json.dumps(r["field_states"], ensure_ascii=False), json.dumps(r["field_notes"], ensure_ascii=False),
    )


def upsert_sqlite(db_path, changed_records, all_records, schema, manifest, now_utc, non_destructive_ok, run_note):
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS index_records (
            record_id TEXT PRIMARY KEY, is_simulated INTEGER NOT NULL, record_type TEXT NOT NULL,
            filename TEXT NOT NULL, folder_name TEXT NOT NULL, local_simulated_path TEXT,
            original_drive_url TEXT, access_boundary TEXT NOT NULL, programme TEXT,
            index_updated_at TEXT NOT NULL, asset_type TEXT, species TEXT, location TEXT,
            capture_date TEXT, photographer TEXT, usage_rights_tier TEXT, usage_rights_detail TEXT,
            minor_consent_status TEXT, auto_tags_needs_review INTEGER, source_document TEXT,
            source_date TEXT, approval_status TEXT, eligible_for_fact_lookup INTEGER,
            page_or_section TEXT, acl_tier TEXT NOT NULL, index_disposition TEXT NOT NULL,
            disposition_note TEXT NOT NULL, file_exists_on_disk INTEGER NOT NULL,
            file_size_bytes INTEGER NOT NULL, source_sha256 TEXT NOT NULL,
            original_relocated_or_copied INTEGER NOT NULL, exif_observed_json TEXT,
            field_states_json TEXT NOT NULL, field_notes_json TEXT NOT NULL)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS index_runs (
            run_id INTEGER PRIMARY KEY AUTOINCREMENT, run_at_utc TEXT NOT NULL,
            schema_version TEXT NOT NULL, dataset_status TEXT NOT NULL,
            total_manifest_items INTEGER NOT NULL, indexed_count INTEGER NOT NULL,
            unindexed_count INTEGER NOT NULL, non_destructive_verified INTEGER NOT NULL, notes TEXT NOT NULL)""")
        existing_ids = {row[0] for row in cur.execute("SELECT record_id FROM index_records").fetchall()}
        changed_ids = {c["record_id"] for c in changed_records}
        cols_sql = ", ".join(SQLITE_COLS)
        placeholders = ",".join("?" for _ in SQLITE_COLS)
        updates_sql = ", ".join(f"{c}=excluded.{c}" for c in SQLITE_COLS[1:])
        for r in all_records:
            if r["record_id"] not in existing_ids or r["record_id"] in changed_ids:
                cur.execute(
                    f"INSERT INTO index_records ({cols_sql}) VALUES ({placeholders}) "
                    f"ON CONFLICT(record_id) DO UPDATE SET {updates_sql}",
                    record_to_row(r),
                )
        cur.execute(
            "INSERT INTO index_runs (run_at_utc, schema_version, dataset_status, total_manifest_items, "
            "indexed_count, unindexed_count, non_destructive_verified, notes) VALUES (?,?,?,?,?,?,?,?)",
            (now_utc, schema["schema_version"], manifest["dataset_status"], len(manifest["items"]),
             len(all_records), 0, int(non_destructive_ok), run_note),
        )
        conn.commit()
    finally:
        conn.close()


def query_acl_checks(db_path, records):
    if not os.path.exists(db_path):
        return {
            role: {
                "allowed_acl_tiers": list(allowed),
                "visible_record_ids": sorted(r["record_id"] for r in records if r["source_verification"]["acl_tier"] in allowed),
                "visible_count": sum(1 for r in records if r["source_verification"]["acl_tier"] in allowed),
                "fact_eligible_ids": sorted(r["record_id"] for r in records if r["source_verification"]["acl_tier"] in allowed and r["record_type"] == "document" and r["eligible_for_fact_lookup"] is True),
            }
            for role, allowed in ROLE_ALLOWED_ACLS.items()
        }
    conn = sqlite3.connect(db_path)
    try:
        cur, res = conn.cursor(), {}
        for role, allowed in ROLE_ALLOWED_ACLS.items():
            ph = ",".join("?" for _ in allowed)
            rows = cur.execute(
                f"SELECT record_id, record_type, eligible_for_fact_lookup FROM index_records WHERE acl_tier IN ({ph}) ORDER BY record_id",
                allowed,
            ).fetchall()
            res[role] = {
                "allowed_acl_tiers": list(allowed),
                "visible_record_ids": [r[0] for r in rows],
                "visible_count": len(rows),
                "fact_eligible_ids": [r[0] for r in rows if r[1] == "document" and r[2] == 1],
            }
        return res
    finally:
        conn.close()


def validate_manifest_item(item):
    if isinstance(item, dict) and "item" in item and "id" not in item:
        item = item["item"]
    missing = [k for k in ("id", "category", "filename", "folder", "local_path", "fields") if not item.get(k)]
    if missing or item["category"] not in ("image", "document"):
        raise ValueError(f"Invalid manifest item: missing={missing}, category={item.get('category')}")
    return item


def build_summary_counts(manifest_items, records, skipped_items):
    images = [r for r in records if r["record_type"] == "image"]
    docs = [r for r in records if r["record_type"] == "document"]
    return {
        "total_manifest_items": len(manifest_items), "indexed_count": len(records), "unindexed_count": len(skipped_items),
        "images_count": len(images), "documents_count": len(docs),
        "files_verified_on_disk": sum(1 for r in records if r["source_verification"]["file_exists_on_disk"]),
        "image_usage_rights_tiers": {t: sum(1 for r in images if r["usage_rights_tier"] == t) for t in ("TIER_1_RESTRICTED", "TIER_2_DONOR_GRANT", "TIER_3_PUBLIC_CLEARED")},
        "fact_lookup_eligibility": {"eligible_true": sum(1 for r in docs if r["eligible_for_fact_lookup"] is True), "eligible_false": sum(1 for r in docs if r["eligible_for_fact_lookup"] is False)},
        "acl_tiers": {t: sum(1 for r in records if r["source_verification"]["acl_tier"] == t) for t in ("standard_team", "restricted_research", "restricted_executive", "restricted_unverified")},
    }


def run_refresh(base_dir, sample_dir, manifest_path, schema_path, index_json_path, index_db_path, dry_run=False, apply_item_path=None):
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    with open(schema_path, "r", encoding="utf-8") as f:
        schema = json.load(f)
    existing_index = json.load(open(index_json_path, "r", encoding="utf-8")) if os.path.exists(index_json_path) else {"index_metadata": {}, "records": []}
    existing_by_id = {r["record_id"]: r for r in existing_index.get("records", [])}
    existing_path_owner = {norm_rel_path(r["local_simulated_path"]): r["record_id"] for r in existing_index.get("records", []) if r.get("local_simulated_path")}

    apply_action, pre_conflicts, working_manifest = None, [], copy.deepcopy(manifest)
    if apply_item_path:
        with open(apply_item_path, "r", encoding="utf-8") as f:
            incoming = validate_manifest_item(json.load(f))
        inc_id, inc_norm = incoming["id"], norm_rel_path(incoming["local_path"])
        man_owner = {norm_rel_path(it["local_path"]): it["id"] for it in working_manifest["items"]}
        owner = man_owner.get(inc_norm) or existing_path_owner.get(inc_norm)
        if owner and owner != inc_id:
            apply_action = "CONFLICT_BLOCKED"
            pre_conflicts.append({
                "record_id": inc_id, "local_simulated_path": incoming["local_path"], "existing_owner_id": owner,
                "status": "CONFLICT_DUPLICATE_SOURCE_PATH",
                "reason": f"Blocked {inc_id}: path '{incoming['local_path']}' already owned by {owner}.",
            })
        else:
            replaced = any(it["id"] == inc_id for it in working_manifest["items"])
            working_manifest["items"] = [incoming if it["id"] == inc_id else it for it in working_manifest["items"]] + ([] if replaced else [incoming])
            apply_action = "UPDATED_IN_MANIFEST" if replaced else "ADDED_TO_MANIFEST"
            if not dry_run:
                with open(manifest_path, "w", encoding="utf-8") as f:
                    json.dump(working_manifest, f, indent=2, ensure_ascii=False)
                    f.write("\n")

    pre_snap = snapshot_sample_folders(base_dir, sample_dir)
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    added, updated, unchanged, conflicts, skipped_missing = [], [], [], list(pre_conflicts), []
    seen_ids, seen_paths, new_by_id, changed_records = set(), {}, {}, []
    schema_fields = [f["name"] for f in schema["fields"]]
    valid_states = set(schema["value_state_conventions"].keys())

    for item in working_manifest["items"]:
        rid, npath = item["id"], norm_rel_path(item["local_path"])
        if rid in seen_ids:
            conflicts.append({"record_id": rid, "local_simulated_path": item["local_path"], "existing_owner_id": rid, "status": "CONFLICT_DUPLICATE_RECORD_ID", "reason": f"Duplicate record_id '{rid}' inside manifest."})
            continue
        other_owner = seen_paths.get(npath) or (existing_path_owner.get(npath) if existing_path_owner.get(npath) not in (None, rid) else None)
        if other_owner and other_owner != rid:
            conflicts.append({"record_id": rid, "local_simulated_path": item["local_path"], "existing_owner_id": other_owner, "status": "CONFLICT_DUPLICATE_SOURCE_PATH", "reason": f"Blocked {rid}: path '{item['local_path']}' already indexed under {other_owner}."})
            continue

        abs_path = resolve_sample_path(base_dir, sample_dir, item["local_path"])
        if not os.path.isfile(abs_path):
            skipped_missing.append({"record_id": rid, "local_simulated_path": item["local_path"], "status": "SKIPPED_MISSING_SOURCE", "reason": f"Source file missing on disk at '{abs_path}'."})
            if rid in existing_by_id:
                new_by_id[rid] = existing_by_id[rid]
            continue

        seen_ids.add(rid)
        seen_paths[npath] = rid
        fsize, fsha = os.path.getsize(abs_path), sha256_file(abs_path)
        candidate = (build_image_record if item["category"] == "image" else build_document_record)(item, now_utc, abs_path, fsize, fsha)

        for fname in schema_fields:
            assert fname in candidate and candidate["field_states"][fname] in valid_states
        assert candidate["is_simulated"] is True and candidate["original_drive_url"] is None and candidate["field_states"]["original_drive_url"] == "PENDING_DRIVE_ACCESS"

        if rid in existing_by_id:
            diffs = compute_record_diff(existing_by_id[rid], candidate)
            if not diffs:
                new_by_id[rid] = copy.deepcopy(existing_by_id[rid])
                unchanged.append({"record_id": rid, "filename": candidate["filename"]})
            else:
                new_by_id[rid] = candidate
                changed_records.append(candidate)
                updated.append({"record_id": rid, "filename": candidate["filename"], "diff_count": len(diffs), "diffs": diffs})
        else:
            new_by_id[rid] = candidate
            changed_records.append(candidate)
            added.append({"record_id": rid, "filename": candidate["filename"], "local_simulated_path": candidate["local_simulated_path"], "acl_tier": candidate["source_verification"]["acl_tier"]})

    stale_records, man_ids = [], {it["id"] for it in working_manifest["items"]}
    for old_id, old_rec in existing_by_id.items():
        if old_id not in man_ids and old_id not in new_by_id:
            sc = copy.deepcopy(old_rec)
            sc["source_verification"]["index_disposition"] = "STALE_NOT_IN_MANIFEST"
            sc["source_verification"]["disposition_note"] = "Preserved in index; source entry no longer in manifest."
            new_by_id[old_id] = sc
            stale_records.append({"record_id": old_id, "filename": sc["filename"]})

    final_records = [new_by_id[k] for k in sorted(new_by_id)]
    dup_ids = len(final_records) - len({r["record_id"] for r in final_records})
    dup_paths = len(final_records) - len({norm_rel_path(r["local_simulated_path"]) for r in final_records})
    assert dup_ids == 0 and dup_paths == 0
    post_snap = snapshot_sample_folders(base_dir, sample_dir)
    non_destructive_ok = pre_snap == post_snap
    assert non_destructive_ok, "R-01 FAILED: Source files modified during refresh!"

    summary_counts = build_summary_counts(working_manifest["items"], final_records, skipped_missing)
    disposition_log = [
        {
            "record_id": r["record_id"], "filename": r["filename"], "record_type": r["record_type"],
            "disposition": r["source_verification"]["index_disposition"], "acl_tier": r["source_verification"]["acl_tier"],
            "usage_rights_or_eligibility": r["usage_rights_tier"] if r["record_type"] == "image" else f"eligible_for_fact_lookup={r['eligible_for_fact_lookup']} ({r['approval_status']})",
            "source_link": r["local_simulated_path"], "drive_link_state": r["field_states"]["original_drive_url"],
            "reason_or_note": r["source_verification"]["disposition_note"],
        }
        for r in final_records
    ]
    run_note = f"TS3024 refresh: added={len(added)}, updated={len(updated)}, unchanged={len(unchanged)}, conflicts={len(conflicts)}, skipped={len(skipped_missing)}"

    if not dry_run:
        upsert_sqlite(index_db_path, changed_records, final_records, schema, working_manifest, now_utc, non_destructive_ok, run_note)
        acl_checks = query_acl_checks(index_db_path, final_records)
        ex_meta = existing_index.get("index_metadata") or {}
        output = {
            "index_metadata": {
                "task_ref": ex_meta.get("task_ref", "TS3023"), "title": ex_meta.get("title", "Team X CWS Prototype Sample Index ([SIMULATED])"),
                "cohort": working_manifest["cohort"], "team": working_manifest["team"], "milestone": working_manifest["milestone"],
                "schema_version": schema["schema_version"], "dataset_status": working_manifest["dataset_status"],
                "live_drive_status": working_manifest["live_drive_status"], "disclaimer": working_manifest["disclaimer"],
                "built_at_utc": ex_meta.get("built_at_utc", now_utc), "last_refreshed_at_utc": now_utc,
                "non_destructive_check_passed": non_destructive_ok, "sample_files_snapshotted": len(pre_snap),
            },
            "summary_counts": summary_counts, "disposition_log": disposition_log,
            "safety_rule_checks": existing_index.get("safety_rule_checks", []), "acl_preview_checks": acl_checks,
            "last_refresh_summary": {"run_at_utc": now_utc, "added_count": len(added), "updated_count": len(updated), "unchanged_count": len(unchanged), "conflict_count": len(conflicts), "skipped_missing_count": len(skipped_missing), "stale_count": len(stale_records), "duplicate_ids": dup_ids, "duplicate_paths": dup_paths},
            "records": final_records,
        }
        with open(index_json_path, "w", encoding="utf-8") as f:
            json.dump(output, f, indent=2, ensure_ascii=False)
            f.write("\n")
    else:
        acl_checks = query_acl_checks(index_db_path, final_records)

    return {
        "dry_run": dry_run, "run_at_utc": now_utc, "apply_action": apply_action,
        "non_destructive_check_passed": non_destructive_ok, "sample_files_snapshotted": len(pre_snap),
        "total_records_after": len(final_records), "duplicate_ids": dup_ids, "duplicate_paths": dup_paths,
        "counts": {"added": len(added), "updated": len(updated), "unchanged": len(unchanged), "conflicts": len(conflicts), "skipped_missing": len(skipped_missing), "stale": len(stale_records)},
        "added": added, "updated": updated, "unchanged": unchanged, "conflicts": conflicts, "skipped_missing": skipped_missing, "stale": stale_records, "acl_checks": acl_checks,
    }


def main():
    p = argparse.ArgumentParser(description="Repeatable add & refresh CLI for Team X's CWS simulated sample index (TS3024).")
    p.add_argument("--base-dir", default=DEFAULT_BASE_DIR, help="Workspace root directory (default: script directory)")
    p.add_argument("--sample-dir", default=None, help="Simulated sample directory")
    p.add_argument("--manifest", default=None, help="Path to SIMULATED_MANIFEST.json")
    p.add_argument("--schema", default=None, help="Path to record_schema.json")
    p.add_argument("--index-json", default=None, help="Path to sample_index.json")
    p.add_argument("--index-db", default=None, help="Path to sample_index.db")
    p.add_argument("--apply-item", default=None, help="Path to single manifest item JSON to add or update")
    p.add_argument("--dry-run", action="store_true", help="Preview changes without writing files")
    p.add_argument("--report-out", default=None, help="Optional JSON path to save refresh report")
    args = p.parse_args()

    sdir = args.sample_dir or os.path.join(args.base_dir, "simulated_sample")
    report = run_refresh(
        base_dir=args.base_dir, sample_dir=sdir,
        manifest_path=args.manifest or os.path.join(sdir, "SIMULATED_MANIFEST.json"),
        schema_path=args.schema or os.path.join(sdir, "record_schema.json"),
        index_json_path=args.index_json or os.path.join(sdir, "sample_index.json"),
        index_db_path=args.index_db or os.path.join(sdir, "sample_index.db"),
        dry_run=args.dry_run, apply_item_path=args.apply_item,
    )
    if args.report_out:
        with open(args.report_out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
            f.write("\n")

    c = report["counts"]
    print(f"[{'DRY-RUN' if report['dry_run'] else 'APPLIED'}] total={report['total_records_after']} | added={c['added']} | updated={c['updated']} | unchanged={c['unchanged']} | conflicts={c['conflicts']} | skipped={c['skipped_missing']} | duplicates={report['duplicate_ids'] + report['duplicate_paths']} | non_destructive={report['non_destructive_check_passed']}")
    for item in report["added"]:
        print(f"  + ADDED {item['record_id']}: {item['filename']} ({item['local_simulated_path']})")
    for item in report["updated"]:
        print(f"  ~ UPDATED {item['record_id']}: {item['filename']} | changed={[d['field'] for d in item['diffs']]}")
    for item in report["conflicts"]:
        print(f"  ! CONFLICT {item['record_id']}: {item['reason']}")
    for item in report["skipped_missing"]:
        print(f"  ? SKIPPED {item['record_id']}: {item['reason']}")


if __name__ == "__main__":
    main()
