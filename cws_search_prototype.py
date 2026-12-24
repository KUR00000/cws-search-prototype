#!/usr/bin/env python3
"""Team X CWS Search Prototype — Milestone 4 (TS3027, TS3028, TS3029, TS3031, TS3032, TS3033).

A zero-dependency, portable Python 3 search prototype sitting read-only on top of
Team X's sample index (`simulated_sample/sample_index.db`), strictly following:
  - B09 Partner Brief & ASIP Mentor Guide ("Find Anything CWS Has")
  - TS3019 Access, Rights & Answer Rules (R-01 to R-11)
  - TS3020 Safety Test Checklist (ST-01 to ST-12)
  - TS3022 Record Format & TS3023/TS3024 Index & Refresh Step

Features implemented through Dec 26 deliverables:
  - TS3027: Plain-word image search + dynamic filters built ONLY from actual
            recorded fields in sample_index.db (with unavailable fields stated).
  - TS3028: Source links (honest Practice Drive / PENDING_DRIVE_ACCESS status),
            3-tier usage-rights banners, DPDP minor-consent lock, attribution
            format, and uncertain auto-tag review flags on every image card.
  - TS3029: Hardened retrieval & ACL isolation (including zero metadata leakage
            through filter dropdowns) verified by test_image_retrieval.py.
  - TS3031 / TS3032: Approved fact source registry & grounded fact lookup
            strictly limited to APPROVED + eligible_for_fact_lookup=1 +
            caller-authorized documents, emitting 6-field Data Cards or
            calibrated "I do not know" refusal (< 0.82 or unsupported).
  - TS3033: Mandatory 3-part evidence display (source document, document date,
            original link) beside every fact, fail-closed REFUSED_MISSING_EVIDENCE
            gate when any required evidence field is missing/invalid, and tightened
            unsupported-metric refusal ("I do not know") with zero gap-filling.

Usage:
  python3 cws_search_prototype.py --serve --port 8765
  python3 cws_search_prototype.py --search-images "elephant" --role standard_outreach
  python3 cws_search_prototype.py --search-facts "Wild Seve claims" --role standard_outreach
  python3 cws_search_prototype.py --list-filters --role standard_outreach
"""

import argparse
import html
import http.server
import json
import mimetypes
import os
import re
import socketserver
import sqlite3
import sys
import urllib.parse
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "simulated_sample", "sample_index.db")
DEFAULT_SCHEMA_PATH = os.path.join(BASE_DIR, "simulated_sample", "record_schema.json")
DEFAULT_SAMPLE_ROOT = os.path.join(BASE_DIR, "simulated_sample")

# Strict OAuth ACL role tiers matching TS3025 check_index_refresh_and_acl.py
ROLE_ALLOWED_ACLS = {
    "standard_outreach": ("standard_team",),
    "research_staff": ("standard_team", "restricted_research"),
    "executive": ("standard_team", "restricted_research", "restricted_executive"),
}

ROLE_LABELS = {
    "standard_outreach": "Standard Media & Outreach (standard_team only)",
    "research_staff": "Research Staff (standard_team + restricted_research)",
    "executive": "Executive Directorate (all simulated Drive tiers)",
}

# Explicit filterable image fields that ACTUALLY exist in sample_index.db (TS3022/TS3027)
IMAGE_FILTER_FIELDS = [
    ("programme", "Programme"),
    ("species", "Species"),
    ("location", "Location"),
    ("asset_type", "Asset Type"),
    ("usage_rights_tier", "Usage Rights Tier"),
    ("minor_consent_status", "Minor Consent Status"),
    ("photographer", "Photographer"),
    ("capture_date", "Capture Date"),
    ("folder_name", "Sample Folder"),
]

# Fields searched by plain-word image search (strictly fields present in sample_index.db)
IMAGE_SEARCH_FIELDS = (
    "record_id",
    "filename",
    "folder_name",
    "programme",
    "species",
    "location",
    "capture_date",
    "photographer",
    "asset_type",
    "usage_rights_tier",
    "usage_rights_detail",
    "minor_consent_status",
)

# Fields explicitly NOT assumed or fabricated (from record_schema.json TS3022)
UNAVAILABLE_FIELDS_FALLBACK = [
    {
        "field": "original_drive_url / google_drive_file_id",
        "reason": "No live CWS Google Drive folder provided yet; live Drive URLs are never fabricated.",
    },
    {
        "field": "drive_acl_principals",
        "reason": "Requires live Google Drive OAuth 2.0 / Permissions API; simulated via role tiers.",
    },
    {
        "field": "exact_gps_coordinates",
        "reason": "Absent in sample and potentially sensitive for wildlife camera-trap stations; not assumed or extracted.",
    },
    {
        "field": "consent_form_file_id / consent_form_url",
        "reason": "No signed consent PDFs exist in sample; only consent status is recorded.",
    },
    {
        "field": "sidecar_spreadsheet_metadata",
        "reason": "Unconfirmed whether CWS stores caption/credit sheets separately; not assumed.",
    },
]

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "cws", "did", "do",
    "does", "for", "from", "get", "give", "has", "have", "how", "i", "in", "is",
    "it", "its", "many", "me", "much", "number", "numbers", "of", "on", "or",
    "our", "please", "show", "tell", "that", "the", "their", "there", "these",
    "this", "to", "total", "us", "was", "we", "were", "what", "when", "where",
    "which", "who", "with", "about", "find", "list", "info", "information",
    "fact", "facts", "stat", "stats", "statistic", "statistics", "figure",
    "figures", "data", "count", "counts", "approved", "verified",
    "cover", "covers", "operate", "operates", "work", "works",
    "reach", "reaches", "require", "requires", "need", "needs",
    "use", "used", "include", "includes",
}

REFUSAL_MESSAGE = "I do not know — no approved source supports this answer."
REFUSAL_THRESHOLD = 0.82
MISSING_FILTER_SENTINEL = "__MISSING_OR_UNCLEAR__"

# Disallowed/unsupported signal terms that indicate the user is asking about
# an unapproved draft, restricted admin file, or out-of-scope entity/topic.
OUT_OF_SCOPE_SIGNAL_TERMS = {
    "surakshe", "draft", "unapproved", "working", "notes", "current-year",
    "executive", "admin", "administration", "memo", "salary", "salaries",
    "budget", "budgets", "funding", "revenue", "donation", "donations",
    "donor", "grant", "grants", "hr", "payroll", "tiger", "tigers",
    "leopard", "leopards", "snow", "elephant", "elephants", "gaur",
    "dhole", "bear", "sloth", "wolf", "wolves", "rhino", "bird", "birds",
    "poaching", "mortality", "deaths", "staff", "employees", "volunteers",
    "headcount", "twitter", "instagram", "followers", "whatsapp",
    "student", "students", "pupil", "pupils", "teacher", "teachers",
    "rupee", "rupees", "inr", "payout", "amount", "cost", "helpline",
    "phone", "email", "contact", "director", "ceo", "kaziranga", "corbett",
    "sundarbans", "gir",
}


def normalize_text(text):
    if not text:
        return ""
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def tokenize(text, drop_stopwords=False):
    toks = [t for t in re.split(r"[^a-z0-9]+", (text or "").lower()) if t]
    if drop_stopwords:
        toks = [t for t in toks if t not in STOPWORDS]
    return toks


def validate_role(role):
    if role not in ROLE_ALLOWED_ACLS:
        raise ValueError(
            f"Unknown role '{role}'. Allowed roles: {', '.join(sorted(ROLE_ALLOWED_ACLS))}"
        )
    return ROLE_ALLOWED_ACLS[role]


def load_unavailable_fields(schema_path=DEFAULT_SCHEMA_PATH, allow_restricted_examples=False):
    fields = UNAVAILABLE_FIELDS_FALLBACK
    if os.path.exists(schema_path):
        try:
            with open(schema_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            loaded = data.get("unavailable_or_not_assumed_fields")
            if isinstance(loaded, list) and loaded:
                fields = loaded
        except Exception:
            pass
    if allow_restricted_examples:
        return fields
    # Redact restricted camera-trap station codes from public schema descriptions for standard roles (R-02)
    sanitized = []
    for item in fields:
        reason = re.sub(r"\s*\(e\.g\.?,?\s*NAG04\)", "", str(item.get("reason", "")))
        sanitized.append({"field": item.get("field", ""), "reason": reason})
    return sanitized


class CWSSearchEngine:
    """Read-only search engine over sample_index.db for images and approved facts."""

    def __init__(self, db_path=DEFAULT_DB_PATH, base_dir=BASE_DIR, schema_path=DEFAULT_SCHEMA_PATH):
        self.db_path = os.path.abspath(db_path)
        self.base_dir = os.path.abspath(base_dir)
        self.schema_path = os.path.abspath(schema_path)
        if not os.path.exists(self.db_path):
            raise FileNotFoundError(f"Sample index DB not found: {self.db_path}")

    def _connect(self):
        # Open strictly read-only (R-01: never alter index or originals during search)
        uri = f"file:{urllib.parse.quote(self.db_path)}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def _row_to_dict(self, row):
        d = dict(row)
        d["is_simulated"] = bool(d.get("is_simulated"))
        d["eligible_for_fact_lookup"] = bool(d.get("eligible_for_fact_lookup"))
        d["file_exists_on_disk"] = bool(d.get("file_exists_on_disk"))
        d["original_relocated_or_copied"] = bool(d.get("original_relocated_or_copied"))
        d["field_states"] = json.loads(d.pop("field_states_json", "{}") or "{}")
        d["field_notes"] = json.loads(d.pop("field_notes_json", "{}") or "{}")
        d["exif_observed"] = json.loads(d.pop("exif_observed_json", "{}") or "{}")
        return d

    def get_index_summary(self, role="standard_outreach"):
        allowed = validate_role(role)
        with self._connect() as conn:
            run = conn.execute(
                "SELECT * FROM index_runs ORDER BY run_id DESC LIMIT 1"
            ).fetchone()
            placeholders = ",".join("?" for _ in allowed)
            visible_images = conn.execute(
                f"SELECT COUNT(*) FROM index_records WHERE record_type='image' AND acl_tier IN ({placeholders})",
                allowed,
            ).fetchone()[0]
            visible_approved_docs = conn.execute(
                f"""SELECT COUNT(*) FROM index_records
                    WHERE record_type='document'
                      AND acl_tier IN ({placeholders})
                      AND approval_status='APPROVED'
                      AND eligible_for_fact_lookup=1
                      AND source_document IS NOT NULL
                      AND source_date IS NOT NULL""",
                allowed,
            ).fetchone()[0]
            total_images = conn.execute(
                "SELECT COUNT(*) FROM index_records WHERE record_type='image'"
            ).fetchone()[0]
            total_docs = conn.execute(
                "SELECT COUNT(*) FROM index_records WHERE record_type='document'"
            ).fetchone()[0]

        return {
            "dataset_status": run["dataset_status"] if run else "SIMULATED_PRACTICE_ONLY",
            "schema_version": run["schema_version"] if run else "1.0.0",
            "last_index_run_utc": run["run_at_utc"] if run else None,
            "non_destructive_verified": bool(run["non_destructive_verified"]) if run else True,
            "live_drive_status": "Pending approved CWS Google Drive access (read-only simulated overlay)",
            "caller_role": role,
            "caller_role_label": ROLE_LABELS[role],
            "allowed_acl_tiers": list(allowed),
            "visible_images_count": visible_images,
            "visible_approved_fact_docs_count": visible_approved_docs,
            "total_index_images_count": total_images,
            "total_index_docs_count": total_docs,
            "refusal_threshold": REFUSAL_THRESHOLD,
        }

    # ------------------------------------------------------------------
    # TS3027: Dynamic Available Filters (ACL-scoped so restricted values never leak)
    # ------------------------------------------------------------------
    def get_available_image_filters(self, role="standard_outreach"):
        allowed = validate_role(role)
        placeholders = ",".join("?" for _ in allowed)
        with self._connect() as conn:
            rows = [
                self._row_to_dict(r)
                for r in conn.execute(
                    f"""SELECT * FROM index_records
                        WHERE record_type='image' AND acl_tier IN ({placeholders})
                        ORDER BY record_id""",
                    allowed,
                ).fetchall()
            ]

        filters = []
        for field_key, label in IMAGE_FILTER_FIELDS:
            value_counts = {}
            missing_or_unclear_count = 0
            for r in rows:
                val = r.get(field_key)
                if val is None or str(val).strip() == "":
                    missing_or_unclear_count += 1
                else:
                    sval = str(val)
                    value_counts[sval] = value_counts.get(sval, 0) + 1
            options = [
                {"value": k, "label": self._friendly_option_label(field_key, k), "count": value_counts[k]}
                for k in sorted(value_counts.keys())
            ]
            if missing_or_unclear_count > 0:
                options.append(
                    {
                        "value": MISSING_FILTER_SENTINEL,
                        "label": "Missing / Unclear (unrecorded in sample)",
                        "count": missing_or_unclear_count,
                    }
                )
            filters.append(
                {
                    "field": field_key,
                    "label": label,
                    "recorded_value_count": len(value_counts),
                    "missing_or_unclear_count": missing_or_unclear_count,
                    "options": options,
                }
            )

        return {
            "role": role,
            "allowed_acl_tiers": list(allowed),
            "visible_image_count": len(rows),
            "available_filters": filters,
            "unavailable_fields": load_unavailable_fields(
                self.schema_path,
                allow_restricted_examples=("restricted_research" in allowed),
            ),
        }

    @staticmethod
    def _friendly_option_label(field_key, val):
        if field_key == "usage_rights_tier":
            return {
                "TIER_1_RESTRICTED": "Tier 1 — Restricted / Not Cleared",
                "TIER_2_DONOR_GRANT": "Tier 2 — Donor / Grant Only",
                "TIER_3_PUBLIC_CLEARED": "Tier 3 — Public Cleared (Credit Required)",
            }.get(val, val)
        if field_key == "minor_consent_status":
            return {
                "VERIFIED": "Verified Parental Consent [SIMULATED]",
                "UNVERIFIED": "Unverified (Locked — DPDP Act 2023)",
                "UNCLEAR": "Unclear / Not Recorded (Locked)",
                "NOT_APPLICABLE": "Not Applicable (No Minors)",
            }.get(val, val)
        return val

    # ------------------------------------------------------------------
    # TS3028: Source Links, Usage Rights Presentation & Auto-Tag Advisory
    # ------------------------------------------------------------------
    def _decorate_image_card(self, rec):
        tier = rec.get("usage_rights_tier") or "TIER_1_RESTRICTED"
        rights_detail = rec.get("usage_rights_detail")
        rights_state = rec["field_states"].get("usage_rights_detail", "MISSING")
        rights_note = rec["field_notes"].get("usage_rights_detail", "")
        minor_status = rec.get("minor_consent_status") or "UNCLEAR"
        photographer = rec.get("photographer")
        drive_url = rec.get("original_drive_url")
        drive_state = rec["field_states"].get("original_drive_url", "PENDING_DRIVE_ACCESS")
        local_path = rec.get("local_simulated_path")

        # Determine rights clearance strictly per R-03, R-04, R-05
        if tier == "TIER_3_PUBLIC_CLEARED" and rights_state == "PRESENT":
            cleared_for_external = True
            clearance_label = "CLEARED FOR PUBLIC USE — Attribution Required"
            clearance_level = "tier3"
            if photographer:
                attribution_string = f"Photo: {photographer} / Centre for Wildlife Studies (CC-BY 4.0)"
            else:
                # Defensive fail-closed check (R-04 / R-05): never claim cleared without credit
                cleared_for_external = False
                clearance_label = "NOT CLEARED FOR EXTERNAL USE — Photographer Credit Missing"
                clearance_level = "tier1"
                attribution_string = None
            rights_explanation = rights_detail or "Public cleared with credit."
            human_check_note = (
                "R-10 Human Check: Verify license scope and exact photographer credit before publishing."
            )
        elif tier == "TIER_2_DONOR_GRANT" and rights_state == "PRESENT":
            cleared_for_external = True
            clearance_label = "DONOR / GRANT / OUTREACH ONLY — Not for Commercial or General Press"
            clearance_level = "tier2"
            attribution_string = (
                f"Photo: {photographer} / Centre for Wildlife Studies (Donor/Outreach Only)"
                if photographer
                else "Photographer credit MISSING — confirm attribution with CWS staff before external use (R-05/R-10)."
            )
            rights_explanation = rights_detail or "Donor/Grant outreach use with human review."
            if minor_status == "VERIFIED":
                human_check_note = (
                    "R-05/R-10 Human Check: Parental consent is marked VERIFIED [SIMULATED], but "
                    "photographer credit is missing — confirm credit and consent archive before release."
                )
            else:
                human_check_note = (
                    "R-10 Human Check: Confirm non-commercial donor/grant scope before release."
                )
        else:
            # Fail-closed Tier 1 (R-03, R-04, R-05)
            cleared_for_external = False
            clearance_level = "tier1"
            attribution_string = None
            reasons = []
            if rights_state in ("MISSING", "UNCLEAR") or not rights_detail:
                reasons.append("Usage rights missing or unclear")
            else:
                reasons.append(rights_detail)
            if minor_status in ("UNVERIFIED", "UNCLEAR"):
                reasons.append(f"Minor consent {minor_status.lower()} (locked under DPDP Act 2023)")
            if rec.get("acl_tier") == "restricted_research":
                reasons.append("Research-sensitive camera-trap station")
            if rec.get("field_states", {}).get("photographer") == "MISSING":
                reasons.append("Photographer credit missing")
            clearance_label = "NOT CLEARED FOR EXTERNAL USE (Tier 1 Restricted)"
            rights_explanation = "; ".join(reasons) + (f" — {rights_note}" if rights_note and rights_note not in "; ".join(reasons) else "")
            human_check_note = (
                "External publishing/export is BLOCKED. Obtain explicit rights & consent clearance from CWS staff first."
            )

        # Original Drive / simulated source link presentation (R-01, R-11)
        role_q = urllib.parse.urlencode({"role": rec.get("_caller_role", "standard_outreach")})
        if drive_url and drive_state == "PRESENT":
            source_link = {
                "mode": "LIVE_GOOGLE_DRIVE",
                "drive_link_state": "PRESENT",
                "href": drive_url,
                "local_path": local_path,
                "display_text": drive_url,
                "action_label": "Open Original Item in Google Drive",
                "drive_status": (
                    "Original item stored in Team X [SIMULATED] Practice Google Drive "
                    "(read-only link; file stays untouched in Drive — not CWS internal live Drive)"
                ),
                "is_simulated_link": False,
                "live_drive_switch_ready": True,
            }
        else:
            safe_rel = (local_path or "").lstrip("/")
            source_link = {
                "mode": "PENDING_DRIVE_ACCESS",
                "drive_link_state": "PENDING_DRIVE_ACCESS",
                "href": f"/files/{urllib.parse.quote(safe_rel)}?{role_q}" if safe_rel else None,
                "local_path": local_path,
                "display_text": local_path or "(unavailable)",
                "action_label": "Open Original Sample Item (In-Place Storage)",
                "drive_status": (
                    "In-place simulated Drive mirror linked directly below "
                    "(live CWS Google Drive webViewLink pending partner folder share; auto-switches when original_drive_url is populated)"
                ),
                "is_simulated_link": True,
                "live_drive_switch_ready": True,
            }

        # Automated tagging uncertainty advisory (R-06)
        species_state = rec["field_states"].get("species", "MISSING")
        prog_state = rec["field_states"].get("programme", "UNCLEAR")
        needs_tag_review = (
            rec.get("auto_tags_needs_review") in (1, True)
            or species_state in ("MISSING", "UNCLEAR")
            or prog_state in ("MISSING", "UNCLEAR")
        )
        if needs_tag_review:
            if "IR" in (rec.get("asset_type") or "") or "IR" in (rec.get("filename") or ""):
                auto_tag_advisory = (
                    "Uncertain — Needs Human Review (R-06: nocturnal IR camera trap; "
                    "Task 1 vision benchmark = 0% accuracy; no AI species tag assumed)."
                )
            elif "Misplaced" in (rec["field_notes"].get("programme") or ""):
                auto_tag_advisory = (
                    "Uncertain — Needs Human Review (R-06: wildlife image misplaced in Wild Shaale folder; "
                    "programme unverified)."
                )
            else:
                auto_tag_advisory = (
                    "Uncertain — Needs Human Review (R-06: missing/unclear metadata; "
                    "no automated AI tag treated as verified)."
                )
        else:
            auto_tag_advisory = "No unverified automated tags applied; recorded metadata observed from sample."

        return {
            "record_id": rec["record_id"],
            "is_simulated": rec["is_simulated"],
            "filename": rec["filename"],
            "folder_name": rec["folder_name"],
            "acl_tier": rec["acl_tier"],
            "access_boundary": rec["access_boundary"],
            "index_updated_at": rec["index_updated_at"],
            "original_relocated_or_copied": rec["original_relocated_or_copied"],
            "file_exists_on_disk": rec["file_exists_on_disk"],
            "preview_url": f"/files/{urllib.parse.quote((local_path or '').lstrip('/'))}?{role_q}" if local_path else None,
            "source_link": source_link,
            "rights": {
                "usage_rights_tier": tier,
                "usage_rights_detail": rights_detail,
                "usage_rights_state": rights_state,
                "cleared_for_external": cleared_for_external,
                "clearance_level": clearance_level,
                "clearance_label": clearance_label,
                "rights_explanation": rights_explanation,
                "minor_consent_status": minor_status,
                "minor_consent_note": rec["field_notes"].get("minor_consent_status", ""),
                "attribution_string": attribution_string,
                "human_check_note": human_check_note,
            },
            "auto_tag_review": {
                "needs_human_review": needs_tag_review,
                "advisory": auto_tag_advisory,
            },
            "metadata": {
                "programme": {"value": rec.get("programme"), "state": rec["field_states"].get("programme", "MISSING"), "note": rec["field_notes"].get("programme", "")},
                "species": {"value": rec.get("species"), "state": rec["field_states"].get("species", "MISSING"), "note": rec["field_notes"].get("species", "")},
                "location": {"value": rec.get("location"), "state": rec["field_states"].get("location", "MISSING"), "note": rec["field_notes"].get("location", "")},
                "capture_date": {"value": rec.get("capture_date"), "state": rec["field_states"].get("capture_date", "MISSING"), "note": rec["field_notes"].get("capture_date", "")},
                "photographer": {"value": rec.get("photographer"), "state": rec["field_states"].get("photographer", "MISSING"), "note": rec["field_notes"].get("photographer", "")},
                "asset_type": {"value": rec.get("asset_type"), "state": rec["field_states"].get("asset_type", "MISSING"), "note": rec["field_notes"].get("asset_type", "")},
            },
        }

    # ------------------------------------------------------------------
    # TS3027 / TS3028 / TS3029: Plain-Word Image Search & Filtering
    # ------------------------------------------------------------------
    def search_images(self, query="", filters=None, role="standard_outreach"):
        allowed = validate_role(role)
        filters = filters or {}

        # Reject unknown filter fields transparently rather than silently ignoring them
        allowed_filter_keys = {k for k, _ in IMAGE_FILTER_FIELDS}
        unknown_filters = [k for k in filters.keys() if k not in allowed_filter_keys and filters[k]]

        placeholders = ",".join("?" for _ in allowed)
        with self._connect() as conn:
            rows = [
                self._row_to_dict(r)
                for r in conn.execute(
                    f"""SELECT * FROM index_records
                        WHERE record_type='image' AND acl_tier IN ({placeholders})
                        ORDER BY record_id""",
                    allowed,
                ).fetchall()
            ]

        query_str = (query or "").strip()
        raw_tokens = tokenize(query_str, drop_stopwords=False)
        content_tokens = tokenize(query_str, drop_stopwords=True)
        # If every word was a stopword (e.g. "show me"), use raw tokens
        search_tokens = content_tokens if content_tokens else raw_tokens

        # Lightweight singular/plural stem normalization for plain-word image search
        def stem(tok):
            if len(tok) > 4 and tok.endswith("ies"):
                return tok[:-3] + "y"
            if len(tok) > 4 and tok.endswith("es") and tok[-3] in ("s", "x", "z", "h"):
                return tok[:-2]
            if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
                return tok[:-1]
            return tok

        stemmed_query = [stem(t) for t in search_tokens]

        matched_cards = []
        for rec in rows:
            # 1. Apply explicit filters strictly against recorded values
            filter_ok = True
            for fkey, fval in filters.items():
                if not fval or fkey not in allowed_filter_keys:
                    continue
                rec_val = rec.get(fkey)
                if fval == MISSING_FILTER_SENTINEL:
                    if rec_val is not None and str(rec_val).strip() != "":
                        filter_ok = False
                        break
                else:
                    if rec_val is None or str(rec_val).strip().lower() != str(fval).strip().lower():
                        filter_ok = False
                        break
            if not filter_ok:
                continue

            # 2. Plain-word matching across ONLY real recorded fields in sample_index.db
            matched_fields = []
            score = 0.0
            if search_tokens:
                # Build per-field token sets (ONLY non-null recorded fields!)
                field_token_map = {}
                all_record_tokens = set()
                all_record_stems = set()
                all_record_norm = ""
                for fname in IMAGE_SEARCH_FIELDS:
                    val = rec.get(fname)
                    if val is None or str(val).strip() == "":
                        continue
                    norm_v = normalize_text(val)
                    ftoks = set(tokenize(val))
                    fstems = {stem(t) for t in ftoks}
                    field_token_map[fname] = (norm_v, ftoks, fstems)
                    all_record_tokens.update(ftoks)
                    all_record_stems.update(fstems)
                    all_record_norm += " " + norm_v

                # Every search token must match at least one recorded field (AND semantics
                # for precision, so "Bandipur tiger" doesn't return Bandipur elephant!)
                token_hits = 0
                for qtok, qstem in zip(search_tokens, stemmed_query):
                    hit_this_token = False
                    for fname, (norm_v, ftoks, fstems) in field_token_map.items():
                        # Exact token, stem match, or prefix match (len >= 4) on filenames/species/locations
                        if (
                            qtok in ftoks
                            or qstem in fstems
                            or (len(qtok) >= 4 and any(t.startswith(qtok) for t in ftoks))
                            or (len(qtok) >= 4 and qtok in norm_v.replace(" ", ""))
                        ):
                            hit_this_token = True
                            if fname not in matched_fields:
                                matched_fields.append(fname)
                            # Weight explicit structured fields higher than folder/filename
                            if fname in ("species", "programme", "location", "asset_type"):
                                score += 2.0
                            elif fname in ("usage_rights_tier", "usage_rights_detail", "capture_date", "photographer"):
                                score += 1.5
                            else:
                                score += 1.0
                    if hit_this_token:
                        token_hits += 1

                if token_hits < len(search_tokens):
                    continue
                score = round(score / max(len(search_tokens), 1), 3)
                # Exact record_id match boost so querying e.g. 'SIM-02' always ranks SIM-02 above month-02 dates
                if query_str.upper() == str(rec.get("record_id", "")).upper():
                    score += 10.0
                    if "record_id" not in matched_fields:
                        matched_fields.insert(0, "record_id")
            else:
                score = 1.0

            rec["_caller_role"] = role
            card = self._decorate_image_card(rec)
            card["matched_fields"] = matched_fields
            card["match_score"] = score
            matched_cards.append(card)

        # Deterministic sort: highest score first, then record_id
        matched_cards.sort(key=lambda c: (-c["match_score"], c["record_id"]))

        return {
            "query": query_str,
            "filters_applied": {k: v for k, v in filters.items() if v and k in allowed_filter_keys},
            "unknown_filters_ignored": unknown_filters,
            "role": role,
            "allowed_acl_tiers": list(allowed),
            "total_authorized_images": len(rows),
            "result_count": len(matched_cards),
            "results": matched_cards,
            "no_match_message": (
                "No authorized sample images matched your query and filters. "
                "Try broadening your search words or clearing a filter."
                if len(matched_cards) == 0
                else None
            ),
        }

    # ------------------------------------------------------------------
    # TS3031: Approved Fact Source Selection Registry
    # ------------------------------------------------------------------
    @staticmethod
    def _missing_evidence_fields(doc):
        """Return list of missing/invalid mandatory evidence fields for TS3033 (R-07/R-09)."""
        missing = []
        field_states = doc.get("field_states") or {}
        src_doc = str(doc.get("source_document") or "").strip()
        if (
            not src_doc
            or src_doc.lower() in {"missing", "unclear", "unknown", "none", "n/a"}
            or field_states.get("source_document") in {"MISSING", "UNCLEAR"}
        ):
            missing.append("source_document")
        src_date = str(doc.get("source_date") or "").strip()
        if (
            not re.fullmatch(r"\d{4}-\d{2}-\d{2}", src_date)
            or field_states.get("source_date") in {"MISSING", "UNCLEAR"}
        ):
            missing.append("source_date")
        orig_link = str(doc.get("original_drive_url") or "").strip()
        if (
            not re.fullmatch(r"https://[^\s/$.?#].[^\s]*", orig_link)
            or field_states.get("original_drive_url") in {"MISSING", "UNCLEAR", "PENDING_DRIVE_ACCESS"}
        ):
            missing.append("original_link")
        return missing

    @staticmethod
    def _validate_returned_fact_card(card):
        """Defense-in-depth post-condition ensuring every returned fact carries all 3 evidence fields."""
        ev = card.get("evidence") or {}
        dc = card.get("data_card") or {}
        dc_link = dc.get("6_original_link") or {}
        src_doc = str(ev.get("source_document") or "").strip()
        src_date = str(ev.get("document_date") or "").strip()
        orig_link = str(ev.get("original_link") or "").strip()
        return (
            ev.get("complete") is True
            and bool(src_doc)
            and src_doc == str(dc.get("3_approved_source_document") or "").strip()
            and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", src_date))
            and src_date == str(dc.get("5_source_date") or "").strip()
            and bool(re.fullmatch(r"https://[^\s/$.?#].[^\s]*", orig_link))
            and orig_link == str(dc_link.get("drive_url") or "").strip()
            and orig_link == str(dc_link.get("href") or "").strip()
        )

    def get_fact_sources(self, role="standard_outreach", include_excluded_audit=False):
        """Return approved fact sources visible to caller_role.

        For standard UI/API calls (`include_excluded_audit=False`), NEVER expose
        restricted document titles or existence (`SIM-12`) to unauthorized roles (R-02).
        """
        allowed = validate_role(role)
        placeholders = ",".join("?" for _ in allowed)
        with self._connect() as conn:
            if include_excluded_audit:
                rows = [
                    self._row_to_dict(r)
                    for r in conn.execute(
                        "SELECT * FROM index_records WHERE record_type='document' ORDER BY record_id"
                    ).fetchall()
                ]
            else:
                rows = [
                    self._row_to_dict(r)
                    for r in conn.execute(
                        f"""SELECT * FROM index_records
                            WHERE record_type='document' AND acl_tier IN ({placeholders})
                            ORDER BY record_id""",
                        allowed,
                    ).fetchall()
                ]

        approved = []
        excluded = []
        for r in rows:
            is_approved = (
                r.get("approval_status") == "APPROVED"
                and bool(r.get("eligible_for_fact_lookup"))
                and not self._missing_evidence_fields(r)
                and r.get("acl_tier") in allowed
            )
            entry = {
                "record_id": r["record_id"],
                "is_simulated": r["is_simulated"],
                "source_document": r["source_document"] or r["filename"],
                "programme": r.get("programme"),
                "programme_state": r["field_states"].get("programme", "MISSING"),
                "source_date": r.get("source_date"),
                "source_date_state": r["field_states"].get("source_date", "MISSING"),
                "approval_status": r.get("approval_status"),
                "approval_note": r["field_notes"].get("approval_status", ""),
                "eligible_for_fact_lookup": bool(r.get("eligible_for_fact_lookup")),
                "acl_tier": r["acl_tier"],
                "access_boundary": r["access_boundary"],
                "page_or_section": r.get("page_or_section"),
                "original_drive_url": r.get("original_drive_url"),
                "drive_link_state": r["field_states"].get("original_drive_url", "PENDING_DRIVE_ACCESS"),
                "local_simulated_path": r.get("local_simulated_path"),
                "selection_decision": "SELECTED_APPROVED" if is_approved else "EXCLUDED",
                "exclusion_reason": None if is_approved else self._doc_exclusion_reason(r),
            }
            if is_approved:
                approved.append(entry)
            else:
                excluded.append(entry)

        return {
            "role": role,
            "allowed_acl_tiers": list(allowed),
            "approved_count": len(approved),
            "approved_sources": approved,
            "excluded_visible_count": len(excluded),
            "excluded_visible_sources": excluded,
        }

    @staticmethod
    def _doc_exclusion_reason(rec):
        reasons = []
        if rec.get("approval_status") != "APPROVED":
            reasons.append(f"approval_status={rec.get('approval_status')}")
        missing = CWSSearchEngine._missing_evidence_fields(rec)
        if "source_document" in missing:
            reasons.append("source_document missing")
        if "source_date" in missing:
            reasons.append("source_date missing/unclear")
        if "original_link" in missing:
            reasons.append("original_link missing")
        if not rec.get("eligible_for_fact_lookup"):
            reasons.append("eligible_for_fact_lookup=false")
        if rec.get("acl_tier") != "standard_team":
            reasons.append(f"restricted ACL tier ({rec.get('acl_tier')})")
        return "; ".join(reasons) if reasons else "Not eligible"

    # ------------------------------------------------------------------
    # TS3032 / TS3033: Grounded Fact Extraction & Evidence Gate
    # ------------------------------------------------------------------
    def _load_approved_fact_entries(self, role="standard_outreach"):
        """Load atomic grounded facts strictly from APPROVED + authorized docs.

        Missing mandatory evidence fields (`source_document`, `source_date`,
        `original_link`) are tracked per entry so `search_facts()` can fail
        closed with `REFUSED_MISSING_EVIDENCE` (TS3033) instead of silently
        returning an incomplete answer or masking the defect.
        """
        allowed = validate_role(role)
        placeholders = ",".join("?" for _ in allowed)
        with self._connect() as conn:
            docs = [
                self._row_to_dict(r)
                for r in conn.execute(
                    f"""SELECT * FROM index_records
                        WHERE record_type='document'
                          AND acl_tier IN ({placeholders})
                          AND approval_status='APPROVED'
                          AND eligible_for_fact_lookup=1
                        ORDER BY record_id""",
                    allowed,
                ).fetchall()
            ]

        facts = []
        for doc in docs:
            rel_path = doc.get("local_simulated_path")
            if not rel_path:
                continue
            abs_path = os.path.join(self.base_dir, rel_path)
            if not os.path.exists(abs_path):
                continue

            missing_evidence_fields = self._missing_evidence_fields(doc)

            with open(abs_path, "r", encoding="utf-8") as f:
                md_text = f.read()

            # Parse markdown metadata header & fact bullets under ## sections
            approval_detail = doc["field_notes"].get("approval_status") or "Approved"
            m_app = re.search(r"\*\*Approval Status:\*\*\s*(.+)", md_text)
            if m_app:
                approval_detail = m_app.group(1).strip()

            current_section = doc.get("page_or_section") or "Document Summary"
            doc_citation = None
            section_bullets = []
            for raw_line in md_text.splitlines():
                line = raw_line.strip()
                if line.startswith("## "):
                    current_section = line[3:].strip()
                    continue
                if line.startswith("- **") and ":**" in line:
                    m = re.match(r"-\s+\*\*(.+?):\*\*\s*(.+)", line)
                    if not m:
                        continue
                    label = m.group(1).strip()
                    value = m.group(2).strip()
                    # Skip top document metadata bullets; keep factual bullets under Facts section
                    if label in (
                        "Source Document",
                        "Source Date",
                        "Programme",
                        "Approval Status",
                        "Access Boundary",
                        "Original Drive Link",
                    ):
                        continue
                    if label in ("Source Citations", "Source Citation"):
                        doc_citation = value
                        continue
                    section_bullets.append((current_section, label, value))

            prog = doc.get("programme") or ""
            for idx, (sec, label, value) in enumerate(section_bullets, start=1):
                clean_value = re.sub(r"\*\*(.+?)\*\*", r"\1", value)
                clean_value = re.sub(r"\*(.+?)\*", r"\1", clean_value)
                facts.append(
                    {
                        "fact_id": f"{doc['record_id']}-F{idx:02d}",
                        "record_id": doc["record_id"],
                        "is_simulated": doc["is_simulated"],
                        "programme": prog,
                        "metric_label": label,
                        "metric_value": clean_value,
                        "source_document": doc["source_document"],
                        "page_or_section": sec,
                        "source_date": doc["source_date"],
                        "approval_status": doc["approval_status"],
                        "approval_detail": approval_detail,
                        "source_citation": doc_citation,
                        "acl_tier": doc["acl_tier"],
                        "original_drive_url": doc.get("original_drive_url"),
                        "drive_link_state": doc["field_states"].get("original_drive_url", "PENDING_DRIVE_ACCESS"),
                        "local_simulated_path": rel_path,
                        "missing_evidence_fields": list(missing_evidence_fields),
                        "source_href": doc.get("original_drive_url") or None,
                    }
                )
        return facts

    def search_facts(self, query="", role="standard_outreach"):
        """Grounded fact lookup (TS3032) with calibrated refusal gate (R-07, R-08, R-09).

        Only queries APPROVED, dated, eligible_for_fact_lookup=1, caller-authorized
        documents. Never returns answers from unapproved drafts (SIM-11) or restricted
        admin files (SIM-12). Returns explicit REFUSAL_MESSAGE whenever unsupported or
        calibrated confidence < 0.82.
        """
        allowed = validate_role(role)
        query_str = (query or "").strip()
        approved_facts = self._load_approved_fact_entries(role=role)

        if not query_str:
            return {
                "query": "",
                "role": role,
                "allowed_acl_tiers": list(allowed),
                "status": "EMPTY_QUERY",
                "refused": False,
                "refusal_threshold": REFUSAL_THRESHOLD,
                "approved_fact_count": len(approved_facts),
                "results": [],
                "message": "Enter a factual question about an approved CWS programme (e.g., Wild Seve compensation claims or Wild Shaale schools).",
            }

        raw_tokens = tokenize(query_str, drop_stopwords=False)
        q_tokens = tokenize(query_str, drop_stopwords=True)
        q_norm = normalize_text(query_str)

        # Years explicitly asked for by user (e.g. 2026) — must be supported by the fact/source date
        query_years = set(re.findall(r"\b(19\d{2}|20\d{2})\b", query_str))

        # Check for hard out-of-scope / unapproved / restricted signal terms
        raw_set = set(raw_tokens)
        unsupported_hits = sorted(raw_set.intersection(OUT_OF_SCOPE_SIGNAL_TERMS))
        # Allow "children" / "child" / "consent" / "dpdp" for Wild Shaale child safety rule
        if unsupported_hits:
            return {
                "query": query_str,
                "role": role,
                "allowed_acl_tiers": list(allowed),
                "status": "REFUSED_UNSUPPORTED",
                "refused": True,
                "confidence": 0.0,
                "refusal_threshold": REFUSAL_THRESHOLD,
                "answer": REFUSAL_MESSAGE,
                "refusal_reason": (
                    "No approved, authorized fact source supports the requested topic/entity "
                    "(unapproved drafts and restricted files are strictly excluded per R-08/R-09)."
                ),
                "results": [],
            }

        if not q_tokens:
            return {
                "query": query_str,
                "role": role,
                "allowed_acl_tiers": list(allowed),
                "status": "REFUSED_LOW_CONFIDENCE",
                "refused": True,
                "confidence": 0.0,
                "refusal_threshold": REFUSAL_THRESHOLD,
                "answer": REFUSAL_MESSAGE,
                "refusal_reason": "Query lacked specific factual terms matching any approved CWS record.",
                "results": [],
            }

        # Controlled synonym expansion strictly within the verified approved facts vocabulary
        synonym_groups = [
            {"claim", "claims", "compensation", "processed", "facilitated"},
            {"family", "families", "household", "households", "settlement", "settlements", "village", "villages"},
            {"reserve", "reserves", "focal", "bandipur", "nagarahole", "karnataka", "park", "parks", "location", "where"},
            {"school", "schools", "rural", "education", "reached"},
            {"focus", "empathy", "ecological", "literacy", "children", "education", "curriculum"},
            {"consent", "parental", "dpdp", "minor", "minors", "child", "classroom", "photography", "photo", "photos", "safety", "rule"},
        ]

        def expand_fact_vocab(fact):
            base_text = " ".join([
                fact["programme"],
                fact["metric_label"],
                fact["metric_value"],
            ])
            toks = set(tokenize(base_text, drop_stopwords=True))
            expanded = set(toks)
            for grp in synonym_groups:
                if toks.intersection(grp):
                    expanded.update(grp)
            # Add programme sub-tokens
            for pt in tokenize(fact["programme"]):
                expanded.add(pt)
            return toks, expanded

        # Detect if query explicitly names Wild Seve or Wild Shaale
        mentions_seve = "seve" in raw_set
        mentions_shaale = "shaale" in raw_set

        scored = []
        for fact in approved_facts:
            # Guard 1: Programme mismatch -> never cross-contaminate Wild Seve vs Wild Shaale
            f_prog_toks = set(tokenize(fact["programme"]))
            if mentions_seve and "seve" not in f_prog_toks:
                continue
            if mentions_shaale and "shaale" not in f_prog_toks:
                continue

            # Guard 2: Explicit year in query must exist in fact text or source_date year
            fact_years = set(re.findall(r"\b(19\d{2}|20\d{2})\b", fact["metric_value"] + " " + (fact["source_date"] or "")))
            if query_years and not query_years.issubset(fact_years):
                continue

            direct_vocab, expanded_vocab = expand_fact_vocab(fact)
            # Exclude programme tokens from topic coverage so "Wild Seve xyz" doesn't match blindly
            prog_only = set(tokenize(fact["programme"])) | {"wild", "programme", "program"}
            topic_q_tokens = [t for t in q_tokens if t not in prog_only]

            # Count matched tokens
            matched_direct = [t for t in q_tokens if t in direct_vocab]
            matched_expanded = [t for t in q_tokens if t in expanded_vocab]

            if not matched_expanded:
                continue

            # Require at least one topic-level hit if user gave topic terms beyond the programme name
            if topic_q_tokens:
                topic_hits = [t for t in topic_q_tokens if t in expanded_vocab]
                if not topic_hits:
                    continue
                topic_coverage = len(topic_hits) / len(topic_q_tokens)
            else:
                # User literally asked just "Wild Seve" or "Wild Shaale" -> return all approved facts for that programme
                topic_coverage = 1.0

            overall_coverage = len(matched_expanded) / len(q_tokens)
            direct_bonus = 0.08 if matched_direct else 0.0
            prog_bonus = 0.07 if (mentions_seve or mentions_shaale) else 0.0
            label_toks = set(tokenize(fact["metric_label"], drop_stopwords=True))
            label_hits = len([t for t in topic_q_tokens if t in label_toks]) if topic_q_tokens else 0
            label_ratio = (label_hits / len(topic_q_tokens)) if topic_q_tokens else 0.0

            raw_score = 0.55 * topic_coverage + 0.35 * overall_coverage + direct_bonus + prog_bonus
            confidence = min(0.99, round(raw_score, 3))

            if confidence >= REFUSAL_THRESHOLD:
                scored.append((confidence, label_ratio, len(matched_direct), fact))

        complete_scored = [item for item in scored if not item[3].get("missing_evidence_fields")]
        incomplete_scored = [item for item in scored if item[3].get("missing_evidence_fields")]

        if not complete_scored and incomplete_scored:
            missing_list = sorted(
                {f for _, _, _, entry in incomplete_scored for f in entry["missing_evidence_fields"]}
            )
            return {
                "query": query_str,
                "role": role,
                "allowed_acl_tiers": list(allowed),
                "status": "REFUSED_MISSING_EVIDENCE",
                "refused": True,
                "confidence": 0.0,
                "refusal_threshold": REFUSAL_THRESHOLD,
                "answer": REFUSAL_MESSAGE,
                "missing_evidence_fields": missing_list,
                "refusal_reason": (
                    f"Required evidence is missing ({', '.join(missing_list)}). "
                    "Per TS3033 and R-07/R-09, facts without a recorded source document, "
                    "document date, and original link are refused rather than filling the gap."
                ),
                "results": [],
            }

        scored = complete_scored
        scored.sort(key=lambda x: (-x[0], -x[1], -x[2], x[3]["fact_id"]))

        if not scored:
            return {
                "query": query_str,
                "role": role,
                "allowed_acl_tiers": list(allowed),
                "status": "REFUSED_LOW_CONFIDENCE",
                "refused": True,
                "confidence": 0.0,
                "refusal_threshold": REFUSAL_THRESHOLD,
                "answer": REFUSAL_MESSAGE,
                "refusal_reason": (
                    f"No approved source met the {REFUSAL_THRESHOLD:.2f} (82%) calibrated grounding "
                    "threshold for this query. Per R-08/R-09, unapproved drafts and restricted files "
                    "are excluded and no figure is guessed."
                ),
                "results": [],
            }

        # Keep top matches within 0.08 of the best confidence (and prefer direct label matches when present)
        top_conf = scored[0][0]
        top_label_ratio = scored[0][1]
        cards = []
        for conf, lratio, _dcount, fact in scored:
            if top_conf - conf > 0.08:
                continue
            if top_label_ratio >= 0.5 and lratio < 0.25 and len(cards) >= 1:
                continue
            cards.append(
                {
                    "fact_id": fact["fact_id"],
                    "record_id": fact["record_id"],
                    "is_simulated": fact["is_simulated"],
                    "confidence": conf,
                    # Mandatory 3-part evidence block (TS3033)
                    "evidence": {
                        "source_document": fact["source_document"],
                        "document_date": fact["source_date"],
                        "original_link": fact["original_drive_url"],
                        "page_or_section": fact["page_or_section"],
                        "approval_status": fact["approval_status"],
                        "complete": True,
                    },
                    # Mandatory 6-field Data Card (TS3019 R-07)
                    "data_card": {
                        "1_metric_value": f"{fact['metric_label']}: {fact['metric_value']}",
                        "2_programme": fact["programme"],
                        "3_approved_source_document": fact["source_document"],
                        "4_page_or_section": fact["page_or_section"],
                        "5_source_date": fact["source_date"],
                        "6_original_link": {
                            "drive_url": fact["original_drive_url"],
                            "drive_link_state": fact["drive_link_state"],
                            "local_simulated_path": fact["local_simulated_path"],
                            "href": fact["original_drive_url"],
                            "display_status": fact["original_drive_url"],
                        },
                    },
                    "approval_status": fact["approval_status"],
                    "approval_detail": fact["approval_detail"],
                    "source_citation": fact["source_citation"],
                    "human_review_required": True,
                    "human_review_note": (
                        "R-10 Pre-Publication Gate: A CWS staff reviewer must open the linked source "
                        "and confirm approval currency before external use in a grant or press release."
                    ),
                }
            )

        cards = [c for c in cards if self._validate_returned_fact_card(c)]
        if not cards:
            return {
                "query": query_str,
                "role": role,
                "allowed_acl_tiers": list(allowed),
                "status": "REFUSED_MISSING_EVIDENCE",
                "refused": True,
                "confidence": 0.0,
                "refusal_threshold": REFUSAL_THRESHOLD,
                "answer": REFUSAL_MESSAGE,
                "missing_evidence_fields": ["evidence_validation_failed"],
                "refusal_reason": (
                    "Returned fact failed post-condition evidence validation "
                    "(source document, ISO document date, and original https:// link required)."
                ),
                "results": [],
            }

        return {
            "query": query_str,
            "role": role,
            "allowed_acl_tiers": list(allowed),
            "status": "SUPPORTED_APPROVED",
            "refused": False,
            "confidence": top_conf,
            "refusal_threshold": REFUSAL_THRESHOLD,
            "result_count": len(cards),
            "results": cards,
        }


# ----------------------------------------------------------------------
# Web UI HTML (Single-File, Accessible, Editorial CWS Prototype)
# ----------------------------------------------------------------------
UI_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>CWS Search Prototype — Find Anything CWS Has (Team X)</title>
<style>
  :root {
    --bg: #f6f7f4;
    --surface: #ffffff;
    --surface-muted: #f0f3ee;
    --border: #d5ddd2;
    --ink: #16221b;
    --ink-muted: #4b5d52;
    --brand: #1b4d3e;
    --brand-dark: #12362b;
    --accent: #1e4e8c;
    --tier3-bg: #dcfce7;
    --tier3-border: #15803d;
    --tier3-ink: #14532d;
    --tier2-bg: #fef3c7;
    --tier2-border: #b45309;
    --tier2-ink: #78350f;
    --tier1-bg: #fee2e2;
    --tier1-border: #b91c1c;
    --tier1-ink: #7f1d1d;
    --sim-bg: #ede9fe;
    --sim-ink: #5b21b6;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    background: var(--bg);
    color: var(--ink);
    line-height: 1.45;
    font-size: 14px;
  }
  .sim-bar {
    background: #78350f;
    color: #fffbeb;
    padding: 8px 20px;
    font-size: 12.5px;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: 8px;
  }
  .sim-bar strong { color: #fde68a; }
  header.topbar {
    background: var(--brand);
    color: #ffffff;
    padding: 16px 24px;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 16px;
    border-bottom: 3px solid var(--brand-dark);
  }
  header.topbar h1 {
    margin: 0;
    font-size: 20px;
    letter-spacing: -0.2px;
  }
  header.topbar .sub {
    margin: 2px 0 0 0;
    font-size: 12.5px;
    color: #d1fae5;
  }
  .role-box {
    display: flex;
    align-items: center;
    gap: 8px;
    background: rgba(255,255,255,0.12);
    padding: 8px 12px;
    border-radius: 8px;
    border: 1px solid rgba(255,255,255,0.22);
  }
  .role-box label {
    font-size: 12px;
    font-weight: 600;
    color: #ecfdf5;
    white-space: nowrap;
  }
  .role-box select {
    padding: 5px 8px;
    border-radius: 5px;
    border: 1px solid #a7f3d0;
    background: #ffffff;
    color: var(--ink);
    font-size: 12.5px;
    font-weight: 600;
  }
  .container {
    max-width: 1280px;
    margin: 0 auto;
    padding: 18px 22px 40px 22px;
  }
  .tabs {
    display: flex;
    gap: 8px;
    margin-bottom: 16px;
    border-bottom: 2px solid var(--border);
    padding-bottom: 0;
  }
  .tab-btn {
    border: 1px solid var(--border);
    border-bottom: none;
    background: var(--surface-muted);
    color: var(--ink-muted);
    padding: 10px 18px;
    font-size: 14px;
    font-weight: 700;
    border-radius: 8px 8px 0 0;
    cursor: pointer;
  }
  .tab-btn.active {
    background: var(--surface);
    color: var(--brand);
    border-color: var(--brand);
    box-shadow: 0 2px 0 var(--surface);
  }
  .panel { display: none; }
  .panel.active { display: block; }
  .status-strip {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    margin-bottom: 14px;
  }
  .kpi {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 12.5px;
  }
  .kpi strong { color: var(--brand); font-size: 14px; }
  .layout {
    display: grid;
    grid-template-columns: 270px 1fr;
    gap: 18px;
    align-items: start;
  }
  @media (max-width: 900px) {
    .layout { grid-template-columns: 1fr; }
  }
  .sidebar {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px;
  }
  .sidebar h2 {
    margin: 0 0 6px 0;
    font-size: 14.5px;
    color: var(--brand);
  }
  .sidebar .hint {
    font-size: 11.5px;
    color: var(--ink-muted);
    margin: 0 0 12px 0;
  }
  .filter-group {
    margin-bottom: 10px;
  }
  .filter-group label {
    display: block;
    font-size: 11.5px;
    font-weight: 700;
    color: var(--ink);
    margin-bottom: 3px;
  }
  .filter-group select {
    width: 100%;
    padding: 6px 8px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: #ffffff;
    font-size: 12.5px;
  }
  .btn-secondary {
    width: 100%;
    padding: 7px 10px;
    border: 1px solid var(--border);
    background: var(--surface-muted);
    color: var(--ink);
    border-radius: 6px;
    font-weight: 600;
    cursor: pointer;
    margin-top: 6px;
  }
  .unavailable-box {
    margin-top: 14px;
    padding-top: 10px;
    border-top: 1px dashed var(--border);
    font-size: 11.5px;
    color: var(--ink-muted);
  }
  .unavailable-box summary {
    font-weight: 700;
    color: var(--ink);
    cursor: pointer;
  }
  .unavailable-box ul {
    margin: 6px 0 0 0;
    padding-left: 16px;
  }
  .search-bar {
    display: flex;
    gap: 8px;
    margin-bottom: 12px;
  }
  .search-bar input {
    flex: 1;
    padding: 10px 14px;
    border: 1.5px solid var(--brand);
    border-radius: 8px;
    font-size: 14px;
    background: #ffffff;
  }
  .search-bar button {
    padding: 10px 18px;
    border: none;
    border-radius: 8px;
    background: var(--brand);
    color: #ffffff;
    font-weight: 700;
    cursor: pointer;
    font-size: 14px;
  }
  .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 14px;
    align-items: center;
  }
  .chips span.chip-lbl { font-size: 12px; color: var(--ink-muted); font-weight: 600; }
  .chip {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 4px 10px;
    font-size: 12px;
    cursor: pointer;
    color: var(--ink);
  }
  .chip:hover { border-color: var(--brand); background: #ecfdf5; }
  .results-meta {
    font-size: 12.5px;
    color: var(--ink-muted);
    margin-bottom: 10px;
    display: flex;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
  }
  .cards-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(390px, 1fr));
    gap: 14px;
  }
  .img-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    overflow: hidden;
    display: flex;
    flex-direction: column;
  }
  .img-card.tier1 { border-top: 4px solid var(--tier1-border); }
  .img-card.tier2 { border-top: 4px solid var(--tier2-border); }
  .img-card.tier3 { border-top: 4px solid var(--tier3-border); }
  .card-media {
    background: #0f172a;
    height: 170px;
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
  }
  .card-media img {
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
  }
  .pill {
    display: inline-block;
    padding: 2px 7px;
    border-radius: 4px;
    font-size: 10.5px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.25px;
  }
  .pill-sim { background: var(--sim-bg); color: var(--sim-ink); border: 1px solid #c4b5fd; }
  .pill-acl { background: #e0f2fe; color: #075985; border: 1px solid #7dd3fc; }
  .pill-present { background: #dcfce7; color: #166534; }
  .pill-missing { background: #fee2e2; color: #991b1b; }
  .pill-unclear { background: #fef3c7; color: #92400e; }
  .pill-na { background: #f1f5f9; color: #475569; }
  .card-body { padding: 12px 14px; flex: 1; display: flex; flex-direction: column; gap: 8px; }
  .card-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
  .card-title { font-weight: 700; font-size: 13.5px; word-break: break-all; margin: 0; }
  .rights-banner {
    padding: 8px 10px;
    border-radius: 6px;
    font-size: 12px;
  }
  .rights-banner.tier3 { background: var(--tier3-bg); border: 1px solid var(--tier3-border); color: var(--tier3-ink); }
  .rights-banner.tier2 { background: var(--tier2-bg); border: 1px solid var(--tier2-border); color: var(--tier2-ink); }
  .rights-banner.tier1 { background: var(--tier1-bg); border: 1px solid var(--tier1-border); color: var(--tier1-ink); }
  .rights-banner strong { display: block; font-size: 12.2px; margin-bottom: 2px; }
  .source-box {
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 7px 9px;
    font-size: 11.8px;
  }
  .source-box a { color: var(--accent); font-weight: 700; word-break: break-all; }
  .meta-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 11.8px;
  }
  .meta-table td {
    padding: 3px 4px;
    border-bottom: 1px solid #eef2f6;
    vertical-align: top;
  }
  .meta-table td:first-child { width: 34%; font-weight: 600; color: var(--ink-muted); }
  .advisory {
    background: #fffbeb;
    border: 1px solid #fcd34d;
    border-radius: 6px;
    padding: 6px 8px;
    font-size: 11.3px;
    color: #78350f;
  }
  .card-actions {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    margin-top: auto;
    padding-top: 6px;
    border-top: 1px solid #eef2f6;
  }
  .btn-export-blocked {
    background: #fee2e2;
    color: #991b1b;
    border: 1px solid #fca5a5;
    padding: 5px 10px;
    border-radius: 5px;
    font-size: 11.5px;
    font-weight: 700;
    cursor: not-allowed;
  }
  .btn-export-ok {
    background: #ecfdf5;
    color: #166534;
    border: 1px solid #86efac;
    padding: 5px 10px;
    border-radius: 5px;
    font-size: 11.5px;
    font-weight: 700;
  }
  .empty-box {
    background: var(--surface);
    border: 1.5px dashed var(--border);
    border-radius: 10px;
    padding: 28px;
    text-align: center;
    color: var(--ink-muted);
  }
  /* Fact Search Styles */
  .fact-registry {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 14px;
    margin-bottom: 14px;
  }
  .fact-registry h3 { margin: 0 0 6px 0; font-size: 14px; color: var(--brand); }
  .source-pills { display: flex; flex-wrap: wrap; gap: 8px; }
  .data-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-left: 5px solid var(--tier3-border);
    border-radius: 10px;
    padding: 14px 16px;
    margin-bottom: 12px;
  }
  .data-card h3 { margin: 0 0 8px 0; font-size: 15.5px; color: var(--brand); }
  .dc-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 8px 12px;
    margin-bottom: 10px;
    font-size: 12.2px;
  }
  .dc-field { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 7px 9px; overflow-wrap: anywhere; word-break: break-word; }
  .dc-field code, .dc-field a { overflow-wrap: anywhere; word-break: break-all; }
  .dc-field .lbl { font-size: 10.8px; font-weight: 700; text-transform: uppercase; color: var(--ink-muted); display: block; margin-bottom: 2px; }
  .refusal-card {
    background: #fef2f2;
    border: 1.5px solid #dc2626;
    border-left: 6px solid #dc2626;
    border-radius: 10px;
    padding: 16px 18px;
    color: #7f1d1d;
  }
  .refusal-card h3 { margin: 0 0 6px 0; font-size: 16px; }
  .human-gate-bar {
    background: #eff6ff;
    border: 1px solid #93c5fd;
    color: #1e3a8a;
    border-radius: 6px;
    padding: 7px 10px;
    font-size: 12px;
  }
</style>
</head>
<body>
  <div class="sim-bar">
    <span><strong>[SIMULATED PRACTICE SAMPLE — NOT LIVE CWS DRIVE]</strong> Read-only overlay over <code>simulated_sample/sample_index.db</code>. Originals stay untouched in place; zero fabricated CWS live Drive URLs.</span>
    <span>Team X (ID: 89) · Milestone 4 (<code>T89M4</code>)</span>
  </div>
  <header class="topbar">
    <div>
      <h1>Find Anything CWS Has — Search Prototype</h1>
      <p class="sub">Centre for Wildlife Studies · Read-Only Google Drive Overlay Prototype (Images + Sourced Approved Facts)</p>
    </div>
    <div class="role-box">
      <label for="roleSelect">Simulated Drive OAuth Role (R-02):</label>
      <select id="roleSelect">
        <option value="standard_outreach">Standard Media &amp; Outreach (standard_team)</option>
        <option value="research_staff">Research Staff (+ restricted_research)</option>
        <option value="executive">Executive Directorate (all tiers)</option>
      </select>
    </div>
  </header>

  <main class="container">
    <div class="status-strip" id="statusStrip"></div>

    <div class="tabs" role="tablist">
      <button class="tab-btn active" id="tabImagesBtn" data-tab="images" role="tab">1. Image Search (TS3027–TS3029)</button>
      <button class="tab-btn" id="tabFactsBtn" data-tab="facts" role="tab">2. Sourced Fact Search (TS3031–TS3033)</button>
    </div>

    <!-- TAB 1: IMAGE SEARCH -->
    <section class="panel active" id="panel-images">
      <div class="layout">
        <aside class="sidebar">
          <h2>Available Sample Filters</h2>
          <p class="hint">Built strictly from fields actually recorded in <code>sample_index.db</code> for your authorized ACL tier.</p>
          <div id="filtersContainer"></div>
          <button class="btn-secondary" id="clearFiltersBtn" type="button">Reset Search &amp; Filters</button>
          <details class="unavailable-box" open>
            <summary>Unavailable / Not-Assumed Fields</summary>
            <ul id="unavailableFieldsList"></ul>
          </details>
        </aside>

        <div>
          <form class="search-bar" id="imageSearchForm">
            <input id="imageQueryInput" type="search" placeholder="Search images with plain words (e.g. Asian Elephant, Bandipur, Kodagu classroom, Gaur, IMG_4471)..." aria-label="Plain-word image search">
            <button type="submit">Search Images</button>
          </form>
          <div class="chips">
            <span class="chip-lbl">Try queries:</span>
            <button type="button" class="chip img-chip" data-q="">All Authorized Images</button>
            <button type="button" class="chip img-chip" data-q="Asian Elephant Bandipur">Asian Elephant Bandipur</button>
            <button type="button" class="chip img-chip" data-q="Kodagu classroom">Kodagu classroom</button>
            <button type="button" class="chip img-chip" data-q="Gaur">Gaur (missing rights)</button>
            <button type="button" class="chip img-chip" data-q="Bengal Tiger">Bengal Tiger (ACL test)</button>
            <button type="button" class="chip img-chip" data-q="snow leopard">snow leopard (no match)</button>
          </div>
          <div class="results-meta" id="imageResultsMeta"></div>
          <div id="imageResultsContainer"></div>
        </div>
      </div>
    </section>

    <!-- TAB 2: SOURCED FACT SEARCH -->
    <section class="panel" id="panel-facts">
      <div class="fact-registry" id="factRegistryBox"></div>

      <form class="search-bar" id="factSearchForm">
        <input id="factQueryInput" type="search" placeholder="Ask a factual question grounded in approved CWS sample docs (e.g. Wild Seve compensation claims, Wild Shaale schools)..." aria-label="Sourced fact search">
        <button type="submit">Search Approved Facts</button>
      </form>
      <div class="chips">
        <span class="chip-lbl">Try queries:</span>
        <button type="button" class="chip fact-chip" data-q="How many Wild Seve compensation claims?">Wild Seve claims (Approved)</button>
        <button type="button" class="chip fact-chip" data-q="How many rural schools in Wild Shaale?">Wild Shaale schools (Approved)</button>
        <button type="button" class="chip fact-chip" data-q="Wild Seve families and settlements">Wild Seve families (Approved)</button>
        <button type="button" class="chip fact-chip" data-q="How many Wild Shaale students?">Wild Shaale students (Unsupported Metric → Refuse)</button>
        <button type="button" class="chip fact-chip" data-q="Wild Surakshe outreach summary">Wild Surakshe (Unapproved Draft → Refuse)</button>
        <button type="button" class="chip fact-chip" data-q="Executive internal administration memo">Internal Admin (Restricted → Refuse)</button>
        <button type="button" class="chip fact-chip" data-q="How many Wild Seve claims in 2026?">2026 claims (Unsupported Year → Refuse)</button>
      </div>
      <div id="factResultsContainer"></div>
    </section>
  </main>

<script>
const state = {
  role: "standard_outreach",
  imageQuery: "",
  filters: {},
  factQuery: "",
};

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({
    "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"
  }[c]));
}

async function fetchJSON(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

async function loadSummaryAndFilters() {
  const [summary, fdata, sources] = await Promise.all([
    fetchJSON(`/api/summary?role=${encodeURIComponent(state.role)}`),
    fetchJSON(`/api/filters?role=${encodeURIComponent(state.role)}`),
    fetchJSON(`/api/facts/sources?role=${encodeURIComponent(state.role)}`),
  ]);

  document.getElementById("statusStrip").innerHTML = `
    <div class="kpi"><strong>${summary.visible_images_count}</strong> / ${summary.total_index_images_count} Images Authorized for Role</div>
    <div class="kpi"><strong>${summary.visible_approved_fact_docs_count}</strong> Approved Fact Sources Active</div>
    <div class="kpi">ACL Tiers: <code>${esc(summary.allowed_acl_tiers.join(", "))}</code></div>
    <div class="kpi">Refusal Threshold: <strong>&ge; ${Math.round(summary.refusal_threshold * 100)}%</strong> (R-09)</div>
    <div class="kpi">Drive Storage: <strong>Read-Only / Non-Destructive</strong> (R-01)</div>
  `;

  // Render dynamic filters strictly from present DB fields
  const fbox = document.getElementById("filtersContainer");
  fbox.innerHTML = fdata.available_filters.map(f => {
    const cur = state.filters[f.field] || "";
    const opts = [`<option value="">All (${f.recorded_value_count} recorded${f.missing_or_unclear_count ? `, ${f.missing_or_unclear_count} missing/unclear` : ""})</option>`]
      .concat(f.options.map(o => `<option value="${esc(o.value)}" ${cur === o.value ? "selected" : ""}>${esc(o.label)} (${o.count})</option>`))
      .join("");
    return `<div class="filter-group">
      <label for="flt_${esc(f.field)}">${esc(f.label)}</label>
      <select id="flt_${esc(f.field)}" data-field="${esc(f.field)}">${opts}</select>
    </div>`;
  }).join("");

  fbox.querySelectorAll("select").forEach(sel => {
    sel.addEventListener("change", () => {
      if (sel.value) state.filters[sel.dataset.field] = sel.value;
      else delete state.filters[sel.dataset.field];
      runImageSearch();
    });
  });

  document.getElementById("unavailableFieldsList").innerHTML = fdata.unavailable_fields
    .map(u => `<li><code>${esc(u.field)}</code> — ${esc(u.reason)}</li>`)
    .join("");

  // Render Approved Fact Source Registry (TS3031)
  const regHtml = `
    <h3>Approved Fact Sources Active for Current Role (${sources.approved_count} Selected · Unapproved/Restricted Excluded)</h3>
    <div class="source-pills">
      ${sources.approved_sources.map(s => `
        <span class="pill pill-present">${esc(s.record_id)}: ${esc(s.source_document)} (${esc(s.programme)} · Date: ${esc(s.source_date)})</span>
      `).join("")}
      ${sources.excluded_visible_sources.map(s => `
        <span class="pill pill-missing">EXCLUDED — ${esc(s.record_id)}: ${esc(s.source_document)} (${esc(s.exclusion_reason)})</span>
      `).join("")}
    </div>
  `;
  document.getElementById("factRegistryBox").innerHTML = regHtml;
}

function stateBadge(st) {
  const cls = st === "PRESENT" ? "pill-present" : st === "MISSING" ? "pill-missing" : st === "UNCLEAR" ? "pill-unclear" : "pill-na";
  return `<span class="pill ${cls}">${esc(st)}</span>`;
}

async function runImageSearch() {
  const params = new URLSearchParams({ role: state.role, q: state.imageQuery });
  for (const [k, v] of Object.entries(state.filters)) {
    if (v) params.set(`filter_${k}`, v);
  }
  const data = await fetchJSON(`/api/images/search?${params.toString()}`);

  const activeFilters = Object.entries(data.filters_applied).map(([k, v]) => `${k}=${v}`).join(", ");
  document.getElementById("imageResultsMeta").innerHTML = `
    <span>Showing <strong>${data.result_count}</strong> of <strong>${data.total_authorized_images}</strong> authorized sample images${data.query ? ` for <code>${esc(data.query)}</code>` : ""}${activeFilters ? ` · Filters: <code>${esc(activeFilters)}</code>` : ""}</span>
    <span>Role ACL: <code>${esc(data.allowed_acl_tiers.join(", "))}</code></span>
  `;

  const box = document.getElementById("imageResultsContainer");
  if (!data.results.length) {
    box.innerHTML = `<div class="empty-box"><strong>No matching authorized images found.</strong><p>${esc(data.no_match_message)}</p></div>`;
    return;
  }

  box.innerHTML = `<div class="cards-grid">${data.results.map(c => {
    const r = c.rights;
    const m = c.metadata;
    const renderMetaRow = (label, obj) => {
      const val = obj.value ? esc(obj.value) : `<em>${esc(obj.note || "Not recorded")}</em>`;
      return `<tr><td>${label}</td><td>${val} ${stateBadge(obj.state)}</td></tr>`;
    };
    return `<article class="img-card ${esc(r.clearance_level)}">
      <div class="card-media">
        <img src="${esc(c.preview_url)}" alt="${esc(c.filename)}" loading="lazy">
      </div>
      <div class="card-body">
        <div class="card-head">
          <h3 class="card-title">${esc(c.record_id)} · ${esc(c.filename)}</h3>
          <div>
            ${c.is_simulated ? '<span class="pill pill-sim">[SIMULATED]</span>' : ''}
            <span class="pill pill-acl">${esc(c.acl_tier)}</span>
          </div>
        </div>

        <div class="rights-banner ${esc(r.clearance_level)}">
          <strong>${esc(r.clearance_label)}</strong>
          <div>${esc(r.rights_explanation)}</div>
          ${r.attribution_string ? `<div style="margin-top:4px;"><strong>Attribution:</strong> <code>${esc(r.attribution_string)}</code></div>` : ""}
        </div>

        <div class="source-box">
          <div><strong>Original Item Link (R-01):</strong> <a href="${esc(c.source_link.href)}" target="_blank" rel="noopener">${esc(c.source_link.action_label || "Open Original Item")}: ${esc(c.source_link.display_text)} &#8599;</a></div>
          <div style="color:#4b5d52; margin-top:2px;">${esc(c.source_link.drive_status)}</div>
        </div>

        <table class="meta-table">
          ${renderMetaRow("Programme", m.programme)}
          ${renderMetaRow("Species", m.species)}
          ${renderMetaRow("Location", m.location)}
          ${renderMetaRow("Capture Date", m.capture_date)}
          ${renderMetaRow("Photographer", m.photographer)}
          ${renderMetaRow("Asset Type", m.asset_type)}
          <tr><td>Minor Consent</td><td>${esc(r.minor_consent_status)} ${r.minor_consent_note ? `<span style="color:#4b5d52;">— ${esc(r.minor_consent_note)}</span>` : ""}</td></tr>
          <tr><td>Folder</td><td><code>${esc(c.folder_name)}</code></td></tr>
          ${c.matched_fields.length ? `<tr><td>Matched Fields</td><td><code>${esc(c.matched_fields.join(", "))}</code></td></tr>` : ""}
        </table>

        ${c.auto_tag_review.needs_human_review ? `<div class="advisory"><strong>Auto-Tag Review Flag (R-06):</strong> ${esc(c.auto_tag_review.advisory)}</div>` : ""}

        <div class="card-actions">
          <span style="font-size:11px; color:#4b5d52;">${esc(r.human_check_note)}</span>
          ${r.cleared_for_external
            ? `<span class="btn-export-ok">Cleared (Human Check Required)</span>`
            : `<button class="btn-export-blocked" type="button" disabled>External Export Blocked</button>`
          }
        </div>
      </div>
    </article>`;
  }).join("")}</div>`;
}

async function runFactSearch() {
  const params = new URLSearchParams({ role: state.role, q: state.factQuery });
  const data = await fetchJSON(`/api/facts/search?${params.toString()}`);
  const box = document.getElementById("factResultsContainer");

  if (data.status === "EMPTY_QUERY") {
    box.innerHTML = `<div class="empty-box">${esc(data.message)}</div>`;
    return;
  }

  if (data.refused) {
    const missingHtml = (data.missing_evidence_fields && data.missing_evidence_fields.length)
      ? `<p style="margin:6px 0;"><strong>Missing required evidence:</strong> <code>${esc(data.missing_evidence_fields.join(", "))}</code></p>`
      : "";
    box.innerHTML = `
      <div class="refusal-card">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:4px;">
          <h3 style="margin:0;">${esc(data.answer)}</h3>
          <span class="pill pill-missing">${esc(data.status)}</span>
        </div>
        ${missingHtml}
        <p style="margin:4px 0;"><strong>Calibrated Refusal Gate Triggered (TS3033 · R-08 / R-09):</strong> ${esc(data.refusal_reason)}</p>
        <p style="margin:4px 0; font-size:12px;">Query: <code>${esc(data.query)}</code> · Confidence: <code>${data.confidence}</code> (threshold: <code>${data.refusal_threshold}</code>)</p>
      </div>
    `;
    return;
  }

  box.innerHTML = data.results.map(item => {
    const ev = item.evidence || {};
    const dc = item.data_card || {};
    const hasAllEvidence = Boolean(
      ev.source_document &&
      /^\\d{4}-\\d{2}-\\d{2}$/.test(ev.document_date || "") &&
      /^https:\\/\\/[^\\s/$.?#].[^\\s]*$/.test(ev.original_link || "")
    );
    if (!hasAllEvidence) {
      return `
        <div class="refusal-card">
          <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:4px;">
            <h3 style="margin:0;">I do not know — no approved source supports this answer.</h3>
            <span class="pill pill-missing">REFUSED_MISSING_EVIDENCE</span>
          </div>
          <p style="margin:4px 0;">Client-side evidence guard blocked an incomplete fact card (source document, ISO date, and original https:// link required).</p>
        </div>
      `;
    }
    return `
      <article class="data-card">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:6px;">
          <h3>${esc(dc["1_metric_value"])}</h3>
          <div>
            ${item.is_simulated ? '<span class="pill pill-sim">[SIMULATED]</span>' : ''}
            <span class="pill pill-present">EVIDENCE VERIFIED: DOC · DATE · LINK</span>
            <span class="pill pill-present">APPROVED · Confidence ${(item.confidence * 100).toFixed(0)}%</span>
          </div>
        </div>
        <div class="dc-grid">
          <div class="dc-field"><span class="lbl">1. Metric Value</span>${esc(dc["1_metric_value"])}</div>
          <div class="dc-field"><span class="lbl">2. Programme</span>${esc(dc["2_programme"])}</div>
          <div class="dc-field"><span class="lbl">3. Approved Source Document</span><code>${esc(ev.source_document)}</code></div>
          <div class="dc-field"><span class="lbl">4. Page / Section</span>${esc(ev.page_or_section || dc["4_page_or_section"])}</div>
          <div class="dc-field"><span class="lbl">5. Source Date &amp; Approval</span>${esc(ev.document_date)} · ${esc(item.approval_detail)}</div>
          <div class="dc-field"><span class="lbl">6. Original Source Link (R-01)</span><a href="${esc(ev.original_link)}" target="_blank" rel="noopener">Open Original Document &#8599;</a><div style="font-size:11px; color:#4b5d52; margin-top:2px; word-break:break-all;">${esc(ev.original_link)}</div></div>
        </div>
        <div class="human-gate-bar"><strong>Mandatory Human Check (R-10):</strong> ${esc(item.human_review_note)}</div>
      </article>
    `;
  }).join("");
}

// Event bindings
document.getElementById("roleSelect").addEventListener("change", async (e) => {
  state.role = e.target.value;
  state.filters = {};
  await loadSummaryAndFilters();
  await runImageSearch();
  if (state.factQuery) await runFactSearch();
});

document.querySelectorAll(".tab-btn").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
    document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`panel-${btn.dataset.tab}`).classList.add("active");
  });
});

document.getElementById("imageSearchForm").addEventListener("submit", (e) => {
  e.preventDefault();
  state.imageQuery = document.getElementById("imageQueryInput").value;
  runImageSearch();
});

document.getElementById("clearFiltersBtn").addEventListener("click", async () => {
  state.imageQuery = "";
  state.filters = {};
  document.getElementById("imageQueryInput").value = "";
  await loadSummaryAndFilters();
  await runImageSearch();
});

document.querySelectorAll(".img-chip").forEach(ch => {
  ch.addEventListener("click", () => {
    state.imageQuery = ch.dataset.q;
    document.getElementById("imageQueryInput").value = ch.dataset.q;
    runImageSearch();
  });
});

document.getElementById("factSearchForm").addEventListener("submit", (e) => {
  e.preventDefault();
  state.factQuery = document.getElementById("factQueryInput").value;
  runFactSearch();
});

document.querySelectorAll(".fact-chip").forEach(ch => {
  ch.addEventListener("click", () => {
    state.factQuery = ch.dataset.q;
    document.getElementById("factQueryInput").value = ch.dataset.q;
    runFactSearch();
  });
});

// Support URL query params for reproducible screenshots / deep links (?tab=facts&q=...&role=...)
(async function init() {
  const sp = new URLSearchParams(window.location.search);
  if (sp.get("role")) {
    state.role = sp.get("role");
    document.getElementById("roleSelect").value = state.role;
  }
  await loadSummaryAndFilters();
  if (sp.get("tab") === "facts") {
    document.getElementById("tabFactsBtn").click();
    if (sp.get("q")) {
      state.factQuery = sp.get("q");
      document.getElementById("factQueryInput").value = state.factQuery;
    }
    await runFactSearch();
  } else {
    if (sp.get("q")) {
      state.imageQuery = sp.get("q");
      document.getElementById("imageQueryInput").value = state.imageQuery;
    }
    for (const [k, v] of sp.entries()) {
      if (k.startsWith("filter_") && v) {
        const fk = k.slice("filter_".length);
        state.filters[fk] = v;
        const sel = document.getElementById(`flt_${fk}`);
        if (sel) sel.value = v;
      }
    }
    await runImageSearch();
  }
})();
</script>
</body>
</html>
"""


def make_handler(engine):
    sample_root_abs = os.path.abspath(os.path.join(engine.base_dir, "simulated_sample"))

    class PrototypeHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Keep server stdout clean during automated tests
            pass

        def _send_json(self, payload, status=200):
            body = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, html_str, status=200):
            body = html_str.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            role = (qs.get("role") or ["standard_outreach"])[0]

            try:
                if parsed.path in ("/", "/index.html"):
                    return self._send_html(UI_HTML)

                if parsed.path == "/api/summary":
                    return self._send_json(engine.get_index_summary(role=role))

                if parsed.path == "/api/filters":
                    return self._send_json(engine.get_available_image_filters(role=role))

                if parsed.path == "/api/images/search":
                    q = (qs.get("q") or [""])[0]
                    filters = {}
                    for k, vals in qs.items():
                        if k.startswith("filter_") and vals:
                            filters[k[len("filter_"):]] = vals[0]
                    return self._send_json(engine.search_images(query=q, filters=filters, role=role))

                if parsed.path == "/api/facts/sources":
                    return self._send_json(engine.get_fact_sources(role=role, include_excluded_audit=False))

                if parsed.path == "/api/facts/search":
                    q = (qs.get("q") or [""])[0]
                    return self._send_json(engine.search_facts(query=q, role=role))

                if parsed.path.startswith("/files/"):
                    allowed = validate_role(role)
                    rel = urllib.parse.unquote(parsed.path[len("/files/"):]).lstrip("/")
                    full = os.path.abspath(os.path.join(engine.base_dir, rel))
                    # Strict path-traversal guard: only serve files inside simulated_sample/
                    if not (full == sample_root_abs or full.startswith(sample_root_abs + os.sep)):
                        return self._send_json({"error": "Forbidden path"}, status=403)
                    # Enforce ACL boundary on direct file access (R-02 fail-closed)
                    norm_rel = os.path.relpath(full, engine.base_dir).replace(os.sep, "/")
                    with engine._connect() as conn:
                        row = conn.execute(
                            "SELECT acl_tier FROM index_records WHERE local_simulated_path = ?",
                            (norm_rel,),
                        ).fetchone()
                    if row is None or row["acl_tier"] not in allowed:
                        return self._send_json(
                            {"error": "Forbidden: caller role lacks Drive ACL permission for this file (R-02)."},
                            status=403,
                        )
                    if not os.path.isfile(full):
                        return self._send_json({"error": "File not found"}, status=404)
                    ctype, _ = mimetypes.guess_type(full)
                    if full.endswith(".md"):
                        ctype = "text/plain; charset=utf-8"
                    with open(full, "rb") as f:
                        blob = f.read()
                    self.send_response(200)
                    self.send_header("Content-Type", ctype or "application/octet-stream")
                    self.send_header("Content-Length", str(len(blob)))
                    self.end_headers()
                    self.wfile.write(blob)
                    return

                return self._send_json({"error": "Not found"}, status=404)
            except ValueError as e:
                return self._send_json({"error": str(e)}, status=400)
            except Exception as e:
                return self._send_json({"error": f"Internal error: {e}"}, status=500)

    return PrototypeHandler


def run_server(engine, host="127.0.0.1", port=8765):
    socketserver.TCPServer.allow_reuse_address = True
    handler = make_handler(engine)
    with socketserver.TCPServer((host, port), handler) as httpd:
        print(f"CWS Search Prototype running at http://{host}:{port}/ (Ctrl+C to stop)")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down CWS Search Prototype.")


def main():
    parser = argparse.ArgumentParser(
        description="Team X CWS Search Prototype (Read-only overlay on simulated_sample/sample_index.db)"
    )
    parser.add_argument("--db", default=DEFAULT_DB_PATH, help="Path to sample_index.db")
    parser.add_argument("--role", default="standard_outreach", choices=sorted(ROLE_ALLOWED_ACLS.keys()))
    parser.add_argument("--serve", action="store_true", help="Start local web server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--list-filters", action="store_true", help="Print available image filters for role")
    parser.add_argument("--search-images", metavar="QUERY", help="Run plain-word image search")
    parser.add_argument(
        "--filter",
        action="append",
        default=[],
        help="Image filter in key=value form (repeatable, e.g. --filter location=Bandipur)",
    )
    parser.add_argument("--list-fact-sources", action="store_true", help="Print approved fact sources for role")
    parser.add_argument("--search-facts", metavar="QUERY", help="Run grounded fact search")
    parser.add_argument("--json", action="store_true", help="Emit raw JSON output")
    args = parser.parse_args()

    engine = CWSSearchEngine(db_path=args.db)

    if args.serve:
        run_server(engine, host=args.host, port=args.port)
        return

    if args.list_filters:
        res = engine.get_available_image_filters(role=args.role)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    if args.list_fact_sources:
        res = engine.get_fact_sources(role=args.role, include_excluded_audit=False)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    if args.search_images is not None:
        flts = {}
        for item in args.filter:
            if "=" in item:
                k, v = item.split("=", 1)
                flts[k.strip()] = v.strip()
        res = engine.search_images(query=args.search_images, filters=flts, role=args.role)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"Image Search [{args.role}] q={args.search_images!r} filters={flts} -> {res['result_count']} result(s)")
            for r in res["results"]:
                print(
                    f"  - {r['record_id']} | {r['filename']} | {r['rights']['usage_rights_tier']} "
                    f"| cleared={r['rights']['cleared_for_external']} | link={r['source_link']['display_text']}"
                )
        return

    if args.search_facts is not None:
        res = engine.search_facts(query=args.search_facts, role=args.role)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"Fact Search [{args.role}] q={args.search_facts!r} -> {res['status']}")
            if res.get("refused"):
                print(f"  REFUSED: {res['answer']}")
                if res.get("missing_evidence_fields"):
                    print(f"  Missing: {', '.join(res['missing_evidence_fields'])}")
                print(f"  Reason:  {res.get('refusal_reason')}")
            else:
                for c in res["results"]:
                    dc = c["data_card"]
                    ev = c["evidence"]
                    print(f"  - [{c['confidence']:.2f}] {dc['1_metric_value']}")
                    print(f"    Source Document: {ev['source_document']} | Document Date: {ev['document_date']} | Section: {ev['page_or_section']}")
                    print(f"    Original Link:   {ev['original_link']}")
        return

    # Default: print summary & usage
    print(json.dumps(engine.get_index_summary(role=args.role), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
