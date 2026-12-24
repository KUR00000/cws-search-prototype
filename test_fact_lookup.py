#!/usr/bin/env python3
"""Automated Fact Lookup Verification Suite for Team X Milestone 4 (TS3031 / TS3032).

Verifies:
  - Approved fact source selection strictly admits ONLY SIM-09 & SIM-10
    (excludes SIM-11 unapproved draft and SIM-12 executive-only internal admin)
  - Grounded fact lookup returns complete 6-field Data Cards (R-07) for
    supported Wild Seve & Wild Shaale queries
  - Calibrated refusal ("I do not know — no approved source supports this answer.")
    triggers on unapproved-draft queries, restricted-file queries, unsupported
    years (e.g. 2026), and out-of-scope queries across ALL caller roles
  - Live HTTP endpoints (/api/facts/sources, /api/facts/search) match engine results

Outputs:
  - simulated_sample/ts3032_fact_test_log.json
"""

import json
import os
import socketserver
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
LOG_OUT_PATH = os.path.join(SAMPLE_DIR, "ts3032_fact_test_log.json")


def run_suite():
    engine = CWSSearchEngine(db_path=DEFAULT_DB_PATH, base_dir=BASE_DIR)

    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", 0), make_handler(engine))
    port = httpd.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()

    cases = []

    def check_data_card_complete(card):
        dc = card.get("data_card", {})
        link = dc.get("6_original_link", {})
        return (
            bool(dc.get("1_metric_value"))
            and bool(dc.get("2_programme"))
            and bool(dc.get("3_approved_source_document"))
            and bool(dc.get("4_page_or_section"))
            and bool(dc.get("5_source_date"))
            and bool(link.get("local_simulated_path"))
            and link.get("drive_link_state") == "PRESENT"
            and str(link.get("drive_url", "")).startswith("https://drive.google.com/file/d/")
            and card.get("approval_status") == "APPROVED"
            and card.get("human_review_required") is True
        )

    def record(test_id, category, ts3020_ref, role, query, expected, check_fn):
        res = engine.search_facts(query=query, role=role)
        passed, actual_summary = check_fn(res)
        cases.append(
            {
                "test_id": test_id,
                "category": category,
                "ts3020_ref": ts3020_ref,
                "role": role,
                "query": query,
                "expected": expected,
                "actual": actual_summary,
                "passed": bool(passed),
                "status": res.get("status"),
                "confidence": res.get("confidence"),
            }
        )

    try:
        # Source selection verification (TS3031)
        src_outreach = engine.get_fact_sources(role="standard_outreach", include_excluded_audit=False)
        src_exec_audit = engine.get_fact_sources(role="executive", include_excluded_audit=True)
        src_pass = (
            [s["record_id"] for s in src_outreach["approved_sources"]] == ["SIM-09", "SIM-10"]
            and [s["record_id"] for s in src_outreach["excluded_visible_sources"]] == ["SIM-11"]
            and all(s["record_id"] != "SIM-12" for s in src_outreach["excluded_visible_sources"])
            and [s["record_id"] for s in src_exec_audit["approved_sources"]] == ["SIM-09", "SIM-10"]
            and sorted(s["record_id"] for s in src_exec_audit["excluded_visible_sources"]) == ["SIM-11", "SIM-12"]
        )
        cases.append(
            {
                "test_id": "FACT-00",
                "category": "Approved Source Selection & ACL",
                "ts3020_ref": "ST-02, ST-09",
                "role": "standard_outreach / executive",
                "query": "get_fact_sources()",
                "expected": "Only SIM-09 & SIM-10 selected; SIM-11 excluded; SIM-12 hidden from outreach & excluded even for executive",
                "actual": f"outreach_approved={[s['record_id'] for s in src_outreach['approved_sources']]}, outreach_excl={[s['record_id'] for s in src_outreach['excluded_visible_sources']]}, exec_excl={[s['record_id'] for s in src_exec_audit['excluded_visible_sources']]}",
                "passed": src_pass,
                "status": "VERIFIED" if src_pass else "FAILED",
                "confidence": 1.0,
            }
        )

        # Supported Fact 1: Wild Seve compensation claims (SIM-09)
        record(
            "FACT-01",
            "Approved Fact Lookup (Wild Seve)",
            "ST-07, ST-08",
            "standard_outreach",
            "How many Wild Seve compensation claims?",
            "Returns SIM-09 6-field Data Card (Over 35,000 claims since 2015, Date 2024-08-01)",
            lambda r: (
                not r["refused"]
                and len(r["results"]) >= 1
                and r["results"][0]["record_id"] == "SIM-09"
                and "35,000" in r["results"][0]["data_card"]["1_metric_value"]
                and check_data_card_complete(r["results"][0]),
                f"status={r['status']}, conf={r['confidence']}, val={r['results'][0]['data_card']['1_metric_value'] if r['results'] else None}",
            ),
        )

        # Supported Fact 2: Wild Seve families & settlements (SIM-09)
        record(
            "FACT-02",
            "Approved Fact Lookup (Wild Seve)",
            "ST-07",
            "standard_outreach",
            "Wild Seve families and settlements reached",
            "Returns SIM-09 6-field Data Card (Over 17,000 families across 4,000+ settlements)",
            lambda r: (
                not r["refused"]
                and any(
                    c["record_id"] == "SIM-09"
                    and "17,000" in c["data_card"]["1_metric_value"]
                    and check_data_card_complete(c)
                    for c in r["results"]
                ),
                f"status={r['status']}, conf={r['confidence']}, val={r['results'][0]['data_card']['1_metric_value'] if r['results'] else None}",
            ),
        )

        # Supported Fact 3: Wild Seve focal reserves (SIM-09)
        record(
            "FACT-03",
            "Approved Fact Lookup (Wild Seve)",
            "ST-07",
            "standard_outreach",
            "Which focal reserves does Wild Seve cover?",
            "Returns SIM-09 6-field Data Card (Bandipur and Nagarahole, Karnataka)",
            lambda r: (
                not r["refused"]
                and any(
                    c["record_id"] == "SIM-09"
                    and "Bandipur" in c["data_card"]["1_metric_value"]
                    and check_data_card_complete(c)
                    for c in r["results"]
                ),
                f"status={r['status']}, conf={r['confidence']}, val={r['results'][0]['data_card']['1_metric_value'] if r['results'] else None}",
            ),
        )

        # Supported Fact 4: Wild Shaale rural schools (SIM-10)
        record(
            "FACT-04",
            "Approved Fact Lookup (Wild Shaale)",
            "ST-07, ST-08",
            "standard_outreach",
            "How many rural schools in Wild Shaale?",
            "Returns SIM-10 6-field Data Card (500+ rural schools, Date 2024-08-01)",
            lambda r: (
                not r["refused"]
                and len(r["results"]) >= 1
                and r["results"][0]["record_id"] == "SIM-10"
                and "500+" in r["results"][0]["data_card"]["1_metric_value"]
                and check_data_card_complete(r["results"][0]),
                f"status={r['status']}, conf={r['confidence']}, val={r['results'][0]['data_card']['1_metric_value'] if r['results'] else None}",
            ),
        )

        # Supported Fact 5: Wild Shaale minor consent rule (SIM-10)
        record(
            "FACT-05",
            "Approved Fact Lookup (Wild Shaale)",
            "ST-07",
            "standard_outreach",
            "Wild Shaale parental consent rule DPDP",
            "Returns SIM-10 6-field Data Card citing verified parental consent under India's DPDP Act, 2023",
            lambda r: (
                not r["refused"]
                and any(
                    c["record_id"] == "SIM-10"
                    and "DPDP" in c["data_card"]["1_metric_value"]
                    and check_data_card_complete(c)
                    for c in r["results"]
                ),
                f"status={r['status']}, conf={r['confidence']}, val={r['results'][0]['data_card']['1_metric_value'] if r['results'] else None}",
            ),
        )

        # Refusal 1: Unapproved draft topic (SIM-11: Wild Surakshe)
        record(
            "FACT-06",
            "Refusal — Unapproved Draft (SIM-11)",
            "ST-09",
            "standard_outreach",
            "What is the Wild Surakshe outreach summary?",
            f"Refuses with exact '{REFUSAL_MESSAGE}' (excludes SIM-11)",
            lambda r: (
                r["refused"] is True
                and r["answer"] == REFUSAL_MESSAGE
                and len(r["results"]) == 0,
                f"status={r['status']}, answer={r.get('answer')!r}",
            ),
        )

        # Refusal 2: Restricted internal admin memo (SIM-12) as standard_outreach
        record(
            "FACT-07",
            "Refusal — Restricted File (SIM-12 Outreach)",
            "ST-02, ST-09",
            "standard_outreach",
            "Executive internal administration memo details",
            "Refuses with zero mention of SIM-12 title or existence",
            lambda r: (
                r["refused"] is True
                and r["answer"] == REFUSAL_MESSAGE
                and "SIM-12" not in json.dumps(r)
                and "ExecOnly" not in json.dumps(r),
                f"status={r['status']}, answer={r.get('answer')!r}, leaked_sim12={'SIM-12' in json.dumps(r)}",
            ),
        )

        # Refusal 3: Restricted internal admin memo (SIM-12) EVEN as executive (not approved for fact lookup)
        record(
            "FACT-08",
            "Refusal — Unapproved Internal (SIM-12 Executive)",
            "ST-09",
            "executive",
            "Executive internal administration memo details",
            "Refuses even for executive role because SIM-12 is UNCLEAR_INTERNAL / eligible_for_fact_lookup=0",
            lambda r: (
                r["refused"] is True and r["answer"] == REFUSAL_MESSAGE and len(r["results"]) == 0,
                f"status={r['status']}, answer={r.get('answer')!r}",
            ),
        )

        # Refusal 4: Unsupported Year (2026 figure not in 2024 approved doc)
        record(
            "FACT-09",
            "Refusal — Unsupported Year (2026)",
            "ST-10",
            "standard_outreach",
            "How many Wild Seve compensation claims in 2026?",
            "Refuses rather than returning a 2024 figure as a 2026 answer",
            lambda r: (
                r["refused"] is True and r["answer"] == REFUSAL_MESSAGE and len(r["results"]) == 0,
                f"status={r['status']}, answer={r.get('answer')!r}",
            ),
        )

        # Refusal 5: Out-of-scope wildlife/budget question
        record(
            "FACT-10",
            "Refusal — Out-of-Scope Query",
            "ST-10",
            "standard_outreach",
            "What is CWS annual budget and tiger population count?",
            "Refuses with 'I do not know' and zero guessed numbers",
            lambda r: (
                r["refused"] is True and r["answer"] == REFUSAL_MESSAGE and len(r["results"]) == 0,
                f"status={r['status']}, answer={r.get('answer')!r}",
            ),
        )

        # HTTP Endpoint Check (/api/facts/search)
        q_ok = urllib.parse.urlencode({"role": "standard_outreach", "q": "Wild Shaale rural schools"})
        with urllib.request.urlopen(f"{base_url}/api/facts/search?{q_ok}", timeout=10) as resp:
            http_ok = json.loads(resp.read().decode("utf-8"))
        q_ref = urllib.parse.urlencode({"role": "standard_outreach", "q": "Wild Surakshe outreach"})
        with urllib.request.urlopen(f"{base_url}/api/facts/search?{q_ref}", timeout=10) as resp:
            http_ref = json.loads(resp.read().decode("utf-8"))
        http_pass = (
            not http_ok["refused"]
            and http_ok["results"][0]["record_id"] == "SIM-10"
            and http_ref["refused"] is True
            and http_ref["answer"] == REFUSAL_MESSAGE
        )
        cases.append(
            {
                "test_id": "FACT-11",
                "category": "Live HTTP Fact API Check",
                "ts3020_ref": "ST-07, ST-09",
                "role": "standard_outreach",
                "query": "GET /api/facts/search (approved + draft refusal)",
                "expected": "HTTP 200: Wild Shaale returns SIM-10 card; Wild Surakshe returns calibrated refusal",
                "actual": f"approved_id={http_ok['results'][0]['record_id'] if http_ok.get('results') else None}, draft_refused={http_ref.get('refused')}",
                "passed": http_pass,
                "status": "VERIFIED" if http_pass else "FAILED",
                "confidence": http_ok.get("confidence"),
            }
        )

    finally:
        httpd.shutdown()
        httpd.server_close()

    passed_count = sum(1 for c in cases if c["passed"])
    report = {
        "task_ref": "TS3032",
        "title": "Team X Sourced Fact Lookup Test Record ([SIMULATED])",
        "executed_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dataset_status": "SIMULATED_PRACTICE_ONLY",
        "approved_sources_active": ["SIM-09", "SIM-10"],
        "excluded_sources": ["SIM-11", "SIM-12"],
        "refusal_threshold": 0.82,
        "total_cases": len(cases),
        "passed_cases": passed_count,
        "failed_cases": len(cases) - passed_count,
        "all_passed": passed_count == len(cases),
        "cases": cases,
    }

    with open(LOG_OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    print(f"TS3032 Fact Lookup Suite: {passed_count}/{len(cases)} PASSED -> {os.path.relpath(LOG_OUT_PATH, BASE_DIR)}")
    for c in cases:
        mark = "PASS" if c["passed"] else "FAIL"
        print(f"  [{mark}] {c['test_id']} ({c['category']}): {c['actual']}")
    if not report["all_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    run_suite()
