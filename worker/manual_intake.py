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

REQUEST_TIMEOUT_SECONDS = 10
MIN_DESCRIPTION_CHARS = 80
MAX_REDIRECTS = 5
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


def _infer_work_mode(
    primary: Optional[str] = None,
    *,
    location_text: Optional[str] = None,
    title: Optional[str] = None,
    description: Optional[str] = None,
) -> str:
    direct = _collapse_ws(primary).lower()
    if direct:
        if "hybrid" in direct:
            return "Hybrid"
        if "remote" in direct or "telecommute" in direct or "work from home" in direct:
            return "Remote"
        if any(tok in direct for tok in ("onsite", "on-site", "on site", "in-office", "in office")):
            return "Onsite"

    loc_title = f"{_collapse_ws(location_text)} {_collapse_ws(title)}".lower()
    if "hybrid" in loc_title:
        return "Hybrid"
    if "remote" in loc_title or "work from home" in loc_title or "wfh" in loc_title:
        return "Remote"
    if any(tok in loc_title for tok in ("onsite", "on-site", "on site", "in-office", "in office")):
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


def _is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_unspecified
        or ip.is_multicast
        or ip.is_reserved
    )


def _validate_public_http_url(url: str, *, resolve_dns: bool = True) -> str:
    """Validate that ``url`` is an http/https URL pointing to a public host (SSRF guard)."""
    raw = (url or "").strip()
    if not raw:
        raise ValueError("URL must not be empty.")

    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise ValueError("URL must start with http:// or https://.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("URL must include a valid hostname.")

    if (
        hostname == "localhost"
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
    ):
        raise ValueError(f"Access to internal or local host '{hostname}' is not allowed.")

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_disallowed_ip(literal_ip):
            raise ValueError(f"Access to non-public IP address '{hostname}' is not allowed.")
        return raw

    if resolve_dns:
        port = parsed.port or (443 if scheme == "https" else 80)
        try:
            infos = socket.getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)
        except socket.gaierror as exc:
            raise ValueError(f"Could not resolve hostname '{hostname}': {exc}") from exc

        if not infos:
            raise ValueError(f"Could not resolve hostname '{hostname}'.")

        for info in infos:
            sockaddr = info[4]
            if not sockaddr:
                continue
            addr_str = str(sockaddr[0]).split("%", 1)[0]
            try:
                resolved_ip = ipaddress.ip_address(addr_str)
            except ValueError:
                continue
            if _is_disallowed_ip(resolved_ip):
                raise ValueError(
                    f"Hostname '{hostname}' resolves to a non-public IP address ({addr_str})."
                )

    return raw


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
    safe_url = _validate_public_http_url(url, resolve_dns=resolve_dns)

    if requests is None and session is None:
        raise RuntimeError(
            "The 'requests' package is not installed. Please paste the job description manually."
        )

    http_client = session if session is not None else requests
    try:
        if session is not None:
            response = http_client.get(safe_url, headers=DEFAULT_HEADERS, timeout=timeout)
        else:
            current_url = safe_url
            response = None
            for _ in range(MAX_REDIRECTS + 1):
                response = http_client.get(
                    current_url,
                    headers=DEFAULT_HEADERS,
                    timeout=timeout,
                    allow_redirects=False,
                )
                if response.status_code in {301, 302, 303, 307, 308}:
                    location_hdr = response.headers.get("Location")
                    if not location_hdr:
                        break
                    next_url = urljoin(current_url, location_hdr)
                    current_url = _validate_public_http_url(next_url, resolve_dns=True)
                    continue
                break
            assert response is not None
    except ValueError:
        raise
    except Exception as exc:
        raise RuntimeError(
            f"Could not fetch job posting URL ({exc}). Please paste the job description manually."
        ) from exc

    if response.status_code != 200:
        raise RuntimeError(
            f"The job page returned HTTP {response.status_code} and may block automated access. "
            "Please paste the job description manually."
        )

    final_url = str(getattr(response, "url", None) or safe_url)
    parsed = parse_job_html(getattr(response, "text", "") or "", final_url)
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
    provider = (os.getenv("LLM_PROVIDER") or sas.DEFAULT_LLM_PROVIDER).strip().lower()
    if provider not in sas.VALID_LLM_PROVIDERS:
        raise RuntimeError(
            f"Unsupported LLM_PROVIDER={provider!r}. Choose one of: {', '.join(sas.VALID_LLM_PROVIDERS)}"
        )

    base_url, model, api_key = sas.resolve_llm_settings(provider)

    try:
        if provider == "ollama":
            try:
                num_ctx = max(4096, int(os.getenv("LOCAL_LLM_CTX", str(sas.DEFAULT_LOCAL_LLM_CTX))))
            except ValueError:
                num_ctx = sas.DEFAULT_LOCAL_LLM_CTX
            think = (os.getenv("LOCAL_LLM_THINK") or "false").strip().lower() in {
                "1",
                "true",
                "yes",
            }
            return sas.score_job_with_ollama(
                job=job,
                location=location,
                config=config,
                resume_text=resume_text,
                base_url=base_url,
                model=model,
                num_ctx=num_ctx,
                think=think,
            )

        if provider == "openai":
            return sas.score_job_with_openai_compat(
                job=job,
                location=location,
                config=config,
                resume_text=resume_text,
                base_url=base_url,
                model=model,
                api_key=api_key,
            )

        if sas.genai is None:
            raise RuntimeError(
                "google-genai is not installed. Install worker dependencies with: "
                "pip install -r worker/requirements.txt"
            )
        gemini_api_key = sas._resolve_gemini_api_key()
        client = sas.genai.Client(api_key=gemini_api_key)
        gemini_model = (
            os.getenv("GEMINI_MODEL") or sas.DEFAULT_GEMINI_MODEL
        ).strip() or sas.DEFAULT_GEMINI_MODEL
        raw_fallbacks = os.getenv("GEMINI_FALLBACK_MODELS")
        fallbacks = sas._parse_csv_list(raw_fallbacks) if raw_fallbacks is not None else None
        model_chain = sas.build_model_chain(gemini_model, fallbacks)
        score_result, _model_used = sas.score_job_with_fallback(
            job=job,
            location=location,
            config=config,
            resume_text=resume_text,
            client=client,
            models=model_chain,
        )
        return score_result
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"LLM scoring failed ({provider}): {exc}") from exc
