"""Free public JSON API scrapers for Greenhouse, Lever, Ashby, and SmartRecruiters company watchlists."""

from __future__ import annotations

from datetime import datetime, timezone
import html
import math
import random
import re
import time
from typing import Any, Optional
from urllib.parse import urlparse

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]

try:
    from bs4 import BeautifulSoup
except ImportError:  # pragma: no cover
    BeautifulSoup = None  # type: ignore[assignment]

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

_PROVIDER_HOST_MAP: dict[str, str] = {
    "boards.greenhouse.io": "greenhouse",
    "job-boards.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever",
    "jobs.ashbyhq.com": "ashby",
    "careers.smartrecruiters.com": "smartrecruiters",
    "jobs.smartrecruiters.com": "smartrecruiters",
}
_PREFIX_RE = re.compile(r"^(greenhouse|lever|ashby|smartrecruiters)\s*:\s*(.+)$", re.IGNORECASE)
_SMARTRECRUITERS_DETAIL_CAP = 25
_SMARTRECRUITERS_SECTION_KEYS = (
    "companyDescription",
    "jobDescription",
    "qualifications",
    "additionalInformation",
)
_VALID_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_ROLE_STOPWORDS = frozenset(
    {"of", "and", "the", "in", "for", "a", "an", "to", "with", "at", "on", "or"}
)

_SALARY_FALLBACK_RE = re.compile(
    r"\$\s?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?:\s*[-–—to]+\s*\$?\s*\d{1,3}(?:,\d{3})+(?:\.\d+)?)?"
    r"(?:\s*(?:/\s*(?:yr|year|hr|hour)|per\s+(?:year|hour)|annually|hourly))?"
    r"|\$\s?\d{2,3}\s*[kK](?:\s*[-–—to]+\s*\$?\s*\d{2,3}\s*[kK])?"
    r"(?:\s*(?:/\s*(?:yr|year)|per\s+year|annually))?"
    r"|\$\s?\d{2,3}(?:\.\d{2})?\s*(?:/\s*(?:hr|hour)|per\s+hour)",
    re.IGNORECASE,
)

_DESC_HYBRID_RE = re.compile(
    r"(?i)\b(?:hybrid\s+(?:work|role|position|schedule|model|environment)|"
    r"(?:work|role|position)\s+is\s+hybrid|"
    r"[1-4]\s+days?\s+(?:a\s+week\s+|per\s+week\s+)?in[\s-]office)\b"
)
_DESC_REMOTE_RE = re.compile(
    r"(?i)\b(?:(?:fully|100%|completely)\s+remote|remote[- ]first|"
    r"work\s+from\s+home|remote\s+(?:role|position|work|opportunity))\b"
)
_DESC_ONSITE_RE = re.compile(
    r"(?i)\b(?:(?:fully|100%)\s+on-?site|on-?site\s+(?:role|position|work|required|only)|"
    r"in-?office\s+(?:role|position|work|required|only|5\s+days))\b"
)

_US_STATES: dict[str, str] = {
    "al": "alabama",
    "ak": "alaska",
    "az": "arizona",
    "ar": "arkansas",
    "ca": "california",
    "co": "colorado",
    "ct": "connecticut",
    "de": "delaware",
    "dc": "district of columbia",
    "fl": "florida",
    "ga": "georgia",
    "hi": "hawaii",
    "id": "idaho",
    "il": "illinois",
    "in": "indiana",
    "ia": "iowa",
    "ks": "kansas",
    "ky": "kentucky",
    "la": "louisiana",
    "me": "maine",
    "md": "maryland",
    "ma": "massachusetts",
    "mi": "michigan",
    "mn": "minnesota",
    "ms": "mississippi",
    "mo": "missouri",
    "mt": "montana",
    "ne": "nebraska",
    "nv": "nevada",
    "nh": "new hampshire",
    "nj": "new jersey",
    "nm": "new mexico",
    "ny": "new york",
    "nc": "north carolina",
    "nd": "north dakota",
    "oh": "ohio",
    "ok": "oklahoma",
    "or": "oregon",
    "pa": "pennsylvania",
    "ri": "rhode island",
    "sc": "south carolina",
    "sd": "south dakota",
    "tn": "tennessee",
    "tx": "texas",
    "ut": "utah",
    "vt": "vermont",
    "va": "virginia",
    "wa": "washington",
    "wv": "west virginia",
    "wi": "wisconsin",
    "wy": "wyoming",
}
_STATE_NAME_TO_CODE: dict[str, str] = {name: code for code, name in _US_STATES.items()}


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


def _slug_to_company(slug: str) -> str:
    cleaned = re.sub(r"[-_]+", " ", (slug or "").strip()).strip()
    return cleaned.title() if cleaned else "Unknown Company"


def _normalize_iso_utc(value: Any) -> Optional[str]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if math.isnan(value) or math.isinf(value) or value <= 0:
            return None
        ts_sec = value / 1000.0 if abs(value) >= 1e11 else float(value)
        try:
            dt = datetime.fromtimestamp(ts_sec, tz=timezone.utc)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OSError, OverflowError, ValueError):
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


def _infer_work_mode(
    primary: Optional[str] = None,
    *,
    is_remote: Any = None,
    location_text: Optional[str] = None,
    title: Optional[str] = None,
    description: Optional[str] = None,
) -> str:
    direct = _collapse_ws(primary).lower()
    if direct:
        if "hybrid" in direct:
            return "Hybrid"
        if "remote" in direct or "work from home" in direct or "wfh" in direct:
            return "Remote"
        if any(
            tok in direct
            for tok in (
                "onsite",
                "on-site",
                "on site",
                "in-office",
                "in office",
                "in-person",
                "in person",
            )
        ):
            return "Onsite"

    loc_title = f"{_collapse_ws(location_text)} {_collapse_ws(title)}".lower()
    if "hybrid" in loc_title:
        return "Hybrid"

    if is_remote is True or (
        isinstance(is_remote, str) and is_remote.strip().lower() in {"true", "1", "yes"}
    ):
        return "Remote"

    if "remote" in loc_title or "work from home" in loc_title or "wfh" in loc_title:
        return "Remote"
    if any(
        tok in loc_title
        for tok in (
            "onsite",
            "on-site",
            "on site",
            "in-office",
            "in office",
            "in-person",
            "in person",
        )
    ):
        return "Onsite"

    desc = _collapse_ws(description)
    if desc:
        if _DESC_HYBRID_RE.search(desc):
            return "Hybrid"
        if _DESC_REMOTE_RE.search(desc):
            return "Remote"
        if _DESC_ONSITE_RE.search(desc):
            return "Onsite"

    return "Unknown"


def _extract_salary(text: str) -> Optional[str]:
    if not text:
        return None
    match = _SALARY_FALLBACK_RE.search(text)
    return _collapse_ws(match.group(0)) if match else None


def _format_num(value: Any) -> str:
    num = float(value)
    if num.is_integer():
        return f"{int(num):,}"
    return f"{num:,.2f}"


def _format_lever_salary(salary_range: Any) -> Optional[str]:
    if not isinstance(salary_range, dict):
        return None
    min_val = salary_range.get("min")
    max_val = salary_range.get("max")
    has_min = min_val is not None and not isinstance(min_val, bool)
    has_max = max_val is not None and not isinstance(max_val, bool)
    if not has_min and not has_max:
        return None

    currency = str(salary_range.get("currency") or "USD").strip().upper()
    prefix = "$" if currency in {"", "USD"} else f"{currency} "
    try:
        if has_min and has_max:
            amount = f"{prefix}{_format_num(min_val)} - {prefix}{_format_num(max_val)}"
        elif has_min:
            amount = f"{prefix}{_format_num(min_val)}"
        else:
            amount = f"{prefix}{_format_num(max_val)}"
    except (TypeError, ValueError):
        return None

    interval = str(salary_range.get("interval") or "").strip().lower()
    suffix = ""
    if "hour" in interval:
        suffix = "/hr"
    elif "year" in interval or "annual" in interval:
        suffix = "/yr"
    elif "month" in interval:
        suffix = "/mo"
    elif "week" in interval:
        suffix = "/wk"
    elif "day" in interval:
        suffix = "/day"
    return f"{amount}{suffix}"


def _join_unique_locations(*parts: Any) -> str:
    seen: set[str] = set()
    ordered: list[str] = []
    for part in parts:
        cleaned = _collapse_ws(str(part or ""))
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            ordered.append(cleaned)
    return "; ".join(ordered)


def parse_watchlist_entry(entry: str) -> Optional[tuple[str, str]]:
    """Parse an ATS watchlist prefix or pasted board URL into ``(provider, slug)``."""
    if not isinstance(entry, str):
        return None
    cleaned = entry.strip().rstrip("/")
    if not cleaned:
        return None

    prefix_match = _PREFIX_RE.match(cleaned)
    if prefix_match:
        provider = prefix_match.group(1).lower()
        raw_slug = prefix_match.group(2).split("?", 1)[0].split("#", 1)[0].strip().strip("/")
        if not raw_slug or "/" in raw_slug or not _VALID_SLUG_RE.match(raw_slug):
            return None
        return provider, raw_slug.lower()

    url_candidate = cleaned if "://" in cleaned else f"https://{cleaned}"
    try:
        parsed = urlparse(url_candidate)
    except ValueError:
        return None

    host = (parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    provider = _PROVIDER_HOST_MAP.get(host)
    if not provider:
        return None

    path_segments = [seg.strip() for seg in parsed.path.split("/") if seg.strip()]
    if not path_segments:
        return None
    slug = path_segments[0]
    if not _VALID_SLUG_RE.match(slug):
        return None
    return provider, slug.lower()


def parse_greenhouse_response(payload: Any, company_slug: str) -> list[dict[str, Any]]:
    """Parse Greenhouse public board JSON into normalized raw job dicts."""
    if not isinstance(payload, dict):
        return []
    raw_items = payload.get("jobs")
    if not isinstance(raw_items, list):
        return []

    default_company = _slug_to_company(company_slug)
    jobs: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        title = _collapse_ws(str(item.get("title") or ""))
        url = str(item.get("absolute_url") or "").strip()
        if not title or not url:
            continue

        company = _collapse_ws(str(item.get("company_name") or "")) or default_company
        loc_obj = item.get("location")
        if isinstance(loc_obj, dict):
            location_text = _collapse_ws(str(loc_obj.get("name") or ""))
        else:
            location_text = _collapse_ws(str(loc_obj or ""))

        description = _strip_html(item.get("content"))
        posted_at = _normalize_iso_utc(item.get("first_published") or item.get("updated_at"))
        work_mode = _infer_work_mode(
            location_text=location_text,
            title=title,
            description=description,
        )
        extracted_salary = _extract_salary(description)

        jobs.append(
            {
                "title": title,
                "company": company,
                "url": url,
                "location_text": location_text,
                "work_mode": work_mode,
                "source_board": "greenhouse",
                "description": description,
                "posted_at": posted_at,
                "extracted_salary": extracted_salary,
            }
        )
    return jobs


def parse_lever_response(payload: Any, company_slug: str) -> list[dict[str, Any]]:
    """Parse Lever public postings JSON array into normalized raw job dicts."""
    if not isinstance(payload, list):
        return []

    default_company = _slug_to_company(company_slug)
    jobs: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        title = _collapse_ws(str(item.get("text") or ""))
        url = str(item.get("hostedUrl") or item.get("applyUrl") or "").strip()
        if not title or not url:
            continue

        company = _collapse_ws(str(item.get("company") or "")) or default_company
        cats = item.get("categories") if isinstance(item.get("categories"), dict) else {}
        all_locs = cats.get("allLocations") if isinstance(cats.get("allLocations"), list) else []
        location_text = _join_unique_locations(cats.get("location"), *all_locs)

        sections: list[str] = []
        base_desc = _collapse_ws(str(item.get("descriptionPlain") or "")) or _strip_html(
            item.get("description")
        )
        if base_desc:
            sections.append(base_desc)

        raw_lists = item.get("lists")
        if isinstance(raw_lists, list):
            for entry in raw_lists:
                if not isinstance(entry, dict):
                    continue
                heading = _collapse_ws(str(entry.get("text") or ""))
                body = _strip_html(entry.get("content"))
                if heading and body:
                    sections.append(f"{heading}: {body}")
                elif body:
                    sections.append(body)

        additional = _collapse_ws(str(item.get("additionalPlain") or "")) or _strip_html(
            item.get("additional")
        )
        if additional:
            sections.append(additional)
        description = "\n\n".join(sections)

        work_mode = _infer_work_mode(
            primary=str(item.get("workplaceType") or ""),
            location_text=location_text,
            title=title,
            description=description,
        )
        posted_at = _normalize_iso_utc(item.get("createdAt"))
        extracted_salary = _format_lever_salary(item.get("salaryRange")) or _extract_salary(
            description
        )

        jobs.append(
            {
                "title": title,
                "company": company,
                "url": url,
                "location_text": location_text,
                "work_mode": work_mode,
                "source_board": "lever",
                "description": description,
                "posted_at": posted_at,
                "extracted_salary": extracted_salary,
            }
        )
    return jobs


def parse_ashby_response(payload: Any, company_slug: str) -> list[dict[str, Any]]:
    """Parse Ashby public posting board JSON into normalized raw job dicts."""
    if not isinstance(payload, dict):
        return []
    raw_items = payload.get("jobs")
    if not isinstance(raw_items, list):
        return []

    default_company = _slug_to_company(company_slug)
    jobs: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        title = _collapse_ws(str(item.get("title") or ""))
        url = str(item.get("jobUrl") or item.get("applyUrl") or "").strip()
        if not title or not url:
            continue

        company = (
            _collapse_ws(str(item.get("companyName") or item.get("organizationName") or ""))
            or default_company
        )
        secondary_locs: list[str] = []
        raw_secondary = item.get("secondaryLocations")
        if isinstance(raw_secondary, list):
            for sec in raw_secondary:
                if isinstance(sec, dict):
                    secondary_locs.append(str(sec.get("location") or ""))
                elif isinstance(sec, str):
                    secondary_locs.append(sec)
        location_text = _join_unique_locations(item.get("location"), *secondary_locs)

        description = _collapse_ws(str(item.get("descriptionPlain") or "")) or _strip_html(
            item.get("descriptionHtml")
        )
        work_mode = _infer_work_mode(
            primary=str(item.get("workplaceType") or ""),
            is_remote=item.get("isRemote"),
            location_text=location_text,
            title=title,
            description=description,
        )
        posted_at = _normalize_iso_utc(item.get("publishedAt"))

        comp = item.get("compensation")
        comp_summary = ""
        if isinstance(comp, dict):
            comp_summary = _collapse_ws(str(comp.get("compensationTierSummary") or ""))
        extracted_salary = comp_summary or _extract_salary(description)

        jobs.append(
            {
                "title": title,
                "company": company,
                "url": url,
                "location_text": location_text,
                "work_mode": work_mode,
                "source_board": "ashby",
                "description": description,
                "posted_at": posted_at,
                "extracted_salary": extracted_salary,
            }
        )
    return jobs


def parse_smartrecruiters_response(payload: Any, company_slug: str) -> list[dict[str, Any]]:
    """Parse SmartRecruiters public postings JSON into normalized raw job dicts."""
    if not isinstance(payload, dict):
        return []
    raw_items = payload.get("content")
    if not isinstance(raw_items, list):
        return []

    default_company = _slug_to_company(company_slug)
    jobs: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        title = _collapse_ws(str(item.get("name") or ""))
        comp_obj = item.get("company") if isinstance(item.get("company"), dict) else {}
        company = _collapse_ws(str(comp_obj.get("name") or "")) or default_company
        comp_ident = _collapse_ws(str(comp_obj.get("identifier") or "")) or company_slug
        posting_id = str(item.get("id") or "").strip()
        posting_url = str(item.get("postingUrl") or "").strip()
        url = posting_url or (
            f"https://jobs.smartrecruiters.com/{comp_ident}/{posting_id}" if posting_id else ""
        )
        if not title or not url:
            continue

        posted_at = _normalize_iso_utc(item.get("releasedDate"))
        loc_obj = item.get("location") if isinstance(item.get("location"), dict) else {}
        full_loc = _collapse_ws(str(loc_obj.get("fullLocation") or ""))
        if full_loc:
            location_text = full_loc
        else:
            loc_parts = [
                _collapse_ws(str(loc_obj.get("city") or "")),
                _collapse_ws(str(loc_obj.get("region") or "")),
                _collapse_ws(str(loc_obj.get("country") or "")),
            ]
            location_text = ", ".join(p for p in loc_parts if p)

        raw_hybrid = loc_obj.get("hybrid")
        raw_remote = loc_obj.get("remote")
        is_hybrid = raw_hybrid is True or (
            isinstance(raw_hybrid, str) and raw_hybrid.strip().lower() in {"true", "1", "yes"}
        )
        is_remote = raw_remote is True or (
            isinstance(raw_remote, str) and raw_remote.strip().lower() in {"true", "1", "yes"}
        )
        if is_hybrid:
            work_mode = "Hybrid"
        elif is_remote:
            work_mode = "Remote"
        else:
            work_mode = _infer_work_mode(
                location_text=location_text,
                title=title,
                description="",
            )

        detail_ref = str(item.get("ref") or "").strip() or None
        jobs.append(
            {
                "title": title,
                "company": company,
                "url": url,
                "location_text": location_text,
                "work_mode": work_mode,
                "source_board": "smartrecruiters",
                "description": "",
                "posted_at": posted_at,
                "extracted_salary": None,
                "_detail_ref": detail_ref,
            }
        )
    return jobs


def parse_smartrecruiters_detail(payload: Any) -> tuple[str, Optional[str], Optional[str]]:
    """Parse a SmartRecruiters posting detail JSON into ``(description, posting_url, extracted_salary)``."""
    if not isinstance(payload, dict):
        return "", None, None

    posting_url = str(payload.get("postingUrl") or "").strip() or None
    job_ad = payload.get("jobAd") if isinstance(payload.get("jobAd"), dict) else {}
    sections = job_ad.get("sections") if isinstance(job_ad.get("sections"), dict) else {}

    parts: list[str] = []
    for key in _SMARTRECRUITERS_SECTION_KEYS:
        sec = sections.get(key)
        if not isinstance(sec, dict):
            continue
        heading = _collapse_ws(str(sec.get("title") or ""))
        body = _strip_html(sec.get("text"))
        if heading and body:
            parts.append(f"{heading}: {body}")
        elif body:
            parts.append(body)

    description = "\n\n".join(parts)
    extracted_salary = _extract_salary(description)
    return description, posting_url, extracted_salary


def fetch_company_board(
    provider: str,
    slug: str,
    *,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
    session: Any = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Fetch and parse a single ATS public board JSON API without raising."""
    prov = (provider or "").strip().lower()
    clean_slug = (slug or "").strip().strip("/")
    if not clean_slug:
        return [], [f"ATS ({prov or 'unknown'}) skipped: empty company slug."]

    if prov == "greenhouse":
        url = f"https://boards-api.greenhouse.io/v1/boards/{clean_slug}/jobs?content=true"
        parser = parse_greenhouse_response
    elif prov == "lever":
        url = f"https://api.lever.co/v0/postings/{clean_slug}?mode=json"
        parser = parse_lever_response
    elif prov == "ashby":
        url = f"https://api.ashbyhq.com/posting-api/job-board/{clean_slug}"
        parser = parse_ashby_response
    elif prov == "smartrecruiters":
        url = f"https://api.smartrecruiters.com/v1/companies/{clean_slug}/postings?limit=100"
        parser = parse_smartrecruiters_response
    else:
        return [], [f"Unsupported ATS provider '{provider}' for slug '{clean_slug}'."]

    if requests is None and session is None:
        return [], [f"ATS ({prov}:{clean_slug}) skipped: 'requests' package is not installed."]

    http_client = session if session is not None else requests
    try:
        response = http_client.get(url, headers=DEFAULT_HEADERS, timeout=timeout)
        if response.status_code != 200:
            return [], [f"ATS ({prov}:{clean_slug}) returned HTTP {response.status_code} for {url}"]
        payload = response.json()
        return parser(payload, clean_slug), []
    except Exception as exc:
        return [], [f"ATS ({prov}:{clean_slug}) fetch failed for {url}: {exc}"]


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


def _location_matches(
    job: dict[str, Any],
    *,
    is_remote_target: bool,
    has_target_terms: bool,
    full_phrases: list[str],
    city_terms: list[str],
    state_codes: list[str],
) -> bool:
    loc_raw = _collapse_ws(str(job.get("location_text") or ""))
    loc_lower = loc_raw.lower()
    work_mode = str(job.get("work_mode") or "Unknown")

    if is_remote_target:
        return work_mode in {"Remote", "Unknown"} or "remote" in loc_lower

    if not has_target_terms:
        return True
    if not loc_lower or loc_lower == "unknown":
        return True

    for phrase in full_phrases:
        if phrase in loc_lower:
            return True

    for term in city_terms:
        if re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", loc_lower):
            return True

    for code in state_codes:
        upper_code = code.upper()
        if re.search(rf",\s*{re.escape(code)}(?![a-z0-9])", loc_lower):
            return True
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(upper_code)}(?![A-Za-z0-9])", loc_raw):
            return True

    return False


def filter_ats_jobs_for_location(
    jobs: list[dict[str, Any]],
    target_roles: list[str],
    location: dict[str, Any],
) -> list[dict[str, Any]]:
    """Broad local pre-filter by target roles and target location compatibility."""
    if not jobs:
        return []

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

    loc_name = _collapse_ws(str((location or {}).get("name") or ""))
    search_terms = [
        _collapse_ws(str(term))
        for term in ((location or {}).get("search_terms") or [])
        if _collapse_ws(str(term))
    ]
    all_loc_inputs = [item for item in (loc_name, *search_terms) if item]
    is_remote_target = any("remote" in item.lower() for item in all_loc_inputs)

    full_phrases: list[str] = []
    city_terms: list[str] = []
    state_codes: list[str] = []

    if not is_remote_target:
        for item in all_loc_inputs:
            lowered = item.lower()
            if lowered not in full_phrases:
                full_phrases.append(lowered)
            for piece in re.split(r"[,;/()]+", item):
                token = _collapse_ws(piece).lower()
                if not token:
                    continue
                if len(token) == 2 and token.isalpha():
                    if token not in state_codes:
                        state_codes.append(token)
                    state_name = _US_STATES.get(token)
                    if state_name and state_name not in city_terms:
                        city_terms.append(state_name)
                elif len(token) >= 3:
                    if token not in city_terms:
                        city_terms.append(token)
                    state_abbr = _STATE_NAME_TO_CODE.get(token)
                    if state_abbr and state_abbr not in state_codes:
                        state_codes.append(state_abbr)

    has_target_terms = bool(full_phrases or city_terms or state_codes)

    return [
        job
        for job in jobs
        if _role_matches_title(str(job.get("title") or ""), role_specs)
        and _location_matches(
            job,
            is_remote_target=is_remote_target,
            has_target_terms=has_target_terms,
            full_phrases=full_phrases,
            city_terms=city_terms,
            state_codes=state_codes,
        )
    ]


def scrape_company_watchlists(
    watchlists: Optional[list[str]],
    location: dict[str, Any],
    target_roles: list[str],
    *,
    cache: Optional[dict[tuple[str, str], Any]] = None,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
    session: Any = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Fetch watched Greenhouse/Lever/Ashby/SmartRecruiters boards (cached per run) and pre-filter for a location.

    Never raises unhandled exceptions; always returns ``(jobs, warnings)``.
    """
    warnings: list[str] = []
    if not watchlists:
        return [], warnings

    try:
        parsed_targets: list[tuple[str, str]] = []
        seen_targets: set[tuple[str, str]] = set()
        for raw_entry in watchlists:
            text = str(raw_entry or "").strip()
            if not text:
                continue
            parsed = parse_watchlist_entry(text)
            if parsed is None:
                warnings.append(f"Unrecognized company watchlist entry skipped: '{text}'")
                continue
            if parsed not in seen_targets:
                seen_targets.add(parsed)
                parsed_targets.append(parsed)

        if not parsed_targets:
            return [], warnings

        active_cache = cache if cache is not None else {}
        combined_jobs: list[dict[str, Any]] = []
        uncached_count = 0

        for provider, slug in parsed_targets:
            cache_key = (provider, slug)
            if cache_key in active_cache:
                company_jobs = active_cache[cache_key]
            else:
                if uncached_count > 0 and session is None:
                    time.sleep(random.uniform(0.5, 1.0))
                uncached_count += 1
                company_jobs, fetch_warnings = fetch_company_board(
                    provider,
                    slug,
                    timeout=timeout,
                    session=session,
                )
                warnings.extend(fetch_warnings)
                active_cache[cache_key] = company_jobs
            combined_jobs.extend(company_jobs)

        filtered = filter_ats_jobs_for_location(combined_jobs, target_roles, location)
        deduped: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for job in filtered:
            norm_url = str(job.get("url") or "").strip().rstrip("/")
            if norm_url and norm_url not in seen_urls:
                seen_urls.add(norm_url)
                deduped.append(dict(job))

        # Fetch SmartRecruiters posting details only for pre-filtered matches (capped per call).
        detail_fetches_made = 0
        http_client = session if session is not None else requests
        for job in deduped:
            detail_ref = str(job.pop("_detail_ref", None) or "").strip()
            if (
                job.get("source_board") != "smartrecruiters"
                or not detail_ref
                or _collapse_ws(str(job.get("description") or ""))
            ):
                continue

            detail_cache_key = ("smartrecruiters_detail", detail_ref)
            if detail_cache_key in active_cache:
                detail_data = active_cache[detail_cache_key]
            else:
                if detail_fetches_made >= _SMARTRECRUITERS_DETAIL_CAP:
                    continue
                if http_client is None:
                    warnings.append(
                        "ATS (smartrecruiters) detail fetch skipped: 'requests' package is not installed."
                    )
                    break
                if detail_fetches_made > 0 and session is None:
                    time.sleep(random.uniform(0.3, 0.6))
                detail_fetches_made += 1
                try:
                    resp = http_client.get(detail_ref, headers=DEFAULT_HEADERS, timeout=timeout)
                    if resp.status_code != 200:
                        warnings.append(
                            f"ATS (smartrecruiters) detail HTTP {resp.status_code} for {detail_ref}"
                        )
                        active_cache[detail_cache_key] = ("", None, None)
                        continue
                    detail_data = parse_smartrecruiters_detail(resp.json())
                    active_cache[detail_cache_key] = detail_data
                except Exception as exc:
                    warnings.append(
                        f"ATS (smartrecruiters) detail fetch failed for {detail_ref}: {exc}"
                    )
                    active_cache[detail_cache_key] = ("", None, None)
                    continue

            desc, posting_url, extracted_salary = detail_data
            if desc:
                job["description"] = desc
            if posting_url:
                job["url"] = posting_url
            if extracted_salary:
                job["extracted_salary"] = extracted_salary
            if job.get("work_mode") == "Unknown" and desc:
                job["work_mode"] = _infer_work_mode(
                    location_text=job.get("location_text"),
                    title=job.get("title"),
                    description=desc,
                )

        return deduped, warnings
    except Exception as exc:
        warnings.append(f"ATS watchlist scrape failed: {exc}")
        return [], warnings
