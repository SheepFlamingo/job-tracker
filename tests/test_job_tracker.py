"""Core automated test suite for JobTrack (Local AI Job Aggregator & Kanban Tracker)."""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import sqlite3
import sys
import time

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
    parse_watchlist_entry,
    scrape_company_watchlists,
)
from worker.builtin_scraper import parse_relative_posted_at, scrape_builtin  # noqa: E402
from worker.usajobs_scraper import parse_usajobs_response, scrape_usajobs  # noqa: E402
from worker.scrape_and_score import (  # noqa: E402
    JobScoreResult,
    _rewrite_localhost_for_docker,
    build_model_chain,
    build_scoring_prompts,
    compute_fingerprint,
    enforce_score_gates,
    is_fatal_gemini_auth_error,
    is_rate_limit_or_block_error,
    is_retryable_gemini_model_error,
    is_within_lookback,
    parse_args,
    parse_max_yoe_from_range,
    resolve_llm_settings,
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

    # 3. docs/MODELS.md covers AMD Radeon RX 570 (both 4 GB & 8 GB VRAM) and valid Docker container names
    models_text = (PROJECT_ROOT / "docs" / "MODELS.md").read_text(encoding="utf-8")
    assert "RX 570" in models_text
    assert "4 GB" in models_text and "8 GB" in models_text
    assert "OLLAMA_VULKAN=1" in models_text
    assert "docker exec job-tracker-ollama " not in models_text

    # 3. start.sh must use LF line endings (no CRLF) so macOS/Linux shells execute cleanly
    start_sh_bytes = (PROJECT_ROOT / "start.sh").read_bytes()
    assert b"\r\n" not in start_sh_bytes
    assert b"python3 -c" not in start_sh_bytes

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
