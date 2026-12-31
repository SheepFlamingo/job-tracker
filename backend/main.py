"""FastAPI application for the Local AI Job Aggregator & Kanban Tracker."""

from collections import deque
from contextlib import asynccontextmanager
import csv
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import statistics
import subprocess
import sys
import threading
from typing import Any, Literal, Optional

from fastapi import Body, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pypdf import PdfReader
from starlette.middleware.gzip import GZipMiddleware

from .db import (
    archive_stale_inbox_jobs,
    compute_fingerprint,
    create_daily_backup,
    get_resumes_dir,
    init_db,
    open_connection,
    parse_iso_utc,
    utc_now_iso,
)
from .models import (
    AnalyticsOut,
    AnalyticsScope,
    AnalyticsSummary,
    ConfigOut,
    ConfigUpdate,
    DEFAULT_ENABLED_SOURCES,
    FilterReasonMetric,
    FilteredJobsRequest,
    FilteredJobsResponse,
    FingerprintsResponse,
    FunnelStage,
    HealthResponse,
    JobBatchRequest,
    JobBatchResponse,
    JobBulkStatusRequest,
    JobBulkStatusResponse,
    JobOut,
    JobUpdate,
    LocationCreate,
    LocationDeleteResponse,
    LocationOut,
    LocationUpdate,
    ManualJobCreate,
    ResponseTimelines,
    ResumeOut,
    ResumeUpdate,
    ScoreBandMetric,
    ScrapeRunCreate,
    ScrapeRunOut,
    ScrapeStartRequest,
    ScrapeStatusOut,
    SourceBoardMetric,
    WebhookTestRequest,
    WebhookTestResponse,
    WeeklyActivityPoint,
)
from .seed import DEFAULT_CONFIG, DEFAULT_RESUME_CONTENT, DEFAULT_RESUME_FILENAME, seed_if_empty

MAX_RESUME_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_RESUME_PDF_PAGES = 50
MAX_RESUME_TEXT_CHARS = 200_000
_ALLOWED_LOCAL_ORIGINS = frozenset(
    {
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    }
)
_DEFAULT_ALLOWED_HOSTS = frozenset(
    {"localhost", "127.0.0.1", "::1", "[::1]", "app", "testserver"}
)
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _extract_host_without_port(raw_host: str) -> str:
    host = (raw_host or "").strip().lower()
    if not host:
        return ""
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end != -1 else host
    if host.count(":") == 1:
        return host.rsplit(":", 1)[0]
    return host


def _allowed_hosts() -> set[str]:
    extra = os.environ.get("ALLOWED_HOSTS") or ""
    extras = {item.strip().lower() for item in extra.split(",") if item.strip()}
    return set(_DEFAULT_ALLOWED_HOSTS) | extras


def _neutralize_csv_cell(value: Any) -> Any:
    """Prevent spreadsheet formula injection on exported CSV text fields."""
    if not isinstance(value, str) or not value:
        return value
    stripped = value.lstrip(" \t\r\n")
    if value[0] in ("=", "+", "-", "@", "\t", "\r") or (
        stripped and stripped[0] in ("=", "+", "-", "@")
    ):
        return "'" + value
    return value


def _query_jobs(
    conn: sqlite3.Connection,
    *,
    location_id: Optional[int] = None,
    include_archived: bool = False,
    status: Optional[str] = None,
) -> list[JobOut]:
    conditions: list[str] = []
    params: list[Any] = []
    if location_id is not None:
        conditions.append("j.location_id = ?")
        params.append(location_id)
    if status is not None:
        conditions.append("j.status = ?")
        params.append(status)
    elif not include_archived:
        conditions.append("j.status NOT IN ('Archived', 'Ignored')")
    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = conn.execute(
        f"""
        SELECT j.*, l.name AS location_name
        FROM jobs j
        JOIN locations l ON l.id = j.location_id
        {where_clause}
        ORDER BY j.confidence_score DESC, j.created_at DESC
        """,
        params,
    ).fetchall()
    return [_row_to_job(row) for row in rows]


def _insert_job_with_event(
    conn: sqlite3.Connection,
    *,
    fingerprint: str,
    url: str,
    title: str,
    company: str,
    location_id: int,
    work_mode: str,
    source_board: str,
    confidence_score: int,
    clearance_mentioned: bool,
    summary: str,
    strengths: list[str],
    gaps: list[str],
    extracted_yoe: str,
    extracted_salary: Optional[str],
    description: str,
    posted_at: Optional[str],
    now: str,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO jobs (
            fingerprint, url, title, company, location_id, work_mode, source_board,
            status, confidence_score, clearance_mentioned, summary, strengths, gaps,
            extracted_yoe, extracted_salary, description, user_notes, posted_at,
            created_at, last_activity_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 'Inbox', ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?)
        """,
        (
            fingerprint,
            url,
            title,
            company,
            location_id,
            work_mode,
            source_board,
            confidence_score,
            1 if clearance_mentioned else 0,
            summary,
            json.dumps(strengths),
            json.dumps(gaps),
            extracted_yoe,
            extracted_salary,
            description,
            posted_at,
            now,
            now,
        ),
    )
    new_job_id = int(cursor.lastrowid)
    conn.execute(
        """
        INSERT INTO job_status_events (job_id, from_status, to_status, changed_at)
        VALUES (?, NULL, 'Inbox', ?)
        """,
        (new_job_id, now),
    )
    return new_job_id


def _sync_ignored_fingerprints(
    conn: sqlite3.Connection,
    rows: list[sqlite3.Row],
    new_status: str,
    now: str,
) -> None:
    if not rows:
        return
    if new_status == "Ignored":
        conn.executemany(
            """
            INSERT OR REPLACE INTO filtered_fingerprints (
                fingerprint, url, reason, created_at
            )
            VALUES (?, ?, 'user_ignored', ?)
            """,
            [(row["fingerprint"], row["url"], now) for row in rows],
        )
    elif new_status == "Inbox":
        conn.executemany(
            """
            DELETE FROM filtered_fingerprints
            WHERE fingerprint = ? AND reason = 'user_ignored'
            """,
            [(row["fingerprint"],) for row in rows],
        )


_EXPORT_CSV_COLUMNS: tuple[str, ...] = (
    "id",
    "status",
    "confidence_score",
    "title",
    "company",
    "location_name",
    "work_mode",
    "source_board",
    "extracted_salary",
    "extracted_yoe",
    "clearance_mentioned",
    "posted_at",
    "url",
    "summary",
    "strengths",
    "gaps",
    "user_notes",
    "created_at",
    "last_activity_at",
)


class _ScrapeManager:
    """Single-flight subprocess manager for in-UI on-demand scrape runs."""

    def __init__(self, max_log_lines: int = 50) -> None:
        self._lock = threading.Lock()
        self._process: Optional[subprocess.Popen[str]] = None
        self._thread: Optional[threading.Thread] = None
        self._running: bool = False
        self._cancelled: bool = False
        self._started_at: Optional[str] = None
        self._finished_at: Optional[str] = None
        self._exit_code: Optional[int] = None
        self._last_line: str = ""
        self._logs: deque[str] = deque(maxlen=max_log_lines)
        self._params: dict[str, Any] = {}

    def _snapshot_locked(self) -> ScrapeStatusOut:
        return ScrapeStatusOut(
            running=self._running,
            cancelled=self._cancelled,
            started_at=self._started_at,
            finished_at=self._finished_at,
            exit_code=self._exit_code,
            last_line=self._last_line,
            logs=list(self._logs),
            params=dict(self._params),
        )

    def status(self) -> ScrapeStatusOut:
        with self._lock:
            return self._snapshot_locked()

    def start(self, req: ScrapeStartRequest) -> ScrapeStatusOut:
        with self._lock:
            if self._running:
                raise HTTPException(
                    status_code=409,
                    detail="A scrape run is already in progress",
                )

            project_root = Path(__file__).resolve().parent.parent
            worker_script = project_root / "worker" / "scrape_and_score.py"
            if not worker_script.is_file():
                raise HTTPException(status_code=500, detail="Worker script not found")

            port = (os.environ.get("PORT") or "8000").strip() or "8000"
            cmd: list[str] = [
                sys.executable,
                str(worker_script),
                "--api-url",
                f"http://127.0.0.1:{port}",
            ]
            if req.hours is not None:
                cmd.extend(["--hours", str(req.hours)])
            if req.location is not None and req.location.strip():
                cmd.extend(["--location", req.location.strip()])
            if req.sites is not None and req.sites.strip():
                cmd.extend(["--sites", req.sites.strip()])
            if req.sources:
                deduped_sources = list(dict.fromkeys(req.sources))
                cmd.extend(["--sources", ",".join(deduped_sources)])
            if req.results is not None:
                cmd.extend(["--results", str(req.results)])
            if req.dry_run:
                cmd.append("--dry-run")

            child_env = os.environ.copy()
            child_env["PYTHONUNBUFFERED"] = "1"
            child_env.setdefault("PYTHONIOENCODING", "utf-8")

            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    cwd=str(project_root),
                    env=child_env,
                )
            except OSError as exc:
                raise HTTPException(
                    status_code=500,
                    detail=f"Failed to start scrape worker: {exc}",
                ) from exc

            self._process = proc
            self._running = True
            self._cancelled = False
            self._started_at = utc_now_iso()
            self._finished_at = None
            self._exit_code = None
            self._last_line = ""
            self._logs.clear()
            self._params = req.model_dump()

            snapshot = self._snapshot_locked()

            reader = threading.Thread(
                target=self._monitor_process,
                args=(proc,),
                name="scrape-worker-monitor",
                daemon=True,
            )
            self._thread = reader
            reader.start()
            return snapshot

    def _monitor_process(self, proc: subprocess.Popen[str]) -> None:
        try:
            if proc.stdout is not None:
                for raw_line in proc.stdout:
                    line = raw_line.rstrip("\r\n")
                    if not line:
                        continue
                    with self._lock:
                        if self._process is proc:
                            self._logs.append(line)
                            self._last_line = line
        except Exception as exc:
            with self._lock:
                if self._process is proc:
                    err_line = f"[monitor error] {exc}"
                    self._logs.append(err_line)
                    self._last_line = err_line
        finally:
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
            exit_code = proc.wait()
            with self._lock:
                if self._process is proc:
                    self._running = False
                    self._finished_at = utc_now_iso()
                    self._exit_code = exit_code
                    self._process = None

    def _terminate_process(self, proc: subprocess.Popen[str], timeout: float) -> None:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except Exception:
                    pass
            except Exception:
                pass

        with self._lock:
            if self._process is proc:
                self._running = False
                if self._finished_at is None:
                    self._finished_at = utc_now_iso()
                self._exit_code = proc.returncode
                self._process = None

    def stop(self, timeout: float = 5.0) -> ScrapeStatusOut:
        with self._lock:
            if not self._running or self._process is None:
                raise HTTPException(
                    status_code=409,
                    detail="No scrape run is currently in progress",
                )
            self._cancelled = True
            cancel_line = "[scrape] Cancellation requested by user."
            self._logs.append(cancel_line)
            self._last_line = cancel_line
            proc = self._process

        self._terminate_process(proc, timeout)
        with self._lock:
            return self._snapshot_locked()

    def shutdown(self, timeout: float = 5.0) -> None:
        with self._lock:
            proc = self._process
        if proc is None:
            return
        self._terminate_process(proc, timeout)


_scrape_manager = _ScrapeManager()


@asynccontextmanager
async def lifespan(app: FastAPI):
    with open_connection() as conn:
        init_db(conn)
        seed_if_empty(conn)
    try:
        yield
    finally:
        _scrape_manager.shutdown()


app = FastAPI(
    title="Local AI Job Aggregator & Kanban Tracker",
    version="1.3.1",
    lifespan=lifespan,
)

app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(_ALLOWED_LOCAL_ORIGINS),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _local_origin_and_host_guard(request: Request, call_next):
    host = _extract_host_without_port(request.headers.get("host", ""))
    if host and host not in _allowed_hosts():
        return JSONResponse(status_code=403, content={"detail": "Forbidden host header"})

    if request.method.upper() not in _SAFE_METHODS:
        sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
        if sec_fetch_site and sec_fetch_site not in {"same-origin", "same-site", "none"}:
            return JSONResponse(status_code=403, content={"detail": "Cross-site request blocked"})
        origin = (request.headers.get("origin") or "").strip().rstrip("/").lower()
        if origin and origin not in _ALLOWED_LOCAL_ORIGINS:
            return JSONResponse(status_code=403, content={"detail": "Cross-origin request blocked"})

    return await call_next(request)


def _json_loads_list(raw: Optional[str]) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
    except json.JSONDecodeError:
        pass
    return []


def _row_to_location(row: sqlite3.Row) -> LocationOut:
    return LocationOut(
        id=int(row["id"]),
        name=row["name"],
        search_terms=_json_loads_list(row["search_terms"]),
        enabled=bool(row["enabled"]),
        builtin_slug=row["builtin_slug"],
        location_notes=row["location_notes"],
        created_at=row["created_at"],
        inbox_count=int(row["inbox_count"]),
    )


def _row_to_job(row: sqlite3.Row) -> JobOut:
    return JobOut(
        id=int(row["id"]),
        fingerprint=row["fingerprint"],
        url=row["url"],
        title=row["title"],
        company=row["company"],
        location_id=int(row["location_id"]),
        location_name=row["location_name"],
        work_mode=row["work_mode"],
        source_board=row["source_board"],
        status=row["status"],
        confidence_score=int(row["confidence_score"]),
        clearance_mentioned=bool(row["clearance_mentioned"]),
        summary=row["summary"],
        strengths=_json_loads_list(row["strengths"]),
        gaps=_json_loads_list(row["gaps"]),
        extracted_yoe=row["extracted_yoe"],
        extracted_salary=row["extracted_salary"],
        description=row["description"],
        user_notes=row["user_notes"],
        posted_at=row["posted_at"],
        created_at=row["created_at"],
        last_activity_at=row["last_activity_at"],
    )


def _row_to_run(row: sqlite3.Row) -> ScrapeRunOut:
    return ScrapeRunOut(
        id=int(row["id"]),
        ran_at=row["ran_at"],
        locations_run=_json_loads_list(row["locations_run"]),
        scraped_count=int(row["scraped_count"]),
        added_count=int(row["added_count"]),
        filtered_count=int(row["filtered_count"]),
        errors=_json_loads_list(row["errors"]),
    )


def _fetch_location_by_id(conn: sqlite3.Connection, location_id: int) -> Optional[LocationOut]:
    row = conn.execute(
        """
        SELECT
            l.id,
            l.name,
            l.search_terms,
            l.enabled,
            l.builtin_slug,
            l.location_notes,
            l.created_at,
            COUNT(CASE WHEN j.status = 'Inbox' THEN 1 END) AS inbox_count
        FROM locations l
        LEFT JOIN jobs j ON j.location_id = l.id
        WHERE l.id = ?
        GROUP BY l.id
        """,
        (location_id,),
    ).fetchone()
    if row is None:
        return None
    return _row_to_location(row)


def _fetch_job_by_id(conn: sqlite3.Connection, job_id: int) -> Optional[JobOut]:
    row = conn.execute(
        """
        SELECT j.*, l.name AS location_name
        FROM jobs j
        JOIN locations l ON l.id = j.location_id
        WHERE j.id = ?
        """,
        (job_id,),
    ).fetchone()
    if row is None:
        return None
    return _row_to_job(row)


def _resolve_static_dir() -> Optional[Path]:
    """Resolve static SPA bundle directory dynamically from STATIC_DIR, /app/static, or frontend/dist."""
    env_dir = os.environ.get("STATIC_DIR")
    if env_dir:
        candidate = Path(env_dir)
        return candidate if candidate.is_dir() else None

    docker_static = Path("/app/static")
    if docker_static.is_dir():
        return docker_static

    local_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if local_dist.is_dir():
        return local_dist

    return None


# ---------------------------------------------------------------------------
# 5.1 Health
# ---------------------------------------------------------------------------


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok")


# ---------------------------------------------------------------------------
# 5.2 Locations
# ---------------------------------------------------------------------------


@app.get("/api/locations", response_model=list[LocationOut])
def list_locations(enabled: Optional[bool] = Query(default=None)) -> list[LocationOut]:
    with open_connection() as conn:
        archive_stale_inbox_jobs(conn)
        params: list[Any] = []
        where_clause = ""
        if enabled is not None:
            where_clause = "WHERE l.enabled = ?"
            params.append(1 if enabled else 0)

        rows = conn.execute(
            f"""
            SELECT
                l.id,
                l.name,
                l.search_terms,
                l.enabled,
                l.builtin_slug,
                l.location_notes,
                l.created_at,
                COUNT(CASE WHEN j.status = 'Inbox' THEN 1 END) AS inbox_count
            FROM locations l
            LEFT JOIN jobs j ON j.location_id = l.id
            {where_clause}
            GROUP BY l.id
            ORDER BY l.id ASC
            """,
            params,
        ).fetchall()
        return [_row_to_location(row) for row in rows]


@app.post("/api/locations", response_model=LocationOut, status_code=201)
def create_location(payload: LocationCreate) -> LocationOut:
    now = utc_now_iso()
    with open_connection() as conn:
        try:
            cursor = conn.execute(
                """
                INSERT INTO locations (
                    name, search_terms, enabled, builtin_slug, location_notes, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    payload.name,
                    json.dumps(payload.search_terms),
                    1 if payload.enabled else 0,
                    payload.builtin_slug,
                    payload.location_notes,
                    now,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail=f"Location '{payload.name}' already exists",
            ) from exc

        location_id = int(cursor.lastrowid)
        created = _fetch_location_by_id(conn, location_id)
        if created is None:
            raise HTTPException(status_code=500, detail="Failed to retrieve created location")
        return created


@app.patch("/api/locations/{location_id}", response_model=LocationOut)
def update_location(location_id: int, payload: LocationUpdate) -> LocationOut:
    fields = payload.model_fields_set
    with open_connection() as conn:
        archive_stale_inbox_jobs(conn)
        existing = conn.execute(
            "SELECT id FROM locations WHERE id = ?",
            (location_id,),
        ).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail="Location not found")

        updates: list[str] = []
        params: list[Any] = []

        if "name" in fields:
            if payload.name is None:
                raise HTTPException(status_code=422, detail="name cannot be null")
            updates.append("name = ?")
            params.append(payload.name)

        if "search_terms" in fields:
            if payload.search_terms is None:
                raise HTTPException(status_code=422, detail="search_terms cannot be null")
            updates.append("search_terms = ?")
            params.append(json.dumps(payload.search_terms))

        if "enabled" in fields:
            if payload.enabled is None:
                raise HTTPException(status_code=422, detail="enabled cannot be null")
            updates.append("enabled = ?")
            params.append(1 if payload.enabled else 0)

        if "builtin_slug" in fields:
            updates.append("builtin_slug = ?")
            params.append(payload.builtin_slug)

        if "location_notes" in fields:
            if payload.location_notes is None:
                raise HTTPException(status_code=422, detail="location_notes cannot be null")
            updates.append("location_notes = ?")
            params.append(payload.location_notes)

        if updates:
            params.append(location_id)
            try:
                conn.execute(
                    f"UPDATE locations SET {', '.join(updates)} WHERE id = ?",
                    params,
                )
            except sqlite3.IntegrityError as exc:
                raise HTTPException(
                    status_code=409,
                    detail="A location with that name already exists",
                ) from exc

        updated = _fetch_location_by_id(conn, location_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="Location not found")
        return updated


@app.delete("/api/locations/{location_id}", response_model=LocationDeleteResponse)
def delete_location(location_id: int) -> LocationDeleteResponse:
    with open_connection() as conn:
        cursor = conn.execute("DELETE FROM locations WHERE id = ?", (location_id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Location not found")
        return LocationDeleteResponse(deleted=True, id=location_id)


# ---------------------------------------------------------------------------
# 5.3 Config
# ---------------------------------------------------------------------------


def _read_config_data(conn: sqlite3.Connection) -> tuple[dict[str, Any], str]:
    row = conn.execute("SELECT data, updated_at FROM config WHERE id = 1").fetchone()
    if row is None:
        now = utc_now_iso()
        conn.execute(
            "INSERT INTO config (id, data, updated_at) VALUES (1, ?, ?)",
            (json.dumps(DEFAULT_CONFIG), now),
        )
        stored_data: dict[str, Any] = {}
        updated_at = now
    else:
        parsed = json.loads(row["data"])
        stored_data = parsed if isinstance(parsed, dict) else {}
        updated_at = row["updated_at"]

    data: dict[str, Any] = {**DEFAULT_CONFIG, **stored_data}
    raw_sources = stored_data.get("enabled_sources")
    merged_sources = dict(DEFAULT_ENABLED_SOURCES)
    if isinstance(raw_sources, dict):
        for key, val in raw_sources.items():
            if key in DEFAULT_ENABLED_SOURCES:
                merged_sources[key] = bool(val)
    data["enabled_sources"] = merged_sources
    data = {k: v for k, v in data.items() if k in ConfigUpdate.model_fields}
    return data, updated_at


@app.get("/api/config", response_model=ConfigOut)
def get_config() -> ConfigOut:
    with open_connection() as conn:
        data, updated_at = _read_config_data(conn)
        return ConfigOut(**data, updated_at=updated_at)


@app.put("/api/config", response_model=ConfigOut)
def update_config(payload: ConfigUpdate) -> ConfigOut:
    now = utc_now_iso()
    data = payload.model_dump()
    with open_connection() as conn:
        conn.execute(
            """
            INSERT INTO config (id, data, updated_at)
            VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                data = excluded.data,
                updated_at = excluded.updated_at
            """,
            (json.dumps(data), now),
        )
    return ConfigOut(**data, updated_at=now)


# ---------------------------------------------------------------------------
# 5.4 Resume
# ---------------------------------------------------------------------------


@app.get("/api/resume", response_model=ResumeOut)
def get_resume() -> ResumeOut:
    with open_connection() as conn:
        row = conn.execute(
            "SELECT content, filename, updated_at FROM resume WHERE id = 1"
        ).fetchone()
        if row is None:
            now = utc_now_iso()
            conn.execute(
                "INSERT INTO resume (id, content, filename, updated_at) VALUES (1, ?, ?, ?)",
                (DEFAULT_RESUME_CONTENT, DEFAULT_RESUME_FILENAME, now),
            )
            return ResumeOut(
                content=DEFAULT_RESUME_CONTENT,
                filename=DEFAULT_RESUME_FILENAME,
                updated_at=now,
            )
        return ResumeOut(
            content=row["content"],
            filename=row["filename"],
            updated_at=row["updated_at"],
        )


@app.put("/api/resume", response_model=ResumeOut)
def update_resume(payload: ResumeUpdate) -> ResumeOut:
    now = utc_now_iso()
    with open_connection() as conn:
        existing = conn.execute("SELECT filename FROM resume WHERE id = 1").fetchone()
        cleaned_filename = (payload.filename or "").strip()
        if cleaned_filename:
            filename = cleaned_filename
        elif existing is not None:
            filename = existing["filename"]
        else:
            filename = DEFAULT_RESUME_FILENAME

        conn.execute(
            """
            INSERT INTO resume (id, content, filename, updated_at)
            VALUES (1, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                content = excluded.content,
                filename = excluded.filename,
                updated_at = excluded.updated_at
            """,
            (payload.content, filename, now),
        )
    return ResumeOut(content=payload.content, filename=filename, updated_at=now)


@app.post("/api/resume/upload", response_model=ResumeOut)
async def upload_resume(file: UploadFile = File(...)) -> ResumeOut:
    raw_name = file.filename or ""
    if any(ord(ch) < 32 for ch in raw_name):
        raise HTTPException(status_code=400, detail="Invalid filename")
    safe_name = re.split(r"[/\\]", raw_name)[-1].strip()
    if not safe_name or safe_name in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid filename")

    ext = Path(safe_name).suffix.lower()
    if ext not in {".pdf", ".md"}:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Only .pdf and .md files are allowed.",
        )

    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > MAX_RESUME_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Resume file exceeds {MAX_RESUME_UPLOAD_BYTES // (1024 * 1024)} MB limit.",
            )
        chunks.append(chunk)
    raw_bytes = b"".join(chunks)

    if ext == ".md":
        try:
            content = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(
                status_code=400,
                detail="Uploaded .md file must be valid UTF-8 text.",
            ) from exc
        if len(content) > MAX_RESUME_TEXT_CHARS:
            raise HTTPException(
                status_code=400,
                detail=f"Resume text exceeds {MAX_RESUME_TEXT_CHARS:,} character limit.",
            )
    else:
        try:
            reader = PdfReader(io.BytesIO(raw_bytes))
            if len(reader.pages) > MAX_RESUME_PDF_PAGES:
                raise HTTPException(
                    status_code=400,
                    detail=f"PDF exceeds maximum supported page count ({MAX_RESUME_PDF_PAGES}).",
                )
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
            content = "\n\n".join(text for text in pages if text)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Failed to extract text from PDF: {exc}",
            ) from exc
        if len(content) > MAX_RESUME_TEXT_CHARS:
            content = content[:MAX_RESUME_TEXT_CHARS]
        if not content.strip():
            raise HTTPException(
                status_code=400,
                detail=(
                    "No selectable text found in PDF (it may be a scanned image). "
                    "Please upload a text-based PDF or paste your resume as Markdown."
                ),
            )

    resumes_dir = get_resumes_dir()
    resolved_dir = resumes_dir.resolve()
    dest_path = (resumes_dir / safe_name).resolve()
    try:
        dest_path.relative_to(resolved_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid filename") from exc
    dest_path.write_bytes(raw_bytes)
    for entry in resumes_dir.iterdir():
        try:
            if entry.is_file() and entry.resolve() != dest_path:
                entry.unlink(missing_ok=True)
        except OSError:
            pass

    now = utc_now_iso()
    with open_connection() as conn:
        conn.execute(
            """
            INSERT INTO resume (id, content, filename, updated_at)
            VALUES (1, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                content = excluded.content,
                filename = excluded.filename,
                updated_at = excluded.updated_at
            """,
            (content, safe_name, now),
        )

    return ResumeOut(content=content, filename=safe_name, updated_at=now)


# ---------------------------------------------------------------------------
# 5.5 Jobs (static sub-routes registered BEFORE /api/jobs/{job_id})
# ---------------------------------------------------------------------------


@app.get("/api/jobs", response_model=list[JobOut])
def list_jobs(
    location_id: Optional[int] = Query(default=None),
    include_archived: bool = Query(default=False),
    status: Optional[str] = Query(default=None),
) -> list[JobOut]:
    with open_connection() as conn:
        archive_stale_inbox_jobs(conn)
        return _query_jobs(
            conn,
            location_id=location_id,
            include_archived=include_archived,
            status=status,
        )


@app.get("/api/jobs/fingerprints", response_model=FingerprintsResponse)
def get_known_fingerprints() -> FingerprintsResponse:
    with open_connection() as conn:
        rows = conn.execute(
            """
            SELECT fingerprint, url FROM jobs
            UNION
            SELECT fingerprint, url FROM filtered_fingerprints
            """
        ).fetchall()

    fingerprints: set[str] = set()
    urls: set[str] = set()
    for row in rows:
        fp = (row["fingerprint"] or "").strip()
        if fp:
            fingerprints.add(fp)
        url = (row["url"] or "").strip()
        if url:
            urls.add(url)

    return FingerprintsResponse(
        fingerprints=sorted(fingerprints),
        urls=sorted(urls),
    )


@app.post("/api/jobs/batch", response_model=JobBatchResponse)
def create_jobs_batch(payload: JobBatchRequest) -> JobBatchResponse:
    # Run daily rolling backup before acquiring write lock on the DB.
    create_daily_backup()

    now = utc_now_iso()
    added_ids: list[int] = []
    skipped_count = 0

    with open_connection() as conn:
        archive_stale_inbox_jobs(conn)

        known_rows = conn.execute(
            """
            SELECT fingerprint FROM jobs
            UNION
            SELECT fingerprint FROM filtered_fingerprints
            """
        ).fetchall()
        known_fingerprints = {row["fingerprint"] for row in known_rows}

        valid_location_ids = {
            int(row["id"])
            for row in conn.execute("SELECT id FROM locations").fetchall()
        }

        for item in payload.jobs:
            if item.fingerprint in known_fingerprints:
                skipped_count += 1
                continue

            if item.location_id not in valid_location_ids:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid location_id: {item.location_id}",
                )

            new_job_id = _insert_job_with_event(
                conn,
                fingerprint=item.fingerprint,
                url=item.url,
                title=item.title,
                company=item.company,
                location_id=item.location_id,
                work_mode=item.work_mode,
                source_board=item.source_board,
                confidence_score=item.confidence_score,
                clearance_mentioned=item.clearance_mentioned,
                summary=item.summary,
                strengths=item.strengths,
                gaps=item.gaps,
                extracted_yoe=item.extracted_yoe,
                extracted_salary=item.extracted_salary,
                description=item.description,
                posted_at=item.posted_at,
                now=now,
            )
            added_ids.append(new_job_id)
            known_fingerprints.add(item.fingerprint)

    return JobBatchResponse(
        added_count=len(added_ids),
        skipped_count=skipped_count,
        added_ids=added_ids,
    )


@app.post("/api/jobs/filtered", response_model=FilteredJobsResponse)
def record_filtered_jobs(payload: FilteredJobsRequest) -> FilteredJobsResponse:
    now = utc_now_iso()
    recorded_count = 0
    with open_connection() as conn:
        for item in payload.items:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO filtered_fingerprints (
                    fingerprint, url, reason, created_at
                )
                VALUES (?, ?, ?, ?)
                """,
                (item.fingerprint, item.url, item.reason, now),
            )
            recorded_count += cursor.rowcount
    return FilteredJobsResponse(recorded_count=recorded_count)


@app.post("/api/jobs/manual", response_model=JobOut, status_code=201)
def create_manual_job(payload: ManualJobCreate) -> JobOut:
    with open_connection() as conn:
        loc_row = conn.execute(
            """
            SELECT id, name, search_terms, enabled, builtin_slug, location_notes
            FROM locations
            WHERE id = ?
            """,
            (payload.location_id,),
        ).fetchone()
        if loc_row is None:
            raise HTTPException(status_code=404, detail="Location not found")

        location_dict: dict[str, Any] = {
            "id": int(loc_row["id"]),
            "name": loc_row["name"],
            "search_terms": _json_loads_list(loc_row["search_terms"]),
            "enabled": bool(loc_row["enabled"]),
            "builtin_slug": loc_row["builtin_slug"],
            "location_notes": loc_row["location_notes"],
        }
        config_dict, _ = _read_config_data(conn)
        resume_row = conn.execute("SELECT content FROM resume WHERE id = 1").fetchone()
        resume_text = str(resume_row["content"]) if resume_row is not None else DEFAULT_RESUME_CONTENT

    url = payload.url.strip()
    description = payload.description.strip()
    title = payload.title.strip()
    company = payload.company.strip()
    work_mode = payload.work_mode
    location_text = ""
    posted_at: Optional[str] = None
    extracted_salary: Optional[str] = None

    if not description and url:
        from worker.manual_intake import fetch_job_from_url

        try:
            fetched = fetch_job_from_url(url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        title = title or str(fetched.get("title") or "").strip()
        company = company or str(fetched.get("company") or "").strip()
        description = str(fetched.get("description") or "").strip()
        if work_mode is None:
            fetched_wm = str(fetched.get("work_mode") or "").strip()
            if fetched_wm in {"Remote", "Hybrid", "Onsite", "Unknown"}:
                work_mode = fetched_wm
        location_text = str(fetched.get("location_text") or "").strip()
        posted_at = fetched.get("posted_at") or None
        extracted_salary = fetched.get("extracted_salary") or None

    title = title or "Untitled Role"
    company = company or "Unknown Company"
    work_mode = work_mode or "Unknown"

    fingerprint = compute_fingerprint(company, title, payload.location_id)
    with open_connection() as conn:
        dup = conn.execute(
            "SELECT id FROM jobs WHERE fingerprint = ?",
            (fingerprint,),
        ).fetchone()
    if dup is not None:
        raise HTTPException(
            status_code=409,
            detail="This job is already tracked in this location.",
        )

    from worker.manual_intake import score_single_job

    job_dict: dict[str, Any] = {
        "title": title,
        "company": company,
        "url": url,
        "description": description,
        "work_mode": work_mode,
        "source_board": "manual",
        "location_text": location_text,
        "posted_at": posted_at,
        "extracted_salary": extracted_salary,
    }
    try:
        score_result = score_single_job(job_dict, location_dict, config_dict, resume_text)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"AI scoring failed: {exc}") from exc

    confidence_score = int(score_result.confidence_score)
    rejection_reason = str(score_result.rejection_reason)
    clearance_mentioned = bool(score_result.clearance_mentioned)
    summary = str(score_result.summary or "").strip()
    strengths = [str(item) for item in (score_result.strengths or [])]
    gaps = [str(item) for item in (score_result.gaps or [])]
    extracted_yoe = str(score_result.extracted_yoe or "")
    final_salary = score_result.extracted_salary or extracted_salary

    threshold = int(config_dict.get("confidence_threshold", 80))
    if rejection_reason not in ("none", "below_threshold"):
        summary = f"[Manual add \u00b7 AI score {confidence_score}/100 ({rejection_reason})] {summary}".strip()
    elif confidence_score < threshold:
        summary = f"[Manual add \u00b7 AI score {confidence_score}/100 (below {threshold} threshold)] {summary}".strip()

    create_daily_backup()
    now = utc_now_iso()
    with open_connection() as conn:
        archive_stale_inbox_jobs(conn)
        dup = conn.execute(
            "SELECT id FROM jobs WHERE fingerprint = ?",
            (fingerprint,),
        ).fetchone()
        if dup is not None:
            raise HTTPException(
                status_code=409,
                detail="This job is already tracked in this location.",
            )

        conn.execute(
            "DELETE FROM filtered_fingerprints WHERE fingerprint = ?",
            (fingerprint,),
        )
        try:
            new_job_id = _insert_job_with_event(
                conn,
                fingerprint=fingerprint,
                url=url,
                title=title,
                company=company,
                location_id=payload.location_id,
                work_mode=work_mode,
                source_board="manual",
                confidence_score=confidence_score,
                clearance_mentioned=clearance_mentioned,
                summary=summary,
                strengths=strengths,
                gaps=gaps,
                extracted_yoe=extracted_yoe,
                extracted_salary=final_salary,
                description=description,
                posted_at=posted_at,
                now=now,
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail="This job is already tracked in this location.",
            ) from exc

        created = _fetch_job_by_id(conn, new_job_id)
        if created is None:
            raise HTTPException(status_code=500, detail="Failed to retrieve created job")
        return created


@app.post("/api/jobs/bulk-status", response_model=JobBulkStatusResponse)
def bulk_update_job_status(payload: JobBulkStatusRequest) -> JobBulkStatusResponse:
    unique_ids = list(dict.fromkeys(payload.job_ids))
    now = utc_now_iso()

    with open_connection() as conn:
        rows_by_id: dict[int, sqlite3.Row] = {}
        chunk_size = 500
        for idx in range(0, len(unique_ids), chunk_size):
            chunk = unique_ids[idx : idx + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT id, fingerprint, url, status FROM jobs WHERE id IN ({placeholders})",
                chunk,
            ).fetchall()
            for row in rows:
                rows_by_id[int(row["id"])] = row

        updated_ids: list[int] = []
        event_rows: list[tuple[int, str, str, str]] = []
        changed_rows: list[sqlite3.Row] = []

        for job_id in unique_ids:
            row = rows_by_id.get(job_id)
            if row is None or row["status"] == payload.status:
                continue
            updated_ids.append(job_id)
            event_rows.append((job_id, str(row["status"]), payload.status, now))
            changed_rows.append(row)

        if updated_ids:
            for idx in range(0, len(updated_ids), chunk_size):
                chunk = updated_ids[idx : idx + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                conn.execute(
                    f"UPDATE jobs SET status = ?, last_activity_at = ? WHERE id IN ({placeholders})",
                    [payload.status, now, *chunk],
                )

            conn.executemany(
                """
                INSERT INTO job_status_events (job_id, from_status, to_status, changed_at)
                VALUES (?, ?, ?, ?)
                """,
                event_rows,
            )

            _sync_ignored_fingerprints(conn, changed_rows, payload.status, now)

    return JobBulkStatusResponse(
        updated_count=len(updated_ids),
        updated_ids=updated_ids,
        status=payload.status,
    )


@app.get("/api/jobs/export")
def export_jobs(
    format: Literal["csv", "json"] = Query(default="csv"),
    location_id: Optional[int] = Query(default=None),
    include_archived: bool = Query(default=False),
) -> Response:
    with open_connection() as conn:
        archive_stale_inbox_jobs(conn)
        jobs = _query_jobs(
            conn,
            location_id=location_id,
            include_archived=include_archived,
        )

    if format == "json":
        payload_bytes = json.dumps(
            [job.model_dump() for job in jobs],
            indent=2,
        ).encode("utf-8")
        return Response(
            content=payload_bytes,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="jobs_export.json"'},
        )

    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=_EXPORT_CSV_COLUMNS,
        lineterminator="\n",
    )
    writer.writeheader()
    for job in jobs:
        row_data = {
            "id": job.id,
            "status": job.status,
            "confidence_score": job.confidence_score,
            "title": job.title,
            "company": job.company,
            "location_name": job.location_name,
            "work_mode": job.work_mode,
            "source_board": job.source_board,
            "extracted_salary": job.extracted_salary or "",
            "extracted_yoe": job.extracted_yoe,
            "clearance_mentioned": job.clearance_mentioned,
            "posted_at": job.posted_at or "",
            "url": job.url,
            "summary": job.summary,
            "strengths": "; ".join(job.strengths),
            "gaps": "; ".join(job.gaps),
            "user_notes": job.user_notes,
            "created_at": job.created_at,
            "last_activity_at": job.last_activity_at,
        }
        writer.writerow({k: _neutralize_csv_cell(v) for k, v in row_data.items()})
    return Response(
        content=buf.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="jobs_export.csv"'},
    )


@app.patch("/api/jobs/{job_id}", response_model=JobOut)
def update_job(job_id: int, payload: JobUpdate) -> JobOut:
    fields = payload.model_fields_set
    now = utc_now_iso()

    with open_connection() as conn:
        existing = conn.execute(
            "SELECT id, fingerprint, url, status FROM jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail="Job not found")

        updates: list[str] = ["last_activity_at = ?"]
        params: list[Any] = [now]

        if "status" in fields:
            if payload.status is None:
                raise HTTPException(status_code=422, detail="status cannot be null")
            updates.append("status = ?")
            params.append(payload.status)

        if "user_notes" in fields:
            if payload.user_notes is None:
                raise HTTPException(status_code=422, detail="user_notes cannot be null")
            updates.append("user_notes = ?")
            params.append(payload.user_notes)

        params.append(job_id)
        conn.execute(
            f"UPDATE jobs SET {', '.join(updates)} WHERE id = ?",
            params,
        )

        if "status" in fields and payload.status is not None and payload.status != existing["status"]:
            conn.execute(
                """
                INSERT INTO job_status_events (job_id, from_status, to_status, changed_at)
                VALUES (?, ?, ?, ?)
                """,
                (job_id, existing["status"], payload.status, now),
            )

        if "status" in fields and payload.status is not None:
            _sync_ignored_fingerprints(conn, [existing], payload.status, now)

        updated = _fetch_job_by_id(conn, job_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return updated


# ---------------------------------------------------------------------------
# 5.6 Scrape Runs & In-UI Single-Flight Trigger
# ---------------------------------------------------------------------------


@app.get("/api/runs", response_model=list[ScrapeRunOut])
def list_scrape_runs(limit: int = Query(default=20, ge=1, le=100)) -> list[ScrapeRunOut]:
    with open_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, ran_at, locations_run, scraped_count, added_count, filtered_count, errors
            FROM scrape_runs
            ORDER BY ran_at DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [_row_to_run(row) for row in rows]


@app.post("/api/runs", response_model=ScrapeRunOut, status_code=201)
def create_scrape_run(payload: ScrapeRunCreate) -> ScrapeRunOut:
    ran_at = payload.ran_at or utc_now_iso()
    with open_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO scrape_runs (
                ran_at, locations_run, scraped_count, added_count, filtered_count, errors
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                ran_at,
                json.dumps(payload.locations_run),
                payload.scraped_count,
                payload.added_count,
                payload.filtered_count,
                json.dumps(payload.errors),
            ),
        )
        run_id = int(cursor.lastrowid)
        row = conn.execute(
            """
            SELECT id, ran_at, locations_run, scraped_count, added_count, filtered_count, errors
            FROM scrape_runs
            WHERE id = ?
            """,
            (run_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=500, detail="Failed to retrieve created scrape run")
        return _row_to_run(row)


@app.post("/api/scrape/start", response_model=ScrapeStatusOut, status_code=202)
def start_scrape(
    payload: ScrapeStartRequest = Body(default_factory=ScrapeStartRequest),
) -> ScrapeStatusOut:
    return _scrape_manager.start(payload)


@app.post("/api/scrape/stop", response_model=ScrapeStatusOut)
def stop_scrape() -> ScrapeStatusOut:
    return _scrape_manager.stop()


@app.get("/api/scrape/status", response_model=ScrapeStatusOut)
def get_scrape_status() -> ScrapeStatusOut:
    return _scrape_manager.status()


@app.post("/api/webhook/test", response_model=WebhookTestResponse)
def test_webhook(
    payload: WebhookTestRequest = Body(default_factory=WebhookTestRequest),
) -> WebhookTestResponse:
    target_url = payload.webhook_url
    if not target_url:
        with open_connection() as conn:
            config_data, _ = _read_config_data(conn)
        raw_saved = config_data.get("webhook_url")
        target_url = raw_saved.strip() if isinstance(raw_saved, str) and raw_saved.strip() else None

    if not target_url or not target_url.lower().startswith(("http://", "https://")):
        raise HTTPException(
            status_code=400,
            detail="No valid webhook URL configured. Provide an http:// or https:// webhook URL.",
        )

    from worker.notify import send_webhook

    ok, provider, detail = send_webhook(
        target_url,
        "Job Tracker: Test Alert",
        "Webhook alerts are configured and working!",
    )
    return WebhookTestResponse(ok=ok, provider=provider, detail=detail)


# ---------------------------------------------------------------------------
# 5.7 Analytics (registered BEFORE SPA catch-all)
# ---------------------------------------------------------------------------

_APPLIED_CURRENT_STATUSES = frozenset({"Applied", "Waiting", "Interview", "Offer", "Rejected"})
_APPLIED_EVENT_STATUSES = frozenset({"Applied", "Waiting", "Interview", "Offer"})
_INTERVIEW_STATUSES = frozenset({"Interview", "Offer"})
_RESPONSE_EVENT_STATUSES = frozenset({"Waiting", "Interview", "Offer", "Rejected"})
_SCORE_BAND_ORDER: tuple[str, ...] = ("90-100", "80-89", "70-79", "<70")


def _pct(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round((numerator / denominator) * 100.0, 1)


def _score_band(score: int) -> str:
    if score >= 90:
        return "90-100"
    if score >= 80:
        return "80-89"
    if score >= 70:
        return "70-79"
    return "<70"


def _monday_key(dt: datetime) -> str:
    return (dt.date() - timedelta(days=dt.weekday())).strftime("%Y-%m-%d")


def _avg_and_median(values: list[float]) -> tuple[Optional[float], Optional[float]]:
    if not values:
        return None, None
    return round(statistics.mean(values), 1), round(statistics.median(values), 1)


@app.get("/api/analytics", response_model=AnalyticsOut)
def get_analytics(
    location_id: Optional[int] = Query(default=None),
    days: Optional[int] = Query(default=None, ge=1, le=3650),
) -> AnalyticsOut:
    now_utc = datetime.now(timezone.utc).replace(microsecond=0)
    cutoff_dt = (now_utc - timedelta(days=days)) if days is not None else None

    with open_connection() as conn:
        archive_stale_inbox_jobs(conn, now_utc=now_utc)

        target_location_name: Optional[str] = None
        if location_id is not None:
            loc_row = conn.execute(
                "SELECT name FROM locations WHERE id = ?",
                (location_id,),
            ).fetchone()
            target_location_name = str(loc_row["name"]) if loc_row is not None else None

        if location_id is not None:
            raw_jobs = conn.execute(
                """
                SELECT id, status, source_board, confidence_score, created_at
                FROM jobs
                WHERE location_id = ?
                """,
                (location_id,),
            ).fetchall()
        else:
            raw_jobs = conn.execute(
                """
                SELECT id, status, source_board, confidence_score, created_at
                FROM jobs
                """
            ).fetchall()

        filtered_jobs: list[tuple[sqlite3.Row, Optional[datetime]]] = []
        for row in raw_jobs:
            created_dt = parse_iso_utc(row["created_at"])
            if cutoff_dt is not None and (created_dt is None or created_dt < cutoff_dt):
                continue
            filtered_jobs.append((row, created_dt))

        events_by_job: dict[int, list[tuple[str, Optional[datetime]]]] = {}
        job_ids = [int(row["id"]) for row, _ in filtered_jobs]
        chunk_size = 500
        for idx in range(0, len(job_ids), chunk_size):
            chunk = job_ids[idx : idx + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            ev_rows = conn.execute(
                f"""
                SELECT id, job_id, to_status, changed_at
                FROM job_status_events
                WHERE job_id IN ({placeholders})
                ORDER BY changed_at ASC, id ASC
                """,
                chunk,
            ).fetchall()
            for ev in ev_rows:
                jid = int(ev["job_id"])
                events_by_job.setdefault(jid, []).append(
                    (ev["to_status"], parse_iso_utc(ev["changed_at"]))
                )

        run_rows = conn.execute(
            "SELECT ran_at, locations_run, scraped_count FROM scrape_runs"
        ).fetchall()
        total_scraped = 0
        for run in run_rows:
            if cutoff_dt is not None:
                ran_dt = parse_iso_utc(run["ran_at"])
                if ran_dt is None or ran_dt < cutoff_dt:
                    continue
            if location_id is not None:
                if target_location_name is None:
                    continue
                if target_location_name not in _json_loads_list(run["locations_run"]):
                    continue
            total_scraped += int(run["scraped_count"])

        if location_id is not None:
            fp_rows = conn.execute(
                "SELECT reason, created_at FROM filtered_fingerprints WHERE fingerprint LIKE ?",
                (f"%::{location_id}",),
            ).fetchall()
        else:
            fp_rows = conn.execute(
                "SELECT reason, created_at FROM filtered_fingerprints"
            ).fetchall()

        reason_counts: dict[str, int] = {}
        for fp in fp_rows:
            if cutoff_dt is not None:
                fp_dt = parse_iso_utc(fp["created_at"])
                if fp_dt is None or fp_dt < cutoff_dt:
                    continue
            reason = str(fp["reason"])
            reason_counts[reason] = reason_counts.get(reason, 0) + 1

    status_counts = {
        "Inbox": 0,
        "Applied": 0,
        "Waiting": 0,
        "Interview": 0,
        "Offer": 0,
        "Rejected": 0,
        "Ignored": 0,
        "Archived": 0,
    }
    applied_reached_total = 0
    interview_reached_total = 0
    offer_reached_total = 0

    inbox_to_applied_deltas: list[float] = []
    applied_to_response_deltas: list[float] = []
    applied_to_interview_deltas: list[float] = []

    board_stats: dict[str, dict[str, int]] = {}
    band_stats: dict[str, dict[str, int]] = {
        band: {"total": 0, "applied": 0, "interviews": 0}
        for band in _SCORE_BAND_ORDER
    }

    current_monday = now_utc.date() - timedelta(days=now_utc.weekday())
    week_order = [
        (current_monday - timedelta(weeks=offset)).strftime("%Y-%m-%d")
        for offset in range(7, -1, -1)
    ]
    weekly_buckets: dict[str, dict[str, int]] = {
        wk: {"added": 0, "applied": 0, "interviews": 0}
        for wk in week_order
    }

    for row, created_dt in filtered_jobs:
        jid = int(row["id"])
        status = str(row["status"])
        score = int(row["confidence_score"])
        board = (row["source_board"] or "").strip().lower()
        job_events = events_by_job.get(jid, [])

        if status in status_counts:
            status_counts[status] += 1

        applied_reached = status in _APPLIED_CURRENT_STATUSES or any(
            to_status in _APPLIED_EVENT_STATUSES for to_status, _ in job_events
        )
        interview_reached = status in _INTERVIEW_STATUSES or any(
            to_status in _INTERVIEW_STATUSES for to_status, _ in job_events
        )
        offer_reached = status == "Offer" or any(
            to_status == "Offer" for to_status, _ in job_events
        )

        if applied_reached:
            applied_reached_total += 1
        if interview_reached:
            interview_reached_total += 1
        if offer_reached:
            offer_reached_total += 1

        first_applied_idx: Optional[int] = None
        first_applied_dt: Optional[datetime] = None
        for idx, (to_status, ev_dt) in enumerate(job_events):
            if to_status == "Applied" and ev_dt is not None:
                first_applied_idx = idx
                first_applied_dt = ev_dt
                break

        if first_applied_idx is not None and first_applied_dt is not None:
            if created_dt is not None:
                delta_days = (first_applied_dt - created_dt).total_seconds() / 86400.0
                if delta_days >= 0:
                    inbox_to_applied_deltas.append(delta_days)

            for to_status, ev_dt in job_events[first_applied_idx + 1 :]:
                if to_status in _RESPONSE_EVENT_STATUSES and ev_dt is not None:
                    delta_days = (ev_dt - first_applied_dt).total_seconds() / 86400.0
                    if delta_days >= 0:
                        applied_to_response_deltas.append(delta_days)
                    break

            for to_status, ev_dt in job_events[first_applied_idx:]:
                if to_status == "Interview" and ev_dt is not None:
                    delta_days = (ev_dt - first_applied_dt).total_seconds() / 86400.0
                    if delta_days >= 0:
                        applied_to_interview_deltas.append(delta_days)
                    break

        board_entry = board_stats.setdefault(
            board,
            {"total": 0, "applied": 0, "interviews": 0, "offers": 0, "score_sum": 0},
        )
        board_entry["total"] += 1
        board_entry["score_sum"] += score
        if applied_reached:
            board_entry["applied"] += 1
        if interview_reached:
            board_entry["interviews"] += 1
        if offer_reached:
            board_entry["offers"] += 1

        band_entry = band_stats[_score_band(score)]
        band_entry["total"] += 1
        if applied_reached:
            band_entry["applied"] += 1
        if interview_reached:
            band_entry["interviews"] += 1

        if created_dt is not None:
            added_week = _monday_key(created_dt)
            if added_week in weekly_buckets:
                weekly_buckets[added_week]["added"] += 1

        for to_status, ev_dt in job_events:
            if to_status in _APPLIED_EVENT_STATUSES and ev_dt is not None:
                applied_week = _monday_key(ev_dt)
                if applied_week in weekly_buckets:
                    weekly_buckets[applied_week]["applied"] += 1
                break

        for to_status, ev_dt in job_events:
            if to_status in _INTERVIEW_STATUSES and ev_dt is not None:
                interview_week = _monday_key(ev_dt)
                if interview_week in weekly_buckets:
                    weekly_buckets[interview_week]["interviews"] += 1
                break

    total_jobs = len(filtered_jobs)
    summary = AnalyticsSummary(
        total_scraped=total_scraped,
        total_jobs=total_jobs,
        inbox_count=status_counts["Inbox"],
        applied_count=status_counts["Applied"],
        waiting_count=status_counts["Waiting"],
        interview_count=status_counts["Interview"],
        offer_count=status_counts["Offer"],
        rejected_count=status_counts["Rejected"],
        ignored_count=status_counts["Ignored"],
        archived_count=status_counts["Archived"],
        apply_rate_pct=_pct(applied_reached_total, total_jobs),
        interview_rate_pct=_pct(interview_reached_total, applied_reached_total),
        offer_rate_pct=_pct(offer_reached_total, applied_reached_total),
    )

    funnel = [
        FunnelStage(
            stage="Added",
            count=total_jobs,
            conversion_pct=100.0 if total_jobs > 0 else 0.0,
        ),
        FunnelStage(
            stage="Applied",
            count=applied_reached_total,
            conversion_pct=_pct(applied_reached_total, total_jobs),
        ),
        FunnelStage(
            stage="Interview",
            count=interview_reached_total,
            conversion_pct=_pct(interview_reached_total, applied_reached_total),
        ),
        FunnelStage(
            stage="Offer",
            count=offer_reached_total,
            conversion_pct=_pct(offer_reached_total, interview_reached_total),
        ),
    ]

    i2a_avg, i2a_med = _avg_and_median(inbox_to_applied_deltas)
    a2r_avg, a2r_med = _avg_and_median(applied_to_response_deltas)
    a2i_avg, a2i_med = _avg_and_median(applied_to_interview_deltas)
    response_timelines = ResponseTimelines(
        inbox_to_applied_avg_days=i2a_avg,
        inbox_to_applied_median_days=i2a_med,
        applied_to_response_avg_days=a2r_avg,
        applied_to_response_median_days=a2r_med,
        applied_to_interview_avg_days=a2i_avg,
        applied_to_interview_median_days=a2i_med,
        response_sample_size=len(applied_to_response_deltas),
        interview_sample_size=len(applied_to_interview_deltas),
    )

    by_source_board = [
        SourceBoardMetric(
            source_board=board,
            total=stats["total"],
            applied=stats["applied"],
            interviews=stats["interviews"],
            offers=stats["offers"],
            avg_score=round(stats["score_sum"] / stats["total"], 1),
        )
        for board, stats in board_stats.items()
    ]
    by_source_board.sort(key=lambda item: (-item.total, -item.avg_score, item.source_board))

    by_score_band = [
        ScoreBandMetric(
            band=band,
            total=band_stats[band]["total"],
            applied=band_stats[band]["applied"],
            interviews=band_stats[band]["interviews"],
            interview_rate_pct=_pct(
                band_stats[band]["interviews"], band_stats[band]["applied"]
            ),
        )
        for band in _SCORE_BAND_ORDER
    ]

    filter_reasons = [
        FilterReasonMetric(reason=reason, count=count)
        for reason, count in reason_counts.items()
    ]
    filter_reasons.sort(key=lambda item: (-item.count, item.reason))

    weekly_activity = [
        WeeklyActivityPoint(
            week_start=wk,
            added=weekly_buckets[wk]["added"],
            applied=weekly_buckets[wk]["applied"],
            interviews=weekly_buckets[wk]["interviews"],
        )
        for wk in week_order
    ]

    return AnalyticsOut(
        scope=AnalyticsScope(location_id=location_id, days=days),
        summary=summary,
        funnel=funnel,
        response_timelines=response_timelines,
        by_source_board=by_source_board,
        by_score_band=by_score_band,
        filter_reasons=filter_reasons,
        weekly_activity=weekly_activity,
    )


# ---------------------------------------------------------------------------
# Static SPA Serving & Fallback (registered last)
# ---------------------------------------------------------------------------


@app.get("/{full_path:path}", include_in_schema=False)
def serve_spa(full_path: str):
    if full_path == "api" or full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found")

    static_dir = _resolve_static_dir()
    if static_dir is None:
        raise HTTPException(status_code=404, detail="Frontend bundle not found")

    static_root = static_dir.resolve()
    if full_path:
        candidate = (static_root / full_path).resolve()
        try:
            candidate.relative_to(static_root)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="Not found") from exc
        if candidate.is_file():
            cache_headers = (
                {"Cache-Control": "public, max-age=31536000, immutable"}
                if full_path.startswith("assets/")
                else {"Cache-Control": "no-cache"}
            )
            return FileResponse(candidate, headers=cache_headers)

    index_file = static_root / "index.html"
    if index_file.is_file():
        return FileResponse(index_file, headers={"Cache-Control": "no-cache"})

    raise HTTPException(status_code=404, detail="Frontend bundle not found")
