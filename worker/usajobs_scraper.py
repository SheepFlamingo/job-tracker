"""Opt-in official USAJOBS Federal API scraper (silent no-op when unconfigured)."""

from __future__ import annotations

from datetime import datetime, timezone
import math
import os
import random
import re
import time
from typing import Any, Optional

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]

USAJOBS_API_URL = "https://data.usajobs.gov/api/search"
REQUEST_TIMEOUT_SECONDS = 10
MAX_ROLES_PER_LOCATION = 3
MAX_SEARCH_TERMS_PER_LOCATION = 2
RESULTS_PER_PAGE = 25

_PLACEHOLDER_VALUES = frozenset(
    {
        "",
        "changeme",
        "placeholder",
        "replace-me",
        "your-api-key",
        "your_api_key_here",
        "your-usajobs-api-key-here",
        "you@example.com",
        "your-email@example.com",
        "example@example.com",
    }
)


def _collapse_ws(text: Optional[str]) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def _clean_credential(raw: Optional[str]) -> str:
    cleaned = (raw or "").strip().strip('"').strip("'").strip()
    if cleaned.lower() in _PLACEHOLDER_VALUES:
        return ""
    return cleaned


def _is_truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value == 1
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "y"}
    return False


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


def _format_amount(raw: Any) -> Optional[str]:
    if raw is None or isinstance(raw, bool):
        return None
    text = str(raw).strip().replace(",", "").replace("$", "")
    if not text:
        return None
    try:
        num = float(text)
    except ValueError:
        return None
    if num.is_integer():
        return f"${int(num):,}"
    return f"${num:,.2f}"


def _format_usajobs_salary(remuneration: Any) -> Optional[str]:
    if not isinstance(remuneration, list) or not remuneration:
        return None
    first = remuneration[0]
    if not isinstance(first, dict):
        return None

    low = _format_amount(first.get("MinimumRange"))
    high = _format_amount(first.get("MaximumRange"))
    if not low and not high:
        return None

    if low and high and low != high:
        amount = f"{low} - {high}"
    else:
        amount = low or high or ""

    interval = _collapse_ws(
        str(first.get("RateIntervalCode") or first.get("Description") or "")
    ).lower()
    suffix = ""
    if interval in {"pa", "per year", "yearly", "annually"} or "year" in interval or "annual" in interval:
        suffix = "/yr"
    elif interval in {"ph", "per hour", "hourly"} or "hour" in interval:
        suffix = "/hr"
    elif interval in {"pm", "per month", "monthly"} or "month" in interval:
        suffix = "/mo"
    elif interval in {"pw", "per week", "weekly"} or "week" in interval:
        suffix = "/wk"
    elif interval in {"pd", "per day", "daily"} or "day" in interval:
        suffix = "/day"
    elif "bi-weekly" in interval or "biweekly" in interval:
        suffix = "/biweekly"
    return f"{amount}{suffix}"


def _build_description(descriptor: dict[str, Any], details: dict[str, Any]) -> str:
    sections: list[str] = []

    major_duties = details.get("MajorDuties")
    if isinstance(major_duties, list):
        duties_text = _collapse_ws(" ".join(str(d) for d in major_duties if str(d).strip()))
    else:
        duties_text = _collapse_ws(str(major_duties or ""))
    if duties_text:
        sections.append(duties_text)

    qual_summary = _collapse_ws(str(descriptor.get("QualificationSummary") or ""))
    if qual_summary:
        sections.append(qual_summary)

    clearance = _collapse_ws(str(details.get("SecurityClearance") or ""))
    if clearance:
        sections.append(f"Security Clearance: {clearance}")

    job_summary = _collapse_ws(
        str(details.get("JobSummary") or descriptor.get("JobSummary") or "")
    )
    if job_summary:
        sections.append(job_summary)

    return "\n\n".join(sections)


def parse_usajobs_response(payload: Any, default_location: str = "") -> list[dict[str, Any]]:
    """Parse USAJOBS API JSON payload into normalized raw job dicts."""
    if not isinstance(payload, dict):
        return []
    search_result = payload.get("SearchResult")
    if not isinstance(search_result, dict):
        return []
    items = search_result.get("SearchResultItems")
    if not isinstance(items, list):
        return []

    jobs: list[dict[str, Any]] = []
    fallback_loc = _collapse_ws(default_location)
    for item in items:
        if not isinstance(item, dict):
            continue
        desc = item.get("MatchedObjectDescriptor")
        if not isinstance(desc, dict):
            continue

        title = _collapse_ws(str(desc.get("PositionTitle") or ""))
        url = str(desc.get("PositionURI") or "").strip()
        if not url:
            apply_uris = desc.get("ApplyURI")
            if isinstance(apply_uris, list):
                for candidate in apply_uris:
                    text = str(candidate or "").strip()
                    if text:
                        url = text
                        break
        if not title or not url:
            continue

        company = _collapse_ws(str(desc.get("OrganizationName") or "")) or "U.S. Government"
        location_text = _collapse_ws(str(desc.get("PositionLocationDisplay") or "")) or fallback_loc

        user_area = desc.get("UserArea") if isinstance(desc.get("UserArea"), dict) else {}
        details = user_area.get("Details") if isinstance(user_area.get("Details"), dict) else {}

        remote_flag = (
            details.get("PositionRemoteIndicator")
            if "PositionRemoteIndicator" in details
            else (
                details.get("RemoteIndicator")
                if "RemoteIndicator" in details
                else desc.get("PositionRemoteIndicator")
            )
        )
        if _is_truthy(remote_flag):
            work_mode = "Remote"
        elif _is_truthy(details.get("TeleworkEligible")):
            work_mode = "Hybrid"
        elif location_text:
            work_mode = "Onsite"
        else:
            work_mode = "Unknown"

        extracted_salary = _format_usajobs_salary(desc.get("PositionRemuneration"))
        posted_at = _normalize_iso_utc(desc.get("PublicationStartDate"))
        description = _build_description(desc, details)

        jobs.append(
            {
                "title": title,
                "company": company,
                "url": url,
                "location_text": location_text,
                "work_mode": work_mode,
                "source_board": "usajobs",
                "description": description,
                "posted_at": posted_at,
                "extracted_salary": extracted_salary,
            }
        )

    return jobs


def scrape_usajobs(
    location: dict[str, Any],
    target_roles: list[str],
    *,
    hours: int = 48,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
    api_key: Optional[str] = None,
    email: Optional[str] = None,
    session: Any = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Query the official USAJOBS API when credentials are configured.

    Returns ``([], [])`` silently when ``USAJOBS_API_KEY`` or ``USAJOBS_EMAIL`` is unset
    or left at placeholder values. Never raises unhandled exceptions.
    """
    resolved_key = _clean_credential(
        api_key if api_key is not None else os.getenv("USAJOBS_API_KEY")
    )
    resolved_email = _clean_credential(
        email if email is not None else os.getenv("USAJOBS_EMAIL")
    )
    if not resolved_key or not resolved_email:
        return [], []

    if requests is None and session is None:
        return [], ["USAJOBS skipped: 'requests' package is not installed."]

    cleaned_roles = [
        _collapse_ws(str(role))
        for role in (target_roles or [])
        if _collapse_ws(str(role))
    ][:MAX_ROLES_PER_LOCATION]
    if not cleaned_roles:
        return [], []

    loc_name = _collapse_ws(str((location or {}).get("name") or ""))
    search_terms = [
        _collapse_ws(str(term))
        for term in ((location or {}).get("search_terms") or [])
        if _collapse_ws(str(term))
    ]
    is_remote = any("remote" in item.lower() for item in (loc_name, *search_terms) if item)
    date_posted = max(1, min(60, math.ceil(max(1, int(hours)) / 24)))

    headers = {
        "Host": "data.usajobs.gov",
        "User-Agent": resolved_email,
        "Authorization-Key": resolved_key,
        "Accept": "application/json",
    }

    queries: list[tuple[str, str, dict[str, Any]]] = []
    if is_remote:
        for role in cleaned_roles:
            queries.append(
                (
                    role,
                    "Remote",
                    {
                        "Keyword": role,
                        "RemoteIndicator": "true",
                        "DatePosted": date_posted,
                        "ResultsPerPage": RESULTS_PER_PAGE,
                    },
                )
            )
    else:
        terms_to_use = search_terms[:MAX_SEARCH_TERMS_PER_LOCATION] or ([loc_name] if loc_name else [])
        if not terms_to_use:
            return [], []
        for role in cleaned_roles:
            for term in terms_to_use:
                queries.append(
                    (
                        role,
                        term,
                        {
                            "Keyword": role,
                            "LocationName": term,
                            "DatePosted": date_posted,
                            "ResultsPerPage": RESULTS_PER_PAGE,
                        },
                    )
                )

    http_client = session if session is not None else requests
    jobs: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen_urls: set[str] = set()

    for idx, (role, loc_label, params) in enumerate(queries):
        if idx > 0 and session is None:
            time.sleep(random.uniform(1.0, 1.5))
        try:
            response = http_client.get(
                USAJOBS_API_URL,
                headers=headers,
                params=params,
                timeout=timeout,
            )
            if response.status_code != 200:
                warnings.append(
                    f"USAJOBS returned HTTP {response.status_code} for '{role}' ({loc_label})"
                )
                continue
            parsed = parse_usajobs_response(response.json(), default_location=loc_name)
            for item in parsed:
                norm_url = str(item.get("url") or "").strip().rstrip("/")
                if norm_url and norm_url not in seen_urls:
                    seen_urls.add(norm_url)
                    jobs.append(item)
        except Exception as exc:
            warnings.append(f"USAJOBS scrape failed for '{role}' ({loc_label}): {exc}")

    return jobs, warnings
