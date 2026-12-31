"""Manual job URL intake & single-job scoring helper (shared by backend and worker)."""

from __future__ import annotations

from datetime import datetime, timezone
import html
import ipaddress
import json
import os
import re
import socket
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]

try:
    from bs4 import BeautifulSoup
except ImportError:  # pragma: no cover
    BeautifulSoup = None  # type: ignore[assignment]

if __package__:
    from ._common import (
        DEFAULT_HTML_HEADERS as DEFAULT_HEADERS,
        REQUEST_TIMEOUT_SECONDS,
        collapse_ws as _collapse_ws,
        extract_salary as _extract_salary,
        is_disallowed_ip as _is_disallowed_ip,
        make_pinned_http_session,
        normalize_iso_utc as _normalize_iso_utc,
        normalize_work_mode as _infer_work_mode,
        read_response_capped,
        strip_html as _strip_html,
        validate_public_http_url as _validate_public_http_url_with_ips,
    )
else:
    from _common import (  # type: ignore[no-redef]
        DEFAULT_HTML_HEADERS as DEFAULT_HEADERS,
        REQUEST_TIMEOUT_SECONDS,
        collapse_ws as _collapse_ws,
        extract_salary as _extract_salary,
        is_disallowed_ip as _is_disallowed_ip,
        make_pinned_http_session,
        normalize_iso_utc as _normalize_iso_utc,
        normalize_work_mode as _infer_work_mode,
        read_response_capped,
        strip_html as _strip_html,
        validate_public_http_url as _validate_public_http_url_with_ips,
    )

MIN_DESCRIPTION_CHARS = 80
MAX_REDIRECTS = 5
MAX_MANUAL_FETCH_BYTES = 2 * 1024 * 1024


def _validate_public_http_url(url: str, *, resolve_dns: bool = True) -> str:
    """Validate that ``url`` is an http/https URL pointing to a public host (SSRF guard)."""
    canonical, _ips = _validate_public_http_url_with_ips(url, resolve_dns=resolve_dns)
    return canonical


def _is_job_posting_type(raw_type: Any) -> bool:
    if isinstance(raw_type, str):
        return raw_type.strip().lower() == "jobposting"
    if isinstance(raw_type, list):
        return any(str(t).strip().lower() == "jobposting" for t in raw_type)
    return False


def _find_job_posting_ld(obj: Any) -> Optional[dict[str, Any]]:
    if isinstance(obj, dict):
        if _is_job_posting_type(obj.get("@type")):
            return obj
        graph = obj.get("@graph")
        if isinstance(graph, list):
            return _find_job_posting_ld(graph)
        return None
    if isinstance(obj, list):
        for entry in obj:
            found = _find_job_posting_ld(entry)
            if found is not None:
                return found
    return None


def _format_num(value: Any) -> str:
    num = float(value)
    if num.is_integer():
        return f"{int(num):,}"
    return f"{num:,.2f}"


def _format_ld_salary(base_salary: Any) -> Optional[str]:
    if base_salary is None:
        return None
    if isinstance(base_salary, (int, float)) and not isinstance(base_salary, bool):
        try:
            return f"${_format_num(base_salary)}"
        except (TypeError, ValueError):
            return None
    if isinstance(base_salary, str):
        return _collapse_ws(base_salary) or None
    if not isinstance(base_salary, dict):
        return None

    currency = str(base_salary.get("currency") or "USD").strip().upper()
    prefix = "$" if currency in {"", "USD"} else f"{currency} "
    value = base_salary.get("value")
    unit = ""
    amount = ""

    if isinstance(value, dict):
        min_v = value.get("minValue")
        max_v = value.get("maxValue")
        single_v = value.get("value")
        unit_raw = _collapse_ws(str(value.get("unitText") or "")).lower()
        if "hour" in unit_raw:
            unit = "/hr"
        elif "year" in unit_raw or "annual" in unit_raw:
            unit = "/yr"
        elif "month" in unit_raw:
            unit = "/mo"
        elif "week" in unit_raw:
            unit = "/wk"
        elif "day" in unit_raw:
            unit = "/day"

        has_min = min_v is not None and not isinstance(min_v, bool)
        has_max = max_v is not None and not isinstance(max_v, bool)
        try:
            if has_min and has_max:
                amount = f"{prefix}{_format_num(min_v)} - {prefix}{_format_num(max_v)}"
            elif has_min:
                amount = f"{prefix}{_format_num(min_v)}"
            elif has_max:
                amount = f"{prefix}{_format_num(max_v)}"
            elif single_v is not None and not isinstance(single_v, bool):
                if isinstance(single_v, str) and not re.match(r"^\s*\d+(?:\.\d+)?\s*$", single_v):
                    amount = _collapse_ws(single_v)
                else:
                    amount = f"{prefix}{_format_num(single_v)}"
        except (TypeError, ValueError):
            amount = ""
    elif value is not None and not isinstance(value, bool):
        if isinstance(value, str):
            amount = _collapse_ws(value)
        else:
            try:
                amount = f"{prefix}{_format_num(value)}"
            except (TypeError, ValueError):
                amount = ""

    if not amount:
        return None
    return f"{amount}{unit}"


def _extract_ld_location(job_location: Any) -> str:
    items = job_location if isinstance(job_location, list) else [job_location]
    parts: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not item:
            continue
        if isinstance(item, str):
            text = _collapse_ws(item)
        elif isinstance(item, dict):
            addr = item.get("address")
            if isinstance(addr, str):
                text = _collapse_ws(addr)
            elif isinstance(addr, dict):
                country = addr.get("addressCountry")
                if isinstance(country, dict):
                    country = country.get("name")
                loc_pieces = [
                    _collapse_ws(str(addr.get("addressLocality") or "")),
                    _collapse_ws(str(addr.get("addressRegion") or "")),
                    _collapse_ws(str(country or "")),
                ]
                text = ", ".join(p for p in loc_pieces if p)
            else:
                text = _collapse_ws(str(item.get("name") or ""))
        else:
            text = ""
        if text and text.lower() not in seen:
            seen.add(text.lower())
            parts.append(text)
    return "; ".join(parts)


def parse_job_html(html_text: str, url: str) -> dict[str, Any]:
    """Extract normalized job fields from HTML using JSON-LD ``JobPosting`` then OpenGraph/DOM fallback."""
    if BeautifulSoup is None:
        raise RuntimeError("'beautifulsoup4' is required to parse job posting HTML.")

    soup = BeautifulSoup(html_text or "", "html.parser")

    title = ""
    company = ""
    description = ""
    location_text = ""
    work_mode = "Unknown"
    extracted_salary: Optional[str] = None
    posted_at: Optional[str] = None

    # 1. Try JSON-LD JobPosting BEFORE stripping <script> tags
    ld_posting: Optional[dict[str, Any]] = None
    for script_tag in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw_json = script_tag.string or script_tag.get_text() or ""
        raw_json = raw_json.strip()
        if not raw_json:
            continue
        try:
            data = json.loads(raw_json)
        except (ValueError, TypeError):
            continue
        found = _find_job_posting_ld(data)
        if found is not None:
            ld_posting = found
            break

    if ld_posting is not None:
        title = _collapse_ws(str(ld_posting.get("title") or ""))
        org = ld_posting.get("hiringOrganization")
        if isinstance(org, dict):
            company = _collapse_ws(str(org.get("name") or ""))
        elif isinstance(org, str):
            company = _collapse_ws(org)
        description = _strip_html(ld_posting.get("description"))
        location_text = _extract_ld_location(ld_posting.get("jobLocation"))
        loc_type = str(ld_posting.get("jobLocationType") or "").strip().upper()
        if loc_type == "TELECOMMUTE":
            work_mode = "Remote"
        extracted_salary = _format_ld_salary(ld_posting.get("baseSalary"))
        posted_at = _normalize_iso_utc(ld_posting.get("datePosted"))

    # 2. Metadata fallbacks (OpenGraph / <title> / <h1>)
    if not title:
        og_title = soup.find("meta", attrs={"property": "og:title"}) or soup.find(
            "meta", attrs={"name": "twitter:title"}
        )
        if og_title and og_title.get("content"):
            title = _collapse_ws(str(og_title["content"]))
    if not title and soup.title and soup.title.string:
        title = _collapse_ws(soup.title.string)
    if not title:
        h1 = soup.find("h1")
        if h1:
            title = _collapse_ws(h1.get_text(" ", strip=True))

    if not company:
        og_site = soup.find("meta", attrs={"property": "og:site_name"})
        if og_site and og_site.get("content"):
            company = _collapse_ws(str(og_site["content"]))

    # 3. DOM text fallback if JSON-LD description was missing/empty
    if not description:
        for tag in soup.find_all(["script", "style", "nav", "footer", "header", "noscript", "svg"]):
            tag.decompose()
        container = soup.find("main") or soup.find("article") or soup.body or soup
        description = _collapse_ws(container.get_text(" ", strip=True))

    if work_mode == "Unknown":
        work_mode = _infer_work_mode(
            location_text=location_text,
            title=title,
            description=description,
        )

    if not extracted_salary:
        extracted_salary = _extract_salary(description)

    return {
        "title": title,
        "company": company or "Unknown Company",
        "url": url,
        "location_text": location_text,
        "work_mode": work_mode,
        "source_board": "manual",
        "description": description,
        "posted_at": posted_at,
        "extracted_salary": extracted_salary,
    }


def fetch_job_from_url(
    url: str,
    *,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
    session: Any = None,
) -> dict[str, Any]:
    """Fetch and parse a public job posting URL with SSRF protection.

    Raises ``ValueError`` for invalid/non-public URLs and ``RuntimeError`` when
    the page cannot be fetched or yields insufficient description text.
    """
    resolve_dns = session is None
    safe_url, approved_ips = _validate_public_http_url_with_ips(url, resolve_dns=resolve_dns)

    if requests is None and session is None:
        raise RuntimeError(
            "The 'requests' package is not installed. Please paste the job description manually."
        )

    body_text = ""
    final_url = safe_url
    try:
        if session is not None:
            response = session.get(safe_url, headers=DEFAULT_HEADERS, timeout=timeout)
            if response.status_code != 200:
                raise RuntimeError(
                    f"The job page returned HTTP {response.status_code} and may block automated access. "
                    "Please paste the job description manually."
                )
            final_url = str(getattr(response, "url", None) or safe_url)
            body_text = getattr(response, "text", "") or ""
        else:
            current_url = safe_url
            current_ips = approved_ips
            response = None
            for _ in range(MAX_REDIRECTS + 1):
                parsed_cur = urlparse(current_url)
                host_cur = (parsed_cur.hostname or "").strip().lower().rstrip(".")
                pinned_ip = current_ips[0] if current_ips else None
                pinned_sess = make_pinned_http_session(host_cur, pinned_ip)
                try:
                    response = pinned_sess.get(
                        current_url,
                        headers=DEFAULT_HEADERS,
                        timeout=timeout,
                        allow_redirects=False,
                        stream=True,
                    )
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location_hdr = response.headers.get("Location")
                        response.close()
                        if not location_hdr:
                            break
                        next_url = urljoin(current_url, location_hdr)
                        current_url, current_ips = _validate_public_http_url_with_ips(
                            next_url, resolve_dns=True
                        )
                        continue
                    if response.status_code != 200:
                        status_code = response.status_code
                        response.close()
                        raise RuntimeError(
                            f"The job page returned HTTP {status_code} and may block automated access. "
                            "Please paste the job description manually."
                        )
                    final_url = str(getattr(response, "url", None) or current_url)
                    body_text = read_response_capped(response, MAX_MANUAL_FETCH_BYTES)
                    response.close()
                    break
                finally:
                    if pinned_sess is not None:
                        pinned_sess.close()
            if response is None:
                raise RuntimeError("Could not fetch job posting URL. Please paste it manually.")
    except (ValueError, RuntimeError):
        raise
    except Exception as exc:
        raise RuntimeError(
            f"Could not fetch job posting URL ({exc}). Please paste the job description manually."
        ) from exc

    parsed = parse_job_html(body_text, final_url)
    non_ws_len = len(re.sub(r"\s+", "", parsed.get("description") or ""))
    if non_ws_len < MIN_DESCRIPTION_CHARS:
        raise RuntimeError(
            "Could not extract enough job description text from this page (it may require JavaScript "
            "or login). Please paste the job description manually."
        )
    return parsed


def score_single_job(
    job: dict[str, Any],
    location: dict[str, Any],
    config: dict[str, Any],
    resume_text: str,
) -> Any:
    """Score a single job dict using the configured Stage 2 LLM provider."""
    if __package__:
        from . import scrape_and_score as sas
    else:
        import scrape_and_score as sas  # type: ignore[no-redef]

    sas._load_environment()
    return sas.score_job_with_provider(
        job=job,
        location=location,
        config=config,
        resume_text=resume_text,
    )
