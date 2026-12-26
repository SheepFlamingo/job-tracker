"""Best-effort requests + BeautifulSoup scraper for regional Built In job boards."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import random
import re
import time
from typing import Any, Iterable, Optional
from urllib.parse import quote_plus, urljoin, urlparse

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
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

SALARY_RE = re.compile(
    r"\$\s?\d[\d,]*(?:\.\d+)?\s*[kK]?(?:\s*[-–—to]+\s*\$?\s*\d[\d,]*(?:\.\d+)?\s*[kK]?)?"
    r"(?:\s*(?:/\s*(?:yr|year|hr|hour)|per\s+(?:year|hour)|annually|hourly))?"
    r"|\b\d{2,3}\s*[kK]\s*[-–—]\s*\d{2,3}\s*[kK](?:\s*(?:annually|/yr|per\s+year))?",
    re.IGNORECASE,
)

RELATIVE_POSTED_RE = re.compile(
    r"(?i)\b(?:reposted\s+)?(?:(?P<num>\d+)\+?\s*(?P<unit>minute|min|hour|hr|day|week|wk|month|mo)s?\s+ago"
    r"|(?P<word>just\s+now|today|yesterday))\b"
)


def parse_relative_posted_at(
    text: str,
    now_utc: Optional[datetime] = None,
) -> Optional[str]:
    """Parse Built In relative posted strings ('3 Days Ago', 'Yesterday', '6 Hours Ago') into UTC ISO-8601."""
    if not text:
        return None
    match = RELATIVE_POSTED_RE.search(text)
    if not match:
        return None

    now = (
        datetime.now(timezone.utc)
        if now_utc is None
        else (now_utc.replace(tzinfo=timezone.utc) if now_utc.tzinfo is None else now_utc.astimezone(timezone.utc))
    )

    word = (match.group("word") or "").strip().lower()
    if word:
        if "yesterday" in word:
            dt = now - timedelta(days=1)
        else:
            dt = now
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    num = int(match.group("num"))
    unit = (match.group("unit") or "").lower()
    if unit in {"minute", "min"}:
        delta = timedelta(minutes=num)
    elif unit in {"hour", "hr"}:
        delta = timedelta(hours=num)
    elif unit == "day":
        delta = timedelta(days=num)
    elif unit in {"week", "wk"}:
        delta = timedelta(days=num * 7)
    elif unit in {"month", "mo"}:
        delta = timedelta(days=num * 30)
    else:
        return None

    return (now - delta).strftime("%Y-%m-%dT%H:%M:%SZ")


def _collapse_ws(text: Optional[str]) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def _infer_work_mode(*texts: Optional[str]) -> str:
    combined = " ".join(_collapse_ws(t) for t in texts if t).lower()
    if not combined:
        return "Unknown"
    if "hybrid" in combined:
        return "Hybrid"
    if "remote" in combined or "work from home" in combined or "wfh" in combined:
        return "Remote"
    if any(
        token in combined
        for token in (
            "in office",
            "in-office",
            "onsite",
            "on-site",
            "on site",
            "in person",
            "in-person",
        )
    ):
        return "Onsite"
    return "Unknown"


def _extract_salary(text: str) -> Optional[str]:
    if not text:
        return None
    match = SALARY_RE.search(text)
    if not match:
        return None
    return _collapse_ws(match.group(0))


def _sanitize_slug(builtin_slug: str) -> str:
    slug = (builtin_slug or "").strip()
    if not slug:
        return ""
    if "://" in slug:
        parsed = urlparse(slug)
        slug = parsed.netloc or parsed.path
    return slug.strip().strip("/").lower()


def _parse_json_ld_jobs(
    soup: Any,
    base_url: str,
    default_location: str,
) -> list[dict[str, Any]]:
    """Extract jobs from embedded JSON-LD JobPosting scripts when available."""
    results: list[dict[str, Any]] = []
    scripts = soup.find_all("script", attrs={"type": "application/ld+json"})

    def _walk(node: Any) -> Iterable[dict[str, Any]]:
        if isinstance(node, list):
            for item in node:
                yield from _walk(item)
        elif isinstance(node, dict):
            node_type = node.get("@type")
            if node_type == "JobPosting" or (
                isinstance(node_type, list) and "JobPosting" in node_type
            ):
                yield node
            for key in ("@graph", "itemListElement", "item"):
                if key in node:
                    yield from _walk(node[key])

    for script in scripts:
        raw_text = script.string or script.get_text() or ""
        raw_text = raw_text.strip()
        if not raw_text:
            continue
        try:
            payload = json.loads(raw_text)
        except (ValueError, TypeError):
            continue

        for item in _walk(payload):
            title = _collapse_ws(str(item.get("title") or ""))
            if not title:
                continue

            org = item.get("hiringOrganization")
            if isinstance(org, dict):
                company = _collapse_ws(str(org.get("name") or ""))
            elif isinstance(org, str):
                company = _collapse_ws(org)
            else:
                company = ""
            if not company:
                company = "Unknown Company"

            raw_url = str(item.get("url") or item.get("@id") or "").strip()
            job_url = urljoin(base_url, raw_url) if raw_url else ""
            if not job_url:
                continue

            loc_parts: list[str] = []
            job_loc = item.get("jobLocation")
            loc_entries = job_loc if isinstance(job_loc, list) else ([job_loc] if job_loc else [])
            for loc in loc_entries:
                if isinstance(loc, dict):
                    addr = loc.get("address")
                    if isinstance(addr, dict):
                        city = _collapse_ws(str(addr.get("addressLocality") or ""))
                        region = _collapse_ws(str(addr.get("addressRegion") or ""))
                        parts = [p for p in (city, region) if p]
                        if parts:
                            loc_parts.append(", ".join(parts))
                    elif isinstance(addr, str) and addr.strip():
                        loc_parts.append(_collapse_ws(addr))
            location_text = "; ".join(loc_parts) or default_location

            loc_type = str(item.get("jobLocationType") or "")
            raw_desc = str(item.get("description") or "")
            if "<" in raw_desc and ">" in raw_desc and BeautifulSoup is not None:
                description = _collapse_ws(
                    BeautifulSoup(raw_desc, "html.parser").get_text(" ", strip=True)
                )
            else:
                description = _collapse_ws(raw_desc)

            work_mode = _infer_work_mode(loc_type, location_text, title)

            salary_text: Optional[str] = None
            base_salary = item.get("baseSalary")
            if isinstance(base_salary, dict):
                val = base_salary.get("value")
                if isinstance(val, dict):
                    min_val = val.get("minValue")
                    max_val = val.get("maxValue")
                    if min_val is not None and max_val is not None:
                        def _fmt(v: Any) -> str:
                            if isinstance(v, float) and v.is_integer():
                                return f"{int(v):,}"
                            if isinstance(v, (int, float)):
                                return f"{v:,}"
                            return str(v)

                        salary_text = f"${_fmt(min_val)} - ${_fmt(max_val)}"
                    elif val.get("value") is not None:
                        raw_v = val.get("value")
                        if isinstance(raw_v, float) and raw_v.is_integer():
                            salary_text = f"${int(raw_v):,}"
                        elif isinstance(raw_v, (int, float)):
                            salary_text = f"${raw_v:,}"
                        else:
                            salary_text = f"${raw_v}"
            if not salary_text:
                salary_text = _extract_salary(description)

            posted_raw = _collapse_ws(str(item.get("datePosted") or ""))
            posted_at: Optional[str] = None
            if posted_raw:
                if len(posted_raw) == 10 and posted_raw[4:5] == "-" and posted_raw[7:8] == "-":
                    posted_at = f"{posted_raw}T00:00:00Z"
                else:
                    posted_at = posted_raw

            results.append(
                {
                    "title": title,
                    "company": company,
                    "url": job_url,
                    "location_text": location_text,
                    "work_mode": work_mode,
                    "source_board": "builtin",
                    "description": description,
                    "posted_at": posted_at,
                    "extracted_salary": salary_text,
                }
            )

    return results


def parse_builtin_html(
    html: str,
    base_url: str,
    default_location: str = "",
) -> list[dict[str, Any]]:
    """Parse Built In job cards from HTML into normalized raw job dicts."""
    if not html or BeautifulSoup is None:
        return []

    soup = BeautifulSoup(html, "html.parser")
    jobs: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    # 1. Try JSON-LD JobPosting entries first (cleanest structured metadata)
    for job in _parse_json_ld_jobs(soup, base_url, default_location):
        norm = job["url"].rstrip("/")
        if norm and norm not in seen_urls:
            seen_urls.add(norm)
            jobs.append(job)

    # 2. Parse HTML job card containers
    cards = soup.select(
        '[data-id="job-card"], '
        'article[data-id*="job"], '
        'div[class*="job-card"], '
        'div[class*="job-bounded-responsive"], '
        'article[class*="job"]'
    )

    card_pairs: list[tuple[Any, Any]] = []
    if cards:
        for card in cards:
            title_link = (
                card.select_one('a[data-id="job-card-title"]')
                or card.select_one('h2 a[href*="/job/"]')
                or card.select_one('h3 a[href*="/job/"]')
                or card.select_one('a[href*="/job/"]')
            )
            if title_link is not None:
                card_pairs.append((card, title_link))
    else:
        # Fallback: inspect every anchor tag pointing to a /job/ page directly
        for link in soup.select('a[data-id="job-card-title"], a[href*="/job/"]'):
            parent = link.find_parent(["article", "li", "div"]) or link
            card_pairs.append((parent, link))

    for card, title_link in card_pairs:

        title = _collapse_ws(title_link.get_text(" ", strip=True))
        href = (title_link.get("href") or "").strip()
        if not title or not href:
            continue

        job_url = urljoin(base_url, href)
        norm_url = job_url.rstrip("/")
        if norm_url in seen_urls:
            continue

        company_el = (
            card.select_one('a[data-id="company-title"]')
            or card.select_one('[data-id="company-title"]')
            or card.select_one('[class*="company-title"]')
            or card.select_one('[class*="company-name"]')
            or card.select_one('a[href*="/company/"]')
        )
        company = _collapse_ws(company_el.get_text(" ", strip=True)) if company_el else ""
        if not company:
            company = "Unknown Company"

        loc_el = (
            card.select_one('[data-id="job-card-location"]')
            or card.select_one('[class*="location"]')
        )
        location_text = (
            _collapse_ws(loc_el.get_text(" ", strip=True)) if loc_el else default_location
        )

        card_text = _collapse_ws(card.get_text(" ", strip=True))

        badge_texts = [
            _collapse_ws(el.get_text(" ", strip=True))
            for el in card.select('[class*="badge"], [class*="work-mode"], [class*="remote"], [class*="hybrid"], span')
        ]
        work_mode = _infer_work_mode(location_text, title, " ".join(badge_texts[:10]))

        salary_el = card.select_one('[class*="salary"], [class*="compensation"]')
        salary_raw = _collapse_ws(salary_el.get_text(" ", strip=True)) if salary_el else card_text
        extracted_salary = _extract_salary(salary_raw)

        time_el = card.find("time")
        posted_at: Optional[str] = None
        if time_el is not None:
            dt_attr = _collapse_ws(str(time_el.get("datetime") or ""))
            if dt_attr:
                if len(dt_attr) == 10 and dt_attr[4:5] == "-" and dt_attr[7:8] == "-":
                    posted_at = f"{dt_attr}T00:00:00Z"
                else:
                    posted_at = dt_attr
        if not posted_at:
            posted_at = parse_relative_posted_at(card_text)

        desc_el = card.select_one('[class*="description"], [class*="summary"], p')
        description = (
            _collapse_ws(desc_el.get_text(" ", strip=True))
            if desc_el is not None
            else card_text
        )

        seen_urls.add(norm_url)
        jobs.append(
            {
                "title": title,
                "company": company,
                "url": job_url,
                "location_text": location_text or default_location,
                "work_mode": work_mode,
                "source_board": "builtin",
                "description": description,
                "posted_at": posted_at,
                "extracted_salary": extracted_salary,
            }
        )

    return jobs


def scrape_builtin(
    builtin_slug: Optional[str],
    target_roles: Optional[list[str]] = None,
    location_name: str = "",
    *,
    max_requests: int = 2,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
    session: Any = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Best-effort first-page scrape of a regional Built In site.

    Never raises unhandled exceptions; always returns ``(jobs, warnings)``.
    """
    warnings: list[str] = []
    jobs: list[dict[str, Any]] = []

    slug = _sanitize_slug(builtin_slug or "")
    if not slug:
        return jobs, warnings

    if requests is None and session is None:
        warnings.append(f"Built In ({slug}) skipped: 'requests' package is not installed.")
        return jobs, warnings

    if BeautifulSoup is None:
        warnings.append(f"Built In ({slug}) skipped: 'beautifulsoup4' package is not installed.")
        return jobs, warnings

    base_url = f"https://{slug}"
    cleaned_roles = [r.strip() for r in (target_roles or []) if str(r).strip()]
    if cleaned_roles:
        candidate_urls = [
            f"{base_url}/jobs?search={quote_plus(role)}"
            for role in cleaned_roles[: max(1, max_requests)]
        ]
    else:
        candidate_urls = [f"{base_url}/jobs"]

    urls_to_fetch = candidate_urls[: max(1, max_requests)]
    http_client = session if session is not None else requests
    seen_urls: set[str] = set()

    for idx, req_url in enumerate(urls_to_fetch):
        if idx > 0:
            time.sleep(random.uniform(1.0, 1.5))

        try:
            response = http_client.get(
                req_url,
                headers=DEFAULT_HEADERS,
                timeout=timeout,
            )
            if response.status_code != 200:
                warnings.append(
                    f"Built In ({slug}) returned HTTP {response.status_code} for {req_url}"
                )
                continue

            parsed = parse_builtin_html(
                response.text,
                base_url=base_url,
                default_location=location_name,
            )
            for item in parsed:
                norm = item["url"].rstrip("/")
                if norm and norm not in seen_urls:
                    seen_urls.add(norm)
                    jobs.append(item)
        except Exception as exc:
            warnings.append(f"Built In ({slug}) scrape failed for {req_url}: {exc}")

    return jobs, warnings
