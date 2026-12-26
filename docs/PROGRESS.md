# Project Progress Board — Public v1 MVP Release

| Stream | Owner | Directory | Status | Blockers / Notes |
|---|---|---|---|---|
| Phase 0: Public MVP Contracts & Env | Orchestrator | `docs/CONTRACTS.md`, `docs/MODELS.md`, `docs/PROGRESS.md`, `.env.example`, `.gitignore` | `[x]` | Generalized config, scrape trigger, CSV export, hardware model matrix locked |
| Phase 1A: Backend & In-UI Trigger | Subagent A | `backend/` | `[x]` | Neutral seed, backward-compatible config, `/api/scrape/*`, `/api/jobs/export` |
| Phase 1B: Generalized Frontend & Controls | Subagent B | `frontend/` | `[x]` | In-UI Run Scrape + live logs, Export CSV, onboarding banner, domain-agnostic Settings |
| Phase 1C: Agnostic Worker & Dynamic Filters | Subagent C | `worker/` | `[x]` | `experience_range`-derived YoE cap, `blocked_titles` seniority/`Level 3+`, `clearance_status`, OpenAI/Ollama/Gemini routing |
| Phase 2: Unified Docker Profiles, Launcher, Docs & Hygiene | Orchestrator | `Dockerfile`, `docker-compose.yml`, `start.ps1`, `start.sh`, `tests/`, `README.md`, `AGENTS.md`, `.agent/skills/` | `[x]` | Unified profiles, one-command launchers, PII-free repo verified |

## Phase 1.5 Handoff Audit Checklist (Public v1 MVP)

### Subagent A (`backend/`)
- [x] Zero personal PII in `backend/seed.py` (neutral `Remote (US)` location, generic `resume_template.md`, empty `target_roles`, `clearance_status="None"`).
- [x] `GET/PUT /api/config` supports streamlined config (`experience_range`, `blocked_titles`, `clearance_status`) with backward-compatible loading of legacy DB rows.
- [x] `POST /api/scrape/start` (202 / 409 single-flight) & `GET /api/scrape/status` implemented with stdlib `subprocess.Popen` (no Celery/Redis/cron).
- [x] `GET /api/jobs/export` (`format=csv|json`) registered BEFORE `/api/jobs/{job_id}` using stdlib `csv`.

### Subagent B (`frontend/`)
- [x] `SettingsView.jsx` consolidates YoE filtering into `Experience Range`, rolls seniority/`Level 3+` filtering into `Blocked Titles` (with quick-add pills), marks `Blocked Cohorts` optional, and exposes `Security Clearance`.
- [x] First-run onboarding banner prompts new users when resume is `resume_template.md` or `target_roles` is empty.
- [x] `StatusBar.jsx` includes in-UI **"Run Scrape"** trigger (hours + active/all locations + live polling status), **"Export CSV"** button, and no hardcoded location fallback.
- [x] `npm run build` succeeds cleanly with zero hardcoded `localhost` API calls.

### Subagent C (`worker/`)
- [x] `build_scoring_prompts()` is domain-agnostic (zero hardcoded SWE or single-clearance assumptions) and enforces dynamic `clearance_status` hierarchy.
- [x] Stage 1 derives YoE cap directly from `experience_range` (disabled on open-ended ranges like `"5+ years"`/`"Mid-level"`/`""`) and handles literal Roman/band tokens + `"Level 3+"` inside `blocked_titles`.
- [x] `OPENAI_API_KEY` honored when `LLM_PROVIDER=openai` (falling back to `LOCAL_LLM_API_KEY`), automatic Docker `localhost` → `host.docker.internal` rewrite, zero hardcoded machine paths anywhere.
- [x] Cleanly runs both on host CLI and inside Docker (`--api-url http://127.0.0.1:8000` / `http://app:8000`).
