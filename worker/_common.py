"""Shared stdlib helpers for JobTrack scrapers, manual intake, and notifications."""

from __future__ import annotations

from datetime import datetime, timezone
import html
import ipaddress
import math
import re
import socket
from typing import Any, Optional
from urllib.parse import urlparse

try:
    from bs4 import BeautifulSoup
except ImportError:  # pragma: no cover
    BeautifulSoup = None  # type: ignore[assignment]

try:
    import requests
    from requests.adapters import HTTPAdapter
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]
    HTTPAdapter = object  # type: ignore[assignment,misc]

REQUEST_TIMEOUT_SECONDS = 10
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_HTML_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
DEFAULT_JSON_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_ROLE_STOPWORDS = frozenset(
    {"of", "and", "the", "in", "for", "a", "an", "to", "with", "at", "on", "or"}
)

SALARY_FALLBACK_RE = re.compile(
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

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_NAT64_NET = ipaddress.ip_network("64:ff9b::/96")


def collapse_ws(text: Optional[str]) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def strip_html(raw: Any) -> str:
    """Unescape HTML entities first, then strip markup tags cleanly."""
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
    return collapse_ws(text)


def normalize_iso_utc(value: Any) -> Optional[str]:
    """Normalize ISO-8601 strings, dates, or Unix epoch sec/ms into UTC ISO-8601."""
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


def extract_salary(text: str) -> Optional[str]:
    if not text:
        return None
    match = SALARY_FALLBACK_RE.search(text)
    return collapse_ws(match.group(0)) if match else None


def _fmt_salary_num(value: Any) -> Optional[str]:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().replace(",", "").replace("$", "")
    if not text:
        return None
    try:
        num = float(text)
    except ValueError:
        return None
    if math.isnan(num) or math.isinf(num):
        return None
    if num.is_integer():
        return f"{int(num):,}"
    return f"{num:,.2f}"


def format_salary_range(
    min_val: Any,
    max_val: Any,
    *,
    currency: Any = "USD",
    interval: Any = "",
) -> Optional[str]:
    """Format a compensation range with currency prefix and interval suffix."""
    low = _fmt_salary_num(min_val)
    high = _fmt_salary_num(max_val)
    if not low and not high:
        return None

    curr = collapse_ws(str(currency or "USD")).upper()
    prefix = "$" if curr in {"", "USD"} else f"{curr} "
    if low and high and low != high:
        amount = f"{prefix}{low} - {prefix}{high}"
    else:
        amount = f"{prefix}{low or high}"

    iv = collapse_ws(str(interval or "")).lower()
    suffix = ""
    if iv in {"ph", "per hour", "hourly"} or "hour" in iv:
        suffix = "/hr"
    elif iv in {"pa", "per year", "yearly", "annually"} or "year" in iv or "annual" in iv:
        suffix = "/yr"
    elif iv in {"pm", "per month", "monthly"} or "month" in iv:
        suffix = "/mo"
    elif iv in {"pw", "per week", "weekly"} or "week" in iv:
        suffix = "/wk"
    elif iv in {"pd", "per day", "daily"} or "day" in iv:
        suffix = "/day"
    elif "bi-weekly" in iv or "biweekly" in iv:
        suffix = "/biweekly"
    return f"{amount}{suffix}"


def normalize_work_mode(
    primary: Any = None,
    *,
    is_remote: Any = None,
    location_text: Any = None,
    title: Any = None,
    description: Any = None,
) -> str:
    """Normalize work arrangement to Remote | Hybrid | Onsite | Unknown."""
    direct = collapse_ws(str(primary or "")).lower()
    if direct:
        if "hybrid" in direct:
            return "Hybrid"
        if any(tok in direct for tok in ("remote", "telecommute", "work from home", "wfh")):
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

    loc_title = f"{collapse_ws(str(location_text or ''))} {collapse_ws(str(title or ''))}".lower()
    if "hybrid" in loc_title:
        return "Hybrid"

    if is_remote is True or (
        isinstance(is_remote, str) and is_remote.strip().lower() in {"true", "1", "yes"}
    ):
        return "Remote"

    if any(tok in loc_title for tok in ("remote", "telecommute", "work from home", "wfh")):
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

    desc = collapse_ws(str(description or ""))
    if desc:
        if _DESC_HYBRID_RE.search(desc):
            return "Hybrid"
        if _DESC_REMOTE_RE.search(desc):
            return "Remote"
        if _DESC_ONSITE_RE.search(desc):
            return "Onsite"
    return "Unknown"


def is_http_url(url: Any) -> bool:
    """Return True only when url is a valid http:// or https:// URL with a non-empty host."""
    raw = str(url or "").strip()
    if not raw or "\\" in raw:
        return False
    try:
        parsed = urlparse(raw)
    except ValueError:
        return False
    return (parsed.scheme or "").lower() in {"http", "https"} and bool(
        (parsed.hostname or "").strip()
    )


def build_role_specs(target_roles: list[str]) -> list[tuple[str, list[str]]]:
    role_specs: list[tuple[str, list[str]]] = []
    for role in target_roles or []:
        cleaned = collapse_ws(str(role))
        if not cleaned:
            continue
        all_tokens = _TOKEN_RE.findall(cleaned.lower())
        sig_tokens = list(dict.fromkeys(tok for tok in all_tokens if tok not in _ROLE_STOPWORDS))
        if not sig_tokens:
            sig_tokens = list(dict.fromkeys(all_tokens))
        role_specs.append((cleaned.lower(), sig_tokens))
    return role_specs


def role_matches_title(title: str, role_specs: list[tuple[str, list[str]]]) -> bool:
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


def is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if an IP (including unwrapped IPv6 transition addresses) is non-public."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None and is_disallowed_ip(ip.ipv4_mapped):
            return True
        if ip.sixtofour is not None and is_disallowed_ip(ip.sixtofour):
            return True
        if ip.teredo is not None:
            server_ip, client_ip = ip.teredo
            if is_disallowed_ip(server_ip) or is_disallowed_ip(client_ip):
                return True
        if ip in _NAT64_NET:
            return True
    elif ip in _CGNAT_NET:
        return True

    return (
        (not ip.is_global)
        or ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_unspecified
        or ip.is_multicast
        or ip.is_reserved
    )


def validate_public_http_url(url: str, *, resolve_dns: bool = True) -> tuple[str, list[str]]:
    """Validate an http/https URL against SSRF vectors and return ``(url, approved_ips)``."""
    raw = (url or "").strip()
    if not raw:
        raise ValueError("URL must not be empty.")
    if "\\" in raw:
        raise ValueError("URL must not contain backslashes.")
    if any(ch in raw for ch in ("\r", "\n", "\x00")):
        raise ValueError("URL contains invalid control characters.")

    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise ValueError("URL must start with http:// or https://.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URL must not contain embedded credentials (userinfo).")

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
        if is_disallowed_ip(literal_ip):
            raise ValueError(f"Access to non-public IP address '{hostname}' is not allowed.")
        return raw, [str(literal_ip)]

    if not resolve_dns:
        return raw, []

    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve hostname '{hostname}': {exc}") from exc

    if not infos:
        raise ValueError(f"Could not resolve hostname '{hostname}'.")

    approved_ips: list[str] = []
    seen_ips: set[str] = set()
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        addr_str = str(sockaddr[0]).split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(addr_str)
        except ValueError:
            continue
        if is_disallowed_ip(resolved_ip):
            raise ValueError(
                f"Hostname '{hostname}' resolves to a non-public IP address ({addr_str})."
            )
        if addr_str not in seen_ips:
            seen_ips.add(addr_str)
            approved_ips.append(addr_str)

    if not approved_ips:
        raise ValueError(f"Could not resolve a usable IP address for '{hostname}'.")

    # Prefer IPv4 addresses before IPv6 so IPv4-only containers don't stall on unroutable AAAA records.
    approved_ips.sort(key=lambda addr: ipaddress.ip_address(addr).version != 4)
    return raw, approved_ips


class _PinnedIPAdapter(HTTPAdapter):
    """HTTPAdapter pinning TCP connections to pre-validated IP(s) to block DNS rebinding."""

    def __init__(self, target_host: str, pinned_ip: str, **kwargs: Any) -> None:
        self._target_host = target_host.lower().rstrip(".")
        self._pinned_ip = pinned_ip
        super().__init__(**kwargs)

    def init_poolmanager(self, *args: Any, **kwargs: Any) -> None:
        super().init_poolmanager(*args, **kwargs)
        orig_new_conn = self.poolmanager.connection_from_pool_key

        def _pinned_conn(pool_key: Any, *args: Any, **kwargs: Any) -> Any:
            pool = orig_new_conn(pool_key, *args, **kwargs)
            if not getattr(pool, "_jt_pinned", False):
                pool_host = str(getattr(pool, "host", "") or "").lower().rstrip(".")
                if pool_host == self._target_host:
                    orig_pool_new_conn = getattr(pool, "_new_conn", None)
                    if callable(orig_pool_new_conn):
                        target_ip = self._pinned_ip

                        def _pinned_pool_new_conn(*p_args: Any, **p_kwargs: Any) -> Any:
                            conn = orig_pool_new_conn(*p_args, **p_kwargs)
                            orig_conn_new_conn = getattr(conn, "_new_conn", None)
                            if callable(orig_conn_new_conn) and hasattr(conn, "_dns_host"):
                                def _pinned_conn_new_conn() -> Any:
                                    orig_dns_host = conn._dns_host
                                    conn._dns_host = target_ip
                                    try:
                                        return orig_conn_new_conn()
                                    finally:
                                        conn._dns_host = orig_dns_host

                                conn._new_conn = _pinned_conn_new_conn
                            return conn

                        pool._new_conn = _pinned_pool_new_conn
                        pool._jt_pinned = True
            return pool

        self.poolmanager.connection_from_pool_key = _pinned_conn


def make_pinned_http_session(hostname: str, pinned_ip: Optional[str]) -> Any:
    """Create a requests.Session with trust_env=False and optional IP pinning (prevents DNS rebinding)."""
    if requests is None:
        return None
    sess = requests.Session()
    sess.trust_env = False
    if pinned_ip and hostname:
        adapter = _PinnedIPAdapter(hostname, pinned_ip)
        sess.mount("http://", adapter)
        sess.mount("https://", adapter)
    return sess


def read_response_capped(response: Any, max_bytes: int = 2 * 1024 * 1024) -> str:
    """Stream-read up to max_bytes from a requests.Response and decode safely."""
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_content(chunk_size=65536):
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(f"Response body exceeded {max_bytes} byte limit.")
        chunks.append(chunk)
    raw = b"".join(chunks)
    encoding = getattr(response, "encoding", None) or "utf-8"
    try:
        return raw.decode(encoding, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")
