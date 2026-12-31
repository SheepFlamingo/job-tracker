# Shared System Contracts (`docs/CONTRACTS.md`)

This document is the **single source of truth** for the Local AI Job Aggregator & Kanban Tracker. All subagents (`backend/`, `frontend/`, `worker/`) and integration tests (`tests/`) MUST obey the exact table schemas, API paths, JSON field names, enums, and invariants below.

---

## 1. Global Invariants & Guardrails

- **No authentication / login** (single-user local tool).
- **No ORM or Alembic** — `backend/` uses Python's built-in `sqlite3` with idempotent `CREATE TABLE IF NOT EXISTS`.
- **SQLite bind-mount safety:** Every connection MUST execute:
  ```sql
  PRAGMA busy_timeout=5000;
  PRAGMA journal_mode=DELETE;
  PRAGMA foreign_keys=ON;
  ```
- **Single `app` container + optional Compose profiles:** FastAPI serves `/api/*` and the compiled React SPA static bundle (`frontend/dist` locally, `/app/static` in Docker) with SPA fallback on port `8000`. Optional `docker-compose.yml` profiles (`local-gpu`, `local-cpu`) run local Ollama automatically with zero external setup.
- **No in-container schedulers or headless browsers:** No Celery, Redis, APScheduler, cron daemons, or Playwright/Selenium. On-demand scrapes can be triggered either from the host CLI (`worker/scrape_and_score.py`) or via the single-flight stdlib `subprocess.Popen` in-UI trigger (`POST /api/scrape/start`).
- **Timestamps:** All server-generated timestamps use ISO-8601 UTC format with `Z` suffix: `YYYY-MM-DDTHH:MM:SSZ` (e.g., `2026-12-26T04:00:00Z`).
- **Directory Ownership:**
  - Subagent A: `backend/` only
  - Subagent B: `frontend/` only
  - Subagent C: `worker/` only

---

## 2. Canonical Enums & Constants

- **`work_mode`**: `"Remote"` | `"Hybrid"` | `"Onsite"` | `"Unknown"`
- **`status`** (Job lifecycle):
  - Active Kanban columns (in order): `"Inbox"`, `"Applied"`, `"Waiting"`, `"Interview"`, `"Offer"`, `"Rejected"`
  - Hidden/Drawer-only tab (`Archive & Ignored`): `"Ignored"`, `"Archived"`
- **`filtered_fingerprints.reason`**:
  - `"blocked_title"`
  - `"blocked_cohort"`
  - `"yoe_mismatch"`
  - `"location_mismatch"`
  - `"clearance_mismatch"`
  - `"below_threshold"`
  - `"user_ignored"`
- **`clearance_status`**: `"None"` | `"Public Trust"` | `"Secret"` | `"Top Secret"` | `"TS/SCI"`
- **Stage 2 LLM `rejection_reason`**:
  - `"none"` | `"location_mismatch"` | `"clearance_mismatch"` | `"below_threshold"`

---

## 3. Per-Location Fingerprint Formula

Used identically by `worker/` and `backend/` tests:

```python
import re

def compute_fingerprint(company: str, title: str, location_id: int) -> str:
    norm_company = re.sub(r"\s+", " ", (company or "").strip().lower())
    norm_title = re.sub(r"\s+", " ", (title or "").strip().lower())
    return f"{norm_company}::{norm_title}::{location_id}"
```

Same company + title scraped under two different locations produces two distinct fingerprints (e.g., `acme corp::software engineer::1` vs. `acme corp::software engineer::2`).

---

## 4. SQLite Schema (`DATA_DIR/jobs.db`, default `DATA_DIR=/app/data`)

```sql
CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    search_terms TEXT NOT NULL,         -- JSON array of strings
    enabled INTEGER NOT NULL DEFAULT 1, -- 0 or 1 (exposed as bool in API)
    builtin_slug TEXT,                  -- nullable text (e.g. "builtinchicago.org")
    location_notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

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
    clearance_mentioned INTEGER NOT NULL DEFAULT 0, -- 0 or 1 (exposed as bool in API)
    summary TEXT NOT NULL DEFAULT '',
    strengths TEXT NOT NULL DEFAULT '[]',           -- JSON array of strings
    gaps TEXT NOT NULL DEFAULT '[]',                -- JSON array of strings
    extracted_yoe TEXT NOT NULL DEFAULT '',
    extracted_salary TEXT,                          -- nullable text
    description TEXT NOT NULL DEFAULT '',
    user_notes TEXT NOT NULL DEFAULT '',
    posted_at TEXT,                                 -- nullable ISO-8601 date/timestamp
    created_at TEXT NOT NULL,
    last_activity_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS filtered_fingerprints (
    fingerprint TEXT PRIMARY KEY,
    url TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    data TEXT NOT NULL,                 -- JSON object
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS resume (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    content TEXT NOT NULL,
    filename TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scrape_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ran_at TEXT NOT NULL,
    locations_run TEXT NOT NULL DEFAULT '[]', -- JSON array of location names
    scraped_count INTEGER NOT NULL DEFAULT 0,
    added_count INTEGER NOT NULL DEFAULT 0,
    filtered_count INTEGER NOT NULL DEFAULT 0,
    errors TEXT NOT NULL DEFAULT '[]'         -- JSON array of error/warning strings
);

CREATE TABLE IF NOT EXISTS job_status_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    from_status TEXT,
    to_status TEXT NOT NULL,
    changed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_job_status_events_job ON job_status_events (job_id, changed_at ASC);
CREATE INDEX IF NOT EXISTS idx_job_status_events_to ON job_status_events (to_status, changed_at DESC);
```

### Status Event History & Backfill (`job_status_events`)
- Tracks every lifecycle transition so historical stage reach (e.g., `Applied → Interview → Rejected`) and response timelines remain intact.
- `init_db()` runs an idempotent backfill for pre-existing `jobs` rows that have no rows in `job_status_events`: inserts `(job_id, NULL, 'Inbox', created_at)`, and if `status != 'Inbox'`, also inserts `(job_id, 'Inbox', status, last_activity_at)`.
- `POST /api/jobs/batch`, `PATCH /api/jobs/{id}` (when `status` changes), and `archive_stale_inbox_jobs()` all append events.

### Rolling Daily Backups
- Stored at `<DATA_DIR>/backups/jobs_YYYY-MM-DD.db` (UTC date).
- Uses SQLite's native `Connection.backup()` API.
- Triggered automatically before `POST /api/jobs/batch` (max once per calendar day — if today's backup file already exists, skip creating a second one).
- Retains only the **7 most recent** backup files; deletes older `jobs_*.db` files in `backups/`.

### Lazy 14-Day Auto-Archiving
- Runs automatically on `GET /api/jobs`, `GET /api/locations`, and `POST /api/jobs/batch`.
- Transitions any job where `status = 'Inbox'` and `last_activity_at` is strictly older than 14 days (`now_utc - timedelta(days=14)`) to `status = 'Archived'`.
- Does **not** overwrite `last_activity_at` during auto-archiving so users can see when it was last touched.

---

## 5. REST API Contract (`/api/*`)

All frontend requests MUST use relative paths (`/api/...`). Backend responses apply `GZipMiddleware(minimum_size=1000)` and `Cache-Control` headers (`public, max-age=31536000, immutable` on `/assets/*`, `no-cache` on HTML/root). A local HTTP guard enforces a `Host` allowlist (`localhost`, `127.0.0.1`, `[::1]`, `testserver`, plus optional `ALLOWED_HOSTS`) and rejects cross-site/cross-origin unsafe requests (`Origin` / `Sec-Fetch-Site`).

### 5.1 Health
- **`GET /api/health`**
  - `200 OK`: `{"status": "ok"}`

### 5.2 Locations
- **Location JSON shape:**
  ```json
  {
    "id": 1,
    "name": "Remote (US)",
    "search_terms": ["Remote"],
    "enabled": true,
    "builtin_slug": null,
    "location_notes": "Must be genuinely Remote (US), not hybrid or onsite.",
    "created_at": "2026-12-26T04:00:00Z",
    "inbox_count": 3
  }
  ```
- **`GET /api/locations`**
  - Query params: `enabled` (optional `bool`, e.g., `?enabled=true`).
  - `200 OK`: `Location[]` ordered by `id ASC`. Includes `inbox_count` (count of `status = 'Inbox'` jobs for that location after lazy archiving).
- **`POST /api/locations`**
  - Request body:
    ```json
    {
      "name": "Seattle",
      "search_terms": ["Seattle, WA"],
      "enabled": true,
      "builtin_slug": "builtinseattle.com",
      "location_notes": ""
    }
    ```
    (`enabled` default `true`, `builtin_slug` default `null`, `location_notes` default `""`).
  - `builtin_slug` (when provided) must be a valid Built In domain (`builtin*.com`/`org`) with no backslashes, credentials, non-standard ports, query strings, or fragments.
  - `201 Created`: `Location` (`inbox_count: 0`).
  - `409 Conflict`: duplicate location name.
- **`PATCH /api/locations/{id}`**
  - Request body: partial subset of `name`, `search_terms`, `enabled`, `builtin_slug`, `location_notes`.
  - `200 OK`: updated `Location`. `404 Not Found` if missing; `409 Conflict` on duplicate name.
- **`DELETE /api/locations/{id}`**
  - `200 OK`: `{"deleted": true, "id": 1}`. `404 Not Found` if missing.

### 5.3 Config
- **Config JSON shape:**
  ```json
  {
    "target_roles": [],
    "experience_range": "0–3 years",
    "blocked_titles": ["Intern"],
    "blocked_cohorts": [],
    "confidence_threshold": 80,
    "lookback_hours": 48,
    "global_scoring_notes": "",
    "clearance_status": "None",
    "company_watchlists": [],
    "notification_threshold": null,
    "webhook_url": null,
    "enabled_sources": {
      "jobspy": true,
      "builtin": true,
      "watchlists": true,
      "usajobs": true,
      "remotive": true
    },
    "followup_days": 7,
    "updated_at": "2026-12-26T04:00:00Z"
  }
  ```
- **`company_watchlists`** (`list[str]`, default `[]`): Optional ATS watchlists using `greenhouse:<slug>`, `lever:<slug>`, `ashby:<slug>`, `smartrecruiters:<slug>`, or full board URLs (e.g., `https://boards.greenhouse.io/stripe`, `https://careers.smartrecruiters.com/acme`, `https://jobs.smartrecruiters.com/acme`).
- **`notification_threshold`** (`int | null`, default `null`): Optional separate minimum score (`50..100`) for host desktop notifications and webhook alerts. When `null`, alerts use `confidence_threshold`.
- **`webhook_url`** (`str | null`, default `null`): Optional Discord, Slack, or ntfy webhook URL for high-score match alerts (useful for Docker-only users without host OS toast support). Blank strings are trimmed to `null`; non-null values must start with `http://` or `https://`.
- **`enabled_sources`** (`dict[SourceKey, bool]`, default all `true`): Per-source toggles for `"jobspy"`, `"builtin"`, `"watchlists"`, `"usajobs"`, and `"remotive"`. `GET /api/config` performs a backward-compatible nested merge so missing keys default to `true` on older SQLite rows.
- **`followup_days`** (`int`, default `7`): Number of days (`1..90`) before `Applied` or `Waiting` jobs are highlighted with a subtle follow-up reminder in the Kanban UI.
- **`GET /api/config`** → `200 OK`: `Config` (merges backward-compatible defaults including nested `enabled_sources` and ignores any obsolete keys when reading older SQLite rows).
- **`PUT /api/config`** → Request body with same fields (excluding `updated_at`, validated: `50 <= confidence_threshold <= 95`, `lookback_hours >= 1`, `clearance_status` in `ClearanceStatus`, `notification_threshold` is `null` or `50 <= notification_threshold <= 100`, `webhook_url` is `null` or starts with `http://`/`https://`, `followup_days` in `1..90`). Returns `200 OK`: updated `Config`.

### 5.4 Resume
- **Resume JSON shape:**
  ```json
  {
    "content": "Full markdown/text resume...",
    "filename": "resume_template.md",
    "updated_at": "2026-12-26T04:00:00Z"
  }
  ```
  *(First-boot seed uses `"resume_template.md"` with a generic placeholder prompt; the frontend treats `filename === "resume_template.md"` or empty `target_roles` as first-run onboarding.)*
- **`GET /api/resume`** → `200 OK`: `Resume`
- **`PUT /api/resume`** → Request body `{"content": "...", "filename": "optional.md"}`. Returns `200 OK`: updated `Resume`.
- **`POST /api/resume/upload`** → `multipart/form-data` with field `file` (`.pdf` or `.md` only; `400 Bad Request` otherwise). Rejects filenames with control/NUL chars (`400`), enforces a 5 MiB chunked upload limit (`413 Payload Too Large`), max 50 PDF pages, and max 200,000 extracted text characters. Persists uploaded file to `<DATA_DIR>/resumes/<filename>`, prunes stale resume files in `<DATA_DIR>/resumes/`, extracts text (via `pypdf` for `.pdf` or UTF-8 decode for `.md`), and saves the active resume row. Returns `200 OK`: updated `Resume`.

### 5.5 Jobs
- **Job JSON shape:**
  ```json
  {
    "id": 1,
    "fingerprint": "acme corp::cloud software engineer::1",
    "url": "https://example.com/jobs/123",
    "title": "Cloud Software Engineer",
    "company": "Acme Corp",
    "location_id": 1,
    "location_name": "Chicago",
    "work_mode": "Hybrid",
    "source_board": "linkedin",
    "status": "Inbox",
    "confidence_score": 88,
    "clearance_mentioned": false,
    "summary": "Strong match on Python, AWS, and AI gateways.",
    "strengths": ["Python microservices", "AWS & Kubernetes"],
    "gaps": ["Prefers Terraform"],
    "extracted_yoe": "1-2 years",
    "extracted_salary": "$120,000 - $140,000",
    "description": "Full job description...",
    "user_notes": "",
    "posted_at": "2026-12-25T15:00:00Z",
    "created_at": "2026-12-26T04:00:00Z",
    "last_activity_at": "2026-12-26T04:00:00Z"
  }
  ```
- **`GET /api/jobs`**
  - Query params:
    - `location_id` (optional `int`)
    - `include_archived` (optional `bool`, default `false` — when `false`, excludes `Archived` and `Ignored` jobs; when `true`, includes all statuses)
    - `status` (optional `str` — if specified, filters to exact status)
  - Runs lazy 14-day auto-archive first.
  - `200 OK`: `Job[]` ordered by `confidence_score DESC, created_at DESC`.
- **`PATCH /api/jobs/{id}`**
  - Request body (partial): `{"status": "...", "user_notes": "..."}`
  - Updates `last_activity_at` to current UTC ISO-8601 timestamp.
  - **Side effect 1:** If `status == "Ignored"`, also `INSERT OR REPLACE` into `filtered_fingerprints` with `reason = "user_ignored"`.
  - **Side effect 2:** If `status == "Inbox"` (e.g., Restore to Inbox), remove any `filtered_fingerprints` row with `fingerprint = job.fingerprint AND reason = 'user_ignored'`.
  - `200 OK`: updated `Job`. `404 Not Found` if missing.
- **`GET /api/jobs/fingerprints`**
  - Returns deduplicated arrays of ALL known `fingerprints` and non-empty `urls` from BOTH `jobs` and `filtered_fingerprints`:
    ```json
    {
      "fingerprints": ["..."],
      "urls": ["..."]
    }
    ```
- **`POST /api/jobs/batch`**
  - Runs rolling daily SQLite `.backup()` (max once/day, keep 7) and lazy 14-day auto-archive before inserting.
  - Request body:
    ```json
    {
      "jobs": [
        {
          "fingerprint": "acme corp::cloud software engineer::1",
          "url": "https://example.com/jobs/123",
          "title": "Cloud Software Engineer",
          "company": "Acme Corp",
          "location_id": 1,
          "work_mode": "Hybrid",
          "source_board": "linkedin",
          "confidence_score": 88,
          "clearance_mentioned": false,
          "summary": "...",
          "strengths": ["..."],
          "gaps": ["..."],
          "extracted_yoe": "1-2 years",
          "extracted_salary": null,
          "description": "...",
          "posted_at": "2026-12-25T15:00:00Z"
        }
      ]
    }
    ```
  - Each item's `url` must start with `http://` or `https://` (`422 Unprocessable Entity` otherwise).
  - Skips any item whose `fingerprint` already exists in `jobs` or `filtered_fingerprints`.
  - `200 OK`: `{"added_count": 1, "skipped_count": 0, "added_ids": [1]}`
- **`POST /api/jobs/filtered`**
  - Request body:
    ```json
    {
      "items": [
        {
          "fingerprint": "bigco::senior engineer::1",
          "url": "https://example.com/jobs/999",
          "reason": "blocked_title"
        }
      ]
    }
    ```
  - Inserts with `INSERT OR IGNORE`.
  - `200 OK`: `{"recorded_count": 1}`
- **`POST /api/jobs/manual`** *(registered BEFORE `/api/jobs/{job_id}`)*
  - Request body:
    ```json
    {
      "url": "https://example.com/jobs/456",
      "description": "",
      "title": "",
      "company": "",
      "location_id": 1,
      "work_mode": null
    }
    ```
    At least one of `url` or `description` must be non-empty. When `url` is provided, it must be a valid `http://` or `https://` URL. `work_mode` is optional (`"Remote"` | `"Hybrid"` | `"Onsite"` | `"Unknown"` | `null`).
  - Loads target `location` (`404 Not Found` if missing), `config`, and `resume`.
  - When `description` is blank and `url` is provided, calls `worker.manual_intake.fetch_job_from_url(url)` (`400 Bad Request` on invalid/SSRF URL; `422 Unprocessable Entity` if blocked or fewer than 80 non-whitespace characters extracted).
  - Scores the job via `worker.manual_intake.score_single_job(job, location, config, resume_text)` (`502 Bad Gateway` on LLM error).
  - **Always inserts straight into `Inbox` (`source_board="manual"`)** even if `confidence_score < config.confidence_threshold` or a Stage 2 hard gate triggered. When below threshold or gate-flagged, prefixes `summary` with `[Manual add · AI score <N>/100 (<reason>)] ` (e.g., `below 80 threshold`, `location_mismatch`, `clearance_mismatch`).
  - Runs `create_daily_backup()` and `archive_stale_inbox_jobs(conn)` before inserting.
  - Returns `409 Conflict` if `fingerprint` already exists in `jobs`. Removes any matching row from `filtered_fingerprints` so the manual add succeeds cleanly.
  - Appends `(job_id, NULL, 'Inbox', now)` to `job_status_events`.
  - `201 Created`: `JobOut`.
- **`POST /api/jobs/bulk-status`** *(registered BEFORE `/api/jobs/{job_id}`)*
  - Request body:
    ```json
    {
      "job_ids": [1, 2, 3],
      "status": "Ignored"
    }
    ```
    `job_ids` must be a non-empty list of ints; `status` must be in `JobStatus`.
  - Executes in a single atomic SQLite transaction (`journal_mode=DELETE`-safe): updates `status` and `last_activity_at` for existing jobs whose status changed, appends `job_status_events` rows, and syncs `filtered_fingerprints` identically to `PATCH /api/jobs/{id}` (`INSERT OR REPLACE ... 'user_ignored'` when `status == 'Ignored'`, `DELETE ... reason='user_ignored'` when `status == 'Inbox'`).
  - `200 OK`: `{"updated_count": 3, "updated_ids": [1, 2, 3], "status": "Ignored"}`.
- **`GET /api/jobs/export`** *(registered BEFORE `/api/jobs/{job_id}`)*
  - Query params: `format` (`"csv"` | `"json"`, default `"csv"`), `location_id` (optional `int`), `include_archived` (optional `bool`, default `false`).
  - Runs lazy 14-day auto-archive first.
  - `format=csv` → `200 OK`, `Content-Type: text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="jobs_export.csv"` with columns: `id, status, confidence_score, title, company, location_name, work_mode, source_board, extracted_salary, extracted_yoe, clearance_mentioned, posted_at, url, summary, strengths, gaps, user_notes, created_at, last_activity_at`. Leading formula characters (`=`, `+`, `-`, `@`, `\t`, `\r`, or whitespace-prefixed formulas) are neutralized with a leading `'`.
  - `format=json` → `200 OK`, `Content-Type: application/json`, `Content-Disposition: attachment; filename="jobs_export.json"`.

### 5.6 Scrape Runs, In-UI Single-Flight Trigger & Webhooks
- **`SourceKey` enum:** `"jobspy"` | `"builtin"` | `"watchlists"` | `"usajobs"` | `"remotive"`
- **ScrapeRun JSON shape:**
  ```json
  {
    "id": 1,
    "ran_at": "2026-12-26T04:00:00Z",
    "locations_run": ["Remote (US)"],
    "scraped_count": 40,
    "added_count": 3,
    "filtered_count": 35,
    "errors": []
  }
  ```
- **`GET /api/runs`**
  - Query param: `limit` (optional `int`, default `20`, max `100`).
  - `200 OK`: `ScrapeRun[]` ordered by `ran_at DESC, id DESC`.
- **`POST /api/runs`**
  - Request body: `locations_run`, `scraped_count`, `added_count`, `filtered_count`, `errors`, optional `ran_at`.
  - `201 Created`: created `ScrapeRun`.
- **`POST /api/scrape/start`**
  - Single-flight on-demand scrape trigger using stdlib `subprocess.Popen` (no Celery/Redis/cron).
  - Request body (all fields optional):
    ```json
    {
      "hours": 48,
      "location": null,
      "sites": null,
      "sources": null,
      "results": 20,
      "dry_run": false
    }
    ```
    When `sources` is provided (`list[SourceKey]`), passes `--sources <csv>` to `worker/scrape_and_score.py` to override `config.enabled_sources` for that run.
  - `202 Accepted`: `ScrapeStatus` (starts `worker/scrape_and_score.py` targeting the running backend).
  - `409 Conflict`: if a scrape run is already active.
- **`POST /api/scrape/stop`**
  - Terminates the currently running scrape worker subprocess cleanly (releases the manager lock before `terminate()`/`wait()`, falling back to `kill()` after timeout).
  - `200 OK`: `ScrapeStatus` with `"cancelled": true`.
  - `409 Conflict`: if no scrape run is currently active.
- **`GET /api/scrape/status`**
  - `200 OK`: `ScrapeStatus`:
    ```json
    {
      "running": true,
      "cancelled": false,
      "started_at": "2026-12-26T04:00:00Z",
      "finished_at": null,
      "exit_code": null,
      "last_line": "[Remote (US)] Scoring 'Financial Analyst' @ Acme... ADD (88%)",
      "logs": ["..."],
      "params": {"hours": 48, "location": null, "sites": null, "sources": null, "results": 20, "dry_run": false}
    }
    ```
- **`POST /api/webhook/test`**
  - Request body: `{"webhook_url": null}` (when `null` or omitted, falls back to saved `config.webhook_url`).
  - Returns `400 Bad Request` if no URL is configured or if the URL does not start with `http://` or `https://`.
  - Calls `worker.notify.send_webhook(...)` and returns `200 OK`:
    ```json
    {
      "ok": true,
      "provider": "discord",
      "detail": "Test webhook delivered."
    }
    ```
    (`provider`: `"discord"` | `"slack"` | `"ntfy"`). Error details MUST mask secret webhook paths/tokens.

### 5.7 Analytics
- **`GET /api/analytics`** *(registered BEFORE `/{full_path:path}`)*
  - Query params:
    - `location_id` (optional `int`)
    - `days` (optional `int`, `1 <= days <= 3650`, e.g., `30` or `90`; omitted/`null` for all time)
  - Runs lazy 14-day auto-archive first.
  - Filters `jobs` by `location_id` (if given) and `created_at >= cutoff_iso` (if `days` given).
  - Filters `scrape_runs` by `ran_at >= cutoff_iso` (if `days` given; when `location_id` is given, sums `scraped_count` only from runs whose `locations_run` contains that location's name).
  - Filters `filtered_fingerprints` by `created_at >= cutoff_iso` (if `days` given) and `fingerprint LIKE '%::' || location_id` (if `location_id` given).
  - **Stage reach (from current `status` + `job_status_events`):**
    - `Applied` reached: current `status IN ('Applied','Waiting','Interview','Offer','Rejected')` OR event `to_status IN ('Applied','Waiting','Interview','Offer')`.
    - `Interview` reached: current `status IN ('Interview','Offer')` OR event `to_status IN ('Interview','Offer')`.
    - `Offer` reached: current `status = 'Offer'` OR event `to_status = 'Offer'`.
    - *(A job that reached `Interview` and later moved to `Rejected` still counts toward `Applied` and `Interview`.)*
  - **Rates:**
    - `summary.apply_rate_pct` = `applied_reached / total_jobs` (`0.0` if `total_jobs == 0`)
    - `summary.interview_rate_pct` = `interview_reached / applied_reached` (`0.0` if `applied_reached == 0`)
    - `summary.offer_rate_pct` = `offer_reached / applied_reached` (`0.0` if `applied_reached == 0`)
    - `funnel[].conversion_pct` is step-over-step: `Added` = `100.0` (or `0.0` if `total_jobs == 0`), `Applied / Added`, `Interview / Applied`, `Offer / Interview` (rounded to 1 decimal, `0.0` when denominator is `0`).
  - **Response timelines (days, rounded to 1 decimal, `null` when sample is empty):**
    - `inbox_to_applied`: first `to_status='Applied'` event timestamp minus `jobs.created_at` (non-negative).
    - `applied_to_response`: first event after first `'Applied'` where `to_status IN ('Waiting','Interview','Offer','Rejected')` minus first `'Applied'` timestamp.
    - `applied_to_interview`: first event with `to_status='Interview'` at or after `'Applied'` minus first `'Applied'` timestamp.
  - **Ordered response shape (`AnalyticsOut`):**
    ```json
    {
      "scope": {"location_id": null, "days": null},
      "summary": {
        "total_scraped": 120,
        "total_jobs": 25,
        "inbox_count": 10,
        "applied_count": 12,
        "waiting_count": 3,
        "interview_count": 4,
        "offer_count": 1,
        "rejected_count": 4,
        "ignored_count": 2,
        "archived_count": 1,
        "apply_rate_pct": 48.0,
        "interview_rate_pct": 33.3,
        "offer_rate_pct": 8.3
      },
      "funnel": [
        {"stage": "Added", "count": 25, "conversion_pct": 100.0},
        {"stage": "Applied", "count": 12, "conversion_pct": 48.0},
        {"stage": "Interview", "count": 4, "conversion_pct": 33.3},
        {"stage": "Offer", "count": 1, "conversion_pct": 25.0}
      ],
      "response_timelines": {
        "inbox_to_applied_avg_days": 1.4,
        "inbox_to_applied_median_days": 1.0,
        "applied_to_response_avg_days": 5.2,
        "applied_to_response_median_days": 4.0,
        "applied_to_interview_avg_days": 6.5,
        "applied_to_interview_median_days": 6.0,
        "response_sample_size": 8,
        "interview_sample_size": 4
      },
      "by_source_board": [
        {"source_board": "indeed", "total": 12, "applied": 6, "interviews": 2, "offers": 1, "avg_score": 86.5}
      ],
      "by_score_band": [
        {"band": "90-100", "total": 6, "applied": 5, "interviews": 3, "interview_rate_pct": 60.0},
        {"band": "80-89", "total": 15, "applied": 7, "interviews": 1, "interview_rate_pct": 14.3},
        {"band": "70-79", "total": 4, "applied": 0, "interviews": 0, "interview_rate_pct": 0.0},
        {"band": "<70", "total": 0, "applied": 0, "interviews": 0, "interview_rate_pct": 0.0}
      ],
      "filter_reasons": [
        {"reason": "blocked_title", "count": 18}
      ],
      "weekly_activity": [
        {"week_start": "2026-12-21", "added": 8, "applied": 4, "interviews": 2}
      ]
    }
    ```
    - `by_source_board` sorted by `total DESC, avg_score DESC`.
    - `by_score_band` always returns all 4 ordered bands (`90-100`, `80-89`, `70-79`, `<70`).
    - `filter_reasons` sorted by `count DESC`.
    - `weekly_activity` returns the last 8 UTC Monday-start weeks (`YYYY-MM-DD`), counting jobs added, unique jobs reaching `'Applied'`, and unique jobs reaching `'Interview'` per week.

---

## 6. Worker Scoring Contract (`worker/`)

### Additional Free Job Board Scrapers & Notifications (v1.1–v1.3)
- **`worker/_common.py` (Shared Scraper & SSRF Helpers):** Flat stdlib helpers (`collapse_ws`, `strip_html` with `html.unescape`, `normalize_iso_utc`, `extract_salary`, `format_salary_range`, `normalize_work_mode`, `is_http_url`, `build_role_specs`, `role_matches_title`) plus hardened SSRF controls (`is_disallowed_ip` unwrapping IPv4-mapped/6to4/Teredo and blocking `100.64.0.0/10`, `64:ff9b::/96`, and non-global IPs; `validate_public_http_url`; `make_pinned_http_session` with `trust_env=False` and IP pinning; `read_response_capped` with a 2 MiB cap).
- **`worker/ats_scraper.py` (Greenhouse, Lever, Ashby, SmartRecruiters):** Queries official free public JSON APIs (no API keys, no headless browsers, 10s HTTP timeout, per-run response cache) for entries in `config.company_watchlists` (`greenhouse:<slug>`, `lever:<slug>`, `ashby:<slug>`, `smartrecruiters:<slug>`, or pasted board URLs including `careers.smartrecruiters.com/<slug>` / `jobs.smartrecruiters.com/<slug>`). Pre-filters locally by `target_roles` and broad location compatibility before recency/dedup/Stage 1/Stage 2. For SmartRecruiters, fetches per-posting detail JSON (`jobAd.sections`) only for pre-filtered matches with strict `https://api.smartrecruiters.com/v1/companies/` validation and `allow_redirects=False` (capped at 25 per call, cached per run). Fails gracefully returning `(jobs, warnings)`.
- **`worker/usajobs_scraper.py` (USAJOBS Federal API):** Opt-in free official API (`https://data.usajobs.gov/api/search`) with `allow_redirects=False` so `Authorization-Key` is never forwarded. Runs ONLY when both `USAJOBS_API_KEY` and `USAJOBS_EMAIL` are configured (non-empty, non-placeholder); otherwise returns `([], [])` silently with zero warnings.
- **`worker/remotive_scraper.py` (Remotive Public API):** Zero-key official JSON API (`https://remotive.com/api/remote-jobs`) for remote roles across industries (`source_board="remotive"`). Fetched once per run (cached), returns `[]` for non-remote locations, filters by `target_roles` and `candidate_required_location`, and fails gracefully returning `(jobs, warnings)`.
- **Board Selection (`enabled_sources` & `--sources`):** `VALID_SOURCES = ("jobspy", "builtin", "watchlists", "usajobs", "remotive")`. CLI `--sources <csv>` overrides `config.enabled_sources` for that run.
- **Desktop Notifications & Optional Webhooks (`notification_threshold`, `webhook_url`, `--notify-threshold`, `--test-notify`):**
  - Effective threshold resolves as: `--notify-threshold` CLI flag → `config.notification_threshold` → `config.confidence_threshold` (default `80`).
  - Fires a native OS toast and (when `config.webhook_url` is set) dispatches `send_webhook(...)` ONLY when `added_count >= 1` AND at least one added job has `confidence_score >= effective_threshold`.
  - Shared `worker/notify.py` interface:
    - `send_webhook(webhook_url: str, title: str, message: str, url: str = DEFAULT_APP_URL, jobs: Optional[list[dict[str, Any]]] = None, *, timeout: int = 10) -> tuple[bool, str, str]`
    - Auto-detects `"discord"`, `"slack"`, or `"ntfy"` using stdlib `urllib.request` only; validates public `http(s)` targets via `validate_public_http_url`, disables redirects on live calls, and masks webhook userinfo/paths/tokens in error messages.
  - `--test-notify` sends a test desktop notification (and tests configured `webhook_url` if reachable via backend config) and exits `0`.
- **Manual Intake Helper (`worker/manual_intake.py`):**
  - Shared backend/worker interfaces:
    - `fetch_job_from_url(url: str, *, timeout: int = 10, session: Any = None) -> dict[str, Any]` (SSRF-safe pinned-IP session with `trust_env=False`, `allow_redirects=False`, and 2 MiB response cap blocking loopback/private/CGNAT/link-local/reserved hosts; JSON-LD `JobPosting` → OpenGraph/HTML fallback via `requests` + `BeautifulSoup`, no headless browser).
    - `score_single_job(job: dict[str, Any], location: dict[str, Any], config: dict[str, Any], resume_text: str) -> JobScoreResult` (reuses Stage 2 `score_job_with_provider`).
- **Clean Cancellation (`SIGTERM`):** `worker/scrape_and_score.py` handles `SIGTERM` on the main thread cleanly via `KeyboardInterrupt` so `POST /api/scrape/stop` stops in-flight scrapes without partial writes.
- **Proxy Support & Diagnostics (`PROXIES`, `JOBSPY_PROXY_SITES`, `--proxy-sites`, `--test-proxies`):**
  - `worker/requirements.txt` includes `PySocks` so `socks5://` and `socks5h://` proxies work on `requests`-based JobSpy boards (`linkedin`, `indeed`) in addition to `curl_cffi`-based boards (`glassdoor`, `zip_recruiter`).
  - **Normalization & Docker host rewrite:** Inside Docker (`/.dockerenv` present), proxy URLs pointing to `localhost:<port>` or `127.0.0.1:<port>` (with optional scheme and `user:pass@` auth) are automatically rewritten to `host.docker.internal:<port>`, while preserving JobSpy's bare `localhost` / `http://localhost` direct-bypass sentinel verbatim.
  - **Credential masking:** Proxy `user:pass@` credentials (scheme-prefixed and bare `user:pass@host:port`) are masked as `***:***@` in logs, warnings, `--test-proxies` output, and persisted `scrape_runs.errors`.
  - **Selective JobSpy proxy routing:** `JOBSPY_PROXY_SITES` (env) / `--proxy-sites` (CLI) defaults to `linkedin,zip_recruiter` so unproxied boards (`indeed`, `glassdoor`) remain direct and conserve proxy bandwidth; supports `all`/`*`, `none`, or any comma-separated subset of JobSpy sites.
  - **`--test-proxies` CLI diagnostic:** Tests configured `PROXIES` across both `requests` and `curl_cffi` (reporting masked URL, Docker rewrite, exit IP, HTTP status, and latency) and runs lightweight JobSpy site probes without requiring the backend API/LLM or modifying SQLite / sending notifications.
- **Built In Scraper Enhancements (`worker/builtin_scraper.py`):**
  - Supports optional `hours` → `daysSinceUpdated` server-side query filtering (`<=24h→1`, `<=72h→3`, `<=168h→7`, `<=720h→30`).
  - Supports path-based Built In slugs (e.g., `builtin.com/jobs/remote`) in addition to regional host slugs (e.g., `builtinchicago.org`).
  - Selective detail-page enrichment via `fetch_builtin_job_detail(url)` extracts full job descriptions, `datePosted`, and `baseSalary` from `@graph JobPosting` JSON-LD for new non-blocked Built In jobs before Stage 1 YoE/cohort filtering and Stage 2 LLM scoring (capped per location, graceful fallback on failure).

### Stage 1 — Local Filter ($0)
1. **Recency Lookback (`stale_posting`, non-persisted):** Every posting with a parseable `posted_at` timestamp (including relative ages parsed from Built In cards such as `"20 Days Ago"`, `"6 Hours Ago"`, `"Yesterday"`) MUST fall within the effective `--hours` window (default `config.lookback_hours`). Older listings are dropped before Stage 2 scoring and counted toward run `filtered_count`, but are **not** permanently written to `filtered_fingerprints` so wider future `--hours` runs can still consider them.
2. **Blocked Title (`blocked_title`):**
   - Word-boundary, case-insensitive match of `config.blocked_titles` against `title` using `(?<!\w)` + `re.escape(kw)` + `(?!\w)` (trailing `.` on abbreviations like `"Sr."` is optional so both `"Sr."` and `"Sr"` match while `"SRE"` and `"Internal"` do NOT match; Roman numerals like `"III"`/`"IV"`/`"V"` guard against hyphenated tech names like `"Hyper-V"`, and band codes like `"L4"` guard against `"L4/L7"`).
   - **Optional `"Level 3+"` shorthand inside `blocked_titles`:** Including `"Level 3+"` (or `"III+"`) in `config.blocked_titles` activates the numeric/Roman seniority-level matcher (`III`, `IV`, `V`, `VI`, role/level + `3–9`, and band codes `E3–E6`, `IC3–IC6`, `L4–L8` excluding `L4/L7`), while passing `I`/`II`/`1`/`2`/`E1`/`E2`/`L3`/`Python 3`/`Web3`/`2X Week`.
3. **Blocked Cohort (`blocked_cohort`, optional):** Case-insensitive match of `config.blocked_cohorts` against `f"{title}\n{description}"` (collapsed whitespace).
4. **Experience / YoE (`yoe_mismatch`):** Automatically derived from the upper bound of `config.experience_range` (e.g., `"0–2 years"` → cap `2`, `"3-5 years"` → cap `5`, `"Up to 3 years"` → cap `3`; open-ended values like `"5+ years"`, `"Mid-level"`, or `""` disable the local Stage 1 cap). When a numeric cap `M` is parsed, drops postings requiring `>= M + 1` years, covering `"minimum/at least/requires N+ years"` as well as `"N years of applied/professional/relevant/industry/work/hands-on/production/practical experience"`. Passes requirements `<= M`, low-end ranges (`0-3`, `1-3`, `2 to 4`), and non-requirement text like `"5+ years in business"`.

### Stage 2 — Provider-Agnostic Structured LLM Scoring (Ollama / OpenAI-Compatible / Gemini)
- **Providers (`LLM_PROVIDER`, default `ollama`):**
  - `ollama`: calls `POST {LOCAL_LLM_URL}/api/chat` with `format: JobScoreResult.model_json_schema()`.
  - `openai`: calls OpenAI-compatible `/v1/chat/completions` (OpenAI Cloud, vLLM, LM Studio, OpenRouter, Ollama `/v1`) using `OPENAI_API_KEY` (falling back to `LOCAL_LLM_API_KEY`) and `response_format: json_schema`.
  - `gemini`: uses `google-genai` (`from google import genai`), `client.interactions.create(...)` with `model=os.getenv("GEMINI_MODEL", "gemini-helium")` (+ `GEMINI_FALLBACK_MODELS` failover), `store=False`, and `response_format={"type": "text", "mime_type": "application/json", "schema": JobScoreResult.model_json_schema()}`.
- **Domain-Agnostic Evaluation:** Stage 2 prompts make zero industry assumptions (works for software, finance, healthcare, marketing, operations, etc.), scoring solely against the user's `resume`, `target_roles`, `experience_range`, `global_scoring_notes`, and `location.location_notes`.
- **Hard Gate 1 (True Work Location):** Reject relocation-bait jobs advertised in one region/state for an office in another (`rejection_reason = "location_mismatch"`, `should_add = False`). Compare job work location against `location.name` + `location.location_notes` (never reject solely because the candidate's current resume city differs from the target location).
- **Hard Gate 2 (Dynamic Clearance Compatibility):** Driven by `config.clearance_status` (`None` < `Public Trust` < `Secret` < `Top Secret` < `TS/SCI`). Always set `clearance_mentioned = True` if the **job posting** mentions any security clearance (ignoring resume). Reject any job requiring an active clearance **strictly above** `config.clearance_status` as `clearance_mismatch` **UNLESS** the description explicitly states willingness to sponsor or obtain/upgrade it.
- **YoE & Seniority Alignment:** Treat `"applied experience"` identically to professional years of experience and penalize roles whose seniority or experience requirements clearly exceed `config.experience_range`.
- **Prompt Injection Hardening:** Untrusted job posting fields are wrapped inside `<untrusted_job_posting>` delimiters with explicit data-only instruction hierarchy.
- **Threshold Enforcement (Fail-Closed):** `enforce_score_gates(result, confidence_threshold)` reconciles Stage 2 structured output deterministically:
  - Hard gates (`location_mismatch`, `clearance_mismatch`) always force `should_add = False`.
  - Scores `< config.confidence_threshold` always force `should_add = False` and `rejection_reason = "below_threshold"`.
  - Explicit `rejection_reason = "below_threshold"` OR explicit `should_add = False` (even when `confidence_score >= config.confidence_threshold`) fails closed: preserves `should_add = False`, sets `rejection_reason = "below_threshold"`, and clamps `confidence_score` to `max(0, config.confidence_threshold - 1)` so score and decision never contradict.
  - **Clearance Mention Guardrail:** `_enrich_score_from_job()` enforces job-only `clearance_mentioned` in both directions — promoting `False → True` when explicit clearance terms appear in the job title/description, clearing hallucinated `True → False` when no high-precision job clearance terms appear (case-sensitive `TS|SCI|SCIF|NACI|SSBI|SAP`, avoiding false matches on terms like `"Kubernetes Secret"` or `"FDA clearance"`), and resetting orphaned `clearance_mismatch` → `"none"` when clearing a hallucinated mention.
