---
name: tune-scoring-and-filters
description: Workflow to adjust Stage 1 local filter rules, Stage 2 provider-agnostic LLM Pydantic schema or hard gates, and update corresponding pytest regression cases.
---

# Skill: Tune Stage 1 Filters & Stage 2 LLM Scoring

Use this workflow when tightening or relaxing local `$0` filters, updating the Stage 2 evaluation rubric/hard gates, or modifying the structured output schema.

## Guardrails
- **Keep Stage 1 config-driven & conservative:**
  - `experience_range` (`str`): `parse_max_yoe_from_range()` extracts an upper YoE cap when bounded (e.g., `"0–2 years"` → `2`, `"3-5 years"` → `5`, `"Up to 3 years"` → `3`), and returns `None` for open-ended values (`"5+ years"`, `"Mid-level"`, `""`) so mid/senior users are never falsely dropped. When capped at `M`, drop `>= M + 1` while passing ranges whose lower bound is `<= M` (e.g., `0-3`, `1-3`, `2 to 4` for `"0–2 years"`) and ignoring company-age text like `"5+ years in business"`.
  - `blocked_titles` (`list[str]`): supports standard word-boundary keywords (with optional trailing `.` for abbreviations like `Sr.`), hyphen/slash-safe Roman numerals & band tokens (`III`, `IV`, `V`, `L4`), and the `"Level 3+"` / `"III+"` shorthand triggering `_has_senior_title_level()`.
- **Keep Stage 2 domain-agnostic & preserve both Hard Gates:**
  1. **True Work Location (`location_mismatch`):** Compare job work location ONLY against the target location + `location_notes` (never reject solely because the candidate's resume lists a different city).
  2. **Dynamic Clearance Compatibility (`clearance_mismatch`):** Driven by `config.clearance_status` (`None` < `Public Trust` < `Secret` < `Top Secret` < `TS/SCI`). Set `clearance_mentioned` strictly from the job posting (ignoring resume); reject requirements strictly above `clearance_status` unless sponsorship/upgrade is explicitly stated.
- **Maintain provider parity:** Any schema or prompt change must continue working across all 3 providers (`ollama` JSON Schema `format`, `openai` strict `json_schema`, and `gemini` `google-genai` Interactions API `response_format` with default `gemini-helium`).

## Step-by-Step Procedure

1. **Check if contracts change (`docs/CONTRACTS.md`):**
   - If you add/rename a `FilterReason`, config key, or `JobScoreResult` field, update `docs/CONTRACTS.md` FIRST, then update `backend/models.py`, `backend/seed.py`, and `frontend/src/components/SettingsView.jsx`.

2. **Edit Stage 1 rules in `worker/scrape_and_score.py`:**
   - Update `_has_yoe_mismatch`, `_has_senior_title_level`, `is_within_lookback`, or `stage1_filter`.

3. **Edit Stage 2 prompts, schema, or guardrails in `worker/scrape_and_score.py`:**
   - Update `JobScoreResult(BaseModel)`, `_build_clearance_gate_instructions(...)`, and `build_scoring_prompts(...)`.
   - Keep `enforce_score_gates(result, confidence_threshold)` deterministic in Python.

4. **Add regression tests in `tests/test_job_tracker.py`:**
   - Add both **positive (must drop)** and **negative (must pass)** test cases, including cross-industry (non-SWE) scenarios and all clearance tiers.

5. **Verify:**
   - Run `pytest -v`
   - Run `docker compose run --rm worker --hours 48 --dry-run` (or host `python worker/scrape_and_score.py --hours 48 --dry-run`) and inspect the summary table before running live.
