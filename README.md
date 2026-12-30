# JobTrack — Local AI Job Aggregator & Kanban Tracker

[![CI](https://github.com/SheepFlamingo/job-tracker/actions/workflows/ci.yml/badge.svg)](https://github.com/SheepFlamingo/job-tracker/actions/workflows/ci.yml)

A self-hosted, single-user, privacy-first job search & Kanban tracker built for **any industry or role** (finance, healthcare, operations, marketing, engineering, design, and more).

- **One-command Docker launch:** FastAPI serves both `/api/*` and the dark-mode React Kanban board + **Analytics** tab on `http://localhost:8000`, with an in-UI **Run Scrape** button and **Export CSV**—no terminal required after startup.
- **Provider-agnostic AI Judge ($0 local or cloud):** Score job descriptions against your resume using a **local Ollama model** (via Docker GPU/CPU profiles or native macOS Metal / AMD Vulkan Ollama at zero token cost), **vLLM / LM Studio**, **OpenAI**, or **Google Gemini** (with multi-model fallback).
- **Multi-board scraping & two-stage filtering:** Combines JobSpy, regional Built In boards, zero-key **Greenhouse / Lever / Ashby** company watchlists, and opt-in **USAJOBS** federal listings. Free local Stage 1 rules (recency lookback, blocked titles & optional `"Level 3+"` shorthand, optional blocked cohorts, and automatic YoE upper-bound derived from Experience Range) drop obvious non-matches before Stage 2 LLM scoring checks **True Work Location**, **Clearance Compatibility**, and resume fit.
- **Own your data:** Bind-mounted SQLite (`./data/jobs.db`) with status-event history, automatic rolling 7-day backups, and 14-day lazy Inbox archiving.

---

## Quick Start (1-Minute Setup)

### Prerequisites
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Windows, macOS, or Linux).
- *(Optional, for macOS Apple Silicon)* [Native Ollama for macOS](https://ollama.com/download) for fast Metal GPU inference—see [docs/MODELS.md](./docs/MODELS.md).

### Option A: One-Command Guided Launcher (Recommended)

**Windows (PowerShell):**
```powershell
.\start.ps1
```

**macOS / Linux:**
```bash
./start.sh        # (if downloaded as a ZIP: chmod +x start.sh)
```

The launcher creates `.env`, asks one question to match your hardware (GPU / CPU / Mac Metal / Cloud API key), pulls the right model if using local Ollama, and starts the stack.

### Option B: Direct Docker Compose Commands

1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env    # Windows PowerShell: Copy-Item .env.example .env
   ```
2. Pick the command matching your hardware (see **[docs/MODELS.md](./docs/MODELS.md)** for the full hardware-to-model matrix):

| Hardware | Command | Default / Recommended Model |
|---|---|---|
| **Windows / Linux with NVIDIA GPU** *(4–12 GB+ VRAM)* | `docker compose --profile local-gpu up -d --build` | `qwen3:4b` *(or `qwen3:8b` on 8 GB+ VRAM)* |
| **Budget AMD GPU** *(e.g., AMD Radeon RX 570 4/8 GB)* | `docker compose up -d --build` *(w/ native Vulkan Ollama)* or `--profile local-cpu` | `qwen3:1.7b` (4 GB) / `qwen3:4b` (8 GB) — see [docs/MODELS.md](./docs/MODELS.md) |
| **No GPU (CPU-only laptop/PC)** | `docker compose --profile local-cpu up -d --build` | Set `LOCAL_LLM_MODEL=qwen2.5:3b` *(or `qwen3:1.7b` on 8 GB RAM; default `qwen3:4b`)* |
| **macOS Apple Silicon** *(native Ollama running on Mac)* | `docker compose up -d --build` | Set `LOCAL_LLM_URL=http://host.docker.internal:11434` |
| **Cloud API** *(OpenAI or Gemini key in `.env`)* | `docker compose up -d --build` | `gpt-4o-mini` or `gemini-helium` |

> **Docker Desktop File Sharing Reminder:** If you store the repo, `DB_HOST_PATH`, or `MODEL_STORAGE_PATH` on a secondary or external drive (e.g., `D:\` / `E:\` on Windows or `/Volumes/...` on macOS), enable that drive in **Docker Desktop → Settings → Resources → File Sharing**.

---

## First-Run Onboarding (In Your Browser)

1. Open **`http://localhost:8000`**.
2. Click **Settings & Resume**:
   - Upload your `.pdf` or `.md` resume (or paste it directly).
   - Add your **Target Roles** (e.g., `Financial Analyst`, `Project Manager`, `Registered Nurse`, `Software Engineer`).
   - Optionally tune **Blocked Titles** (including quick-add seniority chips or `"Level 3+"`), **Experience Range** (drives both Stage 1 YoE filtering when bounded and AI scoring), **Security Clearance**, **Confidence Threshold**, and **Global Scoring Notes**.
3. Use **`+ Add Location`** in the top bar to add your target cities (plus optional regional Built In slugs and location scoring notes).
4. Click **Run Scrape** in the top bar (choose `24h`, `48h`, `72h`, or `7d`) and watch live progress stream directly in the browser.
5. Drag cards across columns (`Inbox / To Apply` → `Applied` → `Waiting` → `Interview` → `Offer` / `Rejected`), filter by **Work Mode**, **Has Salary**, **Board**, or **Sort**, take notes in the detail drawer, check the **Analytics** tab for funnel conversion & response timelines, or click **Export CSV** anytime.

### Optional Free ATS Watchlists & USAJOBS API
- **Company Watchlists (Zero API Keys):** In **Settings & Resume → Company Watchlists (Optional)**, add entries like `greenhouse:stripe`, `lever:netflix`, `ashby:linear`, or paste full board URLs to pull roles directly from official public JSON APIs alongside JobSpy and Built In.
- **USAJOBS Federal API (Opt-In):** Register for a free key at [developer.usajobs.gov](https://developer.usajobs.gov/) and set `USAJOBS_API_KEY` and `USAJOBS_EMAIL` in `.env`. When left blank, USAJOBS is skipped silently with zero warnings.
- **Custom Desktop Alert Threshold:** Inside **Settings & Resume → Confidence Threshold**, optionally turn on **Desktop Alert Threshold** to notify only on high-score matches (e.g., `≥ 90`) while still ingesting `80+` matches into your Inbox. Test host alerts anytime with `python worker/scrape_and_score.py --test-notify`.

---

## Choosing a Local Model vs. Cloud API

See **[docs/MODELS.md](./docs/MODELS.md)** for a complete hardware-to-model matrix, 10-second RAM/VRAM check commands, AMD Vulkan & macOS Metal setup, Hugging Face `hf.co/...` direct GGUF pulls, and cloud API examples.

### Switching Providers in `.env`

| `LLM_PROVIDER` | Required `.env` Variables | Notes |
|---|---|---|
| `ollama` *(default)* | None *(optional: `LOCAL_LLM_URL`, `LOCAL_LLM_MODEL`)* | Defaults to `http://localhost:11434` (auto-rewritten to `host.docker.internal:11434` inside Docker) and `qwen3:4b`; $0 tokens, private, auto-unloads VRAM after 5 min idle |
| `openai` | `OPENAI_API_KEY` *(optional: `LOCAL_LLM_URL` + `LOCAL_LLM_MODEL`)* | OpenAI Cloud auto-defaults to `https://api.openai.com/v1` and `gpt-4o-mini`; set `LOCAL_LLM_URL` / `LOCAL_LLM_MODEL` / `LOCAL_LLM_API_KEY=local` for vLLM, LM Studio, or OpenRouter |
| `gemini` | `GEMINI_API_KEY` *(optional: `GEMINI_MODEL`, `GEMINI_FALLBACK_MODELS`)* | Defaults to `gemini-helium` with built-in multi-model failover on 503/429 spikes via the `google-genai` Interactions API |

---

## Optional CLI & Automated Scheduling

In addition to the in-UI **Run Scrape** button, power users can run one-shot scrapes from the CLI:

### Via Docker (Zero Host Python Needed)
```bash
# Dry run (prints summary table, writes nothing)
docker compose run --rm worker --hours 48 --dry-run

# Live run for a specific location
docker compose run --rm worker --hours 48 --location "Remote (US)"
```

### Via Host Python Virtualenv (Includes Native Desktop Notifications)
```bash
python -m venv .venv
# Windows: .\.venv\Scripts\Activate.ps1   |   macOS/Linux: source .venv/bin/activate
pip install -r worker/requirements.txt
python worker/scrape_and_score.py --hours 48 --dry-run
# Optional: alert only on 90+ matches, or verify desktop notifications
python worker/scrape_and_score.py --hours 48 --notify-threshold 90
python worker/scrape_and_score.py --test-notify
```

> **Note on LinkedIn (`429`) & ZipRecruiter (`307`):** Default `JOBSPY_SITES=indeed,glassdoor` produces clean unproxied runs with full job descriptions. If you add `linkedin,zip_recruiter`, the worker automatically trips a per-site circuit breaker after the first rate-limit/block response—or configure `PROXIES` in `.env` for high-volume scraping.

### Daily Automation (Cron / Task Scheduler / Antigravity)
Schedule `docker compose run --rm worker --hours 26` (or host `.venv` Python running `worker/scrape_and_score.py --hours 26`) once or twice daily (`0 8 * * *` or `0 8,17 * * *`) using your OS scheduler or an Antigravity `/schedule` task. The 2-hour overlap buffer prevents missed postings while fingerprint deduplication guarantees zero duplicates.

---

## Repository Structure

```text
job-tracker/
├── README.md               # Quick Start, onboarding & usage guide
├── AGENTS.md               # Coding-agent architecture guide & invariants
├── LICENSE                 # MIT License
├── docker-compose.yml      # Single app stack + local-gpu / local-cpu / worker profiles
├── Dockerfile              # Multi-stage React SPA + FastAPI + Worker image
├── start.ps1 / start.sh    # One-command guided launchers (Windows / macOS & Linux)
├── .env.example            # Provider-agnostic environment configuration template
├── docs/
│   ├── MODELS.md           # Hardware-to-model guide (CPU, AMD RX 570, NVIDIA, Mac, Cloud)
│   └── CONTRACTS.md        # SQLite schema, REST API contract & scoring rules
├── backend/                # FastAPI REST API, raw sqlite3 + rolling backups, neutral seed
├── frontend/               # Dark-mode React + Vite + Tailwind + @dnd-kit Kanban SPA
├── worker/                 # JobSpy, Built In, Greenhouse/Lever/Ashby & USAJOBS scrapers, Stage 1/2 scorer, OS notifications
├── tests/                  # Automated pytest suite
├── .github/workflows/      # GitHub Actions CI (pytest, frontend build, Compose validation)
└── .agent/skills/          # Reusable coding-agent workflow skills
```

---

## Local Development & Testing

```bash
# Run automated pytest suite (backend, analytics, Stage 1/2 filters, ATS/USAJOBS scrapers, alert thresholds, export, scrape trigger, PII hygiene)
pip install -r backend/requirements.txt -r worker/requirements.txt pytest httpx
pytest -v

# Frontend dev server (http://localhost:5173 proxying /api -> http://localhost:8000)
cd frontend && npm install && npm run dev

# Frontend production build
cd frontend && npm run build
```

---

## Roadmap & Completed Releases

- [x] **In-UI Scrape Trigger** *(v1 MVP — single-flight `subprocess.Popen` trigger + live progress logs)*
- [x] **CSV / JSON Export** *(v1 MVP — `GET /api/jobs/export` + top-bar Export CSV button)*
- [x] **Additional Free Job Boards** *(v1.1 — Greenhouse, Lever & Ashby public JSON watchlists + opt-in USAJOBS federal API; ClearanceJobs omitted due to anti-bot JS walls without headless browsers)*
- [x] **Funnel Analytics Dashboard** *(v1.1 — `job_status_events` history, `GET /api/analytics`, React/Tailwind/inline-SVG **Analytics** tab with conversion funnel, response timelines, weekly chart, source-board ROI & score-band calibration)*
- [x] **Custom Notification Thresholds** *(v1.1 — `notification_threshold` setting, `--notify-threshold`, and `--test-notify` CLI self-test)*
- [x] **Kanban Quick Controls & CI** *(v1.1 — `Has Salary`, `Board` & `Sort` controls on Kanban board + GitHub Actions CI workflow)*

Upcoming v1.2 enhancements are tracked in [Issue #1 (v1.2 Roadmap)](https://github.com/SheepFlamingo/job-tracker/issues/1).
