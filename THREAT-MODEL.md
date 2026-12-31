# Threat model: JobTrack
<!-- threat-model-format: 1 -->

## System
JobTrack is a self-hosted, single-user, local AI job aggregator and Kanban tracker packaged in a single Docker container (`FastAPI` REST API + static `React`/`Vite` SPA on port `8000`). Persistence uses raw `sqlite3` bind-mounted at `./data/jobs.db` with rolling backups and uploaded resumes under `./data/resumes/`. An on-demand Python worker (`worker/scrape_and_score.py`) runs via `subprocess.Popen` or CLI, optionally calling local Ollama Compose profiles or cloud LLM APIs. Shipped components: `backend/`, `frontend/`, `worker/`, `Dockerfile`, `docker-compose.yml`, `start.ps1`, `start.sh`. Non-shipped: `tests/`, `docs/`, `.github/`, `.agent/`. Intended deployment: single-user workstation, not exposed to the public internet.

## Principals
- P1 Remote job boards, ATS APIs, and manual-intake target servers: untrusted external HTTP endpoints fetched during scraping or manual URL import. Controls: job titles, companies, descriptions, salaries, HTML/JSON-LD markup, redirect headers, and job URLs. Trusted for: nothing.
- P2 LAN peers and arbitrary websites visited in the operator's browser `(assumed)`: external network peers (if port `8000` is reachable beyond loopback) and third-party browser origins. Controls: HTTP requests, `Host`/`Origin` headers, and cross-origin simple-request POSTs. Trusted for: nothing.
- P3 Local operator: the single human user interacting via browser UI, CLI, and `.env`. Controls: target roles, locations, watchlists, resume uploads, manual URLs, webhook URLs, proxy settings, and LLM API keys. Trusted for: managing their own local job data and scraper/LLM configuration.

## Assets
- A1 Operator resume text and uploaded resume files (`data/resumes/`, SQLite `resume` table): personal PII disclosure, corruption, or overwrite.
- A2 Credentials and secrets (`.env` LLM, USAJOBS, HF, and proxy credentials; SQLite `config.webhook_url` bearer tokens): disclosure or paid API quota abuse.
- A3 Local host and container network boundary (loopback services, host Ollama `11434`, LAN hosts, cloud metadata endpoints): SSRF reachability or unauthorized state mutations.
- A4 Job database, analytics history, and backups (`data/jobs.db`, `data/backups/`): loss, tampering, or injection of malicious URLs/formulas/phishing entries.

## Wanted
- W1 Unintended network or browser access (LAN exposure, CSRF, DNS rebinding) reaching unauthenticated control-plane routes. Where: S1, S5. Why: exposes A1, A2, A3, and A4 to P2 `(assumed)`.
- W2 SSRF, redirect escapes, or DNS rebinding from manual URL fetch, webhook delivery, or scraper detail fetches into loopback, host, LAN, or metadata services. Where: S2, S3. Why: breaches A3 `(assumed)`.
- W3 Credential or webhook secret disclosure in logs, error responses, Docker images, or tracked files. Where: S1, S3, S5. Why: compromises A2 `(assumed)`.
- W4 Client-side or spreadsheet execution from untrusted scraped fields (URI schemes, DOM XSS, CSV formulas) or path traversal in uploads/static serving. Where: S1, S4. Why: harms operator workstation via P1 `(assumed)`.
- W5 Resource exhaustion (unbounded uploads, PDF decompression, remote HTTP reads) or prompt-injection bypass of Stage 2 hard gates. Where: S1, S2, S3. Why: degrades availability or integrity of A4 `(assumed)`.

## Not wanted
- N1 Missing user authentication, login flows, or multi-user RBAC on loopback-only single-user API routes.
  Reason: explicit architectural non-goal for a single-user local tool. Source: `AGENTS.md` Section 2, Rule 1.
- N2 Self-impact requiring direct write access to local `.env`, host filesystem, or SQLite database by the host operator (`P3`).
  Reason: trusted local operator boundary `(assumed)`. Source: `README.md`.

## Validation
- V1 Every finding must cite exact repository-relative `file:line`, lower-trust principal (`P1`–`P3`), source-to-sink path, missing control, and concrete impact on `A1`–`A4`.
- V2 Security regressions are verified locally with `pytest -v` (`tests/test_job_tracker.py`, including SSRF, webhook masking, and PII hygiene checks) and `cd frontend && npm run build`.

## Surfaces
### S1 Backend REST API, Persistence & Subprocess Control
- paths: `backend/*.py`
- reached by: P2, P3
- input: JSON bodies, query params, multipart `.pdf`/`.md` uploads, `Host`/`Origin` headers
- invariants:
  - I1 SQL queries use `?` parameter binding and hardcoded clause/column allowlists. Enforced: `backend/main.py`, `backend/db.py`.
  - I2 Every SQLite connection sets `busy_timeout=5000`, `journal_mode=DELETE`, and `foreign_keys=ON`. Enforced: `backend/db.py` `get_connection`.
  - I3 Daily backups use SQLite `Connection.backup()` to a temp file followed by atomic `os.replace()` with 7-file retention. Enforced: `backend/db.py` `create_daily_backup`.
  - I4 Static SPA serving resolves paths, enforces `candidate.relative_to(static_root)` while blocking `api` and `api/*`, and sets explicit `Cache-Control` headers; responses >= 1 KB are compressed via `GZipMiddleware`. Enforced: `backend/main.py` `serve_spa`, `GZipMiddleware`.
  - I5 Resume uploads reject control/NUL filenames, strip directory separators, allow only `.pdf`/`.md`, enforce 5 MiB chunked size / 50 PDF page / 200k text limits, verify `dest_path.relative_to(resumes_dir.resolve())`, and prune stale files in `data/resumes/`. Enforced: `backend/main.py` `upload_resume`.
  - I6 On-demand scraping executes with a single-flight mutex and `subprocess.Popen` argv list (`shell=False`). Enforced: `backend/main.py` `_ScrapeManager.start`.
  - I19 HTTP requests enforce a local `Host` allowlist (`localhost`, `127.0.0.1`, `[::1]`, `testserver`, plus optional `ALLOWED_HOSTS`) and block cross-site/cross-origin unsafe methods (`Origin`, `Sec-Fetch-Site`), with `allow_credentials=False`. Enforced: `backend/main.py` `_local_origin_and_host_guard`.
  - I20 CSV exports neutralize spreadsheet formula prefixes (`=`, `+`, `-`, `@`, `\t`, `\r`, and whitespace-prefixed formulas) with a leading `'`. Enforced: `backend/main.py` `_neutralize_csv_cell`.
  - I21 API schema validators restrict `builtin_slug` to Built In domains (no backslashes, credentials, ports, query, or fragment) and require `http://`/`https://` on `JobBatchItem.url`. Enforced: `backend/models.py` `_validate_optional_builtin_slug`, `JobBatchItem`.
- sinks: SQLite read/write, disk writes under `data/resumes/`, subprocess execution, CSV/JSON export, outbound manual/webhook helpers

### S2 Manual Job Intake & Outbound Notifications
- paths: `worker/_common.py`, `worker/manual_intake.py`, `worker/notify.py`
- reached by: P1, P2, P3
- input: user/API-supplied job URLs, webhook URLs, remote HTML/JSON-LD and HTTP redirects, notification titles/messages
- invariants:
  - I7 Manual URL fetches validate `http`/`https` scheme (rejecting backslashes, userinfo, control chars, and internal hostnames), unwrap IPv4-mapped/6to4/Teredo addresses, reject loopback/private/CGNAT/NAT64/link-local/non-global IPs, pin resolved IPs via `make_pinned_http_session` (`trust_env=False`), disable redirects, and cap response bodies at 2 MiB. Enforced: `worker/_common.py`, `worker/manual_intake.py` `fetch_job_from_url`.
  - I8 macOS AppleScript notifications escape `\`, `"`, and strip CR/LF; Windows PowerShell fallback passes fields via environment variables and escapes XML (with `http(s)://`-only action URLs); Linux `notify-send` passes `--` before untrusted title/message. Enforced: `worker/notify.py` `_escape_applescript_string`, `_notify_windows_powershell`, `_notify_linux`.
  - I9 Outbound webhooks validate public `http(s)` targets via `validate_public_http_url`, disable redirects on live calls, strip CR/LF on ntfy headers, restrict `Click` to `http://`/`https://`, and scrub userinfo/path tokens/query strings via hostname-only masking. Enforced: `worker/notify.py` `send_webhook`, `_mask_webhook_url`, `_scrub_webhook_secret`.
- sinks: outbound HTTP GET/POST, BeautifulSoup HTML parsing, OS notification subprocesses (`osascript`, `powershell.exe`, `notify-send`)

### S3 Multi-Board Scrapers, Proxies & Stage 2 LLM Scorer
- paths: `worker/scrape_and_score.py`, `worker/builtin_scraper.py`, `worker/ats_scraper.py`, `worker/remotive_scraper.py`, `worker/usajobs_scraper.py`, `worker/requirements.txt`
- reached by: P1, P3
- input: remote job listings, ATS JSON, Built In HTML/JSON-LD, `PROXIES`/`JOBSPY_PROXY_SITES`, user filter keywords, LLM structured JSON output
- invariants:
  - I10 Company watchlist entries pass an explicit provider host map and strict slug regex before constructing board API URLs; SmartRecruiters detail fetches enforce `https://api.smartrecruiters.com/v1/companies/` with `allow_redirects=False`; USAJOBS sets `allow_redirects=False` to protect `Authorization-Key`; Built In restricts slugs and detail URLs to `builtin*.com`/`org` with redirect checking. Enforced: `worker/ats_scraper.py`, `worker/usajobs_scraper.py`, `worker/builtin_scraper.py`.
  - I11 User-configured keywords in Stage 1 and ATS/Remotive matching are escaped via `re.escape()`. Enforced: `worker/scrape_and_score.py` `stage1_filter`, `worker/ats_scraper.py`, `worker/remotive_scraper.py`.
  - I12 Gemini Interactions API calls set `store=False` so resumes and postings are not retained server-side. Enforced: `worker/scrape_and_score.py` `score_job_with_gemini`.
  - I13 Stage 2 structured output wraps untrusted postings in `<untrusted_job_posting>` delimiters, applies two-way high-precision job-only clearance checks, and fails closed on explicit rejections (`should_add=False` or `rejection_reason != "none"`). Enforced: `worker/scrape_and_score.py` `build_scoring_prompts`, `_enrich_score_from_job`, `enforce_score_gates`.
- sinks: outbound HTTP/SOCKS requests, LLM API prompts, stored job records and `scrape_runs.errors`

### S4 React Kanban & Analytics SPA
- paths: `frontend/src/**`, `frontend/index.html`, `frontend/vite.config.js`, `frontend/package.json`
- reached by: P1 (stored job fields rendered in DOM), P3
- input: API JSON responses (scraped titles, companies, descriptions, salaries, URLs, LLM summaries), user notes and form inputs
- invariants:
  - I14 All browser API requests use relative `/api/...` paths with no hardcoded `localhost` hosts. Enforced: `frontend/src/api.js` and `.github/workflows/ci.yml`.
  - I15 UI rendering relies on React JSX escaping with zero `dangerouslySetInnerHTML`/`innerHTML`/`eval` sinks. Enforced: `frontend/src/**`.
  - I16 External job links validate `http(s)` via `isSafeHttpUrl` and set `rel="noopener noreferrer"` alongside `target="_blank"`; clipboard CLI commands shell-escape location names. Enforced: `frontend/src/utils/format.js`, `frontend/src/components/JobDrawer.jsx`, `frontend/src/components/StatusBar.jsx`.
- sinks: DOM rendering, external `<a href>` navigation, clipboard CLI command generation

### S5 Container Packaging, Launchers & CI
- paths: `Dockerfile`, `docker-compose.yml`, `start.ps1`, `start.sh`, `.env.example`, `.gitignore`, `.dockerignore`, `.github/workflows/*.yml`
- reached by: P2 (published container ports), P3
- input: `.env` variables, Docker Compose profile selections, interactive setup choices
- invariants:
  - I17 `.env`, `data/`, and `models/` are excluded from version control and Docker build contexts. Enforced: `.gitignore`, `.dockerignore`.
  - I18 Launcher scripts edit `.env` safely via `ENVIRON` in `awk` with `chmod 600 .env`, `umask 077`, and `mktemp` (`start.sh`) and `.NET` file APIs (`start.ps1`) without `eval` or `Invoke-Expression`; `start.sh` writes Ollama logs under `${HOME:-.}/.cache/jobtrack/ollama.log`. Enforced: `start.sh` `set_env`, `start.ps1` `Set-EnvValue`.
  - I22 Container runtime drops to non-root `appuser` (`uid 1000`) via `backend/entrypoint.py` after normalizing `/app/data` ownership without following symlinks (`worker` runs directly as `user: "1000:1000"`), publishes host ports on loopback `${BIND_HOST:-127.0.0.1}` by default, sets `security_opt: ["no-new-privileges:true"]` on `app`/`worker`, and invokes `ollama pull` via exec-form argv (no `/bin/sh -c`). Enforced: `Dockerfile`, `backend/entrypoint.py`, `docker-compose.yml`.
- sinks: Docker published host ports, container entrypoint shell commands, `.env` file creation/updates

## Global invariants
- G1 Tracked repository files contain zero personal PII or machine-specific paths. Enforced: `tests/test_job_tracker.py` `test_repo_contains_no_personal_pii_or_machine_paths`.
- G2 No ORM, no headless browser, no background queue daemon, and `journal_mode=DELETE` on bind-mounted SQLite. Enforced: `backend/db.py` `get_connection` and `AGENTS.md` Section 2.
