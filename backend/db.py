"""SQLite database connection management, schema initialization, backups, and maintenance."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import re
import sqlite3
from typing import Iterator, Optional

DEFAULT_DATA_DIR = "/app/data"
BACKUP_RETENTION_COUNT = 7
ARCHIVE_AFTER_DAYS = 14

_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS locations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        search_terms TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1,
        builtin_slug TEXT,
        location_notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        fingerprint TEXT NOT NULL UNIQUE,
        url TEXT NOT NULL,
        title TEXT NOT NULL,
        company TEXT NOT NULL,
        location_id INTEGER NOT NULL REFERENCES locations(id) ON DELETE CASCADE,
        work_mode TEXT NOT NULL DEFAULT 'Unknown',
        source_board TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Inbox',
        confidence_score INTEGER NOT NULL,
        clearance_mentioned INTEGER NOT NULL DEFAULT 0,
        summary TEXT NOT NULL DEFAULT '',
        strengths TEXT NOT NULL DEFAULT '[]',
        gaps TEXT NOT NULL DEFAULT '[]',
        extracted_yoe TEXT NOT NULL DEFAULT '',
        extracted_salary TEXT,
        description TEXT NOT NULL DEFAULT '',
        user_notes TEXT NOT NULL DEFAULT '',
        posted_at TEXT,
        created_at TEXT NOT NULL,
        last_activity_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS filtered_fingerprints (
        fingerprint TEXT PRIMARY KEY,
        url TEXT NOT NULL DEFAULT '',
        reason TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS config (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        data TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS resume (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        content TEXT NOT NULL,
        filename TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS scrape_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ran_at TEXT NOT NULL,
        locations_run TEXT NOT NULL DEFAULT '[]',
        scraped_count INTEGER NOT NULL DEFAULT 0,
        added_count INTEGER NOT NULL DEFAULT 0,
        filtered_count INTEGER NOT NULL DEFAULT 0,
        errors TEXT NOT NULL DEFAULT '[]'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS job_status_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        from_status TEXT,
        to_status TEXT NOT NULL,
        changed_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_jobs_location_status ON jobs (location_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_status_activity ON jobs (status, last_activity_at)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_score_created ON jobs (confidence_score DESC, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_filtered_reason ON filtered_fingerprints (reason)",
    "CREATE INDEX IF NOT EXISTS idx_scrape_runs_ran_at ON scrape_runs (ran_at DESC, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_job_status_events_job ON job_status_events (job_id, changed_at ASC)",
    "CREATE INDEX IF NOT EXISTS idx_job_status_events_to ON job_status_events (to_status, changed_at DESC)",
)


def get_data_dir() -> Path:
    """Resolve DATA_DIR dynamically at call time and ensure it exists."""
    raw = os.environ.get("DATA_DIR") or DEFAULT_DATA_DIR
    path = Path(raw)
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_db_path() -> Path:
    """Return the path to <DATA_DIR>/jobs.db, ensuring DATA_DIR exists."""
    return get_data_dir() / "jobs.db"


def get_backups_dir() -> Path:
    """Return <DATA_DIR>/backups and ensure it exists."""
    path = get_data_dir() / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_resumes_dir() -> Path:
    """Return <DATA_DIR>/resumes and ensure it exists."""
    path = get_data_dir() / "resumes"
    path.mkdir(parents=True, exist_ok=True)
    return path


def utc_now_iso() -> str:
    """Return current UTC timestamp in canonical ISO-8601 format YYYY-MM-DDTHH:MM:SSZ."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso_utc(value: str) -> Optional[datetime]:
    """Safely parse ISO-8601 timestamps (with Z or explicit timezone offset) into UTC datetime."""
    if not value:
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def compute_fingerprint(company: str, title: str, location_id: int) -> str:
    """Compute canonical per-location job fingerprint."""
    norm_company = re.sub(r"\s+", " ", (company or "").strip().lower())
    norm_title = re.sub(r"\s+", " ", (title or "").strip().lower())
    return f"{norm_company}::{norm_title}::{location_id}"


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """Open a SQLite connection with row_factory=sqlite3.Row and all required safety PRAGMAs."""
    path = Path(db_path) if db_path is not None else get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA journal_mode=DELETE;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def open_connection(db_path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    """Context manager that commits on success, rolls back on error, and always closes the connection."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _backfill_status_events(conn: sqlite3.Connection) -> None:
    """Idempotently backfill job_status_events for pre-existing jobs with no event history."""
    rows = conn.execute(
        """
        SELECT id, status, created_at, last_activity_at
        FROM jobs
        WHERE NOT EXISTS (
            SELECT 1 FROM job_status_events e WHERE e.job_id = jobs.id
        )
        ORDER BY id ASC
        """
    ).fetchall()
    if not rows:
        return

    events: list[tuple[int, Optional[str], str, str]] = []
    for row in rows:
        job_id = int(row["id"])
        status = row["status"]
        events.append((job_id, None, "Inbox", row["created_at"]))
        if status != "Inbox":
            events.append((job_id, "Inbox", status, row["last_activity_at"]))

    conn.executemany(
        """
        INSERT INTO job_status_events (job_id, from_status, to_status, changed_at)
        VALUES (?, ?, ?, ?)
        """,
        events,
    )


def init_db(conn: Optional[sqlite3.Connection] = None) -> None:
    """Idempotently create all 7 tables and supporting indexes, and backfill status events."""
    if conn is not None:
        for statement in _SCHEMA_STATEMENTS:
            conn.execute(statement)
        _backfill_status_events(conn)
        conn.commit()
        return

    with open_connection() as managed_conn:
        for statement in _SCHEMA_STATEMENTS:
            managed_conn.execute(statement)
        _backfill_status_events(managed_conn)


def _prune_old_backups(backups_dir: Path, keep: int = BACKUP_RETENTION_COUNT) -> None:
    """Retain at most `keep` most recent jobs_*.db backup files by filename."""
    existing = sorted(
        (p for p in backups_dir.glob("jobs_*.db") if p.is_file()),
        key=lambda p: p.name,
    )
    if len(existing) > keep:
        for old_file in existing[:-keep]:
            old_file.unlink(missing_ok=True)


def create_daily_backup(backup_date: Optional[date] = None) -> Optional[Path]:
    """Create a daily SQLite backup using Connection.backup(), max once per day, keeping 7 backups.

    Returns the Path of the newly created backup file, or None if today's backup already exists
    or the database file does not exist yet.
    """
    target_date = backup_date if backup_date is not None else datetime.now(timezone.utc).date()
    date_str = target_date.strftime("%Y-%m-%d")

    backups_dir = get_backups_dir()
    backup_path = backups_dir / f"jobs_{date_str}.db"
    if backup_path.exists():
        _prune_old_backups(backups_dir)
        return None

    db_path = get_db_path()
    if not db_path.exists():
        _prune_old_backups(backups_dir)
        return None

    tmp_path = backups_dir / f".jobs_{date_str}.db.tmp"
    src_conn: Optional[sqlite3.Connection] = None
    dst_conn: Optional[sqlite3.Connection] = None
    try:
        src_conn = get_connection(db_path)
        dst_conn = get_connection(tmp_path)
        src_conn.backup(dst_conn)
    except Exception:
        if dst_conn is not None:
            dst_conn.close()
            dst_conn = None
        if src_conn is not None:
            src_conn.close()
            src_conn = None
        tmp_path.unlink(missing_ok=True)
        raise
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()

    os.replace(tmp_path, backup_path)
    _prune_old_backups(backups_dir)
    return backup_path


def archive_stale_inbox_jobs(
    conn: sqlite3.Connection,
    now_utc: Optional[datetime] = None,
) -> int:
    """Transition Inbox jobs whose last_activity_at is strictly older than 14 days to Archived.

    Does NOT modify last_activity_at. Returns the number of jobs archived.
    """
    if now_utc is None:
        now = datetime.now(timezone.utc)
    elif now_utc.tzinfo is None:
        now = now_utc.replace(tzinfo=timezone.utc)
    else:
        now = now_utc.astimezone(timezone.utc)

    cutoff = now - timedelta(days=ARCHIVE_AFTER_DAYS)
    rows = conn.execute(
        "SELECT id, last_activity_at FROM jobs WHERE status = 'Inbox'"
    ).fetchall()

    stale_ids: list[int] = []
    for row in rows:
        activity_dt = parse_iso_utc(row["last_activity_at"])
        if activity_dt is not None and activity_dt < cutoff:
            stale_ids.append(int(row["id"]))

    if not stale_ids:
        return 0

    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    chunk_size = 500
    for idx in range(0, len(stale_ids), chunk_size):
        chunk = stale_ids[idx : idx + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        conn.execute(
            f"UPDATE jobs SET status = 'Archived' WHERE id IN ({placeholders})",
            chunk,
        )
    conn.executemany(
        """
        INSERT INTO job_status_events (job_id, from_status, to_status, changed_at)
        VALUES (?, 'Inbox', 'Archived', ?)
        """,
        [(job_id, now_iso) for job_id in stale_ids],
    )
    conn.commit()
    return len(stale_ids)
