"""Core automated test suite for JobTrack (Local AI Job Aggregator & Kanban Tracker)."""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend import db  # noqa: E402
from backend.main import _scrape_manager, app  # noqa: E402
from backend.seed import DEFAULT_CONFIG, DEFAULT_RESUME_FILENAME  # noqa: E402
from worker.ats_scraper import (  # noqa: E402
    filter_ats_jobs_for_location,
    parse_ashby_response,
    parse_greenhouse_response,
    parse_lever_response,
    parse_smartrecruiters_detail,
    parse_smartrecruiters_response,
    parse_watchlist_entry,
    scrape_company_watchlists,
)
from worker.builtin_scraper import fetch_builtin_job_detail, parse_relative_posted_at, scrape_builtin  # noqa: E402
from worker.manual_intake import (  # noqa: E402
    _validate_public_http_url,
    fetch_job_from_url,
    parse_job_html,
)
from worker.notify import detect_webhook_provider, send_webhook  # noqa: E402
from worker.remotive_scraper import (  # noqa: E402
    filter_remotive_jobs_for_location,
    parse_remotive_response,
    scrape_remotive,
)
from worker.usajobs_scraper import parse_usajobs_response, scrape_usajobs  # noqa: E402
from worker.scrape_and_score import (  # noqa: E402
    JobScoreResult,
    _enrich_score_from_job,
    _rewrite_localhost_for_docker,
    build_model_chain,
    build_scoring_prompts,
    compute_fingerprint,
    enforce_score_gates,
    is_fatal_gemini_auth_error,
    is_proxy_error,
    is_rate_limit_or_block_error,
    is_retryable_gemini_model_error,
    is_within_lookback,
    mask_proxy_credentials,
    normalize_proxies,
    parse_args,
    parse_max_yoe_from_range,
    resolve_enabled_sources,
    resolve_llm_settings,
    resolve_proxy_sites,
    run_worker,
    score_job_with_fallback,
    score_job_with_ollama,
    score_job_with_openai_compat,
    select_notifiable_jobs,
    stage1_filter,
)

EARLY_CAREER_CONFIG = {
    **DEFAULT_CONFIG,
    "target_roles": ["Software Engineer", "Cloud Software Engineer", "Backend Software Engineer"],
    "experience_range": "0-2 years",
    "blocked_titles": ["Senior", "Sr.", "Staff", "Principal", "Lead", "Manager", "Director", "Intern", "Level 3+"],
    "blocked_cohorts": ["2026 New Grad", "2027 New Grad", "Class of 2026", "Class of 2027", "currently enrolled"],
    "confidence_threshold": 82,
    "clearance_status": "Secret",
}


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point DATA_DIR at an isolated temp directory for every test."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    return data_dir


@pytest.fixture()
def client(isolated_env: Path) -> TestClient:
    """FastAPI TestClient backed by an isolated SQLite database."""
    with TestClient(app) as test_client:
        yield test_client


# ---------------------------------------------------------------------------
# 1. Per-Location Fingerprint Deduplication
# ---------------------------------------------------------------------------


def test_per_location_fingerprint_normalization_and_isolation():
    fp_a = compute_fingerprint("  Acme   Corp ", "Cloud   Software Engineer", 1)
    fp_b = compute_fingerprint("acme corp", "cloud software engineer", 1)
    fp_other_location = compute_fingerprint("Acme Corp", "Cloud Software Engineer", 2)

    assert fp_a == "acme corp::cloud software engineer::1"
    assert fp_a == fp_b
    assert fp_a != fp_other_location
    assert fp_other_location == "acme corp::cloud software engineer::2"


def test_backend_per_location_batch_deduplication_and_user_ignored(client: TestClient):
    # First boot seeds Remote (US); create a second location to test per-location isolation
    locations = client.get("/api/locations").json()
    assert len(locations) == 1
    remote_id = locations[0]["id"]

    chi_resp = client.post(
        "/api/locations",
        json={
            "name": "Chicago",
            "search_terms": ["Chicago, IL"],
            "enabled": True,
            "builtin_slug": "builtinchicago.org",
            "location_notes": "Must be genuinely in Chicago metro.",
        },
    )
    assert chi_resp.status_code == 201
    chicago_id = chi_resp.json()["id"]

    fp_chicago = compute_fingerprint("Northwind Corp", "Financial Analyst", chicago_id)
    fp_remote = compute_fingerprint("Northwind Corp", "Financial Analyst", remote_id)

    batch_payload = {
        "jobs": [
            {
                "fingerprint": fp_chicago,
                "url": "https://example.com/jobs/chi-1",
                "title": "Financial Analyst",
                "company": "Northwind Corp",
                "location_id": chicago_id,
                "work_mode": "Hybrid",
                "source_board": "linkedin",
                "confidence_score": 91,
                "clearance_mentioned": False,
                "summary": "Great fit in Chicago.",
                "strengths": ["FP&A", "Excel & SQL"],
                "gaps": [],
                "extracted_yoe": "1-2 years",
                "extracted_salary": "$85,000 - $100,000",
                "description": "Hybrid role in downtown Chicago.",
                "posted_at": "2026-12-25T12:00:00Z",
            },
            {
                "fingerprint": fp_remote,
                "url": "https://example.com/jobs/rem-1",
                "title": "Financial Analyst",
                "company": "Northwind Corp",
                "location_id": remote_id,
                "work_mode": "Remote",
                "source_board": "indeed",
                "confidence_score": 89,
                "clearance_mentioned": False,
                "summary": "Great remote fit.",
                "strengths": ["Forecasting", "SQL"],
                "gaps": [],
                "extracted_yoe": "0-2 years",
                "extracted_salary": None,
                "description": "100% Remote US role.",
                "posted_at": "2026-12-25T12:00:00Z",
            },
        ]
    }

    resp = client.post("/api/jobs/batch", json=batch_payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["added_count"] == 2
    assert body["skipped_count"] == 0
    assert len(body["added_ids"]) == 2

    # Re-sending the exact same batch must skip both
    dup_resp = client.post("/api/jobs/batch", json=batch_payload)
    assert dup_resp.status_code == 200
    assert dup_resp.json()["added_count"] == 0
    assert dup_resp.json()["skipped_count"] == 2

    # Filtered fingerprints must also block future batch insertion
    blocked_fp = compute_fingerprint("BigCo", "Operations Analyst", chicago_id)
    filt_resp = client.post(
        "/api/jobs/filtered",
        json={
            "items": [
                {
                    "fingerprint": blocked_fp,
                    "url": "https://example.com/jobs/blocked-1",
                    "reason": "clearance_mismatch",
                }
            ]
        },
    )
    assert filt_resp.status_code == 200
    assert filt_resp.json()["recorded_count"] == 1

    known = client.get("/api/jobs/fingerprints").json()
    assert fp_chicago in known["fingerprints"]
    assert fp_remote in known["fingerprints"]
    assert blocked_fp in known["fingerprints"]
    assert "https://example.com/jobs/blocked-1" in known["urls"]

    # Ignoring a job records user_ignored; restoring to Inbox removes user_ignored
    first_job_id = body["added_ids"][0]
    ign_resp = client.patch(f"/api/jobs/{first_job_id}", json={"status": "Ignored"})
    assert ign_resp.status_code == 200
    assert ign_resp.json()["status"] == "Ignored"

    with db.open_connection() as conn:
        row = conn.execute(
            "SELECT reason FROM filtered_fingerprints WHERE fingerprint = ?",
            (fp_chicago,),
        ).fetchone()
        assert row is not None
        assert row["reason"] == "user_ignored"

    restore_resp = client.patch(f"/api/jobs/{first_job_id}", json={"status": "Inbox"})
    assert restore_resp.status_code == 200
    assert restore_resp.json()["status"] == "Inbox"

    with db.open_connection() as conn:
        row = conn.execute(
            "SELECT reason FROM filtered_fingerprints WHERE fingerprint = ?",
            (fp_chicago,),
        ).fetchone()
        assert row is None


# ---------------------------------------------------------------------------
# 2. Stage 1 Dynamic Filter Rules & Stage 2 Domain-Agnostic Prompts/Gates
# ---------------------------------------------------------------------------


def test_stage1_yoe_filter_passes_valid_and_non_requirement_mentions():
    assert stage1_filter("Software Engineer", "Requires 2+ years of Python experience.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Financial Analyst", "2 years of applied experience in corporate finance.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Project Coordinator", "We have 5+ years in business serving healthcare clients.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Backend Engineer", "Requires 0-3+ years of backend work.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Backend Engineer", "0-3 years of applied experience in Java.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Backend Engineer", "At least 1-3+ years building APIs.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Backend Engineer", "1 - 3 years of applied experience building microservices.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("AI Engineer", "Minimum 2-4+ years in cloud systems.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("AI Engineer", "2 to 4 years of professional software experience.", EARLY_CAREER_CONFIG) is None


def test_stage1_yoe_filter_dynamic_thresholds_and_disabled_mode():
    # parse_max_yoe_from_range parses bounded ranges and leaves open-ended values uncapped
    assert parse_max_yoe_from_range("0-2 years") == 2
    assert parse_max_yoe_from_range("0–3 years") == 3
    assert parse_max_yoe_from_range("3 to 5 yrs") == 5
    assert parse_max_yoe_from_range("Up to 2 years") == 2
    assert parse_max_yoe_from_range("<= 4 years") == 4
    assert parse_max_yoe_from_range("2 years") == 2
    assert parse_max_yoe_from_range("5+ years") is None
    assert parse_max_yoe_from_range("Mid-level") is None
    assert parse_max_yoe_from_range("") is None

    # With experience_range="0-2 years", 3+ years drops
    assert stage1_filter("Software Engineer", "Minimum 3+ years of software engineering experience.", EARLY_CAREER_CONFIG) == "yoe_mismatch"
    assert stage1_filter("Cloud Engineer", "Requires at least 4+ years of AWS experience.", EARLY_CAREER_CONFIG) == "yoe_mismatch"
    assert stage1_filter("Backend Engineer", "Requires 5+ years of production Go.", EARLY_CAREER_CONFIG) == "yoe_mismatch"
    assert stage1_filter("AI Engineer", "Minimum of 10+ years in distributed systems.", EARLY_CAREER_CONFIG) == "yoe_mismatch"
    assert stage1_filter("Financial Analyst", "Requires 3 years of applied experience in FP&A.", EARLY_CAREER_CONFIG) == "yoe_mismatch"
    assert stage1_filter("Operations Specialist", "- 3 years of applied experience in logistics.", EARLY_CAREER_CONFIG) == "yoe_mismatch"
    assert stage1_filter("Marketing Analyst", "4+ years of professional analytics experience.", EARLY_CAREER_CONFIG) == "yoe_mismatch"
    assert stage1_filter("Registered Nurse", "At least 3 years of hands-on clinical experience.", EARLY_CAREER_CONFIG) == "yoe_mismatch"

    # With open-ended experience_range ("5+ years", "Mid-level", ""), Stage 1 YoE filter is disabled
    open_cfg = {**DEFAULT_CONFIG, "experience_range": "5+ years"}
    assert stage1_filter("Financial Analyst", "Requires 5+ years of applied experience.", open_cfg) is None
    assert stage1_filter("Financial Analyst", "Requires 8+ years of applied experience.", {**DEFAULT_CONFIG, "experience_range": "Mid-level"}) is None

    # With experience_range="3-5 years", 4+ and 4-7 pass while 6+ drops
    mid_cfg = {**DEFAULT_CONFIG, "experience_range": "3-5 years"}
    assert stage1_filter("Operations Lead", "Requires 4+ years of applied experience.", mid_cfg) is None
    assert stage1_filter("Operations Lead", "Requires 4-7 years of applied experience.", mid_cfg) is None
    assert stage1_filter("Operations Lead", "Requires 6+ years of applied experience.", mid_cfg) == "yoe_mismatch"


def test_stage1_blocked_titles_seniority_toggle_and_cohorts():
    assert stage1_filter("Senior Financial Analyst", "Great role.", EARLY_CAREER_CONFIG) == "blocked_title"
    assert stage1_filter("Sr. Cloud Software Engineer", "Great role.", EARLY_CAREER_CONFIG) == "blocked_title"
    assert stage1_filter("Machine Learning Engineering Sr", "Great role.", EARLY_CAREER_CONFIG) == "blocked_title"
    assert stage1_filter("Marketing Intern", "Summer role.", EARLY_CAREER_CONFIG) == "blocked_title"

    # With "Level 3+" inside blocked_titles, numeric/Roman level 3+ titles drop
    assert stage1_filter("Backend Software Engineer III - JAVA/Springboot", "Great role.", EARLY_CAREER_CONFIG) == "blocked_title"
    assert stage1_filter("Accountant III", "Great role.", EARLY_CAREER_CONFIG) == "blocked_title"
    assert stage1_filter("Software Engineer IV", "Great role.", EARLY_CAREER_CONFIG) == "blocked_title"
    assert stage1_filter("Cloud Engineer V", "Great role.", EARLY_CAREER_CONFIG) == "blocked_title"
    assert stage1_filter("Software Engineer 3", "Great role.", EARLY_CAREER_CONFIG) == "blocked_title"
    assert stage1_filter("Project Analyst - Level 4", "Great role.", EARLY_CAREER_CONFIG) == "blocked_title"
    assert stage1_filter("SDE 3 - Core Services", "Great role.", EARLY_CAREER_CONFIG) == "blocked_title"
    assert stage1_filter("Systems Engineering - E3", "Great role.", EARLY_CAREER_CONFIG) == "blocked_title"
    assert stage1_filter("Product Designer (L4)", "Great role.", EARLY_CAREER_CONFIG) == "blocked_title"
    assert stage1_filter("Operations Specialist - IC3", "Great role.", EARLY_CAREER_CONFIG) == "blocked_title"

    # Literal Roman/band tokens in blocked_titles also match safely without false positives
    literal_cfg = {**DEFAULT_CONFIG, "blocked_titles": ["III", "IV", "V", "L4"]}
    assert stage1_filter("Financial Analyst III", "Great role.", literal_cfg) == "blocked_title"
    assert stage1_filter("Product Designer (L4)", "Great role.", literal_cfg) == "blocked_title"
    assert stage1_filter("Hyper-V Systems Engineer", "Infra.", literal_cfg) is None
    assert stage1_filter("L4/L7 Load Balancing Engineer", "Networking.", literal_cfg) is None

    # Default config does not include "Level 3+" so mid/senior users aren't blocked
    assert stage1_filter("Registered Nurse III", "Great role.", DEFAULT_CONFIG) is None
    assert stage1_filter("Financial Analyst III", "Great role.", DEFAULT_CONFIG) is None

    # Entry/junior levels & tech version numbers MUST NOT falsely drop even when toggle is True
    assert stage1_filter("Internal Audit Analyst", "Build controls.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Site Reliability Engineer (SRE)", "Build observability.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Financial Analyst I", "Early career role.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Software Engineer II - Observability", "0-2 years.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("AI Engineering - E2", "Early career AI.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Software Engineer (L3)", "Early career.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Python 3 Developer", "Build APIs.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Web3 Product Analyst", "Analytics.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Hyper-V Systems Engineer", "Infra.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("L4/L7 Load Balancing Engineer", "Networking.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Marketing Coordinator - ONSITE 2X Week", "Campaigns.", EARLY_CAREER_CONFIG) is None
    assert stage1_filter("Operations Analyst - 3 days/week onsite", "Supply chain.", EARLY_CAREER_CONFIG) is None

    assert stage1_filter("Operations Analyst", "Open only to Class of   2026 graduates.", EARLY_CAREER_CONFIG) == "blocked_cohort"
    assert stage1_filter("2027 New Grad Analyst", "Full-time role.", EARLY_CAREER_CONFIG) == "blocked_cohort"
    assert stage1_filter("Nurse", "Must be currently enrolled in a BSN program.", EARLY_CAREER_CONFIG) == "blocked_cohort"


def test_stage2_prompts_are_domain_agnostic_and_dynamic_clearance():
    job = {
        "title": "Financial Analyst",
        "company": "Contoso Health",
        "source_board": "indeed",
        "location_text": "Remote",
        "work_mode": "Remote",
        "url": "https://example.com/job/1",
        "description": "Manage hospital budgeting, forecasting, and Excel financial models.",
    }
    loc = {"id": 1, "name": "Remote (US)", "search_terms": ["Remote"], "location_notes": "US Remote only."}

    # Default non-SWE user with clearance_status="None"
    non_swe_cfg = {
        **DEFAULT_CONFIG,
        "target_roles": ["Financial Analyst", "FP&A Analyst"],
        "experience_range": "3-5 years",
        "clearance_status": "None",
    }
    sys_none, usr_none = build_scoring_prompts(job, loc, non_swe_cfg, "CPA & FP&A resume.")
    assert "software/cloud/AI engineer" not in sys_none.lower()
    assert "does NOT currently hold an active security clearance" in sys_none
    assert "Clearance Status: None" in usr_none

    # User with active Secret clearance
    secret_cfg = {**non_swe_cfg, "clearance_status": "Secret"}
    sys_secret, usr_secret = build_scoring_prompts(job, loc, secret_cfg, "Cleared analyst resume.")
    assert "active Secret security clearance" in sys_secret
    assert "Top Secret, TS/SCI" in sys_secret
    assert "Clearance Status: Secret" in usr_secret


def test_posted_at_recency_lookback_and_builtin_relative_dates():
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)

    ts_20d = parse_relative_posted_at("Acme Corp 20 Days Ago Saved Hybrid Chicago, IL", now_utc=now)
    ts_6h = parse_relative_posted_at("Acme Corp 6 Hours Ago Saved Remote", now_utc=now)
    ts_yesterday = parse_relative_posted_at("Acme Corp Yesterday Saved Hybrid", now_utc=now)
    ts_today = parse_relative_posted_at("Acme Corp Today Saved Hybrid", now_utc=now)
    ts_3d = parse_relative_posted_at("Contoso 3 Days Ago Saved Hybrid", now_utc=now)

    assert ts_20d == "2026-12-06T12:00:00Z"
    assert ts_6h == "2026-12-26T06:00:00Z"
    assert ts_yesterday == "2026-12-25T12:00:00Z"
    assert ts_today == "2026-12-26T12:00:00Z"
    assert ts_3d == "2026-12-23T12:00:00Z"

    assert is_within_lookback(ts_6h, 48, now_utc=now) is True
    assert is_within_lookback(ts_today, 48, now_utc=now) is True
    assert is_within_lookback(ts_yesterday, 48, now_utc=now) is True
    assert is_within_lookback(ts_3d, 48, now_utc=now) is False
    assert is_within_lookback(ts_20d, 48, now_utc=now) is False

    assert is_within_lookback("2026-12-26T00:00:00Z", 48, now_utc=now) is True
    assert is_within_lookback("2026-12-25T00:00:00Z", 48, now_utc=now) is True
    assert is_within_lookback("2026-12-24T00:00:00Z", 48, now_utc=now) is True
    assert is_within_lookback("2026-12-22T00:00:00Z", 48, now_utc=now) is False
    assert is_within_lookback("2026-12-06T00:00:00Z", 48, now_utc=now) is False
    assert is_within_lookback(None, 48, now_utc=now) is True


def test_stage2_enforce_score_gates():
    base = JobScoreResult(
        confidence_score=90,
        should_add=True,
        rejection_reason="none",
        clearance_mentioned=True,
        summary="Strong match.",
        strengths=["Financial modeling"],
        gaps=[],
        extracted_yoe="1-2 years",
        extracted_salary=None,
    )
    assert enforce_score_gates(base, 82).should_add is True

    low = base.model_copy(update={"confidence_score": 78})
    enforced_low = enforce_score_gates(low, 82)
    assert enforced_low.should_add is False
    assert enforced_low.rejection_reason == "below_threshold"

    clearance_fail = base.model_copy(
        update={"should_add": True, "rejection_reason": "clearance_mismatch"}
    )
    enforced_clr = enforce_score_gates(clearance_fail, 82)
    assert enforced_clr.should_add is False
    assert enforced_clr.rejection_reason == "clearance_mismatch"

    # Hard gate location_mismatch forces should_add=False without clamping score
    loc_fail = base.model_copy(
        update={"confidence_score": 92, "should_add": True, "rejection_reason": "location_mismatch"}
    )
    enforced_loc = enforce_score_gates(loc_fail, 82)
    assert enforced_loc.should_add is False
    assert enforced_loc.rejection_reason == "location_mismatch"
    assert enforced_loc.confidence_score == 92

    # Contradictory below_threshold with score >= threshold preserves reject and clamps score to threshold - 1
    contra_rej_false = base.model_copy(
        update={"confidence_score": 85, "should_add": False, "rejection_reason": "below_threshold"}
    )
    enforced_cf = enforce_score_gates(contra_rej_false, 82)
    assert enforced_cf.should_add is False
    assert enforced_cf.rejection_reason == "below_threshold"
    assert enforced_cf.confidence_score == 81

    contra_rej_true = base.model_copy(
        update={"confidence_score": 85, "should_add": True, "rejection_reason": "below_threshold"}
    )
    enforced_ct = enforce_score_gates(contra_rej_true, 82)
    assert enforced_ct.should_add is False
    assert enforced_ct.rejection_reason == "below_threshold"
    assert enforced_ct.confidence_score == 81

    # Fail closed: passing score >= threshold with explicit should_add=False MUST stay rejected
    # and clamp score below threshold so score and rejection reason never contradict.
    omitted_add = base.model_copy(
        update={"confidence_score": 85, "should_add": False, "rejection_reason": "none"}
    )
    enforced_oa = enforce_score_gates(omitted_add, 82)
    assert enforced_oa.should_add is False
    assert enforced_oa.rejection_reason == "below_threshold"
    assert enforced_oa.confidence_score == 81

    # Threshold 0 fail-closed edge case clamps to 0
    zero_thresh = base.model_copy(
        update={"confidence_score": 10, "should_add": False, "rejection_reason": "none"}
    )
    enforced_zero = enforce_score_gates(zero_thresh, 0)
    assert enforced_zero.should_add is False
    assert enforced_zero.rejection_reason == "below_threshold"
    assert enforced_zero.confidence_score == 0

    # Two-way job-only clearance_mentioned check prevents resume hallucinations
    hallucinated = _enrich_score_from_job(
        base.model_copy(update={"clearance_mentioned": True, "rejection_reason": "clearance_mismatch"}),
        {"title": "Software Engineer", "description": "Build cloud APIs using Python and SQL."},
    )
    assert hallucinated.clearance_mentioned is False
    assert hallucinated.rejection_reason == "none"

    for false_positive_desc in (
        "Manage Kubernetes Secret objects and OAuth client secret rotation.",
        "Support FDA 510(k) clearance submissions and FSP reporting workflows.",
    ):
        cleared = _enrich_score_from_job(
            base.model_copy(update={"clearance_mentioned": True}),
            {"title": "Platform Engineer", "description": false_positive_desc},
        )
        assert cleared.clearance_mentioned is False

    for real_clearance_desc in (
        "Must be able to work in a SCIF.",
        "Requires active TS SCI eligibility.",
    ):
        promoted = _enrich_score_from_job(
            base.model_copy(update={"clearance_mentioned": False}),
            {"title": "Systems Engineer", "description": real_clearance_desc},
        )
        assert promoted.clearance_mentioned is True

    title_secret = _enrich_score_from_job(
        base.model_copy(update={"clearance_mentioned": True}),
        {"title": "Software Developer Jr. - Secret", "description": "Develop backend services."},
    )
    assert title_secret.clearance_mentioned is True

    missed_clearance = _enrich_score_from_job(
        base.model_copy(update={"clearance_mentioned": False}),
        {"title": "Systems Engineer", "description": "Active Secret clearance required for this role."},
    )
    assert missed_clearance.clearance_mentioned is True


# ---------------------------------------------------------------------------
# 3. SQLite PRAGMAs & Rolling Daily Backup Creation (7-day retention)
# ---------------------------------------------------------------------------


def test_sqlite_pragmas_and_rolling_daily_backups(isolated_env: Path):
    db.init_db()

    with db.open_connection() as conn:
        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        busy_timeout = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        foreign_keys = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        assert str(journal_mode).lower() == "delete"
        assert int(busy_timeout) == 5000
        assert int(foreign_keys) == 1

    day_one = date(2026, 12, 1)
    first_backup = db.create_daily_backup(backup_date=day_one)
    assert first_backup is not None
    assert first_backup.name == "jobs_2026-12-01.db"
    assert first_backup.is_file()

    check_conn = sqlite3.connect(str(first_backup))
    try:
        tables = {
            row[0]
            for row in check_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert {"locations", "jobs", "filtered_fingerprints", "config", "resume", "scrape_runs"}.issubset(tables)
    finally:
        check_conn.close()

    assert db.create_daily_backup(backup_date=day_one) is None

    for offset in range(1, 10):
        created = db.create_daily_backup(backup_date=day_one + timedelta(days=offset))
        assert created is not None

    backups = sorted(p.name for p in db.get_backups_dir().glob("jobs_*.db"))
    assert len(backups) == 7
    assert backups == [
        "jobs_2026-12-04.db",
        "jobs_2026-12-05.db",
        "jobs_2026-12-06.db",
        "jobs_2026-12-07.db",
        "jobs_2026-12-08.db",
        "jobs_2026-12-09.db",
        "jobs_2026-12-10.db",
    ]


def test_batch_endpoint_triggers_daily_backup(client: TestClient, isolated_env: Path):
    resp = client.post("/api/jobs/batch", json={"jobs": []})
    assert resp.status_code == 200
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    expected_backup = isolated_env / "backups" / f"jobs_{today_str}.db"
    assert expected_backup.is_file()


# ---------------------------------------------------------------------------
# 4. 14-Day Lazy Auto-Archiving
# ---------------------------------------------------------------------------


def test_14_day_lazy_auto_archiving(client: TestClient):
    locations = client.get("/api/locations").json()
    remote_id = locations[0]["id"]

    now = datetime.now(timezone.utc)
    stale_ts = (now - timedelta(days=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
    aging_ts = (now - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    applied_old_ts = (now - timedelta(days=20)).strftime("%Y-%m-%dT%H:%M:%SZ")

    with db.open_connection() as conn:
        rows = [
            ("stale::inbox::1", "https://example.com/1", "Stale Inbox Role", "OldCo", "Inbox", stale_ts),
            ("aging::inbox::1", "https://example.com/2", "Aging Inbox Role", "MidCo", "Inbox", aging_ts),
            ("old::applied::1", "https://example.com/3", "Old Applied Role", "DoneCo", "Applied", applied_old_ts),
        ]
        for fp, url, title, company, status, ts in rows:
            conn.execute(
                """
                INSERT INTO jobs (
                    fingerprint, url, title, company, location_id, work_mode,
                    source_board, status, confidence_score, clearance_mentioned,
                    summary, strengths, gaps, extracted_yoe, extracted_salary,
                    description, user_notes, posted_at, created_at, last_activity_at
                )
                VALUES (?, ?, ?, ?, ?, 'Remote', 'indeed', ?, 88, 0,
                        'Summary', '[]', '[]', '1-2 years', NULL,
                        'Desc', '', ?, ?, ?)
                """,
                (fp, url, title, company, remote_id, status, ts, ts, ts),
            )

    active_jobs = client.get("/api/jobs").json()
    active_titles = {job["title"] for job in active_jobs}
    assert "Stale Inbox Role" not in active_titles
    assert "Aging Inbox Role" in active_titles
    assert "Old Applied Role" in active_titles

    all_jobs = client.get("/api/jobs", params={"include_archived": "true"}).json()
    stale_job = next(job for job in all_jobs if job["title"] == "Stale Inbox Role")
    assert stale_job["status"] == "Archived"
    assert stale_job["last_activity_at"] == stale_ts


# ---------------------------------------------------------------------------
# 5. Neutral Seed, Legacy Config Merge, Export, Scrape Trigger & SPA Fallback
# ---------------------------------------------------------------------------


def test_health_neutral_seed_legacy_config_resume_and_spa(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    assert client.get("/api/health").json() == {"status": "ok"}

    # Neutral public seed: Remote (US), empty target_roles, resume_template.md
    locations = client.get("/api/locations").json()
    assert len(locations) == 1
    assert locations[0]["name"] == "Remote (US)"
    assert locations[0]["enabled"] is True

    cfg = client.get("/api/config").json()
    assert cfg["target_roles"] == []
    assert cfg["confidence_threshold"] == 80
    assert cfg["lookback_hours"] == 48
    assert cfg["clearance_status"] == "None"
    assert "max_yoe_years" not in cfg
    assert "filter_senior_title_levels" not in cfg

    res = client.get("/api/resume").json()
    assert res["filename"] == DEFAULT_RESUME_FILENAME
    assert "Getting Started" in res["content"]

    # Legacy DB row with missing clearance_status OR obsolete max_yoe_years/filter_senior_title_levels keys must load cleanly
    legacy_blob = {
        "target_roles": ["Product Manager"],
        "experience_range": "3-5 years",
        "blocked_titles": ["Intern"],
        "blocked_cohorts": [],
        "confidence_threshold": 82,
        "lookback_hours": 24,
        "global_scoring_notes": "",
        "max_yoe_years": 2,
        "filter_senior_title_levels": True,
    }
    with db.open_connection() as conn:
        conn.execute("UPDATE config SET data = ? WHERE id = 1", (json.dumps(legacy_blob),))
    merged_cfg = client.get("/api/config").json()
    assert merged_cfg["target_roles"] == ["Product Manager"]
    assert merged_cfg["experience_range"] == "3-5 years"
    assert merged_cfg["clearance_status"] == "None"
    assert "max_yoe_years" not in merged_cfg
    assert "filter_senior_title_levels" not in merged_cfg

    # Resume upload accepts .md and rejects unsupported extensions
    bad_upload = client.post(
        "/api/resume/upload",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad_upload.status_code == 400

    good_upload = client.post(
        "/api/resume/upload",
        files={"file": ("my_resume.md", b"# Candidate\nFinancial Modeling & SQL", "text/markdown")},
    )
    assert good_upload.status_code == 200
    assert good_upload.json()["filename"] == "my_resume.md"
    assert "Financial Modeling" in good_upload.json()["content"]

    # Static SPA fallback
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html><body>JobTrack SPA</body></html>", encoding="utf-8")
    monkeypatch.setenv("STATIC_DIR", str(static_dir))

    spa_resp = client.get("/some/client/route")
    assert spa_resp.status_code == 200
    assert "JobTrack SPA" in spa_resp.text

    api_404 = client.get("/api/nonexistent-endpoint")
    assert api_404.status_code == 404


def test_jobs_export_csv_and_json(client: TestClient):
    loc_id = client.get("/api/locations").json()[0]["id"]
    client.post(
        "/api/jobs/batch",
        json={
            "jobs": [
                {
                    "fingerprint": compute_fingerprint("Contoso", "Project Manager", loc_id),
                    "url": "https://example.com/pm-1",
                    "title": "Project Manager",
                    "company": "Contoso",
                    "location_id": loc_id,
                    "work_mode": "Remote",
                    "source_board": "indeed",
                    "confidence_score": 88,
                    "clearance_mentioned": False,
                    "summary": "Strong agile & stakeholder match.",
                    "strengths": ["PMP", "Budgeting"],
                    "gaps": ["Jira Admin"],
                    "extracted_yoe": "2-4 years",
                    "extracted_salary": "$95,000 - $115,000",
                    "description": "Remote PM role.",
                    "posted_at": "2026-12-25T12:00:00Z",
                }
            ]
        },
    )

    csv_resp = client.get("/api/jobs/export", params={"format": "csv"})
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "jobs_export.csv" in csv_resp.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    assert len(rows) == 1
    assert rows[0]["title"] == "Project Manager"
    assert rows[0]["strengths"] == "PMP; Budgeting"

    json_resp = client.get("/api/jobs/export", params={"format": "json"})
    assert json_resp.status_code == 200
    assert "jobs_export.json" in json_resp.headers["content-disposition"]
    exported = json_resp.json()
    assert len(exported) == 1
    assert exported[0]["company"] == "Contoso"


def test_in_ui_scrape_trigger_single_flight_and_status(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    # Mock subprocess.Popen so we test real single-flight concurrency & log streaming cleanly
    class FakePopen:
        def __init__(self, cmd, **kwargs):
            self.cmd = cmd
            self.returncode = None
            self.stdout = self._gen()

        def _gen(self):
            yield "Starting scrape...\n"
            time.sleep(0.25)
            yield "Run complete: added=1\n"

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            time.sleep(0.05)
            self.returncode = 0
            return 0

        def terminate(self):
            self.returncode = 0

        def kill(self):
            self.returncode = -9

    monkeypatch.setattr("backend.main.subprocess.Popen", FakePopen)

    start1 = client.post("/api/scrape/start", json={"hours": 48, "location": "Remote (US)"})
    assert start1.status_code == 202
    assert start1.json()["running"] is True

    # Second concurrent start must return 409 Conflict
    start2 = client.post("/api/scrape/start", json={"hours": 48})
    assert start2.status_code == 409

    # Poll until finished
    deadline = time.time() + 3.0
    final_status = None
    while time.time() < deadline:
        st = client.get("/api/scrape/status").json()
        if not st["running"]:
            final_status = st
            break
        time.sleep(0.05)

    assert final_status is not None
    assert final_status["exit_code"] == 0
    assert "Run complete: added=1" in final_status["logs"]
    _scrape_manager.shutdown()


# ---------------------------------------------------------------------------
# 6. Worker Provider Routing, Rate-Limit Detection, Built In & Fallbacks
# ---------------------------------------------------------------------------


def test_worker_rate_limit_detection_cli_and_provider_routing(monkeypatch: pytest.MonkeyPatch):
    assert is_rate_limit_or_block_error("response status code 429 (blocked: use a proxy)") is True
    assert is_rate_limit_or_block_error("response status code 307") is True
    assert is_rate_limit_or_block_error("HTTP 403 Forbidden") is True
    assert is_rate_limit_or_block_error("location 'Foo' not found") is False

    assert is_fatal_gemini_auth_error("Error code: 400 - 'API_KEY_INVALID'") is True
    assert is_fatal_gemini_auth_error("API key not valid. Please pass a valid API key.") is True
    assert is_fatal_gemini_auth_error("timeout reading response") is False

    args = parse_args(
        ["--hours", "48", "--location", "Remote (US)", "--sites", "indeed,glassdoor", "--results", "10", "--dry-run"]
    )
    assert args.hours == 48
    assert args.location == "Remote (US)"
    assert args.sites == "indeed,glassdoor"
    assert args.results == 10
    assert args.dry_run is True

    # OpenAI Cloud auto-defaults when OPENAI_API_KEY is set and LOCAL_LLM_URL is unset
    monkeypatch.delenv("LOCAL_LLM_URL", raising=False)
    monkeypatch.delenv("LOCAL_LLM_MODEL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-123")
    url, model, key = resolve_llm_settings("openai", in_docker=False)
    assert url == "https://api.openai.com/v1"
    assert model == "gpt-4o-mini"
    assert key == "sk-test-key-123"

    # Docker localhost rewrite routes localhost -> host.docker.internal inside containers
    assert _rewrite_localhost_for_docker("http://localhost:11434", in_docker=True) == "http://host.docker.internal:11434"
    assert _rewrite_localhost_for_docker("http://127.0.0.1:8001/v1", in_docker=True) == "http://host.docker.internal:8001/v1"
    assert _rewrite_localhost_for_docker("https://api.openai.com/v1", in_docker=True) == "https://api.openai.com/v1"
    assert _rewrite_localhost_for_docker("http://localhost:11434", in_docker=False) == "http://localhost:11434"


def test_builtin_scraper_uses_role_filtered_urls_only():
    requested_urls: list[str] = []

    class FakeResp:
        status_code = 200
        text = "<html><body></body></html>"

    class FakeSession:
        def get(self, url, headers=None, timeout=10):
            requested_urls.append(url)
            return FakeResp()

    jobs, warnings = scrape_builtin(
        "builtinchicago.org",
        target_roles=["Financial Analyst", "Project Manager", "Data Analyst"],
        location_name="Chicago",
        max_requests=2,
        session=FakeSession(),
    )
    assert jobs == []
    assert warnings == []
    assert requested_urls == [
        "https://builtinchicago.org/jobs?search=Financial+Analyst",
        "https://builtinchicago.org/jobs?search=Project+Manager",
    ]


def test_gemini_multi_model_fallback_and_cooldown():
    chain = build_model_chain("gemini-helium", ["gemini-4-hydrogen", "gemini-helium", "gemini-3.5-flash-lite"])
    assert chain == ["gemini-helium", "gemini-4-hydrogen", "gemini-3.5-flash-lite"]

    assert is_retryable_gemini_model_error("Error code: 503 - service_unavailable high demand") is True
    assert is_retryable_gemini_model_error("Error code: 429 - RESOURCE_EXHAUSTED") is True
    assert is_retryable_gemini_model_error("Error code: 400 - API_KEY_INVALID") is False

    calls: list[str] = []

    class FakeInteraction:
        def __init__(self, output_text: str):
            self.output_text = output_text

    class FakeInteractions:
        def create(self, *, model: str, **kwargs):
            calls.append(model)
            if model == "gemini-helium":
                raise RuntimeError("Error code: 503 - gemini-helium is currently experiencing high demand")
            if model == "gemini-4-hydrogen":
                raise RuntimeError("Error code: 429 - RESOURCE_EXHAUSTED quota")
            return FakeInteraction(
                JobScoreResult(
                    confidence_score=89,
                    should_add=True,
                    rejection_reason="none",
                    clearance_mentioned=False,
                    summary="Great fit.",
                    strengths=["Forecasting", "SQL"],
                    gaps=[],
                    extracted_yoe="1-2 years",
                    extracted_salary="$95,000",
                ).model_dump_json()
            )

    class FakeClient:
        interactions = FakeInteractions()

    cooldowns: dict[str, float] = {}
    job = {"title": "Financial Analyst", "company": "Acme", "url": "https://example.com/1", "description": "FP&A SQL"}
    loc = {"id": 1, "name": "Chicago", "search_terms": ["Chicago, IL"], "location_notes": ""}

    res1, used1 = score_job_with_fallback(
        job,
        loc,
        DEFAULT_CONFIG,
        "Candidate resume",
        client=FakeClient(),
        models=chain,
        model_cooldowns=cooldowns,
    )
    assert res1.should_add is True
    assert used1 == "gemini-3.5-flash-lite"
    assert calls == ["gemini-helium", "gemini-4-hydrogen", "gemini-3.5-flash-lite"]
    assert "gemini-helium" in cooldowns
    assert "gemini-4-hydrogen" in cooldowns

    calls.clear()
    res2, used2 = score_job_with_fallback(
        job,
        loc,
        DEFAULT_CONFIG,
        "Candidate resume",
        client=FakeClient(),
        models=chain,
        model_cooldowns=cooldowns,
    )
    assert res2.should_add is True
    assert used2 == "gemini-3.5-flash-lite"
    assert calls == ["gemini-3.5-flash-lite"]

    class AuthFailInteractions:
        def create(self, *, model: str, **kwargs):
            calls.append(model)
            raise RuntimeError("Error code: 400 - API_KEY_INVALID")

    class AuthFailClient:
        interactions = AuthFailInteractions()

    calls.clear()
    with pytest.raises(RuntimeError, match="API_KEY_INVALID"):
        score_job_with_fallback(
            job,
            loc,
            DEFAULT_CONFIG,
            "Candidate resume",
            client=AuthFailClient(),
            models=chain,
            model_cooldowns={},
        )
    assert calls == ["gemini-helium"]


def test_local_ollama_and_openai_compat_scoring():
    job = {"title": "Operations Analyst", "company": "Acme", "url": "https://example.com/1", "description": "SQL Excel"}
    loc = {"id": 1, "name": "Chicago", "search_terms": ["Chicago, IL"], "location_notes": "Chicago only."}

    sample_json = JobScoreResult(
        confidence_score=87,
        should_add=True,
        rejection_reason="none",
        clearance_mentioned=False,
        summary="Strong local GPU match.",
        strengths=["SQL", "Process improvement"],
        gaps=[],
        extracted_yoe="1-2 years",
        extracted_salary="$90,000",
    ).model_dump_json()

    ollama_calls: list[tuple[str, dict]] = []

    class FakeOllamaResp:
        status_code = 200
        text = ""

        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": f"<think>reasoning</think>\n```json\n{sample_json}\n```"}}

    class FakeOllamaSession:
        def post(self, url, json=None, timeout=180):
            ollama_calls.append((url, json))
            return FakeOllamaResp()

    res_ol = score_job_with_ollama(
        job,
        loc,
        DEFAULT_CONFIG,
        "Candidate resume",
        base_url="http://localhost:11434",
        model="qwen3:8b",
        num_ctx=16384,
        think=False,
        session=FakeOllamaSession(),
    )
    assert res_ol.should_add is True
    assert res_ol.confidence_score == 87
    assert ollama_calls[0][0] == "http://localhost:11434/api/chat"
    assert ollama_calls[0][1]["think"] is False
    assert ollama_calls[0][1]["options"]["num_ctx"] == 16384

    low_json = JobScoreResult(
        confidence_score=70,
        should_add=True,
        rejection_reason="none",
        clearance_mentioned=False,
        summary="Weak fit.",
        strengths=[],
        gaps=["Low match"],
        extracted_yoe="2 years",
        extracted_salary=None,
    ).model_dump_json()

    class FakeOAIResp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": low_json}}]}

    class FakeOAISession:
        def post(self, url, json=None, headers=None, timeout=180):
            assert url == "http://localhost:8001/v1/chat/completions"
            assert json["response_format"]["type"] == "json_schema"
            assert json["response_format"]["json_schema"]["schema"]["additionalProperties"] is False
            return FakeOAIResp()

    res_oai = score_job_with_openai_compat(
        job,
        loc,
        DEFAULT_CONFIG,
        "Candidate resume",
        base_url="http://localhost:8001/v1",
        model="qwen3:8b",
        session=FakeOAISession(),
    )
    assert res_oai.should_add is False
    assert res_oai.rejection_reason == "below_threshold"


# ---------------------------------------------------------------------------
# 7. GitHub Hygiene: Zero Personal PII or Machine-Specific Paths in Repo
# ---------------------------------------------------------------------------


def test_repo_contains_no_personal_pii_or_machine_paths():
    skip_dirs = {".venv", "venv", "node_modules", "dist", "data", "models", "__pycache__", ".pytest_cache", ".git"}
    skip_files = {".env", "test_job_tracker.py"}
    forbidden = re.compile(
        r"(?i)(melvin|quintanilla|gaithersburg|E:\\melvi|E:/melvi|local-llm-ollama|qwen3-8b-local)"
    )

    offenders: list[str] = []
    for path in PROJECT_ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in skip_dirs for part in path.parts):
            continue
        if path.name in skip_files or path.suffix.lower() in {".png", ".jpg", ".ico", ".db", ".woff2"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if forbidden.search(text):
            offenders.append(str(path.relative_to(PROJECT_ROOT)))

    assert offenders == [], f"Found personal PII or machine-specific paths in tracked files: {offenders}"


def test_public_release_packaging_and_hardware_guide_hygiene():
    # 1. docker-compose.yml must not shadow LOCAL_LLM_URL or LOCAL_LLM_MODEL on app/worker with Ollama defaults
    compose_text = (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "LOCAL_LLM_URL: ${LOCAL_LLM_URL:-http://" not in compose_text
    assert "LOCAL_LLM_MODEL: ${LOCAL_LLM_MODEL:-qwen" not in compose_text
    assert "LOCAL_LLM_URL: ${LOCAL_LLM_URL:-}" in compose_text
    assert "LOCAL_LLM_MODEL: ${LOCAL_LLM_MODEL:-}" in compose_text

    # 2. Clean repo documentation layout (docs/ folder + root entrypoints + LICENSE; internal PROGRESS.md gitignored)
    assert (PROJECT_ROOT / "README.md").is_file()
    assert (PROJECT_ROOT / "AGENTS.md").is_file()
    assert (PROJECT_ROOT / "LICENSE").is_file()
    assert (PROJECT_ROOT / "docs" / "CONTRACTS.md").is_file()
    assert (PROJECT_ROOT / "docs" / "MODELS.md").is_file()
    assert not (PROJECT_ROOT / "CONTRACTS.md").exists()
    assert not (PROJECT_ROOT / "MODELS.md").exists()
    assert not (PROJECT_ROOT / "PROGRESS.md").exists()
    gitignore_text = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "docs/PROGRESS.md" in gitignore_text

    # 3. docs/MODELS.md covers AMD Radeon RX 570 (both 4 GB & 8 GB VRAM), macOS Ollama setup, and valid Docker container names
    models_text = (PROJECT_ROOT / "docs" / "MODELS.md").read_text(encoding="utf-8")
    assert "RX 570" in models_text
    assert "4 GB" in models_text and "8 GB" in models_text
    assert "OLLAMA_VULKAN=1" in models_text
    assert "brew services start ollama" in models_text
    assert "host.docker.internal:11434/api/tags" in models_text
    assert "docker exec job-tracker-ollama " not in models_text

    # 4. start.sh must use LF line endings (no CRLF), avoid python3 -c, and automate host Ollama checks
    start_sh_bytes = (PROJECT_ROOT / "start.sh").read_bytes()
    assert b"\r\n" not in start_sh_bytes
    assert b"python3 -c" not in start_sh_bytes
    start_sh_text = start_sh_bytes.decode("utf-8")
    assert "ensure_host_ollama" in start_sh_text
    assert "ollama pull" in start_sh_text

    # 4. .gitattributes enforces LF on shell scripts
    gitattributes = (PROJECT_ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.sh text eol=lf" in gitattributes


def test_resume_upload_rejects_empty_text_pdf(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    class FakePage:
        def extract_text(self):
            return "   "

    class FakePdfReader:
        def __init__(self, _stream):
            self.pages = [FakePage()]

    monkeypatch.setattr("backend.main.PdfReader", FakePdfReader)
    resp = client.post(
        "/api/resume/upload",
        files={"file": ("scanned_resume.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")},
    )
    assert resp.status_code == 400
    assert "selectable text" in resp.json()["detail"].lower()


# ---------------------------------------------------------------------------
# 8. v1.1: Status Events, Analytics Funnel, Watchlists, ATS/USAJOBS & Alerts
# ---------------------------------------------------------------------------


def test_v11_config_watchlists_notification_threshold_and_legacy_merge(client: TestClient):
    cfg = client.get("/api/config").json()
    assert cfg["company_watchlists"] == []
    assert cfg["notification_threshold"] is None

    updated_payload = {
        "target_roles": ["Operations Analyst"],
        "experience_range": "0-3 years",
        "blocked_titles": ["Intern"],
        "blocked_cohorts": [],
        "confidence_threshold": 80,
        "lookback_hours": 48,
        "global_scoring_notes": "",
        "clearance_status": "None",
        "company_watchlists": ["greenhouse:acme", "https://jobs.lever.co/northwind"],
        "notification_threshold": 90,
    }
    put_resp = client.put("/api/config", json=updated_payload)
    assert put_resp.status_code == 200
    body = put_resp.json()
    assert body["company_watchlists"] == ["greenhouse:acme", "https://jobs.lever.co/northwind"]
    assert body["notification_threshold"] == 90

    bad_resp = client.put("/api/config", json={**updated_payload, "notification_threshold": 49})
    assert bad_resp.status_code == 422
    bad_resp_hi = client.put("/api/config", json={**updated_payload, "notification_threshold": 101})
    assert bad_resp_hi.status_code == 422

    # Legacy DB row missing new v1.1 keys merges defaults cleanly
    legacy = {k: v for k, v in updated_payload.items() if k not in {"company_watchlists", "notification_threshold"}}
    with db.open_connection() as conn:
        conn.execute("UPDATE config SET data = ? WHERE id = 1", (json.dumps(legacy),))
    merged = client.get("/api/config").json()
    assert merged["company_watchlists"] == []
    assert merged["notification_threshold"] is None


def test_v11_status_events_backfill_and_archive_logging(isolated_env: Path):
    db.init_db()
    now_dt = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)
    created_old = "2026-12-01T12:00:00Z"
    activity_old = "2026-12-05T12:00:00Z"

    with db.open_connection() as conn:
        conn.execute(
            "INSERT INTO locations (name, search_terms, enabled, builtin_slug, location_notes, created_at) VALUES (?, ?, 1, NULL, '', ?)",
            ("Remote (US)", '["Remote"]', created_old),
        )
        loc_id = int(conn.execute("SELECT id FROM locations LIMIT 1").fetchone()["id"])
        # Pre-existing job with status='Interview' and stale Inbox job (no events yet)
        conn.execute(
            """
            INSERT INTO jobs (
                fingerprint, url, title, company, location_id, work_mode, source_board,
                status, confidence_score, clearance_mentioned, summary, strengths, gaps,
                extracted_yoe, extracted_salary, description, user_notes, posted_at,
                created_at, last_activity_at
            )
            VALUES
                ('co::role1::1', 'https://example.com/1', 'Role 1', 'Co', ?, 'Remote', 'indeed', 'Interview', 92, 0, '', '[]', '[]', '', NULL, '', '', NULL, ?, ?),
                ('co::role2::1', 'https://example.com/2', 'Role 2', 'Co', ?, 'Remote', 'greenhouse', 'Inbox', 84, 0, '', '[]', '[]', '', NULL, '', '', NULL, ?, ?)
            """,
            (loc_id, created_old, activity_old, loc_id, created_old, activity_old),
        )

    # Calling init_db twice must backfill idempotently without duplicating events
    db.init_db()
    db.init_db()

    with db.open_connection() as conn:
        ev1 = conn.execute(
            "SELECT from_status, to_status, changed_at FROM job_status_events WHERE job_id = 1 ORDER BY id ASC"
        ).fetchall()
        assert [(r["from_status"], r["to_status"], r["changed_at"]) for r in ev1] == [
            (None, "Inbox", created_old),
            ("Inbox", "Interview", activity_old),
        ]
        ev2 = conn.execute(
            "SELECT from_status, to_status FROM job_status_events WHERE job_id = 2 ORDER BY id ASC"
        ).fetchall()
        assert [(r["from_status"], r["to_status"]) for r in ev2] == [(None, "Inbox")]

        archived = db.archive_stale_inbox_jobs(conn, now_utc=now_dt)
        assert archived == 1
        ev2_after = conn.execute(
            "SELECT from_status, to_status, changed_at FROM job_status_events WHERE job_id = 2 ORDER BY id ASC"
        ).fetchall()
        assert [(r["from_status"], r["to_status"]) for r in ev2_after] == [
            (None, "Inbox"),
            ("Inbox", "Archived"),
        ]
        assert ev2_after[1]["changed_at"] == "2026-12-29T12:00:00Z"


def test_v11_analytics_funnel_timelines_and_scoping(client: TestClient):
    loc1_id = client.get("/api/locations").json()[0]["id"]
    loc2_id = client.post(
        "/api/locations",
        json={"name": "Chicago", "search_terms": ["Chicago, IL"], "enabled": True},
    ).json()["id"]

    # Insert jobs via batch API so initial Inbox events are logged
    batch_resp = client.post(
        "/api/jobs/batch",
        json={
            "jobs": [
                {
                    "fingerprint": compute_fingerprint("Acme", "Analyst A", loc1_id),
                    "url": "https://example.com/a",
                    "title": "Analyst A",
                    "company": "Acme",
                    "location_id": loc1_id,
                    "work_mode": "Remote",
                    "source_board": "greenhouse",
                    "confidence_score": 92,
                },
                {
                    "fingerprint": compute_fingerprint("Beta", "Analyst B", loc1_id),
                    "url": "https://example.com/b",
                    "title": "Analyst B",
                    "company": "Beta",
                    "location_id": loc1_id,
                    "work_mode": "Remote",
                    "source_board": "indeed",
                    "confidence_score": 84,
                },
                {
                    "fingerprint": compute_fingerprint("Gamma", "Analyst C", loc2_id),
                    "url": "https://example.com/c",
                    "title": "Analyst C",
                    "company": "Gamma",
                    "location_id": loc2_id,
                    "work_mode": "Hybrid",
                    "source_board": "lever",
                    "confidence_score": 76,
                },
            ]
        },
    )
    job_a, job_b, job_c = batch_resp.json()["added_ids"]

    # Job A: Inbox -> Applied -> Interview -> Rejected (MUST still count toward Applied & Interview!)
    assert client.patch(f"/api/jobs/{job_a}", json={"status": "Applied"}).status_code == 200
    assert client.patch(f"/api/jobs/{job_a}", json={"status": "Interview"}).status_code == 200
    assert client.patch(f"/api/jobs/{job_a}", json={"status": "Rejected"}).status_code == 200

    # Job B: Applied -> Waiting -> Offer
    assert client.patch(f"/api/jobs/{job_b}", json={"status": "Applied"}).status_code == 200
    assert client.patch(f"/api/jobs/{job_b}", json={"status": "Offer"}).status_code == 200

    # Overwrite timestamps deterministically to test avg/median timelines
    now = datetime.now(timezone.utc).replace(microsecond=0)
    def _iso(days_ago: int) -> str:
        return (now - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")

    with db.open_connection() as conn:
        conn.execute("UPDATE jobs SET created_at = ? WHERE id = ?", (_iso(10), job_a))
        conn.execute("UPDATE jobs SET created_at = ? WHERE id = ?", (_iso(10), job_b))
        conn.execute("UPDATE jobs SET created_at = ? WHERE id = ?", (_iso(60), job_c))
        conn.execute("DELETE FROM job_status_events WHERE job_id IN (?, ?)", (job_a, job_b))
        conn.executemany(
            "INSERT INTO job_status_events (job_id, from_status, to_status, changed_at) VALUES (?, ?, ?, ?)",
            [
                (job_a, None, "Inbox", _iso(10)),
                (job_a, "Inbox", "Applied", _iso(9)),      # inbox->applied = 1d
                (job_a, "Applied", "Interview", _iso(5)),  # applied->resp = 4d, applied->interview = 4d
                (job_a, "Interview", "Rejected", _iso(2)),
                (job_b, None, "Inbox", _iso(10)),
                (job_b, "Inbox", "Applied", _iso(7)),      # inbox->applied = 3d
                (job_b, "Applied", "Offer", _iso(1)),      # applied->resp = 6d
            ],
        )

    client.post(
        "/api/jobs/filtered",
        json={
            "items": [
                {"fingerprint": f"x::y::{loc1_id}", "url": "", "reason": "blocked_title"},
                {"fingerprint": f"x::z::{loc1_id}", "url": "", "reason": "blocked_title"},
                {"fingerprint": f"x::w::{loc2_id}", "url": "", "reason": "below_threshold"},
            ]
        },
    )
    client.post(
        "/api/runs",
        json={"locations_run": ["Remote (US)"], "scraped_count": 40, "added_count": 2, "filtered_count": 10},
    )
    client.post(
        "/api/runs",
        json={"locations_run": ["Chicago"], "scraped_count": 25, "added_count": 1, "filtered_count": 5},
    )

    all_analytics = client.get("/api/analytics").json()
    assert all_analytics["summary"]["total_jobs"] == 3
    assert all_analytics["summary"]["total_scraped"] == 65
    assert all_analytics["summary"]["rejected_count"] == 1
    assert all_analytics["summary"]["offer_count"] == 1
    # Funnel stage reach keeps Interview even after Job A moved to Rejected
    funnel_map = {s["stage"]: s for s in all_analytics["funnel"]}
    assert funnel_map["Added"]["count"] == 3
    assert funnel_map["Applied"]["count"] == 2
    assert funnel_map["Interview"]["count"] == 2  # Job A (Interview->Rejected) + Job B (Offer)
    assert funnel_map["Offer"]["count"] == 1
    assert all_analytics["response_timelines"]["inbox_to_applied_avg_days"] == 2.0
    assert all_analytics["response_timelines"]["inbox_to_applied_median_days"] == 2.0
    assert all_analytics["response_timelines"]["applied_to_response_avg_days"] == 5.0
    assert all_analytics["response_timelines"]["applied_to_response_median_days"] == 5.0
    assert all_analytics["response_timelines"]["applied_to_interview_median_days"] == 4.0
    assert [b["band"] for b in all_analytics["by_score_band"]] == ["90-100", "80-89", "70-79", "<70"]
    assert len(all_analytics["weekly_activity"]) == 8
    assert all_analytics["filter_reasons"][0] == {"reason": "blocked_title", "count": 2}

    # Location + days scoping
    scoped = client.get("/api/analytics", params={"location_id": loc1_id, "days": 30}).json()
    assert scoped["summary"]["total_jobs"] == 2
    assert scoped["summary"]["total_scraped"] == 40
    assert scoped["filter_reasons"] == [{"reason": "blocked_title", "count": 2}]


def test_v11_ats_watchlist_scraper_parsers_cache_and_errors():
    assert parse_watchlist_entry("greenhouse:acme-corp") == ("greenhouse", "acme-corp")
    assert parse_watchlist_entry("lever:northwind") == ("lever", "northwind")
    assert parse_watchlist_entry("ashby:contoso") == ("ashby", "contoso")
    assert parse_watchlist_entry("https://boards.greenhouse.io/acme-corp/jobs/123?gh_src=abc") == ("greenhouse", "acme-corp")
    assert parse_watchlist_entry("https://job-boards.greenhouse.io/exampleco") == ("greenhouse", "exampleco")
    assert parse_watchlist_entry("https://jobs.lever.co/northwind/abc-123") == ("lever", "northwind")
    assert parse_watchlist_entry("https://jobs.ashbyhq.com/contoso/role") == ("ashby", "contoso")
    assert parse_watchlist_entry("invalid-entry") is None

    gh_jobs = parse_greenhouse_response(
        {
            "jobs": [
                {
                    "title": "Financial Analyst",
                    "company_name": "Acme Corp",
                    "absolute_url": "https://boards.greenhouse.io/acme/jobs/1",
                    "location": {"name": "Chicago, IL"},
                    "content": "&lt;p&gt;Build models. $90,000 - $110,000&lt;/p&gt;",
                    "first_published": "2026-12-28T10:00:00-05:00",
                }
            ]
        },
        "acme",
    )
    assert len(gh_jobs) == 1
    assert gh_jobs[0]["source_board"] == "greenhouse"
    assert gh_jobs[0]["posted_at"] == "2026-12-28T15:00:00Z"
    assert "Build models." in gh_jobs[0]["description"]
    assert "$90,000 - $110,000" in (gh_jobs[0]["extracted_salary"] or "")

    lever_jobs = parse_lever_response(
        [
            {
                "text": "Operations Specialist",
                "hostedUrl": "https://jobs.lever.co/northwind/1",
                "categories": {"location": "Remote - US"},
                "workplaceType": "remote",
                "descriptionPlain": "Streamline logistics.",
                "createdAt": 1798470000000,
                "salaryRange": {"min": 80000, "max": 95000, "currency": "USD", "interval": "per-year-salary"},
            }
        ],
        "northwind",
    )
    assert len(lever_jobs) == 1
    assert lever_jobs[0]["source_board"] == "lever"
    assert lever_jobs[0]["work_mode"] == "Remote"
    assert lever_jobs[0]["posted_at"] is not None

    ashby_jobs = parse_ashby_response(
        {
            "jobs": [
                {
                    "title": "Product Analyst",
                    "jobUrl": "https://jobs.ashbyhq.com/contoso/1",
                    "location": "New York, NY",
                    "isRemote": True,
                    "descriptionHtml": "<p>Analyze funnels.</p>",
                    "publishedAt": "2026-12-28T12:00:00Z",
                    "compensation": {"compensationTierSummary": "$100K – $125K"},
                }
            ]
        },
        "contoso",
    )
    assert len(ashby_jobs) == 1
    assert ashby_jobs[0]["source_board"] == "ashby"
    assert ashby_jobs[0]["work_mode"] == "Remote"
    assert ashby_jobs[0]["extracted_salary"] == "$100K – $125K"

    # Broad location + role pre-filter
    kept_chi = filter_ats_jobs_for_location(
        gh_jobs + lever_jobs,
        ["Financial Analyst"],
        {"name": "Chicago", "search_terms": ["Chicago, IL"]},
    )
    assert [j["title"] for j in kept_chi] == ["Financial Analyst"]

    # Cache fetches each watched board once across locations & handles HTTP 500 gracefully
    calls: list[str] = []

    class FakeResp:
        def __init__(self, status_code: int, payload: Any):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    class FakeSession:
        def get(self, url, headers=None, timeout=10):
            calls.append(url)
            if "broken" in url:
                return FakeResp(500, {})
            return FakeResp(
                200,
                {
                    "jobs": [
                        {
                            "title": "Financial Analyst",
                            "absolute_url": "https://boards.greenhouse.io/acme/jobs/1",
                            "location": {"name": "Chicago, IL"},
                            "content": "FP&A — fully on-site role in downtown Chicago.",
                        }
                    ]
                },
            )

    cache: dict = {}
    session = FakeSession()
    jobs1, warns1 = scrape_company_watchlists(
        ["greenhouse:acme", "greenhouse:broken", "bad-entry"],
        {"name": "Chicago", "search_terms": ["Chicago, IL"]},
        ["Financial Analyst"],
        cache=cache,
        session=session,
    )
    jobs2, _ = scrape_company_watchlists(
        ["greenhouse:acme"],
        {"name": "Remote (US)", "search_terms": ["Remote"]},
        ["Financial Analyst"],
        cache=cache,
        session=session,
    )
    assert len(jobs1) == 1
    assert jobs2 == []
    assert any("500" in w for w in warns1)
    assert any("bad-entry" in w for w in warns1)
    assert sum("acme" in u for u in calls) == 1


def test_v11_usajobs_scraper_opt_in_parser_and_errors(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("USAJOBS_API_KEY", raising=False)
    monkeypatch.delenv("USAJOBS_EMAIL", raising=False)
    jobs, warns = scrape_usajobs({"name": "Remote (US)", "search_terms": ["Remote"]}, ["Analyst"])
    assert jobs == []
    assert warns == []

    parsed = parse_usajobs_response(
        {
            "SearchResult": {
                "SearchResultItems": [
                    {
                        "MatchedObjectDescriptor": {
                            "PositionTitle": "Budget Analyst",
                            "OrganizationName": "Department of Example",
                            "PositionURI": "https://www.usajobs.gov/job/12345",
                            "PositionLocationDisplay": "Anywhere in the U.S. (remote job)",
                            "PublicationStartDate": "2026-12-28",
                            "QualificationSummary": "Federal budget analysis.",
                            "PositionRemuneration": [
                                {"MinimumRange": "75000", "MaximumRange": "95000", "RateIntervalCode": "PA"}
                            ],
                            "UserArea": {
                                "Details": {
                                    "PositionRemoteIndicator": True,
                                    "SecurityClearance": "Public Trust",
                                    "MajorDuties": ["Manage forecasts."],
                                }
                            },
                        }
                    }
                ]
            }
        }
    )
    assert len(parsed) == 1
    assert parsed[0]["source_board"] == "usajobs"
    assert parsed[0]["work_mode"] == "Remote"
    assert parsed[0]["extracted_salary"] == "$75,000 - $95,000/yr"
    assert parsed[0]["posted_at"] == "2026-12-28T00:00:00Z"
    assert "Public Trust" in parsed[0]["description"]

    class FailSession:
        def get(self, url, headers=None, params=None, timeout=10):
            raise TimeoutError("timed out")

    _, fail_warns = scrape_usajobs(
        {"name": "Remote (US)", "search_terms": ["Remote"]},
        ["Budget Analyst"],
        api_key="test-key",
        email="tester@contoso.org",
        session=FailSession(),
    )
    assert len(fail_warns) == 1
    assert "timed out" in fail_warns[0]


def test_v11_notification_thresholds_and_ci_workflow(monkeypatch: pytest.MonkeyPatch):
    jobs_payload = [
        {"title": "Good Match", "company": "A", "confidence_score": 82},
        {"title": "Great Match", "company": "B", "confidence_score": 93},
    ]
    # Default (no custom notification_threshold) falls back to confidence_threshold
    sel_default, thr_default = select_notifiable_jobs(jobs_payload, {"confidence_threshold": 80, "notification_threshold": None})
    assert thr_default == 80
    assert len(sel_default) == 2

    # Custom config notification_threshold filters out 82% job while keeping 93%
    sel_custom, thr_custom = select_notifiable_jobs(jobs_payload, {"confidence_threshold": 80, "notification_threshold": 90})
    assert thr_custom == 90
    assert [j["title"] for j in sel_custom] == ["Great Match"]

    # CLI override wins over config
    sel_cli, thr_cli = select_notifiable_jobs(jobs_payload, {"confidence_threshold": 80, "notification_threshold": 90}, cli_notify_threshold=95)
    assert thr_cli == 95
    assert sel_cli == []

    # --test-notify triggers notification and exits 0 without backend calls
    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr("worker.scrape_and_score.send_notification", lambda title, message, url="": sent.append((title, message, url)) or True)
    rc = run_worker(["--test-notify"])
    assert rc == 0
    assert len(sent) == 1

    # GitHub Actions CI workflow exists and validates pytest, frontend build, and compose
    ci_path = PROJECT_ROOT / ".github" / "workflows" / "ci.yml"
    assert ci_path.is_file()
    ci_text = ci_path.read_text(encoding="utf-8")
    assert "pytest -v" in ci_text
    assert "npm run build" in ci_text
    assert "compose" in ci_text


# ---------------------------------------------------------------------------
# 9. v1.2: Stop Scrape, Webhooks, Sources, Remotive, SmartRecruiters, Manual Intake & Bulk Status
# ---------------------------------------------------------------------------


def test_v12_scrape_stop_and_sources_forwarding(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    # Idle stop returns 409 Conflict
    idle_stop = client.post("/api/scrape/stop")
    assert idle_stop.status_code == 409

    # Real short-lived child process that catches SIGTERM cleanly and prints status
    captured_cmds: list[list[str]] = []
    real_popen = subprocess.Popen

    child_script = (
        "import signal, sys, time\n"
        "def _stop(_sig, _frm):\n"
        "    print('caught SIGTERM', flush=True)\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, _stop)\n"
        "print('worker started', flush=True)\n"
        "time.sleep(30)\n"
    )

    def fake_popen(cmd, **kwargs):
        captured_cmds.append(list(cmd))
        return real_popen([sys.executable, "-c", child_script], **kwargs)

    monkeypatch.setattr("backend.main.subprocess.Popen", fake_popen)

    start_resp = client.post(
        "/api/scrape/start",
        json={"hours": 24, "sources": ["jobspy", "remotive"]},
    )
    assert start_resp.status_code == 202
    assert start_resp.json()["running"] is True
    assert start_resp.json()["cancelled"] is False
    assert len(captured_cmds) == 1
    cmd = captured_cmds[0]
    assert "--sources" in cmd
    sources_idx = cmd.index("--sources")
    assert cmd[sources_idx + 1] == "jobspy,remotive"

    # Wait briefly for child process to install SIGTERM handler
    deadline = time.time() + 3.0
    while time.time() < deadline:
        st = client.get("/api/scrape/status").json()
        if "worker started" in st["logs"]:
            break
        time.sleep(0.05)

    stop_resp = client.post("/api/scrape/stop")
    assert stop_resp.status_code == 200
    stopped = stop_resp.json()
    assert stopped["running"] is False
    assert stopped["cancelled"] is True
    assert stopped["finished_at"] is not None

    # Stopping again after completion returns 409
    assert client.post("/api/scrape/stop").status_code == 409
    _scrape_manager.shutdown()


def test_v12_webhooks_provider_detection_payloads_masking_and_endpoints(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    assert detect_webhook_provider("https://discord.com/api/webhooks/123456789/secret-tok") == "discord"
    assert detect_webhook_provider("https://discordapp.com/api/webhooks/987654321/other-tok") == "discord"
    assert detect_webhook_provider("https://hooks.slack.com/services/T00/B00/XXXX") == "slack"
    assert detect_webhook_provider("https://ntfy.sh/my-jobtrack-topic") == "ntfy"

    sample_jobs = [
        {"title": f"Role {i}", "company": f"Co {i}", "confidence_score": score, "url": f"https://example.com/{i}"}
        for i, score in enumerate([82, 95, 88, 91, 79, 98, 86])
    ]

    recorded: list[dict[str, Any]] = []

    class FakeResp:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def getcode(self):
            return self.status

    def fake_urlopen(req, timeout=10):
        recorded.append(
            {
                "url": req.full_url,
                "headers": {k.lower(): v for k, v in req.header_items()},
                "data": req.data.decode("utf-8"),
                "timeout": timeout,
            }
        )
        return FakeResp()

    monkeypatch.setattr("worker.notify.urlopen", fake_urlopen)

    # Discord: {"content": ...} <= 1900 chars, top 5 sorted by score desc
    discord_url = "https://discord.com/api/webhooks/12345678901234/discordSecretToken99"
    long_msg = "X" * 2500
    ok_d, prov_d, _ = send_webhook(discord_url, "High Match", long_msg, jobs=sample_jobs)
    assert ok_d is True
    assert prov_d == "discord"
    discord_payload = json.loads(recorded[-1]["data"])
    assert "content" in discord_payload
    assert len(discord_payload["content"]) <= 1900

    ok_d2, _, _ = send_webhook(discord_url, "High Match", "Found matches", jobs=sample_jobs)
    assert ok_d2 is True
    d2_content = json.loads(recorded[-1]["data"])["content"]
    top_scores = [int(s) for s in re.findall(r"\[(\d+)%\]", d2_content)]
    assert top_scores == [98, 95, 91, 88, 86]

    # Slack: {"text": ...}
    slack_url = "https://hooks.slack.com/services/T12345678/B12345678/slackSecretToken"
    ok_s, prov_s, _ = send_webhook(slack_url, "High Match", "Found matches", jobs=sample_jobs)
    assert ok_s is True
    assert prov_s == "slack"
    slack_payload = json.loads(recorded[-1]["data"])
    assert "text" in slack_payload
    assert "[98%]" in slack_payload["text"]
    assert "[82%]" not in slack_payload["text"]

    # ntfy: UTF-8 body + Title, Tags, Click headers
    ntfy_url = "https://ntfy.sh/jobtrack-alerts-topic"
    ok_n, prov_n, _ = send_webhook(
        ntfy_url,
        "High Match",
        "Found matches",
        url="http://localhost:8000",
        jobs=sample_jobs,
    )
    assert ok_n is True
    assert prov_n == "ntfy"
    ntfy_req = recorded[-1]
    assert ntfy_req["headers"]["title"] == "High Match"
    assert ntfy_req["headers"]["tags"] == "briefcase"
    assert ntfy_req["headers"]["click"] == "http://localhost:8000"
    assert "[98%]" in ntfy_req["data"]
    assert "[79%]" not in ntfy_req["data"]

    # Error handling masks raw webhook URL / token / secret path segments (URLError & HTTPError)
    def failing_urlopen(req, timeout=10):
        raise URLError(f"Failed connecting to {discord_url} with token discordSecretToken99")

    monkeypatch.setattr("worker.notify.urlopen", failing_urlopen)
    ok_err, prov_err, detail_err = send_webhook(discord_url, "Test", "Body")
    assert ok_err is False
    assert prov_err == "discord"
    assert discord_url not in detail_err
    assert "discordSecretToken99" not in detail_err
    assert "12345678901234" not in detail_err
    assert "/api/webhooks/" not in detail_err

    def http_error_urlopen(req, timeout=10):
        raise HTTPError(discord_url, 404, "Not Found", hdrs=None, fp=None)

    monkeypatch.setattr("worker.notify.urlopen", http_error_urlopen)
    ok_http, prov_http, detail_http = send_webhook(discord_url, "Test", "Body")
    assert ok_http is False
    assert prov_http == "discord"
    assert "404" in detail_http
    assert "discordSecretToken99" not in detail_http
    assert "12345678901234" not in detail_http

    # Config webhook_url validation & trimming
    base_cfg = {
        "target_roles": ["Data Analyst"],
        "experience_range": "0-3 years",
        "blocked_titles": ["Intern"],
        "blocked_cohorts": [],
        "confidence_threshold": 80,
        "lookback_hours": 48,
        "global_scoring_notes": "",
        "clearance_status": "None",
    }
    assert client.put("/api/config", json={**base_cfg, "webhook_url": "   "}).json()["webhook_url"] is None
    assert client.put("/api/config", json={**base_cfg, "webhook_url": "ftp://example.com/hook"}).status_code == 422
    assert client.put("/api/config", json={**base_cfg, "webhook_url": "javascript:alert(1)"}).status_code == 422

    # POST /api/webhook/test returns 400 when missing in payload and config
    assert client.post("/api/webhook/test", json={}).status_code == 400

    saved_resp = client.put("/api/config", json={**base_cfg, "webhook_url": slack_url})
    assert saved_resp.status_code == 200
    assert saved_resp.json()["webhook_url"] == slack_url

    def fake_send_webhook(url, title, message, **kwargs):
        return True, detect_webhook_provider(url), f"Mocked delivery to {detect_webhook_provider(url)}"

    monkeypatch.setattr("worker.notify.send_webhook", fake_send_webhook)

    # Falls back to saved config.webhook_url
    fallback_test = client.post("/api/webhook/test", json={})
    assert fallback_test.status_code == 200
    assert fallback_test.json() == {
        "ok": True,
        "provider": "slack",
        "detail": "Mocked delivery to slack",
    }

    # Explicit payload URL overrides saved config URL
    override_test = client.post("/api/webhook/test", json={"webhook_url": ntfy_url})
    assert override_test.status_code == 200
    assert override_test.json()["provider"] == "ntfy"
    assert override_test.json()["ok"] is True

    # Invalid scheme rejected with 422
    assert client.post("/api/webhook/test", json={"webhook_url": "ftp://bad.example/hook"}).status_code == 422

    # Threshold gating with notification_threshold and CLI override
    sel_cfg, thr_cfg = select_notifiable_jobs(
        sample_jobs,
        {"confidence_threshold": 80, "notification_threshold": 90},
    )
    assert thr_cfg == 90
    assert sorted(j["confidence_score"] for j in sel_cfg) == [91, 95, 98]
    sel_cli, thr_cli = select_notifiable_jobs(
        sample_jobs,
        {"confidence_threshold": 80, "notification_threshold": 90},
        cli_notify_threshold=96,
    )
    assert thr_cli == 96
    assert [j["confidence_score"] for j in sel_cli] == [98]


def test_v12_enabled_sources_legacy_merge_and_cli_override(client: TestClient):
    # Legacy SQLite config missing webhook_url, enabled_sources, and followup_days
    legacy_missing = {
        "target_roles": ["Business Analyst"],
        "experience_range": "1-3 years",
        "blocked_titles": ["Intern"],
        "blocked_cohorts": [],
        "confidence_threshold": 80,
        "lookback_hours": 48,
        "global_scoring_notes": "",
        "clearance_status": "None",
    }
    with db.open_connection() as conn:
        conn.execute("UPDATE config SET data = ? WHERE id = 1", (json.dumps(legacy_missing),))

    cfg = client.get("/api/config").json()
    assert cfg["webhook_url"] is None
    assert cfg["followup_days"] == 7
    assert cfg["enabled_sources"] == {
        "jobspy": True,
        "builtin": True,
        "watchlists": True,
        "usajobs": True,
        "remotive": True,
    }

    # Partial enabled_sources merges missing keys as True
    partial_sources = {**legacy_missing, "enabled_sources": {"jobspy": False}}
    with db.open_connection() as conn:
        conn.execute("UPDATE config SET data = ? WHERE id = 1", (json.dumps(partial_sources),))

    merged_partial = client.get("/api/config").json()
    assert merged_partial["enabled_sources"] == {
        "jobspy": False,
        "builtin": True,
        "watchlists": True,
        "usajobs": True,
        "remotive": True,
    }

    # resolve_enabled_sources respects config, overrides with --sources, rejects unknown keys
    assert resolve_enabled_sources(merged_partial) == {"builtin", "watchlists", "usajobs", "remotive"}
    assert resolve_enabled_sources(merged_partial, cli_sources="jobspy,remotive") == {"jobspy", "remotive"}
    with pytest.raises(ValueError, match="Unknown source"):
        resolve_enabled_sources(merged_partial, cli_sources="jobspy,bogus_board")


def test_v12_remotive_scraper_parsing_filtering_fingerprints_and_cache():
    payload = {
        "jobs": [
            {
                "title": "Software Engineer",
                "company_name": "RemoteCo",
                "url": "https://remotive.com/remote-jobs/software-dev/se-1",
                "candidate_required_location": "USA",
                "publication_date": "2026-12-29T10:30:00",
                "salary": "",
                "description": "<p>Build Python APIs. Compensation: <b>$110,000 - $135,000/yr</b>.</p>",
            },
            {
                "title": "Software Engineer",
                "company_name": "GlobalCo",
                "url": "https://remotive.com/remote-jobs/software-dev/se-2",
                "candidate_required_location": "Worldwide",
                "publication_date": "2026-12-29T08:00:00+02:00",
                "salary": "$100k - $120k",
                "description": "<div>Work from anywhere.</div>",
            },
            {
                "title": "Software Engineer",
                "company_name": "EuroCo",
                "url": "https://remotive.com/remote-jobs/software-dev/se-3",
                "candidate_required_location": "EU only",
                "publication_date": "2026-12-29",
                "description": "Europe residents only.",
            },
            {
                "title": "Software Engineer",
                "company_name": "BritCo",
                "url": "https://remotive.com/remote-jobs/software-dev/se-4",
                "candidate_required_location": "UK only",
                "publication_date": "2026-12-29",
                "description": "UK residents only.",
            },
            {
                "title": "Software Engineer",
                "company_name": "LatamCo",
                "url": "https://remotive.com/remote-jobs/software-dev/se-5",
                "candidate_required_location": "LATAM",
                "publication_date": "2026-12-29",
                "description": "Latin America only.",
            },
        ]
    }

    parsed = parse_remotive_response(payload)
    assert len(parsed) == 5
    first = parsed[0]
    assert first["source_board"] == "remotive"
    assert first["work_mode"] == "Remote"
    assert "<p>" not in first["description"] and "<b>" not in first["description"]
    assert first["posted_at"] == "2026-12-29T10:30:00Z"
    assert first["extracted_salary"] == "$110,000 - $135,000/yr"
    assert parsed[1]["posted_at"] == "2026-12-29T06:00:00Z"

    # Non-remote city location returns []
    assert (
        filter_remotive_jobs_for_location(
            parsed,
            ["Software Engineer"],
            {"name": "Chicago", "search_terms": ["Chicago, IL"]},
        )
        == []
    )

    # Remote (US) keeps USA/Worldwide and excludes EU-only/UK-only/LATAM-only
    kept = filter_remotive_jobs_for_location(
        parsed,
        ["Software Engineer"],
        {"name": "Remote (US)", "search_terms": ["Remote"]},
    )
    assert [j["company"] for j in kept] == ["RemoteCo", "GlobalCo"]

    # Per-location fingerprint isolation across two location_ids
    fp_loc1 = compute_fingerprint(kept[0]["company"], kept[0]["title"], 1)
    fp_loc2 = compute_fingerprint(kept[0]["company"], kept[0]["title"], 2)
    assert fp_loc1 == "remoteco::software engineer::1"
    assert fp_loc2 == "remoteco::software engineer::2"
    assert fp_loc1 != fp_loc2

    # Caching: single HTTP fetch reused across multiple calls
    calls: list[str] = []

    class FakeResp:
        def __init__(self, status_code: int, body: dict[str, Any]):
            self.status_code = status_code
            self._body = body

        def json(self):
            return self._body

    class FakeSession:
        def __init__(self, status_code: int, body: dict[str, Any]):
            self._status = status_code
            self._body = body

        def get(self, url, headers=None, timeout=10):
            calls.append(url)
            return FakeResp(self._status, self._body)

    cache: dict[str, list[dict[str, Any]]] = {}
    ok_session = FakeSession(200, payload)
    jobs_a, warns_a = scrape_remotive(
        {"name": "Remote (US)", "search_terms": ["Remote"]},
        ["Software Engineer"],
        cache=cache,
        session=ok_session,
    )
    jobs_b, warns_b = scrape_remotive(
        {"name": "Remote (US)", "search_terms": ["Remote"]},
        ["Software Engineer"],
        cache=cache,
        session=ok_session,
    )
    assert len(jobs_a) == 2
    assert len(jobs_b) == 2
    assert warns_a == [] and warns_b == []
    assert len(calls) == 1

    # HTTP 500 returns ([], [warning]) without raising
    err_jobs, err_warns = scrape_remotive(
        {"name": "Remote (US)", "search_terms": ["Remote"]},
        ["Software Engineer"],
        cache={},
        session=FakeSession(500, {}),
    )
    assert err_jobs == []
    assert len(err_warns) == 1
    assert "500" in err_warns[0]


def test_v12_smartrecruiters_watchlist_detail_cache_and_errors():
    assert parse_watchlist_entry("smartrecruiters:acme-co") == ("smartrecruiters", "acme-co")
    assert parse_watchlist_entry("https://careers.smartrecruiters.com/acme-co") == ("smartrecruiters", "acme-co")
    assert parse_watchlist_entry("https://jobs.smartrecruiters.com/acme-co/12345") == ("smartrecruiters", "acme-co")

    list_payload = {
        "content": [
            {
                "id": "101",
                "name": "Financial Analyst",
                "company": {"name": "Acme Co", "identifier": "acme-co"},
                "releasedDate": "2026-12-28T15:00:00.000Z",
                "location": {"city": "Chicago", "region": "IL", "country": "us", "hybrid": True, "remote": True},
                "ref": "https://api.smartrecruiters.com/v1/companies/acme-co/postings/101",
            },
            {
                "id": "102",
                "name": "Warehouse Manager",
                "company": {"name": "Acme Co", "identifier": "acme-co"},
                "releasedDate": "2026-12-28T15:00:00.000Z",
                "location": {"city": "Chicago", "region": "IL", "country": "us", "hybrid": False, "remote": True},
                "ref": "https://api.smartrecruiters.com/v1/companies/acme-co/postings/102",
            },
            {
                "id": "103",
                "name": "Financial Analyst II",
                "company": {"name": "Acme Co", "identifier": "acme-co"},
                "releasedDate": "2026-12-28T15:00:00.000Z",
                "location": {"city": "Chicago", "region": "IL", "country": "us", "hybrid": False, "remote": False},
                "ref": "https://api.smartrecruiters.com/v1/companies/acme-co/postings/103",
            },
        ]
    }
    parsed_list = parse_smartrecruiters_response(list_payload, "acme-co")
    assert len(parsed_list) == 3
    # hybrid takes precedence over remote
    assert parsed_list[0]["work_mode"] == "Hybrid"
    assert parsed_list[1]["work_mode"] == "Remote"
    assert parsed_list[2]["work_mode"] == "Unknown"
    assert parsed_list[0]["source_board"] == "smartrecruiters"

    detail_payload = {
        "postingUrl": "https://jobs.smartrecruiters.com/acme-co/101-financial-analyst",
        "jobAd": {
            "sections": {
                "jobDescription": {"title": "Role", "text": "<p>Own FP&amp;A forecasting.</p>"},
                "qualifications": {"title": "Requirements", "text": "<ul><li>2+ years Excel. $90,000 - $115,000</li></ul>"},
            }
        },
    }
    desc, posting_url, salary = parse_smartrecruiters_detail(detail_payload)
    assert posting_url == "https://jobs.smartrecruiters.com/acme-co/101-financial-analyst"
    assert "<p>" not in desc and "<li>" not in desc
    assert "FP&A forecasting" in desc
    assert salary == "$90,000 - $115,000"

    # Pre-filtering before detail fetch, detail caching, _detail_ref stripped, detail HTTP error handled gracefully
    requested_urls: list[str] = []

    class FakeResp:
        def __init__(self, status_code: int, body: dict[str, Any]):
            self.status_code = status_code
            self._body = body

        def json(self):
            return self._body

    class FakeSession:
        def get(self, url, headers=None, timeout=10):
            requested_urls.append(url)
            if url.endswith("/postings?limit=100"):
                return FakeResp(200, list_payload)
            if url.endswith("/postings/101"):
                return FakeResp(200, detail_payload)
            if url.endswith("/postings/103"):
                return FakeResp(500, {})
            raise AssertionError(f"Unexpected URL fetched: {url}")

    cache: dict[tuple[str, str], Any] = {}
    session = FakeSession()
    jobs1, warns1 = scrape_company_watchlists(
        ["smartrecruiters:acme-co"],
        {"name": "Chicago", "search_terms": ["Chicago, IL"]},
        ["Financial Analyst"],
        cache=cache,
        session=session,
    )
    jobs2, _ = scrape_company_watchlists(
        ["smartrecruiters:acme-co"],
        {"name": "Chicago", "search_terms": ["Chicago, IL"]},
        ["Financial Analyst"],
        cache=cache,
        session=session,
    )

    assert len(jobs1) == 2
    assert len(jobs2) == 2
    # Warehouse Manager (102) was pre-filtered out so its detail URL was NEVER fetched
    assert not any(u.endswith("/postings/102") for u in requested_urls)
    # Detail for 101 was fetched exactly once across both calls (cached)
    assert sum(u.endswith("/postings/101") for u in requested_urls) == 1
    # _detail_ref must be stripped from returned job dicts
    for job in jobs1 + jobs2:
        assert "_detail_ref" not in job
    # Detail 101 populated description/url/salary
    j101 = next(j for j in jobs1 if j["title"] == "Financial Analyst")
    assert j101["url"] == "https://jobs.smartrecruiters.com/acme-co/101-financial-analyst"
    assert j101["extracted_salary"] == "$90,000 - $115,000"
    assert "FP&A forecasting" in j101["description"]
    # Detail 103 HTTP 500 produced a warning without raising
    assert any("500" in w and "103" in w for w in warns1)


def test_v12_manual_intake_parsing_ssrf_and_endpoint(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    # JSON-LD inside @graph with TELECOMMUTE -> Remote
    ld_html = """
    <html><head>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@graph": [
          {"@type": "Organization", "name": "IgnoreMe"},
          {
            "@type": "JobPosting",
            "title": "Cloud Engineer",
            "hiringOrganization": {"@type": "Organization", "name": "Acme Cloud"},
            "jobLocationType": "TELECOMMUTE",
            "datePosted": "2026-12-28",
            "baseSalary": {
              "currency": "USD",
              "value": {"minValue": 120000, "maxValue": 145000, "unitText": "YEAR"}
            },
            "description": "<p>Build resilient APIs on AWS and Python with Kubernetes.</p>"
          }
        ]
      }
      </script>
    </head><body></body></html>
    """
    parsed_ld = parse_job_html(ld_html, "https://example.com/jobs/cloud")
    assert parsed_ld["title"] == "Cloud Engineer"
    assert parsed_ld["company"] == "Acme Cloud"
    assert parsed_ld["work_mode"] == "Remote"
    assert parsed_ld["extracted_salary"] == "$120,000 - $145,000/yr"
    assert parsed_ld["posted_at"] == "2026-12-28T00:00:00Z"
    assert "<p>" not in parsed_ld["description"]

    # Fallback to OpenGraph + HTML main text
    og_html = """
    <html><head>
      <meta property="og:title" content="Operations Analyst" />
      <meta property="og:site_name" content="Northwind" />
    </head><body>
      <nav>Menu</nav>
      <main>This is a fully remote operations analyst role supporting supply chain dashboards and KPI reporting.</main>
    </body></html>
    """
    parsed_og = parse_job_html(og_html, "https://example.com/jobs/ops")
    assert parsed_og["title"] == "Operations Analyst"
    assert parsed_og["company"] == "Northwind"
    assert parsed_og["work_mode"] == "Remote"
    assert "supply chain dashboards" in parsed_og["description"]
    assert "Menu" not in parsed_og["description"]

    # SSRF validation blocks loopback, localhost, metadata IP, private IPs, and non-http schemes
    for bad_url in [
        "http://127.0.0.1:8000",
        "http://localhost",
        "http://169.254.169.254/latest/meta-data/",
        "ftp://example.com",
        "http://10.0.0.5",
    ]:
        with pytest.raises(ValueError):
            _validate_public_http_url(bad_url, resolve_dns=False)

    # fetch_job_from_url raises RuntimeError on HTTP 403 or description < 80 chars
    class FakeResp:
        def __init__(self, status_code: int, text: str, url: str = "https://example.com/job"):
            self.status_code = status_code
            self.text = text
            self.url = url

    class FakeSession:
        def __init__(self, resp: FakeResp):
            self._resp = resp

        def get(self, url, headers=None, timeout=10):
            return self._resp

    with pytest.raises(RuntimeError, match="403"):
        fetch_job_from_url("https://example.com/blocked", session=FakeSession(FakeResp(403, "Forbidden")))
    with pytest.raises(RuntimeError, match="enough job description"):
        fetch_job_from_url("https://example.com/thin", session=FakeSession(FakeResp(200, "<html><body>Short text</body></html>")))

    # Endpoint integration tests
    loc_id = client.get("/api/locations").json()[0]["id"]
    long_desc = (
        "Build and maintain Python microservices, SQL pipelines, and cloud infrastructure "
        "for a distributed team with automated testing and CI/CD."
    )

    def _make_score(score: int, should_add: bool = True, reason: str = "none", summary: str = "Strong fit."):
        return JobScoreResult(
            confidence_score=score,
            should_add=should_add,
            rejection_reason=reason,
            clearance_mentioned=False,
            summary=summary,
            strengths=["Python"],
            gaps=[],
            extracted_yoe="1-2 years",
            extracted_salary=None,
        )

    fetch_calls: list[str] = []

    def fake_fetch(url: str, **_kwargs):
        fetch_calls.append(url)
        if "blocked" in url:
            raise RuntimeError("The job page returned HTTP 403")
        if "ssrf" in url:
            raise ValueError("Access to non-public IP address is not allowed.")
        return {
            "title": "Cloud Engineer",
            "company": "Acme Cloud",
            "url": url,
            "location_text": "Remote - US",
            "work_mode": "Remote",
            "source_board": "manual",
            "description": long_desc,
            "posted_at": "2026-12-28T00:00:00Z",
            "extracted_salary": "$125,000",
        }

    score_box: dict[str, Any] = {"fn": lambda *a, **k: _make_score(92)}
    monkeypatch.setattr("worker.manual_intake.fetch_job_from_url", fake_fetch)
    monkeypatch.setattr("worker.manual_intake.score_single_job", lambda *a, **k: score_box["fn"](*a, **k))

    # 1. High-score job inserts straight into Inbox with event recorded
    ok_resp = client.post(
        "/api/jobs/manual",
        json={"url": "https://example.com/jobs/1", "location_id": loc_id},
    )
    assert ok_resp.status_code == 201
    created = ok_resp.json()
    assert created["status"] == "Inbox"
    assert created["source_board"] == "manual"
    assert created["confidence_score"] == 92
    assert created["summary"] == "Strong fit."
    with db.open_connection() as conn:
        events = conn.execute(
            "SELECT from_status, to_status FROM job_status_events WHERE job_id = ?",
            (created["id"],),
        ).fetchall()
        assert [(e["from_status"], e["to_status"]) for e in events] == [(None, "Inbox")]

    # 2. Duplicate in same location returns 409
    dup_resp = client.post(
        "/api/jobs/manual",
        json={"url": "https://example.com/jobs/1", "location_id": loc_id},
    )
    assert dup_resp.status_code == 409

    # 3. Below-threshold job STILL returns 201 straight to Inbox with prefixed note
    score_box["fn"] = lambda *a, **k: _make_score(68, should_add=False, reason="below_threshold", summary="Partial fit.")
    low_resp = client.post(
        "/api/jobs/manual",
        json={"title": "Junior Analyst", "company": "BetaCo", "description": long_desc, "location_id": loc_id},
    )
    assert low_resp.status_code == 201
    low_job = low_resp.json()
    assert low_job["status"] == "Inbox"
    assert low_job["summary"].startswith("[Manual add · AI score 68/100 (below 80 threshold)]")

    # 4. Gate-flagged job (location_mismatch) STILL returns 201 straight to Inbox with prefixed note
    score_box["fn"] = lambda *a, **k: _make_score(85, should_add=False, reason="location_mismatch", summary="Onsite role.")
    gate_resp = client.post(
        "/api/jobs/manual",
        json={"title": "Platform Engineer", "company": "GammaCo", "description": long_desc, "location_id": loc_id},
    )
    assert gate_resp.status_code == 201
    gate_job = gate_resp.json()
    assert gate_job["status"] == "Inbox"
    assert gate_job["summary"].startswith("[Manual add · AI score 85/100 (location_mismatch)]")

    # 5. Description-only submissions did NOT call fetch_job_from_url
    assert fetch_calls == ["https://example.com/jobs/1", "https://example.com/jobs/1"]

    # 6. Blocked URL (RuntimeError) returns 422
    blocked_resp = client.post(
        "/api/jobs/manual",
        json={"url": "https://example.com/blocked", "location_id": loc_id},
    )
    assert blocked_resp.status_code == 422

    # 7. Invalid / SSRF URL returns 400 or 422
    ssrf_resp = client.post(
        "/api/jobs/manual",
        json={"url": "https://example.com/ssrf", "location_id": loc_id},
    )
    assert ssrf_resp.status_code in (400, 422)
    ftp_resp = client.post(
        "/api/jobs/manual",
        json={"url": "ftp://example.com/job", "location_id": loc_id},
    )
    assert ftp_resp.status_code in (400, 422)

    # 8. LLM error returns 502
    def boom(*_args, **_kwargs):
        raise RuntimeError("Ollama unreachable")

    score_box["fn"] = boom
    err_resp = client.post(
        "/api/jobs/manual",
        json={"title": "SRE", "company": "DeltaCo", "description": long_desc, "location_id": loc_id},
    )
    assert err_resp.status_code == 502


def test_v12_followup_days_validation_and_bulk_status(client: TestClient):
    cfg = client.get("/api/config").json()
    assert cfg["followup_days"] == 7

    base_cfg = {k: v for k, v in cfg.items() if k != "updated_at"}
    assert client.put("/api/config", json={**base_cfg, "followup_days": 1}).json()["followup_days"] == 1
    assert client.put("/api/config", json={**base_cfg, "followup_days": 90}).json()["followup_days"] == 90
    assert client.put("/api/config", json={**base_cfg, "followup_days": 0}).status_code == 422
    assert client.put("/api/config", json={**base_cfg, "followup_days": 91}).status_code == 422

    loc_id = client.get("/api/locations").json()[0]["id"]
    batch_resp = client.post(
        "/api/jobs/batch",
        json={
            "jobs": [
                {
                    "fingerprint": compute_fingerprint("CoA", "Role A", loc_id),
                    "url": "https://example.com/a",
                    "title": "Role A",
                    "company": "CoA",
                    "location_id": loc_id,
                    "work_mode": "Remote",
                    "source_board": "indeed",
                    "confidence_score": 85,
                },
                {
                    "fingerprint": compute_fingerprint("CoB", "Role B", loc_id),
                    "url": "https://example.com/b",
                    "title": "Role B",
                    "company": "CoB",
                    "location_id": loc_id,
                    "work_mode": "Remote",
                    "source_board": "remotive",
                    "confidence_score": 89,
                },
            ]
        },
    )
    id_a, id_b = batch_resp.json()["added_ids"]
    fp_a = compute_fingerprint("CoA", "Role A", loc_id)
    fp_b = compute_fingerprint("CoB", "Role B", loc_id)

    # Empty job_ids rejected with 422
    assert client.post("/api/jobs/bulk-status", json={"job_ids": [], "status": "Ignored"}).status_code == 422

    # Bulk Ignore with duplicated IDs deduplicates cleanly & records events + user_ignored fingerprints
    ign_resp = client.post(
        "/api/jobs/bulk-status",
        json={"job_ids": [id_a, id_b, id_a], "status": "Ignored"},
    )
    assert ign_resp.status_code == 200
    assert ign_resp.json() == {"updated_count": 2, "updated_ids": [id_a, id_b], "status": "Ignored"}

    with db.open_connection() as conn:
        fps = conn.execute(
            "SELECT fingerprint, reason FROM filtered_fingerprints WHERE fingerprint IN (?, ?)",
            (fp_a, fp_b),
        ).fetchall()
        assert {r["fingerprint"]: r["reason"] for r in fps} == {
            fp_a: "user_ignored",
            fp_b: "user_ignored",
        }
        ev = conn.execute(
            "SELECT from_status, to_status FROM job_status_events WHERE job_id = ? ORDER BY id ASC",
            (id_a,),
        ).fetchall()
        assert [(r["from_status"], r["to_status"]) for r in ev] == [(None, "Inbox"), ("Inbox", "Ignored")]

    # Bulk Archive
    arch_resp = client.post(
        "/api/jobs/bulk-status",
        json={"job_ids": [id_a, id_b], "status": "Archived"},
    )
    assert arch_resp.status_code == 200
    assert arch_resp.json()["updated_count"] == 2
    assert arch_resp.json()["status"] == "Archived"

    # Bulk Restore to Inbox clears user_ignored from filtered_fingerprints
    restore_resp = client.post(
        "/api/jobs/bulk-status",
        json={"job_ids": [id_a, id_b], "status": "Inbox"},
    )
    assert restore_resp.status_code == 200
    assert restore_resp.json() == {"updated_count": 2, "updated_ids": [id_a, id_b], "status": "Inbox"}

    with db.open_connection() as conn:
        remaining_fp = conn.execute(
            "SELECT fingerprint FROM filtered_fingerprints WHERE fingerprint IN (?, ?)",
            (fp_a, fp_b),
        ).fetchall()
        assert remaining_fp == []
        ev_final = conn.execute(
            "SELECT from_status, to_status FROM job_status_events WHERE job_id = ? ORDER BY id ASC",
            (id_a,),
        ).fetchall()
        assert [(r["from_status"], r["to_status"]) for r in ev_final] == [
            (None, "Inbox"),
            ("Inbox", "Ignored"),
            ("Ignored", "Archived"),
            ("Archived", "Inbox"),
        ]


def test_proxy_normalization_docker_rewrite_masking_and_site_routing():
    raw = [
        "localhost",
        "http://localhost",
        "LOCALHOST",
        "HTTP://LOCALHOST",
        "http://127.0.0.1:8118",
        "socks5h://localhost:9050",
        "socks4a://[::1]:1080",
        "http://[::1]:8118",
        "http://user:secret@127.0.0.1:8888",
        "localhost:8080",
        "https://proxy.example.com:8443",
        "  ",
    ]
    assert normalize_proxies(raw, in_docker=True) == [
        "localhost",
        "http://localhost",
        "localhost",
        "http://localhost",
        "http://host.docker.internal:8118",
        "socks5h://host.docker.internal:9050",
        "socks4a://host.docker.internal:1080",
        "http://host.docker.internal:8118",
        "http://user:secret@host.docker.internal:8888",
        "host.docker.internal:8080",
        "https://proxy.example.com:8443",
    ]
    assert normalize_proxies(raw, in_docker=False) == [
        "localhost",
        "http://localhost",
        "localhost",
        "http://localhost",
        "http://127.0.0.1:8118",
        "socks5h://localhost:9050",
        "socks4a://[::1]:1080",
        "http://[::1]:8118",
        "http://user:secret@127.0.0.1:8888",
        "localhost:8080",
        "https://proxy.example.com:8443",
    ]

    assert mask_proxy_credentials("http://alice:s3cr3t@proxy.example.com:8000") == (
        "http://***:***@proxy.example.com:8000"
    )
    assert mask_proxy_credentials("socks5h://bob:pw99@127.0.0.1:9050 failed") == (
        "socks5h://***:***@127.0.0.1:9050 failed"
    )
    assert mask_proxy_credentials("socks4a://u:p@proxy.example.com:1080 err") == (
        "socks4a://***:***@proxy.example.com:1080 err"
    )
    assert mask_proxy_credentials("https://apikey@proxy.example.com:8443 err") == (
        "https://***@proxy.example.com:8443 err"
    )
    assert mask_proxy_credentials("http://apikey:@proxy.example.com:8000 err") == (
        "http://***:***@proxy.example.com:8000 err"
    )
    assert mask_proxy_credentials("http://user:p*ssword@proxy.example.com:8000") == (
        "http://***:***@proxy.example.com:8000"
    )
    assert mask_proxy_credentials("http://user:p@ssword@proxy.example.com:8000") == (
        "http://***:***@proxy.example.com:8000"
    )
    assert mask_proxy_credentials("http://proxy.example.com:8000/@alice") == (
        "http://proxy.example.com:8000/@alice"
    )
    assert mask_proxy_credentials("bare bob:pw99@proxy.example.com:3128 err") == (
        "bare ***:***@proxy.example.com:3128 err"
    )
    assert mask_proxy_credentials("bare ***:***@proxy.example.com:3128 err") == (
        "bare ***:***@proxy.example.com:3128 err"
    )
    assert mask_proxy_credentials("HTTP 429 rate limited") == "HTTP 429 rate limited"

    assert resolve_proxy_sites(None) == {"linkedin", "zip_recruiter"}
    assert resolve_proxy_sites("") == {"linkedin", "zip_recruiter"}
    assert resolve_proxy_sites(",") == {"linkedin", "zip_recruiter"}
    assert resolve_proxy_sites("all") == {"linkedin", "indeed", "glassdoor", "zip_recruiter"}
    assert resolve_proxy_sites("all", active_sites=["indeed", "google"]) == {"indeed", "google"}
    assert resolve_proxy_sites("*") == {"linkedin", "indeed", "glassdoor", "zip_recruiter"}
    assert resolve_proxy_sites("none") == set()
    assert resolve_proxy_sites("LinkedIn, indeed ") == {"linkedin", "indeed"}

    args = parse_args(["--proxy-sites", "linkedin,indeed", "--test-proxies"])
    assert args.proxy_sites == "linkedin,indeed"
    assert args.test_proxies is True

    assert is_rate_limit_or_block_error("response status code 999") is True
    assert is_rate_limit_or_block_error("HTTP 407 Proxy Authentication Required") is True
    assert is_rate_limit_or_block_error("job id 999 failed") is False
    assert is_rate_limit_or_block_error("found 407 results") is False
    assert is_proxy_error("ProxyError: Tunnel connection failed: 407") is True
    assert is_proxy_error("curl: (5) Could not resolve proxy") is True
    assert is_proxy_error("SOCKS5Error: handshake failed") is True
    assert is_proxy_error("Missing dependencies for SOCKS support.") is True
    assert is_proxy_error("response status code 429") is False


def test_builtin_days_since_updated_remote_slug_and_detail_jsonld():
    requested_urls: list[str] = []

    class FakeSearchResp:
        status_code = 200
        text = "<html><body></body></html>"

    class FakeSearchSession:
        def get(self, url, headers=None, timeout=10):
            requested_urls.append(url)
            return FakeSearchResp()

    scrape_builtin(
        "builtinchicago.org",
        target_roles=["Data Analyst"],
        location_name="Chicago",
        hours=24,
        session=FakeSearchSession(),
    )
    scrape_builtin(
        "builtinchicago.org",
        target_roles=["Data Analyst"],
        location_name="Chicago",
        hours=72,
        session=FakeSearchSession(),
    )
    scrape_builtin(
        "builtinchicago.org",
        target_roles=["Data Analyst"],
        location_name="Chicago",
        hours=168,
        session=FakeSearchSession(),
    )
    scrape_builtin(
        "builtin.com/jobs/remote",
        target_roles=["Software Engineer"],
        location_name="Remote (US)",
        session=FakeSearchSession(),
    )
    assert requested_urls == [
        "https://builtinchicago.org/jobs?search=Data+Analyst&daysSinceUpdated=1",
        "https://builtinchicago.org/jobs?search=Data+Analyst&daysSinceUpdated=3",
        "https://builtinchicago.org/jobs?search=Data+Analyst&daysSinceUpdated=7",
        "https://builtin.com/jobs/remote?search=Software+Engineer",
    ]

    detail_html = """
    <html><head>
    <script type="application/ld+json">
    {
      "@context": "https://schema.org",
      "@graph": [
        {
          "@type": "JobPosting",
          "title": "Software Engineer",
          "hiringOrganization": {"@type": "Organization", "name": "Example Corp"},
          "description": "<p>Build backend APIs with Python and SQL.</p>",
          "datePosted": "2026-12-30",
          "baseSalary": {
            "@type": "MonetaryAmount",
            "currency": "USD",
            "value": {"@type": "QuantitativeValue", "minValue": 90000, "maxValue": 120000}
          }
        }
      ]
    }
    </script>
    </head><body></body></html>
    """

    class FakeDetailSession:
        def __init__(self, status_code: int = 200, text: str = detail_html, exc: Optional[Exception] = None):
            self.status_code = status_code
            self.text = text
            self.exc = exc

        def get(self, url, headers=None, timeout=10):
            if self.exc is not None:
                raise self.exc
            resp = FakeSearchResp()
            resp.status_code = self.status_code
            resp.text = self.text
            return resp

    desc, posted_at, salary = fetch_builtin_job_detail(
        "https://www.builtinchicago.org/job/software-engineer/12345",
        session=FakeDetailSession(),
    )
    assert desc == "Build backend APIs with Python and SQL."
    assert posted_at == "2026-12-30T00:00:00Z"
    assert salary == "$90,000 - $120,000"

    assert fetch_builtin_job_detail(
        "https://www.builtinchicago.org/job/missing/999",
        session=FakeDetailSession(status_code=404, text="Not found"),
    ) == (None, None, None)
    assert fetch_builtin_job_detail(
        "https://www.builtinchicago.org/job/boom/999",
        session=FakeDetailSession(exc=RuntimeError("network down")),
    ) == (None, None, None)

    # Reject non-Built-In slugs and URLs; preserve path casing and strip query/fragment
    scrape_builtin(
        "builtin.com/Jobs/Remote?foo=1#bar",
        target_roles=["Software Engineer"],
        location_name="Remote (US)",
        hours=True,  # type: ignore[arg-type]
        session=FakeSearchSession(),
    )
    assert requested_urls[-1] == "https://builtin.com/Jobs/Remote?search=Software+Engineer"

    url_count_before = len(requested_urls)
    assert scrape_builtin(
        "https://evil.example.com/jobs",
        target_roles=["Software Engineer"],
        location_name="Remote (US)",
        session=FakeSearchSession(),
    ) == ([], [])
    assert len(requested_urls) == url_count_before
    assert fetch_builtin_job_detail(
        "https://evil.example.com/job/fake/1",
        session=FakeDetailSession(),
    ) == (None, None, None)

    # html.unescape + baseSalary unitText/currency/single-sided
    rich_html = """
    <html><head>
    <script type="application/ld+json">
    {
      "@context": "https://schema.org",
      "@type": "JobPosting",
      "title": "Contract Data Engineer",
      "hiringOrganization": {"@type": "Organization", "name": "Euro Corp"},
      "description": "&lt;p&gt;Build &amp; scale data pipelines.&lt;/p&gt;",
      "datePosted": "2026-12-30",
      "baseSalary": {
        "@type": "MonetaryAmount",
        "currency": "EUR",
        "value": {"@type": "QuantitativeValue", "minValue": 85, "unitText": "HOUR"}
      }
    }
    </script>
    </head><body></body></html>
    """
    desc2, posted2, salary2 = fetch_builtin_job_detail(
        "https://www.builtinchicago.org/job/contract-data-engineer/54321",
        session=FakeDetailSession(text=rich_html),
    )
    assert desc2 == "Build & scale data pipelines."
    assert posted2 == "2026-12-30T00:00:00Z"
    assert salary2 == "EUR 85/hr"


def test_security_host_csrf_csv_upload_and_url_schemes(client: TestClient, isolated_env: Path):
    from pydantic import ValidationError
    from backend.main import _neutralize_csv_cell
    from backend.models import JobBatchItem

    # H2: Host header allowlist + CSRF Sec-Fetch-Site/Origin guard
    assert client.get("/api/health", headers={"host": "evil.example.com"}).status_code == 403
    assert (
        client.post(
            "/api/locations",
            json={"name": "BadOrigin", "search_terms": ["Remote"]},
            headers={"origin": "https://evil.example.com"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/locations",
            json={"name": "CrossSite", "search_terms": ["Remote"]},
            headers={"sec-fetch-site": "cross-site"},
        ).status_code
        == 403
    )

    # M1: CSV formula neutralization
    for dangerous in ("=CMD|' /C calc'!A0", "+1+1", "-2+3", "@SUM(A1)", "\t=1+1", "\r=1+1", "  =SUM(A1)"):
        assert _neutralize_csv_cell(dangerous).startswith("'")
    assert _neutralize_csv_cell("Software Engineer") == "Software Engineer"
    assert _neutralize_csv_cell(42) == 42

    # M2: JobBatchItem rejects javascript: URLs
    with pytest.raises(ValidationError):
        JobBatchItem(
            fingerprint="acme::eng::1",
            url="javascript:alert(1)",
            title="Engineer",
            company="Acme",
            location_id=1,
            source_board="indeed",
            confidence_score=90,
        )

    # M3: Resume upload size limit, NUL/control filename rejection, and stale file pruning
    import asyncio
    from fastapi import HTTPException, UploadFile
    from backend.main import upload_resume

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(upload_resume(UploadFile(filename="bad\x00name.md", file=io.BytesIO(b"# Resume"))))
    assert exc_info.value.status_code == 400

    oversized = b"a" * (5 * 1024 * 1024 + 1)
    r_big = client.post(
        "/api/resume/upload",
        files={"file": ("huge.md", oversized, "text/markdown")},
    )
    assert r_big.status_code == 413

    r_ok1 = client.post(
        "/api/resume/upload",
        files={"file": ("first_resume.md", b"# First Resume", "text/markdown")},
    )
    assert r_ok1.status_code == 200
    resumes_dir = isolated_env / "resumes"
    assert (resumes_dir / "first_resume.md").is_file()

    r_ok2 = client.post(
        "/api/resume/upload",
        files={"file": ("second_resume.md", b"# Second Resume", "text/markdown")},
    )
    assert r_ok2.status_code == 200
    assert (resumes_dir / "second_resume.md").is_file()
    assert not (resumes_dir / "first_resume.md").exists()

    # P1: GZip compression + static Cache-Control headers
    locs = client.get("/api/locations").json()
    loc_id = locs[0]["id"]
    batch_res = client.post(
        "/api/jobs/batch",
        json={
            "jobs": [
                {
                    "fingerprint": f"gzipco::engineer {idx}::{loc_id}",
                    "url": f"https://example.com/jobs/{idx}",
                    "title": f"Backend Engineer {idx}",
                    "company": "GzipCo",
                    "location_id": loc_id,
                    "source_board": "indeed",
                    "confidence_score": 88,
                    "description": "Cloud APIs and Python microservices. " * 40,
                }
                for idx in range(3)
            ]
        },
    )
    assert batch_res.status_code == 200
    gzip_resp = client.get("/api/jobs", headers={"Accept-Encoding": "gzip"})
    assert gzip_resp.status_code == 200
    assert gzip_resp.headers.get("content-encoding") == "gzip"

    static_dir = PROJECT_ROOT / "frontend" / "dist"
    if (static_dir / "index.html").is_file():
        idx_resp = client.get("/")
        assert idx_resp.headers.get("cache-control") == "no-cache"
        asset_files = list((static_dir / "assets").glob("*.js"))
        if asset_files:
            asset_resp = client.get(f"/assets/{asset_files[0].name}")
            assert asset_resp.headers.get("cache-control") == "public, max-age=31536000, immutable"


def test_security_ssrf_webhooks_manual_intake_and_scrapers(monkeypatch: pytest.MonkeyPatch):
    import worker.notify as notify_mod
    from worker.ats_scraper import _is_allowed_smartrecruiters_detail_url

    # H4: _validate_public_http_url blocks backslash bypass, CGNAT, and IPv4-mapped CGNAT
    for bad_url in (
        "http://127.0.0.1\\@example.com/",
        "http://100.64.0.1/",
        "http://[::ffff:100.64.0.1]/",
    ):
        with pytest.raises(ValueError):
            _validate_public_http_url(bad_url, resolve_dns=False)

    # H3: send_webhook blocks SSRF targets and masks Basic-Auth userinfo in errors
    for blocked in (
        "http://127.0.0.1:8000/hook",
        "http://169.254.169.254/latest/meta-data",
        "http://host.docker.internal:11434/api/tags",
        "http://127.0.0.1\\@example.com/hook",
    ):
        ok, _, detail = notify_mod.send_webhook(blocked, "Alert", "Body")
        assert ok is False, f"Expected SSRF block for {blocked}"
        assert "rejected" in detail.lower()

    ok_auth, _, detail_auth = notify_mod.send_webhook(
        "http://secretuser:s3cr3tpass@127.0.0.1:8000/hook/tok12345678",
        "Alert",
        "Body",
    )
    assert ok_auth is False
    assert "secretuser" not in detail_auth
    assert "s3cr3tpass" not in detail_auth
    assert "tok12345678" not in detail_auth

    # M5: SmartRecruiters skips non-api.smartrecruiters.com detail_ref URLs
    assert _is_allowed_smartrecruiters_detail_url("https://api.smartrecruiters.com/v1/companies/acme/postings/1") is True
    assert _is_allowed_smartrecruiters_detail_url("https://evil.example.com/v1/companies/acme/postings/1") is False
    assert _is_allowed_smartrecruiters_detail_url("http://api.smartrecruiters.com/v1/companies/acme/postings/1") is False

    # L4: notify-send passes "--" separator before untrusted title/message
    recorded_cmds: list[list[str]] = []

    class FakeProc:
        returncode = 0

    monkeypatch.setattr(notify_mod.shutil, "which", lambda cmd: "/usr/bin/notify-send")
    monkeypatch.setattr(
        notify_mod.subprocess,
        "run",
        lambda cmd, **kwargs: (recorded_cmds.append(list(cmd)), FakeProc())[1],
    )
    assert notify_mod._notify_linux("-i", "--help") is True
    assert recorded_cmds == [["notify-send", "--", "-i", "--help"]]

    # Verify _PinnedIPAdapter actually dials the pinned IP instead of re-resolving DNS
    import requests
    import urllib3.util.connection as u3conn
    from worker._common import make_pinned_http_session

    dialed_addrs: list[tuple[str, int]] = []

    def _fake_create_connection(address, *args, **kwargs):
        dialed_addrs.append(tuple(address))
        raise OSError("stop-after-capture")

    monkeypatch.setattr(u3conn, "create_connection", _fake_create_connection)
    sess = make_pinned_http_session("example.com", "93.184.216.34")
    try:
        assert sess.trust_env is False
        with pytest.raises(requests.RequestException):
            sess.get("https://example.com/job/1", timeout=2)
    finally:
        sess.close()
    assert dialed_addrs == [("93.184.216.34", 443)]


def test_entrypoint_data_dir_normalization_and_privilege_drop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import os
    import types
    from backend import entrypoint

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_file = data_dir / "jobs.db"
    db_file.write_bytes(b"sqlite")
    link_file = data_dir / "evil_link.db"
    link_file.write_bytes(b"target")

    chowned: list[tuple[str, int, int, bool]] = []
    chmodded: list[tuple[str, int]] = []
    real_islink = os.path.islink

    monkeypatch.setattr(
        os,
        "chown",
        lambda path, uid, gid, follow_symlinks=True: chowned.append(
            (str(path), uid, gid, follow_symlinks)
        ),
        raising=False,
    )
    monkeypatch.setattr(
        os,
        "chmod",
        lambda path, mode: chmodded.append((str(path), mode)),
    )
    monkeypatch.setattr(
        os.path,
        "islink",
        lambda path: True if str(path) == str(link_file) else real_islink(path),
    )

    entrypoint.ensure_data_dir_writable(data_dir, 1000, 1000)

    assert (data_dir / "backups").is_dir()
    assert (data_dir / "resumes").is_dir()
    chowned_paths = {p for p, _, _, _ in chowned}
    assert str(data_dir) in chowned_paths
    assert str(db_file) in chowned_paths
    assert str(data_dir / "backups") in chowned_paths
    assert str(data_dir / "resumes") in chowned_paths
    assert str(link_file) not in chowned_paths
    assert all(follow is False for _, _, _, follow in chowned)

    # Verify privilege-drop order when starting as root
    events: list[tuple[Any, ...]] = []
    fake_pwd = types.SimpleNamespace(
        getpwnam=lambda name: types.SimpleNamespace(
            pw_uid=1000, pw_gid=1000, pw_dir="/home/appuser"
        )
    )
    monkeypatch.setitem(sys.modules, "pwd", fake_pwd)
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(
        os, "setgroups", lambda gids: events.append(("setgroups", list(gids))), raising=False
    )
    monkeypatch.setattr(
        os, "setgid", lambda gid: events.append(("setgid", gid)), raising=False
    )
    monkeypatch.setattr(
        os, "setuid", lambda uid: events.append(("setuid", uid)), raising=False
    )
    monkeypatch.setattr(
        os, "execvp", lambda cmd, args: events.append(("execvp", cmd, list(args)))
    )
    monkeypatch.setattr(
        entrypoint,
        "ensure_data_dir_writable",
        lambda target, uid, gid: events.append(("chown_dir", Path(target), uid, gid)),
    )

    entrypoint.drop_privileges_and_exec(
        ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"],
        data_dir=data_dir,
    )
    assert events == [
        ("chown_dir", data_dir, 1000, 1000),
        ("setgroups", [1000]),
        ("setgid", 1000),
        ("setuid", 1000),
        ("execvp", "uvicorn", ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]),
    ]

    # When already non-root, skip chown/privilege drop and exec directly
    events.clear()
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    entrypoint.drop_privileges_and_exec(["uvicorn", "backend.main:app"], data_dir=data_dir)
    assert events == [("execvp", "uvicorn", ["uvicorn", "backend.main:app"])]
