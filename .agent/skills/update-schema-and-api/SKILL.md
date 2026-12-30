---
name: update-schema-and-api
description: Workflow to add SQLite columns/tables and REST API endpoints across docs/CONTRACTS.md, backend/, frontend/, and worker/ without breaking bind-mount SQLite safety or rolling backups.
---

# Skill: Update SQLite Schema & REST API

Use this workflow whenever adding a database table/column, changing a JSON payload, or introducing/modifying a `/api/*` endpoint.

## Guardrails
- **No ORM or Alembic:** Keep raw Python `sqlite3` with idempotent DDL in `backend/db.py`.
- **SQLite bind-mount safety:** Never change `PRAGMA journal_mode=DELETE;`, `PRAGMA busy_timeout=5000;`, or `PRAGMA foreign_keys=ON;`. Always use `open_connection()` so connections commit/rollback and close cleanly (required on Windows + Docker bind mounts).
- **Preserve rolling backups:** Any schema change must remain compatible with SQLite's native `Connection.backup()` in `create_daily_backup()`.
- **Route ordering in FastAPI:** Register static sub-routes (e.g., `/api/jobs/fingerprints`, `/api/jobs/batch`, `/api/jobs/filtered`, `/api/jobs/export`, `/api/analytics`) BEFORE parameterized routes like `/api/jobs/{job_id}`, and keep the SPA catch-all `/{full_path:path}` strictly LAST in `backend/main.py`.

## Step-by-Step Procedure

1. **Lock the contract in `docs/CONTRACTS.md` FIRST:**
   - Document the exact SQLite table/column definition, default value, API path, query parameters, status codes, and JSON field names.

2. **Update `backend/db.py` (Idempotent Schema + Safe Additive Migrations):**
   - Update `_SCHEMA_STATEMENTS` for fresh databases (`CREATE TABLE IF NOT EXISTS`).
   - For adding a column to an existing table on already-seeded `jobs.db` files, add a lightweight idempotent migration helper called inside `init_db(conn)`:
     ```python
     existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
     if "new_column" not in existing_cols:
         conn.execute("ALTER TABLE jobs ADD COLUMN new_column TEXT NOT NULL DEFAULT ''")
     ```
   - Ensure `DATA_DIR` remains dynamically resolved via `get_data_dir()` (never cached at import time).

3. **Update `backend/models.py`, `backend/seed.py`, and `backend/main.py`:**
   - Add/update Pydantic v2 models in `backend/models.py` matching `docs/CONTRACTS.md` verbatim.
   - Update `backend/seed.py` if new default config/location fields are introduced.
   - Update row serializers (`_row_to_location`, `_row_to_job`, `_row_to_run`) and route handlers in `backend/main.py`.
   - For partial `PATCH` endpoints, inspect `payload.model_fields_set` so explicit `null` values can clear nullable fields while omitted fields remain untouched.

4. **Sync `frontend/` and `worker/`:**
   - Update `frontend/src/api.js` (using relative `/api/...` paths only) and affected React components.
   - Update `worker/scrape_and_score.py` payloads/parsers if the endpoint is consumed by the host worker.

5. **Add tests & verify end-to-end:**
   - Add `pytest` cases in `tests/test_job_tracker.py` testing fresh DB creation, existing-DB additive migration (if applicable), API CRUD/validation, and backward compatibility.
   - Run:
     ```bash
     pytest -v
     cd frontend && npm run build
     ```
   - Rebuild the container when ready: `docker compose up -d --build`.
