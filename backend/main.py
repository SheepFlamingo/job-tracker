"""FastAPI application for the Local AI Job Aggregator & Kanban Tracker."""

from collections import deque
from contextlib import asynccontextmanager
import csv
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import threading
from typing import Any, Literal, Optional

from fastapi import Body, FastAPI, File, HTTPException, Query, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pypdf import PdfReader

from .db import (
    archive_stale_inbox_jobs,
    create_daily_backup,
    get_resumes_dir,
    init_db,
    open_connection,
    utc_now_iso,
)
from .models import (
    ConfigOut,
    ConfigUpdate,
    FilteredJobsRequest,
    FilteredJobsResponse,
    FingerprintsResponse,
    HealthResponse,
    JobBatchRequest,
    JobBatchResponse,
    JobOut,
    JobUpdate,
    LocationCreate,
    LocationDeleteResponse,
    LocationOut,
    LocationUpdate,
    ResumeOut,
    ResumeUpdate,
    ScrapeRunCreate,
    ScrapeRunOut,
    ScrapeStartRequest,
    ScrapeStatusOut,
)
from .seed import DEFAULT_CONFIG, DEFAULT_RESUME_CONTENT, DEFAULT_RESUME_FILENAME, seed_if_empty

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
        self._started_at: Optional[str] = None
        self._finished_at: Optional[str] = None
        self._exit_code: Optional[int] = None
        self._last_line: str = ""
        self._logs: deque[str] = deque(maxlen=max_log_lines)
        self._params: dict[str, Any] = {}

    def _snapshot_locked(self) -> ScrapeStatusOut:
        return ScrapeStatusOut(
            running=self._running,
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

    def shutdown(self, timeout: float = 5.0) -> None:
        with self._lock:
            proc = self._process

        if proc is None:
            return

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
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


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


@app.get("/api/config", response_model=ConfigOut)
def get_config() -> ConfigOut:
    with open_connection() as conn:
        row = conn.execute("SELECT data, updated_at FROM config WHERE id = 1").fetchone()
        if row is None:
            now = utc_now_iso()
            conn.execute(
                "INSERT INTO config (id, data, updated_at) VALUES (1, ?, ?)",
                (json.dumps(DEFAULT_CONFIG), now),
            )
            data = dict(DEFAULT_CONFIG)
            updated_at = now
        else:
            stored_data = json.loads(row["data"])
            data = {**DEFAULT_CONFIG, **stored_data}
            updated_at = row["updated_at"]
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
    safe_name = re.split(r"[/\\]", raw_name)[-1].strip()
    if not safe_name or safe_name in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid filename")

    ext = Path(safe_name).suffix.lower()
    if ext not in {".pdf", ".md"}:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Only .pdf and .md files are allowed.",
        )

    raw_bytes = await file.read()

    if ext == ".md":
        try:
            content = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(
                status_code=400,
                detail="Uploaded .md file must be valid UTF-8 text.",
            ) from exc
    else:
        try:
            reader = PdfReader(io.BytesIO(raw_bytes))
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
            content = "\n\n".join(text for text in pages if text)
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Failed to extract text from PDF: {exc}",
            ) from exc
        if not content.strip():
            raise HTTPException(
                status_code=400,
                detail=(
                    "No selectable text found in PDF (it may be a scanned image). "
                    "Please upload a text-based PDF or paste your resume as Markdown."
                ),
            )

    resumes_dir = get_resumes_dir()
    dest_path = (resumes_dir / safe_name).resolve()
    try:
        dest_path.relative_to(resumes_dir.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid filename") from exc
    dest_path.write_bytes(raw_bytes)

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

            cursor = conn.execute(
                """
                INSERT INTO jobs (
                    fingerprint,
                    url,
                    title,
                    company,
                    location_id,
                    work_mode,
                    source_board,
                    status,
                    confidence_score,
                    clearance_mentioned,
                    summary,
                    strengths,
                    gaps,
                    extracted_yoe,
                    extracted_salary,
                    description,
                    user_notes,
                    posted_at,
                    created_at,
                    last_activity_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'Inbox', ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?)
                """,
                (
                    item.fingerprint,
                    item.url,
                    item.title,
                    item.company,
                    item.location_id,
                    item.work_mode,
                    item.source_board,
                    item.confidence_score,
                    1 if item.clearance_mentioned else 0,
                    item.summary,
                    json.dumps(item.strengths),
                    json.dumps(item.gaps),
                    item.extracted_yoe,
                    item.extracted_salary,
                    item.description,
                    item.posted_at,
                    now,
                    now,
                ),
            )
            added_ids.append(int(cursor.lastrowid))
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


@app.get("/api/jobs/export")
def export_jobs(
    format: Literal["csv", "json"] = Query(default="csv"),
    location_id: Optional[int] = Query(default=None),
    include_archived: bool = Query(default=False),
) -> Response:
    with open_connection() as conn:
        archive_stale_inbox_jobs(conn)

        conditions: list[str] = []
        params: list[Any] = []

        if location_id is not None:
            conditions.append("j.location_id = ?")
            params.append(location_id)

        if not include_archived:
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
        jobs = [_row_to_job(row) for row in rows]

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
        writer.writerow(
            {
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
        )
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
            "SELECT id, fingerprint, url FROM jobs WHERE id = ?",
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

        if "status" in fields:
            if payload.status == "Ignored":
                conn.execute(
                    """
                    INSERT OR REPLACE INTO filtered_fingerprints (
                        fingerprint, url, reason, created_at
                    )
                    VALUES (?, ?, 'user_ignored', ?)
                    """,
                    (existing["fingerprint"], existing["url"], now),
                )
            elif payload.status == "Inbox":
                conn.execute(
                    """
                    DELETE FROM filtered_fingerprints
                    WHERE fingerprint = ? AND reason = 'user_ignored'
                    """,
                    (existing["fingerprint"],),
                )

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


@app.get("/api/scrape/status", response_model=ScrapeStatusOut)
def get_scrape_status() -> ScrapeStatusOut:
    return _scrape_manager.status()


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
            return FileResponse(candidate)

    index_file = static_root / "index.html"
    if index_file.is_file():
        return FileResponse(index_file)

    raise HTTPException(status_code=404, detail="Frontend bundle not found")
