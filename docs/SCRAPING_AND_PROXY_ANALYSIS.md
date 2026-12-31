# Scraping Sources & Proxy Analysis Report

This document records empirical testing results, niche edge cases, v1.3.0 hardening changes, and troubleshooting steps for **JobTrack**'s scraping pipeline and proxy configuration.

> **Note:** No personal IPs, credentials, API keys, or machine-specific paths are included in this report. Placeholders such as `<direct-ip>`, `<tor-exit-A>`, and `<port>` are used throughout.

---

## 1. Executive Summary

- **JobSpy unproxied baseline:** `indeed` and `glassdoor` succeed reliably with full job descriptions (~6.2k chars). `linkedin` immediately returns HTTP `429 (blocked: use a proxy)` and `zip_recruiter` returns HTTP `307` / `403`.
- **Proxy plumbing gaps resolved in v1.3.0:**
  - Added `PySocks` to `worker/requirements.txt` so `socks5://` / `socks5h://` proxies work on `requests`-based JobSpy boards (`linkedin`, `indeed`), not just `curl_cffi`-based boards (`glassdoor`, `zip_recruiter`).
  - Added Docker loopback auto-rewrite (`localhost:<port>` / `127.0.0.1:<port>` → `host.docker.internal:<port>`) while preserving JobSpy's bare `localhost` / `http://localhost` direct-bypass sentinel.
  - Added credential masking (`***:***@`) across logs, warnings, `--test-proxies` output, and persisted `scrape_runs.errors`.
  - Added selective proxy routing (`JOBSPY_PROXY_SITES` / `--proxy-sites`, defaulting to `linkedin,zip_recruiter`) so clean direct boards (`indeed`, `glassdoor`) stay direct and avoid Tor/datacenter blocks or wasted proxy bandwidth.
  - Added `--test-proxies` CLI diagnostic flag (zero DB writes, no backend/LLM required) that tests both `requests` and `curl_cffi` transports plus lightweight JobSpy probes.
- **Built In scraper upgraded in v1.3.0:** Added `daysSinceUpdated` server-side filtering, path-based slug support (e.g., `builtin.com/jobs/remote`), selective `@graph JobPosting` detail JSON-LD enrichment (fixing missing `url`/`@id` so full ~6.2k-char descriptions are extracted instead of ~800-char card snippets), and fixed a `"Yesterday"` 24h elapsed-time drift bug where scraping latency pushed cards past a 24h lookback cutoff.
- **Other sources verified:** ATS watchlists (`greenhouse`, `lever`, `ashby`, `smartrecruiters`) and opt-in `usajobs` work cleanly; `remotive`'s free public API currently serves a fixed 10-job delayed sample ignoring query parameters.

---

## 2. Verified Source Health Matrix

| Source / Board | Auth / Key | Transport | Unproxied Result | Proxied Result (Tor SOCKS5h) | Avg Description Length | Key Quirk / Status |
|---|---|---|---|---|---|---|
| **Indeed** (JobSpy) | None | `requests` | OK (200) | OK (200) | ~5.0k–6.2k chars | Shares catalog with Glassdoor (Recruit Holdings); keep direct via `JOBSPY_PROXY_SITES` |
| **Glassdoor** (JobSpy) | None | `curl_cffi` (`chrome`) | OK (200) | Blocked (403) | ~4.2k–6.2k chars | Blocks Tor exits; keep direct via `JOBSPY_PROXY_SITES` |
| **LinkedIn** (JobSpy) | None | `requests` | Blocked (429) | Intermittent (200 / 403 / 429) | ~6.9k chars when unthrottled | Ignores `is_remote=True` in `python-jobspy 1.5.x`; exit IP reputation determines pass/block |
| **ZipRecruiter** (JobSpy) | None | `curl_cffi` (`safari` direct / `chrome` proxied) | Blocked (307) | Blocked (403) | N/A | Strict bot protection; blocks both direct datacenter/home IPs and Tor exits |
| **Built In** (`builtin_scraper.py`) | None | `requests` + BS4 | OK (200) | N/A (direct) | ~780 chars (card) → ~6.2k chars (JSON-LD detail) | Detail `@graph JobPosting` omits `url`/`@id`; `"Yesterday"` needs `microsecond=0` pre-scrape clock |
| **Greenhouse** (Watchlists) | None | `requests` JSON | OK (200) | N/A (direct) | ~3.0k–8.1k chars | Uses `first_published` (avoids bulk `updated_at` floods) |
| **Lever** (Watchlists) | None | `requests` JSON | OK (200) | N/A (direct) | ~4.7k chars | EU tenants use `api.eu.lever.co`; `lever:netflix` returns 404 (use `lever:palantir`) |
| **Ashby** (Watchlists) | None | `requests` JSON | OK (200) | N/A (direct) | ~5.5k–9.5k chars | Clean structured `compensationTierSummary` and `publishedAt` |
| **SmartRecruiters** (Watchlists) | None | `requests` JSON | OK (200) | N/A (direct) | ~3.5k chars (detail) | List endpoint has `limit=100` & empty descriptions; details fetched for pre-filtered matches (cap 25) |
| **USAJOBS** (`usajobs_scraper.py`) | Free API key + email | `requests` JSON | OK (200) | N/A (direct) | ~5.0k–6.6k chars | Silent no-op when unconfigured; low `RemoteIndicator=true` inventory; GS-2210 naming |
| **Remotive** (`remotive_scraper.py`) | None | `requests` JSON | OK (200) | N/A (direct) | ~3.3k–4.7k chars | Fixed 10-job sample (>13 days old); ignores `category`, `search`, `limit`; 4x/day soft limit |

---

## 3. Live Proxy Verification Results

All tests were executed inside the rebuilt `job-tracker` Docker container using `worker/scrape_and_score.py --test-proxies` (read-only, zero DB writes).

| Test Scenario | Proxy Setting | Rewritten Target | `requests` | `curl_cffi` | `indeed` | `glassdoor` | `linkedin` | `zip_recruiter` |
|---|---|---|---|---|---|---|---|---|
| **Direct baseline** | None | Direct | OK | OK | 2 rows | 2 rows | 429 | 307 |
| **A1: Local Auth HTTP (valid)** | `http://testuser:***@localhost:18888` | `http://***:***@host.docker.internal:18888` | OK 200 (102ms, `<direct-ip>`) | OK 200 (35ms, `<direct-ip>`) | 2 rows [proxy] | 2 rows [proxy] | 429 [proxy] | 403 [proxy] |
| **A2: Local Auth HTTP (bad pass)** | `http://testuser:***@localhost:18888` | `http://***:***@host.docker.internal:18888` | FAIL 407 (2ms, masked) | FAIL 407 (2ms, masked) | N/A | N/A | 407 [proxy, masked] | 407 [proxy, masked] |
| **B1: Tor SOCKS5h (`--proxy-sites all`)** | `socks5h://127.0.0.1:19050` | `socks5h://host.docker.internal:19050` | OK 200 (585ms, `<tor-exit-A>`) | OK 200 (586ms, `<tor-exit-A>`) | 2 rows [proxy] | 403 [proxy] | **2 rows [proxy]** | 403 [proxy] |
| **B1b: LinkedIn `fetch_description=True` via Tor SOCKS5h** | `socks5h://127.0.0.1:19050` | `socks5h://host.docker.internal:19050` | OK | N/A | N/A | N/A | 2 rows (`errors={}`; 1 full 6,948-char JD, 1 warning 429) | N/A |
| **B2: Tor Privoxy HTTP (default `proxy_sites`)** | `http://localhost:18118` | `http://host.docker.internal:18118` | OK 200 (753ms, `<tor-exit-B>`) | OK 200 (733ms, `<tor-exit-B>`) | **2 rows [direct]** (211ms) | **2 rows [direct]** (326ms) | 403 [proxy] | 403 [proxy] |
| **B3: Tor SOCKS5 (vs SOCKS5h)** | `socks5://127.0.0.1:19050` | `socks5://host.docker.internal:19050` | OK 200 (842ms, `<tor-exit-C>`) | OK 200 (705ms, `<tor-exit-C>`) | N/A | N/A | 429 [proxy] | 403 [proxy] |

### Proxy Option Comparison

| Option | Cost | Setup Effort | LinkedIn Success | Glassdoor / Indeed | ZipRecruiter | Best Use Case |
|---|---|---|---|---|---|---|
| **Direct (no proxy)** | \$0 | None | Blocked (429) | Reliable (200) | Blocked (307) | Default daily runs (`JOBSPY_SITES=indeed,glassdoor`) |
| **Tor (SOCKS5h / Privoxy)** | \$0 | Low | Intermittent (exit-dependent) | Indeed OK, Glassdoor 403 | Blocked (403) | Quick privacy testing with `JOBSPY_PROXY_SITES=linkedin` |
| **Self-hosted VPN sidecar (Gluetun)** | VPN sub | Medium | Moderate–High (clean IP) | Reliable (direct or clean VPN) | Low–Moderate | Always-on Docker home-lab routing |
| **Rotating Residential / ISP Proxy** | Paid (per GB) | Low | High | High | Moderate–High | High-reliability multi-board scraping (`JOBSPY_PROXY_SITES=linkedin,zip_recruiter`) |

---

## 4. Niche Outcomes & Root-Cause Findings

1. **Missing `PySocks` silently splits SOCKS5 behavior across JobSpy boards.**
   `python-jobspy` uses `requests` for `linkedin`/`indeed` and `curl_cffi` for `glassdoor`/`zip_recruiter`. Without `PySocks`, `socks5://` / `socks5h://` fails immediately on `requests` while working on `curl_cffi`. Adding `PySocks` to `worker/requirements.txt` fixes both transports.

2. **Docker `localhost` rewrite vs. JobSpy's direct-bypass sentinel.**
   Inside Docker, `localhost:9050` or `127.0.0.1:8118` points to the app container itself rather than the host. `_rewrite_proxy_for_docker()` rewrites loopback URLs with a port to `host.docker.internal:<port>` inside containers (`/.dockerenv`), while preserving JobSpy's portless `localhost` and `http://localhost` direct-bypass sentinel verbatim.

3. **Credential masking in error paths.**
   Failed authenticated proxies can echo `user:pass@host:port` inside exception strings. `mask_proxy_credentials()` redacts both scheme-prefixed and bare credentials as `***:***@` before logging or storing errors in `scrape_runs.errors`. Note: avoid overlapping regex double-masking by excluding `*` in the bare-credential pattern.

4. **Selective proxy routing (`JOBSPY_PROXY_SITES`).**
   Passing `PROXIES` to every JobSpy board caused Tor exit nodes to break previously healthy `glassdoor` queries (HTTP 403) and wastes paid residential bandwidth on boards that work unproxied. Defaulting `JOBSPY_PROXY_SITES=linkedin,zip_recruiter` keeps `indeed` and `glassdoor` direct.

5. **`python-jobspy` `TLSRotating` `SSL_SESSIONID_CACHE` quirk.**
   In `jobspy/util.py`, `RotatingProxySession.__init__` sets `self.rotates = len(set(proxies)) > 1`, and `TLSRotating` disables `SSL_SESSIONID_CACHE` only when `self.rotates` is `True`. A single rotating gateway URL (e.g., one `http://user:pass@gate.provider:8000` endpoint) leaves `self.rotates = False`, reusing TLS sessions across requests unless multiple proxy entries are supplied.

6. **Indeed & Glassdoor shared catalog syndication.**
   Both boards frequently return identical job descriptions (exact byte length) with slight date skew (±1 day) and company-name casing differences (`PayPal` vs `paypal`). JobTrack's canonical lowercase fingerprint dedup cleanly collapses duplicates.

7. **LinkedIn `is_remote=True` & partial detail throttling.**
   In `python-jobspy 1.5.x`, LinkedIn logs a warning that `is_remote` and `job_type` are unsupported and ignores them. Even when the LinkedIn search request succeeds over Tor, individual `/jobs/view/<id>` detail calls under `fetch_description=True` can still return HTTP `429` warnings, yielding a nearly empty placeholder description (`desc_len=3`).

8. **ZipRecruiter TLS impersonation switch & `307`/`403` blocks.**
   `jobspy.ziprecruiter` impersonates `"safari"` when unproxied and `"chrome"` when `proxies` is set. Both paths hit anti-bot redirects/blocks (`307` direct, `403` over local/Tor proxies).

9. **Built In four-part quirk & fix.**
   - *Server-side recency:* Adding `&daysSinceUpdated={1|3|7|30}` reduces stale card noise on search pages.
   - *Remote path slug:* `builtin.com/jobs/remote` previously got turned into host-only `builtin.com/jobs`. Path-aware `_build_search_base_url()` now supports both regional hosts and path-based slugs.
   - *Detail JSON-LD missing `url`/`@id`:* Search cards only contain ~780-char snippets. Built In's detail page embeds a full ~6.2k-char `@graph JobPosting` JSON-LD object, **but omits `url` and `@id` keys**, causing `_parse_json_ld_jobs()` to drop it. Adding `allow_missing_url=True` in `fetch_builtin_job_detail()` restores full descriptions, `datePosted`, and `baseSalary`.
   - *`"Yesterday"` 24h elapsed-time drift:* `parse_relative_posted_at("Yesterday")` computes `now - 24h` truncated to whole seconds. If `run_now_utc` is captured *after* scraping finishes (or retains microseconds), `now - (now_trunc - 24h) > 24h` drops 100% of `"Yesterday"` cards on 24h lookbacks. Capturing `run_now_utc = datetime.now(timezone.utc).replace(microsecond=0)` *before* scraping resolves the drift.

10. **Remotive free public API limitations.**
    `https://remotive.com/api/remote-jobs` currently returns a fixed 10-job delayed sample (all postings >13 days old during testing) and ignores `category`, `search`, and `limit` query parameters. Its RSS feed (`https://remotive.com/remote-jobs/feed`) mirrors the same stale sample (9 items). The API's `0-legal-notice` also requests a max of ~4 GET requests per day. Expect 100% `stale_posting` filtering on `<= 7d` lookback windows.

11. **ATS Watchlist slugs, timestamps & limits.**
    - `lever:netflix` returns HTTP `404` and `smartrecruiters:visa` returns `0` jobs; verified active examples updated to `lever:palantir` (315 jobs) and `smartrecruiters:experian` (100 jobs, 3.5k-char detail).
    - Greenhouse boards expose both `first_published` and `updated_at`. Keeping `first_published` prevents bulk-sync timestamps from flooding a 24h run with hundreds of old roles.
    - Lever EU tenants host on `api.eu.lever.co` rather than `api.lever.co` (not yet auto-detected).
    - SmartRecruiters list queries cap at `limit=100` with empty descriptions, fetching full `jobAd.sections` details only for pre-filtered matches (capped at 25 per call).

12. **USAJOBS federal inventory & title naming.**
    Works cleanly with zero warnings when `USAJOBS_API_KEY` and `USAJOBS_EMAIL` are configured. Note `MAX_ROLES_PER_LOCATION = 3`, sparse `RemoteIndicator=true` listings (0 in 30d test), and federal job-series titles (e.g., `IT Specialist (APPSW/SYSANALYSIS)`) that rarely match commercial role titles verbatim.

13. **Docker Compose `.env` reload caveat.**
    `worker/scrape_and_score.py` calls `load_dotenv(override=False)`, so editing `.env` does **not** take effect inside an already-running `job-tracker` container. Always recreate the container after changing `.env`:
    ```bash
    docker compose up -d app
    ```

14. **Local LLM score vs. decision contradiction (`SKIP (below_threshold, 85%)`).**
    During live dry runs against a quantized local Ollama model (`think=false`), postings could emit `confidence_score >= threshold` alongside `rejection_reason="below_threshold"` or `should_add=false` (e.g., summarizing *"3+ years exceeds target range"* while still writing `85` into the first JSON field). Fixed via three layers:
    - *Evidence-first `JobScoreResult` field order* (`extracted_yoe`, `extracted_salary`, `clearance_mentioned`, `strengths`, `gaps`, `summary` → `confidence_score`, `rejection_reason`, `should_add`) so autoregressive decoding reasons from facts before picking the score.
    - *Strict consistency instruction* in `build_scoring_prompts()` prohibiting `confidence_score >= threshold` with `below_threshold` / `should_add=false` when both hard gates pass.
    - *Deterministic reconciliation* in `enforce_score_gates()`: preserves `should_add=false` and clamps contradictory `below_threshold` scores to `max(0, threshold - 1)`, while coercing `should_add=true` when `confidence_score >= threshold` and `rejection_reason == "none"`.

15. **Local LLM `clearance_mentioned=true` hallucination from resume.**
    Even with explicit prompt instructions to inspect only the job posting, local models frequently copied the candidate's active clearance status onto commercial non-cleared postings (causing `Clr=YES` false positives on all 3 added Built In jobs in the dry run). Fixed by making `_enrich_score_from_job()` a two-way deterministic job-only guardrail: promotes `False → True` on explicit requirement terms (`_JOB_CLEARANCE_RE`) and clears `True → False` when no clearance terms (`_JOB_ANY_CLEARANCE_RE`) appear anywhere in the job title or description.

---

## 5. Self-Hosted Proxy Setup & Troubleshooting Playbook

### Option A: Host-Side HTTP or SOCKS5 Proxy (Tor Browser, Privoxy, VPN Local Proxy)
1. Start your local proxy listening on `0.0.0.0` (or bind appropriately so Docker Desktop's `host.docker.internal` can reach it).
2. Add to `.env`:
   ```env
   JOBSPY_SITES=indeed,glassdoor,linkedin
   JOBSPY_PROXY_SITES=linkedin,zip_recruiter
   PROXIES=socks5h://127.0.0.1:9050
   # or HTTP proxy (e.g., Privoxy):
   # PROXIES=http://localhost:8118
   ```
   Use `socks5h://` (not `socks5://`) so DNS resolution happens on the proxy exit rather than locally.
3. Recreate the container and run diagnostics:
   ```bash
   docker compose up -d app
   docker exec job-tracker python worker/scrape_and_score.py --test-proxies
   ```

### Option B: Docker Sidecar VPN (`gluetun` WireGuard / OpenVPN)
You can run a local VPN-backed HTTP proxy (`http://gluetun:8888`) on the same Docker network using [qmcgaw/gluetun](https://github.com/qdm12/gluetun), then set:
```env
PROXIES=http://gluetun:8888
JOBSPY_PROXY_SITES=linkedin,zip_recruiter
```
Always validate with `--test-proxies` before enabling `linkedin` or `zip_recruiter` in scheduled runs.

### Option C: Rotating Residential / ISP Proxy
```env
JOBSPY_SITES=indeed,glassdoor,linkedin,zip_recruiter
JOBSPY_PROXY_SITES=linkedin,zip_recruiter
PROXIES=http://user:pass@proxy-host:port
```
If your provider offers multiple ports/endpoints, supply them comma-separated so `python-jobspy` rotates TLS sessions across entries.

### Error Code Quick Reference

| Error / Symptom | Likely Cause | Fix |
|---|---|---|
| `Missing dependencies for SOCKS support` | `PySocks` missing in Python env | Run `pip install -r worker/requirements.txt` or rebuild Docker image |
| `HTTP 407 Proxy Authentication Required` | Invalid `user:pass` in `PROXIES` | Verify credentials; output is auto-masked as `***:***@` |
| `Connection refused` to `127.0.0.1:<port>` | Container cannot reach host loopback | Ensure local proxy binds `0.0.0.0` / check firewall; worker auto-rewrites to `host.docker.internal` |
| `HTTP 429` / `999` on LinkedIn | Exit IP rate-limited or flagged | Use cleaner exit / residential proxy, or omit `linkedin` from `JOBSPY_SITES` |
| `HTTP 307` / `403` on ZipRecruiter | Anti-bot block on IP or Tor exit | Use residential proxy or omit `zip_recruiter` from `JOBSPY_SITES` |
| `HTTP 403` on Glassdoor with `PROXIES` set | `JOBSPY_PROXY_SITES=all` sent Glassdoor through Tor/datacenter IP | Set `JOBSPY_PROXY_SITES=linkedin,zip_recruiter` |
| `PROXIES` change ignored inside Docker | Stale container env vars | Run `docker compose up -d app` to recreate container |
| `ATS (lever:...) returned HTTP 404` | Company migrated off Lever or uses EU API | Verify public careers URL or try a current active slug |
| Remotive returns 0 fresh jobs | Free API serves a fixed 10-job delayed sample | Expected on `<= 7d` lookbacks; toggle off `remotive` or widen lookback |

---

## 6. v1.3.0 Change Summary

Changes included in the `v1.3.0` release:

- `docs/CONTRACTS.md` — Documented `PySocks`, proxy normalization/rewrite, credential masking, `JOBSPY_PROXY_SITES` / `--proxy-sites`, `--test-proxies`, Built In enhancements, `worker/_common.py`, fail-closed Stage 2 score reconciliation, high-precision clearance guardrail, and backend/container hardening.
- `docs/SCRAPING_AND_PROXY_ANALYSIS.md` — This analysis report and troubleshooting playbook.
- `THREAT-MODEL.md` — Local threat model documenting verified invariants (`I1`–`I22`) and trust boundaries.
- `worker/_common.py` — Shared stdlib scraper helpers plus hardened SSRF IP-pinning (`is_disallowed_ip`, `validate_public_http_url`, `make_pinned_http_session`, `read_response_capped`).
- `worker/requirements.txt` — Added `PySocks`.
- `worker/scrape_and_score.py` — Added `mask_proxy_credentials`, `_rewrite_proxy_for_docker`, `normalize_proxies`, `resolve_proxy_sites`, `is_proxy_error`, `--proxy-sites`, `--test-proxies` / `run_proxy_diagnostics`, selective per-site proxy routing, Built In `hours`/`max_requests`/detail enrichment, pre-scrape `run_now_utc` (`microsecond=0`), evidence-first `JobScoreResult` ordering with `<untrusted_job_posting>` prompt delimiters, high-precision two-way `_enrich_score_from_job()` clearance guardrail, fail-closed `enforce_score_gates()`, and shared `score_job_with_provider()`.
- `worker/builtin_scraper.py` — Added path-based slug support, `hours` → `daysSinceUpdated`, `fetch_builtin_job_detail`, `allow_missing_url` for `@graph JobPosting` JSON-LD, `_BUILTIN_HOST_RE` allowlist, redirect checks, and delegation to `worker/_common.py`.
- `worker/ats_scraper.py`, `worker/remotive_scraper.py`, `worker/usajobs_scraper.py`, `worker/manual_intake.py`, `worker/notify.py` — Delegated shared helpers to `worker/_common.py`; hardened SmartRecruiters `detail_ref` allowlist, USAJOBS `allow_redirects=False`, manual-intake IP pinning / 2 MiB cap, webhook SSRF/no-redirect/hostname-only masking, and `notify-send --`.
- `backend/main.py`, `backend/models.py`, `backend/db.py` — Added `GZipMiddleware`, `Cache-Control` headers, local `Host`/CSRF guard, CSV formula neutralization, resume upload bounds and pruning, `builtin_slug` and `JobBatchItem.url` validation, and SQL-level stale-inbox archiving.
- `frontend/src/*` — Lazy-loaded routes/modals/drawer, `isSafeHttpUrl` guard, accessibility & keyboard navigation fixes, `StatusBar` CLI escaping, `SettingsView` config normalization and verified watchlist examples (`lever:palantir`, `smartrecruiters:experian`), and removed unused `@dnd-kit/utilities`.
- `Dockerfile`, `docker-compose.yml`, `start.sh`, `.env.example` — Non-root `appuser`, loopback `${BIND_HOST:-127.0.0.1}` binding, `no-new-privileges:true`, exec-form `ollama pull`, `JOBSPY_PROXY_SITES`, `chmod 600 .env`, `umask 077` / `mktemp`, and user-cache Ollama log path.
- `README.md` — Updated watchlist examples, Remotive caveat, proxy troubleshooting note, and link to this report.
- `tests/test_job_tracker.py` — Expanded proxy, Built In, and Stage 2 fail-closed/clearance tests, and added `test_security_host_csrf_csv_upload_and_url_schemes` and `test_security_ssrf_webhooks_manual_intake_and_scrapers`.
