"""Free public Remotive remote jobs API scraper (zero API keys)."""

from __future__ import annotations

from datetime import datetime, timezone
import html
import math
import re
from typing import Any, Optional

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]

try:
    from bs4 import BeautifulSoup
except ImportError:  # pragma: no cover
    BeautifulSoup = None  # type: ignore[assignment]

REMOTIVE_API_URL = "https://remotive.com/api/remote-jobs"
REQUEST_TIMEOUT_SECONDS = 10
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_ROLE_STOPWORDS = frozenset(
    {"of", "and", "the", "in", "for", "a", "an", "to", "with", "at", "on", "or"}
)
_LOC_STOPWORDS = frozenset(
    {"remote", "only", "in", "the", "or", "and", "for", "from", "based", "work", "job", "jobs"}
)

_SALARY_FALLBACK_RE = re.compile(
    r"\$\s?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?:\s*[-–—to]+\s*\$?\s*\d{1,3}(?:,\d{3})+(?:\.\d+)?)?"
    r"(?:\s*(?:/\s*(?:yr|year|hr|hour)|per\s+(?:year|hour)|annually|hourly))?"
    r"|\$\s?\d{2,3}\s*[kK](?:\s*[-–—to]+\s*\$?\s*\d{2,3}\s*[kK])?"
    r"(?:\s*(?:/\s*(?:yr|year)|per\s+year|annually))?"
    r"|\$\s?\d{2,3}(?:\.\d{2})?\s*(?:/\s*(?:hr|hour)|per\s+hour)",
    re.IGNORECASE,
)

_US_TARGET_RE = re.compile(r"\b(?:us|usa|united\s+states)\b", re.IGNORECASE)
_US_COMPAT_LOC_RE = re.compile(
    r"\b(?:us|usa|united\s+states|north\s+america|americas|worldwide|anywhere)\b",
    re.IGNORECASE,
)
_NON_US_ONLY_LOC_RE = re.compile(
    r"\b(?:europe\s+only|eu\s+only|uk\s+only|canada\s+only|"
    r"latam|apac|emea|germany|france|india|australia|"
    r"europe|eu|uk|united\s+kingdom|canada)\b",
    re.IGNORECASE,
)
_GLOBAL_ALLOW_RE = re.compile(r"\b(?:worldwide|anywhere)\b", re.IGNORECASE)


def _collapse_ws(text: Optional[str]) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def _strip_html(raw: Any) -> str:
    if raw is None:
        return ""
    text = html.unescape(str(raw))
    if not text.strip():
        return ""
    if "<" in text and ">" in text:
        if BeautifulSoup is not None:
            text = BeautifulSoup(text, "html.parser").get_text(" ", strip=True)
        else:
            text = re.sub(r"<[^>]+>", " ", text)
    return _collapse_ws(text)


def _normalize_iso_utc(value: Any) -> Optional[str]:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) == 10 and text[4:5] == "-" and text[7:8] == "-":
        return f"{text}T00:00:00Z"
    normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_salary(text: str) -> Optional[str]:
    if not text:
        return None
    match = _SALARY_FALLBACK_RE.search(text)
    return _collapse_ws(match.group(0)) if match else None


def _build_role_specs(target_roles: list[str]) -> list[tuple[str, list[str]]]:
    role_specs: list[tuple[str, list[str]]] = []
    for role in target_roles or []:
        cleaned = _collapse_ws(str(role))
        if not cleaned:
            continue
        all_tokens = _TOKEN_RE.findall(cleaned.lower())
        sig_tokens = list(dict.fromkeys(tok for tok in all_tokens if tok not in _ROLE_STOPWORDS))
        if not sig_tokens:
            sig_tokens = list(dict.fromkeys(all_tokens))
        role_specs.append((cleaned.lower(), sig_tokens))
    return role_specs


def _role_matches_title(title: str, role_specs: list[tuple[str, list[str]]]) -> bool:
    if not role_specs:
        return True
    title_lower = (title or "").lower()
    title_tokens = set(_TOKEN_RE.findall(title_lower))
    for phrase_lower, significant_tokens in role_specs:
        if phrase_lower and phrase_lower in title_lower:
            return True
        if significant_tokens:
            needed = max(1, math.ceil(len(significant_tokens) / 2))
            matched = sum(1 for tok in significant_tokens if tok in title_tokens)
            if matched >= needed:
                return True
    return False


def _location_inputs(location: dict[str, Any]) -> list[str]:
    loc_name = _collapse_ws(str((location or {}).get("name") or ""))
    search_terms = [
        _collapse_ws(str(term))
        for term in ((location or {}).get("search_terms") or [])
        if _collapse_ws(str(term))
    ]
    return [item for item in (loc_name, *search_terms) if item]


def _location_is_remote(location: dict[str, Any]) -> bool:
    return any("remote" in item.lower() for item in _location_inputs(location))


def _remotive_location_matches(
    location_text: str,
    *,
    is_us_remote: bool,
    region_tokens: list[str],
) -> bool:
    loc = _collapse_ws(location_text)
    if not loc:
        return True

    if is_us_remote:
        if _US_COMPAT_LOC_RE.search(loc):
            return True
        if _NON_US_ONLY_LOC_RE.search(loc):
            return False
        return True

    if _GLOBAL_ALLOW_RE.search(loc):
        return True
    if not region_tokens:
        return True

    loc_lower = loc.lower()
    for token in region_tokens:
        if re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", loc_lower):
            return True
    return False


def parse_remotive_response(payload: Any) -> list[dict[str, Any]]:
    """Parse Remotive public API JSON payload into normalized raw job dicts."""
    if not isinstance(payload, dict):
        return []
    raw_items = payload.get("jobs")
    if not isinstance(raw_items, list):
        return []

    jobs: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        title = _collapse_ws(str(item.get("title") or ""))
        url = str(item.get("url") or "").strip()
        if not title or not url:
            continue

        company = _collapse_ws(str(item.get("company_name") or "")) or "Unknown Company"
        location_text = _collapse_ws(str(item.get("candidate_required_location") or ""))
        description = _strip_html(item.get("description"))
        posted_at = _normalize_iso_utc(item.get("publication_date"))
        raw_salary = _collapse_ws(str(item.get("salary") or ""))
        extracted_salary = raw_salary or _extract_salary(description)

        jobs.append(
            {
                "title": title,
                "company": company,
                "url": url,
                "location_text": location_text,
                "work_mode": "Remote",
                "source_board": "remotive",
                "description": description,
                "posted_at": posted_at,
                "extracted_salary": extracted_salary,
            }
        )
    return jobs


def filter_remotive_jobs_for_location(
    jobs: list[dict[str, Any]],
    target_roles: list[str],
    location: dict[str, Any],
) -> list[dict[str, Any]]:
    """Filter Remotive remote jobs by remote target location and target roles."""
    if not jobs:
        return []
    if not _location_is_remote(location):
        return []

    inputs = _location_inputs(location)
    combined_loc = " ".join(inputs)
    is_us_remote = bool(_US_TARGET_RE.search(combined_loc))

    region_tokens: list[str] = []
    if not is_us_remote:
        for item in inputs:
            for tok in _TOKEN_RE.findall(item.lower()):
                if tok in _LOC_STOPWORDS or tok in {"worldwide", "anywhere"}:
                    continue
                if tok not in region_tokens:
                    region_tokens.append(tok)

    role_specs = _build_role_specs(target_roles)

    return [
        job
        for job in jobs
        if _role_matches_title(str(job.get("title") or ""), role_specs)
        and _remotive_location_matches(
            str(job.get("location_text") or ""),
            is_us_remote=is_us_remote,
            region_tokens=region_tokens,
        )
    ]


def scrape_remotive(
    location: dict[str, Any],
    target_roles: list[str],
    *,
    cache: Optional[dict[str, list[dict[str, Any]]]] = None,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
    session: Any = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Fetch Remotive public remote jobs once per run (cached) and filter for a remote location.

    Never raises unhandled exceptions; always returns ``(jobs, warnings)``.
    """
    warnings: list[str] = []
    try:
        if not _location_is_remote(location):
            return [], warnings

        active_cache = cache if cache is not None else {}
        if "remotive" in active_cache:
            all_jobs = active_cache["remotive"]
        else:
            if requests is None and session is None:
                return [], ["Remotive skipped: 'requests' package is not installed."]

            http_client = session if session is not None else requests
            try:
                response = http_client.get(
                    REMOTIVE_API_URL,
                    headers=DEFAULT_HEADERS,
                    timeout=timeout,
                )
                if response.status_code != 200:
                    warn = f"Remotive API returned HTTP {response.status_code} for {REMOTIVE_API_URL}"
                    active_cache["remotive"] = []
                    return [], [warn]
                payload = response.json()
                all_jobs = parse_remotive_response(payload)
                active_cache["remotive"] = all_jobs
            except Exception as exc:
                warn = f"Remotive API fetch failed for {REMOTIVE_API_URL}: {exc}"
                active_cache["remotive"] = []
                return [], [warn]

        filtered = filter_remotive_jobs_for_location(all_jobs, target_roles, location)
        deduped: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for job in filtered:
            norm_url = str(job.get("url") or "").strip().rstrip("/")
            if norm_url and norm_url not in seen_urls:
                seen_urls.add(norm_url)
                deduped.append(job)
        return deduped, warnings
    except Exception as exc:
        warnings.append(f"Remotive scrape failed: {exc}")
        return [], warnings
