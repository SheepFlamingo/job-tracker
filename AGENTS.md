# `AGENTS.md` — Agent Onboarding Guide

Welcome to **JobTrack** (Local AI Job Aggregator & Kanban Tracker). Read this guide and [`docs/CONTRACTS.md`](./docs/CONTRACTS.md) before modifying code.

---

## 1. Architecture Overview

- **Single `app` Container (`Dockerfile` + `docker-compose.yml`):**
  - Stage 1 (`node:22-alpine`) builds `frontend/` into `frontend/dist/`.
  - Stage 2 (`python:3.11-slim`) installs `backend/` and `worker/` dependencies, copies `backend/`, `worker/`, and `/app/static` (React SPA with `index.html` fallback), and runs FastAPI (`backend/main.py`) on port `8000`.
- **Hardware-Adaptive Optional Compose Profiles (`docker-compose.yml`):**
  - `--profile local-gpu`: NVIDIA GPU Ollama + auto-pull init container (`MODEL_STORAGE_PATH:/models`).
  - `--profile local-cpu`: CPU-only Ollama + auto-pull init container.
  - `--profile worker`: One-shot CLI worker (`docker compose run --rm worker --hours 48`).
- **Persistence:** Bind-mounted SQLite database at `${DB_HOST_PATH:-./data}/jobs.db` (inside container: `/app/data/jobs.db`), rolling daily backups under `/app/data/backups/jobs_YYYY-MM-DD.db`, and uploaded resumes under `/app/data/resumes/`.
- **Worker (`worker/scrape_and_score.py`):** Runs either via the single-flight in-UI trigger (`POST /api/scrape/start` / `POST /api/scrape/stop` with clean `SIGTERM` handling), `docker compose run --rm worker`, or host CLI/cron.

---

## 2. Strict Non-Goals & Invariants

Do **not** violate these architectural guardrails:

1. **No authentication / login** (single-user local tool).
2. **Raw `sqlite3` only** — NO SQLAlchemy, NO ORM, NO Alembic. Schema initialization uses idempotent `CREATE TABLE IF NOT EXISTS` (7 tables including `job_status_events` with idempotent backfill, plus `PRAGMA table_info` + `ALTER TABLE` for additive column changes).
3. **SQLite bind-mount safety:** Every connection MUST run:
   - `PRAGMA busy_timeout=5000;`
   - `PRAGMA journal_mode=DELETE;` (never WAL on Docker bind mounts)
   - `PRAGMA foreign_keys=ON;`
4. **Rolling daily backups:** Use SQLite's native `Connection.backup()` API max once/day before `POST /api/jobs/batch`, retaining the 7 most recent `jobs_YYYY-MM-DD.db` files.
5. **No Nginx or separate frontend container.**
6. **No background job queue daemons** (no Celery, Redis, APScheduler, or in-container cron — in-UI scraping uses stdlib `subprocess.Popen` with a single-flight lock).
7. **No headless browsers** (no Playwright/Selenium).
8. **Domain-agnostic & PII-free repo:** Never hardcode personal resumes, private company names, machine-specific paths, or SWE-only assumptions into tracked files. Keep Stage 1 (`experience_range`-derived YoE cap, `blocked_titles` with optional `"Level 3+"` pattern) and Stage 2 (`clearance_status`) config-driven.
9. **Per-location fingerprinting:** `lowercase(collapse_ws(company))::lowercase(collapse_ws(title))::location_id`.
10. **Provider-agnostic Stage 2 LLM routing:**
    - `ollama`: native `/api/chat` with JSON Schema `format` (auto-rewriting `localhost` → `host.docker.internal` inside Docker).
    - `openai`: OpenAI-compatible `/v1/chat/completions` with strict `json_schema` (`OPENAI_API_KEY` or `LOCAL_LLM_API_KEY`).
    - `gemini`: current `google-genai` (`client.interactions.create(...)` + `response_format` JSON Schema, default `gemini-helium` + multi-model fallback; never deprecated `gemini-2.5-*`/`2.0-*`/`1.5-*` or legacy `google-generativeai`).
    - **Hard Gate 1 (True Work Location):** Reject relocation-bait postings (`location_mismatch`), comparing job work location only against target location + `location_notes`.
    - **Hard Gate 2 (Dynamic Clearance Compatibility):** Driven by `config.clearance_status` (`None` → `TS/SCI`); set `clearance_mentioned` from job posting only; reject strictly higher clearance requirements unless sponsorship/upgrade is explicitly stated.
11. **Relative API URLs & zero-bloat Frontend:** All browser requests use `/api/...` (zero hardcoded `localhost` in `frontend/src/`). Analytics visualizations use React JSX + existing Tailwind CSS v4 + inline SVG (zero external chart libraries).

---

## 3. Directory Map

| Path | Responsibility |
|---|---|
| `docs/CONTRACTS.md` | Single source of truth for SQLite schema, REST API, enums, fingerprint formula, and scoring rules |
| `docs/MODELS.md` | Hardware-to-model reference guide for choosing quantized local models vs. cloud APIs |
| `docs/assets/` | Clean dark-mode README screenshots rendered from synthetic, PII-free demo data |
| `backend/` | FastAPI app (`main.py`), raw `sqlite3` & backups (`db.py`), Pydantic schemas (`models.py`), neutral first-boot seed (`seed.py`) |
| `frontend/` | React + Vite + Tailwind CSS + `@dnd-kit/core` dark-mode Kanban SPA (including `AddJobModal.jsx`, bulk Inbox actions, follow-up highlights, and scrape cancel/sources controls) |
| `worker/` | Scraping & two-stage scoring engine (`scrape_and_score.py`), Built In (`builtin_scraper.py`), Greenhouse/Lever/Ashby/SmartRecruiters (`ats_scraper.py`), Remotive (`remotive_scraper.py`), USAJOBS (`usajobs_scraper.py`), SSRF-safe manual URL intake (`manual_intake.py`), OS & Discord/Slack/ntfy webhook alerts (`notify.py`) |
| `tests/` | Automated `pytest` suite covering dedup, Stage 1/2 filters, analytics & status events, ATS/SmartRecruiters/Remotive/USAJOBS scrapers, manual URL intake & SSRF guards, bulk status, webhooks & notification thresholds, export, scrape start/stop trigger, SQLite backups, 14-day archiving, and PII hygiene |
| `.github/workflows/ci.yml` | GitHub Actions CI (`pytest`, frontend build + relative `/api` check, Compose profile validation) |
| `.agent/skills/` | Focused reusable `SKILL.md` workflows for common changes |
| `Dockerfile`, `docker-compose.yml`, `start.ps1`, `start.sh` | Single-container build, hardware profiles, and one-command launchers |

---

## 4. `docs/CONTRACTS.md` Update Rule

Any change to SQLite columns/tables, REST paths, query parameters, JSON response/request shapes, or filter reason enums **MUST update `docs/CONTRACTS.md` first**, followed by synchronized updates across `backend/`, `frontend/`, `worker/`, and `tests/`.

---

## 5. Verification Commands

```bash
# Backend + worker unit & integration tests (including PII hygiene check)
pytest -v

# Frontend production build check
cd frontend && npm run build

# Full rebuild & startup (or use --profile local-gpu / --profile local-cpu)
docker compose up -d --build

# Safe end-to-end worker check (no writes, no OS notification)
docker compose run --rm worker --hours 48 --dry-run
```

---

## 6. Reusable Agent Skills

Check `.agent/skills/` before making targeted feature changes:
- `.agent/skills/add-job-board/SKILL.md` — Adding a new free job board scraper to `worker/`.
- `.agent/skills/tune-scoring-and-filters/SKILL.md` — Adjusting Stage 1 filters or Stage 2 LLM scoring & hard gates.
- `.agent/skills/update-schema-and-api/SKILL.md` — Evolving SQLite tables/columns and REST endpoints safely across the stack.
