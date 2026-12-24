#!/usr/bin/env python3
"""Automated Evidence Display & Unknown Handling Verification Suite (TS3033).

Verifies:
  - EVD-01..EVD-05: Every returned approved fact carries all 3 mandatory evidence
    fields (source document, document date, clickable original Drive link) in both
    `evidence` and `data_card`.
  - EVD-06..EVD-08, EVD-17..EVD-18: Isolated missing/invalid-evidence fail-closed tests
    on temporary DB copies (never mutates simulated_sample/sample_index.db):
      * Missing `source_date`                -> REFUSED_MISSING_EVIDENCE ("I do not know")
      * Missing `source_document`            -> REFUSED_MISSING_EVIDENCE ("I do not know")
      * Missing `original_link`              -> REFUSED_MISSING_EVIDENCE ("I do not know")
      * Invalid non-ISO `source_date='TBD'`  -> REFUSED_MISSING_EVIDENCE ("I do not know")
      * Invalid local-path `original_link`   -> REFUSED_MISSING_EVIDENCE ("I do not know")
  - EVD-09..EVD-14: Unsupported / unknown queries (including former "Wild Shaale
    students" synonym gap-filling bug, payout in rupees, unsupported reserve,
    unsupported year 2026, unapproved draft SIM-11, restricted memo SIM-12 across
    both standard_outreach and executive roles) strictly return REFUSAL_MESSAGE.
  - EVD-15..EVD-16: Live HTTP `/api/facts/search` verification on both the real
    DB and an isolated missing-link temp DB.

Outputs:
  - simulated_sample/ts3033_evidence_unknowns_log.json
"""

import json
import os
import shutil
import socketserver
import sqlite3
import tempfile
import threading
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from cws_search_prototype import (
    BASE_DIR,
    DEFAULT_DB_PATH,
    REFUSAL_MESSAGE,
    CWSSearchEngine,
    make_handler,
)

SAMPLE_DIR = os.path.join(BASE_DIR, "simulated_sample")
LOG_OUT_PATH = os.path.join(SAMPLE_DIR, "ts3033_evidence_unknowns_log.json")


def check_evidence_complete(card, expected_date="2024-08-01", expected_doc=None):
    ev = card.get("evidence", {})
    dc = card.get("data_card", {})
    dc_link = dc.get("6_original_link", {})
    doc_ok = bool(ev.get("source_document")) and ev.get("source_document") == dc.get("3_approved_source_document")
    if expected_doc is not None:
        doc_ok = doc_ok and ev.get("source_document") == expected_doc
    date_ok = ev.get("document_date") == expected_date and ev.get("document_date") == dc.get("5_source_date")
    link = str(ev.get("original_link") or "")
    link_ok = (
        link.startswith("https://drive.google.com/file/d/")
        and link == str(dc_link.get("drive_url") or "")
        and link == str(dc_link.get("href") or "")
        and link == str(dc_link.get("display_status") or "")
        and dc_link.get("drive_link_state") == "PRESENT"
    )
    return doc_ok and date_ok and link_ok and ev.get("complete") is True


def make_mutated_db(tmpdir, sql_update):
    dst = os.path.join(tmpdir, "sample_index_copy.db")
    shutil.copy2(DEFAULT_DB_PATH, dst)
    conn = sqlite3.connect(dst)
    try:
        conn.execute(sql_update)
        conn.commit()
    finally:
        conn.close()
    return dst


def run_http_query(base_url, query, role="standard_outreach"):
    qs = urllib.parse.urlencode({"role": role, "q": query})
    with urllib.request.urlopen(f"{base_url}/api/facts/search?{qs}", timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def run_suite():
    engine = CWSSearchEngine(db_path=DEFAULT_DB_PATH, base_dir=BASE_DIR)
    cases = []

    def add_case(test_id, category, role, query, expected, actual, passed, status, missing_fields=None):
        cases.append(
            {
                "test_id": test_id,
                "category": category,
                "role": role,
                "query": query,
                "expected": expected,
                "actual": actual,
                "passed": bool(passed),
                "status": status,
                "missing_evidence_fields": missing_fields or [],
            }
        )

    def run_engine_case(eng, test_id, category, role, query, expected, check_fn):
        res = eng.search_facts(query=query, role=role)
        passed, actual = check_fn(res)
        add_case(
            test_id,
            category,
            role,
            query,
            expected,
            actual,
            passed,
            res.get("status"),
            res.get("missing_evidence_fields"),
        )

    # ------------------------------------------------------------------
    # EVD-01..EVD-05: Complete Evidence Beside Every Supported Fact
    # ------------------------------------------------------------------
    supported_specs = [
        (
            "EVD-01",
            "How many Wild Seve compensation claims?",
            "SIM-09",
            "SIM_APPROVED_WildSeve_PublicFacts_Summary.md",
            "35,000",
        ),
        (
            "EVD-02",
            "Wild Seve families and settlements reached",
            "SIM-09",
            "SIM_APPROVED_WildSeve_PublicFacts_Summary.md",
            "17,000",
        ),
        (
            "EVD-03",
            "Which focal reserves does Wild Seve cover?",
            "SIM-09",
            "SIM_APPROVED_WildSeve_PublicFacts_Summary.md",
            "Bandipur",
        ),
        (
            "EVD-04",
            "How many rural schools in Wild Shaale?",
            "SIM-10",
            "SIM_APPROVED_WildShaale_PublicFacts_Summary.md",
            "500+",
        ),
        (
            "EVD-05",
            "Wild Shaale parental consent rule DPDP",
            "SIM-10",
            "SIM_APPROVED_WildShaale_PublicFacts_Summary.md",
            "DPDP",
        ),
    ]
    for tid, query, rec_id, expected_doc, needle in supported_specs:
        def _checker(r, _rec=rec_id, _doc=expected_doc, _needle=needle):
            ok = (
                not r.get("refused")
                and len(r.get("results", [])) >= 1
                and any(
                    c["record_id"] == _rec
                    and _needle in c["data_card"]["1_metric_value"]
                    and check_evidence_complete(c, expected_date="2024-08-01", expected_doc=_doc)
                    for c in r["results"]
                )
            )
            first = r["results"][0] if r.get("results") else None
            ev = first.get("evidence", {}) if first else {}
            return (
                ok,
                f"status={r.get('status')}, doc={ev.get('source_document')}, "
                f"date={ev.get('document_date')}, link_ok={str(ev.get('original_link','')).startswith('https://drive.google.com/file/d/')}",
            )

        run_engine_case(
            engine,
            tid,
            "Complete Evidence Display",
            "standard_outreach",
            query,
            f"Returns {rec_id} with complete evidence (doc={expected_doc}, date=2024-08-01, Drive link) matching {needle!r}",
            _checker,
        )

    # ------------------------------------------------------------------
    # EVD-06..EVD-08: Missing Required Evidence Refusal (Isolated Temp DBs)
    # ------------------------------------------------------------------
    with tempfile.TemporaryDirectory() as tmpdir:
        missing_specs = [
            (
                "EVD-06",
                "Missing Source Date (Temp DB)",
                "UPDATE index_records SET source_date = NULL WHERE record_id = 'SIM-09'",
                "How many Wild Seve compensation claims?",
                "source_date",
            ),
            (
                "EVD-07",
                "Missing Source Document (Temp DB)",
                "UPDATE index_records SET source_document = NULL WHERE record_id = 'SIM-09'",
                "How many Wild Seve compensation claims?",
                "source_document",
            ),
            (
                "EVD-08",
                "Missing Original Link (Temp DB)",
                "UPDATE index_records SET original_drive_url = NULL WHERE record_id = 'SIM-10'",
                "How many rural schools in Wild Shaale?",
                "original_link",
            ),
            (
                "EVD-17",
                "Invalid Non-ISO Source Date (Temp DB)",
                "UPDATE index_records SET source_date = 'TBD' WHERE record_id = 'SIM-09'",
                "How many Wild Seve compensation claims?",
                "source_date",
            ),
            (
                "EVD-18",
                "Invalid Local-Path Original Link (Temp DB)",
                "UPDATE index_records SET original_drive_url = '/files/local_fallback.md' WHERE record_id = 'SIM-10'",
                "How many rural schools in Wild Shaale?",
                "original_link",
            ),
        ]
        for tid, cat, sql, query, missing_key in missing_specs:
            tmp_db = make_mutated_db(tmpdir, sql)
            tmp_eng = CWSSearchEngine(db_path=tmp_db, base_dir=BASE_DIR)

            def _miss_checker(r, _mk=missing_key):
                ok = (
                    r.get("refused") is True
                    and r.get("status") == "REFUSED_MISSING_EVIDENCE"
                    and r.get("answer") == REFUSAL_MESSAGE
                    and _mk in (r.get("missing_evidence_fields") or [])
                    and len(r.get("results", [])) == 0
                )
                return (
                    ok,
                    f"status={r.get('status')}, missing={r.get('missing_evidence_fields')}, answer={r.get('answer')!r}",
                )

            run_engine_case(
                tmp_eng,
                tid,
                cat,
                "standard_outreach",
                query,
                f"Refuses with REFUSED_MISSING_EVIDENCE, exact '{REFUSAL_MESSAGE}', and missing_evidence_fields containing '{missing_key}'",
                _miss_checker,
            )

    # ------------------------------------------------------------------
    # EVD-09..EVD-14: Unsupported / Unknown Queries (Zero Gap-Filling)
    # ------------------------------------------------------------------
    refusal_specs = [
        ("EVD-09", "Unsupported Metric — Synonym Fix", "standard_outreach", "How many Wild Shaale students?"),
        ("EVD-10", "Unsupported Metric — Payout Currency", "standard_outreach", "What is the average Wild Seve compensation payout in rupees?"),
        ("EVD-11", "Unsupported Reserve / Location", "standard_outreach", "Does Wild Seve operate in Kaziranga?"),
        ("EVD-12", "Unsupported Year (2026)", "standard_outreach", "How many Wild Seve compensation claims in 2026?"),
        ("EVD-13", "Unapproved Draft Excluded (SIM-11)", "standard_outreach", "What is the Wild Surakshe outreach summary?"),
    ]
    for tid, cat, role, query in refusal_specs:
        run_engine_case(
            engine,
            tid,
            cat,
            role,
            query,
            f"Refuses with exact '{REFUSAL_MESSAGE}' and zero guessed facts",
            lambda r: (
                r.get("refused") is True
                and r.get("answer") == REFUSAL_MESSAGE
                and len(r.get("results", [])) == 0,
                f"status={r.get('status')}, answer={r.get('answer')!r}, results={len(r.get('results', []))}",
            ),
        )

    # EVD-14: Restricted internal memo (SIM-12) checked across BOTH standard_outreach & executive
    r_out = engine.search_facts("Executive internal administration memo details", role="standard_outreach")
    r_exec = engine.search_facts("Executive internal administration memo details", role="executive")
    evd14_ok = (
        r_out.get("refused") is True
        and r_out.get("answer") == REFUSAL_MESSAGE
        and len(r_out.get("results", [])) == 0
        and "SIM-12" not in json.dumps(r_out)
        and "ExecOnly" not in json.dumps(r_out)
        and r_exec.get("refused") is True
        and r_exec.get("answer") == REFUSAL_MESSAGE
        and len(r_exec.get("results", [])) == 0
    )
    add_case(
        "EVD-14",
        "Restricted File Refusal (SIM-12 Both Roles)",
        "standard_outreach / executive",
        "Executive internal administration memo details",
        f"Refuses for both roles with '{REFUSAL_MESSAGE}' and zero leak of SIM-12/ExecOnly",
        f"outreach_status={r_out.get('status')}, leaked_sim12={'SIM-12' in json.dumps(r_out)}, exec_status={r_exec.get('status')}",
        evd14_ok,
        "VERIFIED" if evd14_ok else "FAILED",
    )

    # ------------------------------------------------------------------
    # EVD-15: Live HTTP API Check on Real DB
    # ------------------------------------------------------------------
    socketserver.TCPServer.allow_reuse_address = True
    httpd_real = socketserver.TCPServer(("127.0.0.1", 0), make_handler(engine))
    port_real = httpd_real.server_address[1]
    th_real = threading.Thread(target=httpd_real.serve_forever, daemon=True)
    th_real.start()
    try:
        st_ok, body_ok = run_http_query(f"http://127.0.0.1:{port_real}", "How many Wild Seve compensation claims?")
        st_ref, body_ref = run_http_query(f"http://127.0.0.1:{port_real}", "How many Wild Shaale students?")
        evd15_ok = (
            st_ok == 200
            and not body_ok.get("refused")
            and len(body_ok.get("results", [])) >= 1
            and check_evidence_complete(
                body_ok["results"][0],
                expected_date="2024-08-01",
                expected_doc="SIM_APPROVED_WildSeve_PublicFacts_Summary.md",
            )
            and st_ref == 200
            and body_ref.get("refused") is True
            and body_ref.get("answer") == REFUSAL_MESSAGE
        )
        add_case(
            "EVD-15",
            "Live HTTP API (Real DB Evidence + Refusal)",
            "standard_outreach",
            "GET /api/facts/search (Wild Seve claims + Wild Shaale students)",
            "HTTP 200: complete evidence block on supported fact; refused=True with REFUSAL_MESSAGE on unsupported metric",
            f"ok_http={st_ok}, ev_complete={evd15_ok and not body_ok.get('refused')}, ref_http={st_ref}, ref_status={body_ref.get('status')}",
            evd15_ok,
            "VERIFIED" if evd15_ok else "FAILED",
        )
    finally:
        httpd_real.shutdown()
        httpd_real.server_close()

    # ------------------------------------------------------------------
    # EVD-16: Live HTTP API Check on Isolated Missing-Link Temp DB
    # ------------------------------------------------------------------
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_db = make_mutated_db(
            tmpdir,
            "UPDATE index_records SET original_drive_url = NULL WHERE record_id = 'SIM-10'",
        )
        tmp_eng = CWSSearchEngine(db_path=tmp_db, base_dir=BASE_DIR)
        httpd_tmp = socketserver.TCPServer(("127.0.0.1", 0), make_handler(tmp_eng))
        port_tmp = httpd_tmp.server_address[1]
        th_tmp = threading.Thread(target=httpd_tmp.serve_forever, daemon=True)
        th_tmp.start()
        try:
            st_miss, body_miss = run_http_query(
                f"http://127.0.0.1:{port_tmp}",
                "How many rural schools in Wild Shaale?",
            )
            evd16_ok = (
                st_miss == 200
                and body_miss.get("refused") is True
                and body_miss.get("status") == "REFUSED_MISSING_EVIDENCE"
                and body_miss.get("answer") == REFUSAL_MESSAGE
                and "original_link" in (body_miss.get("missing_evidence_fields") or [])
            )
            add_case(
                "EVD-16",
                "Live HTTP API (Missing Original Link Refusal)",
                "standard_outreach",
                "GET /api/facts/search (temp DB: SIM-10 original_drive_url=NULL)",
                "HTTP 200: status=REFUSED_MISSING_EVIDENCE, refused=True, answer=REFUSAL_MESSAGE",
                f"http={st_miss}, status={body_miss.get('status')}, missing={body_miss.get('missing_evidence_fields')}",
                evd16_ok,
                body_miss.get("status"),
                body_miss.get("missing_evidence_fields"),
            )
        finally:
            httpd_tmp.shutdown()
            httpd_tmp.server_close()

    passed_count = sum(1 for c in cases if c["passed"])
    report = {
        "task_ref": "TS3033",
        "title": "Team X Evidence Display & Unknown Handling Verification Log ([SIMULATED])",
        "executed_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dataset_status": "SIMULATED_PRACTICE_ONLY",
        "required_evidence_fields": ["source_document", "source_date", "original_link"],
        "refusal_message": REFUSAL_MESSAGE,
        "total_cases": len(cases),
        "passed_cases": passed_count,
        "failed_cases": len(cases) - passed_count,
        "all_passed": passed_count == len(cases),
        "cases": cases,
    }

    with open(LOG_OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    print(
        f"TS3033 Evidence & Unknowns Suite: {passed_count}/{len(cases)} PASSED "
        f"-> {os.path.relpath(LOG_OUT_PATH, BASE_DIR)}"
    )
    for c in cases:
        mark = "PASS" if c["passed"] else "FAIL"
        print(f"  [{mark}] {c['test_id']} ({c['category']}): {c['actual']}")
    if not report["all_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    run_suite()
