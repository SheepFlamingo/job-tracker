---
name: add-job-board
description: Step-by-step workflow to add a new free job board scraper to worker/ with graceful error handling, rate-limit politeness, and per-location fingerprinting.
---

# Skill: Add a Free Job Board Scraper

Use this workflow when adding a new free/public job board scraper (e.g., USAJOBS, ClearanceJobs, Greenhouse, Lever, Wellfound) to `worker/`.

## Guardrails
- **No headless browsers** (no Playwright/Selenium). Use `requests` + `BeautifulSoup` or public JSON APIs only.
- **Never crash the worker** if the new board blocks requests, times out, or changes HTML structure. Return `(jobs, warnings)` and append warnings to `errors`.
- **Keep requests polite:** 10-second HTTP timeout, realistic `User-Agent`, first-page or capped pagination, and `1.0–2.0`s randomized delay between requests.
- **Obey `docs/CONTRACTS.md`:** All scraped jobs flow through the existing per-location fingerprint (`company::title::location_id`), URL dedup, Stage 1 local filter, and Stage 2 LLM scoring (Ollama / OpenAI-compatible / Gemini).

## Step-by-Step Procedure

1. **Create the scraper module in `worker/<board>_scraper.py`:**
   - Export a top-level function:
     ```python
     def scrape_<board>(
         location: dict[str, Any],
         target_roles: list[str],
         *,
         hours: int = 24,
         timeout: int = 10,
         session: Any = None,
     ) -> tuple[list[dict[str, Any]], list[str]]:
     ```
   - Normalize every extracted posting into the worker's raw job dict shape (matching `worker/builtin_scraper.py` and `worker/scrape_and_score.py:dataframe_to_raw_jobs`):
     - `title` (`str`, required)
     - `company` (`str`, fallback `"Unknown Company"`)
     - `url` (`str`, absolute URL, required)
     - `location_text` (`str`)
     - `work_mode` (`"Remote"` | `"Hybrid"` | `"Onsite"` | `"Unknown"`)
     - `source_board` (`str`, lowercase identifier e.g. `"usajobs"`)
     - `description` (`str`, plain text with HTML stripped)
     - `posted_at` (`Optional[str]`, ISO-8601 UTC `YYYY-MM-DDTHH:MM:SSZ` or `None`)
     - `extracted_salary` (`Optional[str]`)
   - Wrap all HTTP and parsing logic in `try/except`, returning `(jobs, warnings)`.
   - Keep an HTML/JSON parser helper pure (e.g., `parse_<board>_response(...)`) so tests can feed fixture payloads without network calls.

2. **Wire into `worker/scrape_and_score.py`:**
   - Import the scraper using the same dual-mode package/script pattern used for `builtin_scraper`.
   - Call it inside the per-location loop in `run_worker()` (Step 3), extending `raw_jobs` and `errors`.
   - Confirm every yielded job passes through Step 4 (`compute_fingerprint` + `normalize_url`), Step 5 (`stage1_filter`), and Step 6 (provider-agnostic Stage 2 LLM scoring via Ollama / OpenAI-compatible / Gemini).
   - If the board requires an optional per-location config field (like `builtin_slug`), follow `.agent/skills/update-schema-and-api/SKILL.md` first.

3. **Add display formatting in `frontend/src/utils/format.js`:**
   - Add the new lowercase `source_board` key to `formatSourceBoard()` so cards and drawers render a clean human-readable badge.

4. **Update dependencies & tests:**
   - Avoid new packages if `requests` + `beautifulsoup4` already suffice; if a new lightweight package is required, add it to `worker/requirements.txt`.
   - Add unit tests in `tests/` using mocked HTML/JSON payloads verifying:
     - Successful normalization of valid postings.
     - Per-location fingerprinting produces distinct keys across two `location_id`s.
     - HTTP 500 / timeout / malformed payload returns `([], [warning])` without raising.

5. **Verify:**
   - Run `pytest -v`
   - Run `cd frontend && npm run build` (if `format.js` changed)
   - Run `python worker/scrape_and_score.py --dry-run`
