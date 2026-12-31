"""Cross-platform native OS notification and webhook helper (Discord, Slack, ntfy)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from typing import Any, Literal, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

if __package__:
    from ._common import validate_public_http_url
else:
    from _common import validate_public_http_url  # type: ignore[no-redef]

_STDLIB_URLOPEN = urlopen


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIRECT_OPENER = build_opener(_NoRedirectHandler)

DEFAULT_APP_URL = "http://localhost:8000"
WEBHOOK_USER_AGENT = (
    "Mozilla/5.0 (compatible; JobTracker/1.3; +http://localhost:8000)"
)


def _escape_applescript_string(value: str) -> str:
    """Escape backslashes, quotes, and newlines for AppleScript string literals."""
    cleaned = (value or "").replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    return cleaned.replace("\\", "\\\\").replace('"', '\\"')


def _notify_macos(title: str, message: str) -> bool:
    safe_title = _escape_applescript_string(title)
    safe_message = _escape_applescript_string(message)
    script = f'display notification "{safe_message}" with title "{safe_title}"'
    try:
        proc = subprocess.run(
            ["osascript", "-e", script],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _notify_windows_powershell(title: str, message: str, url: str) -> bool:
    """Safe fallback Windows Toast Notification using PowerShell and env vars."""
    ps_script = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
$title = [System.Security.SecurityElement]::Escape($env:JT_NOTIFY_TITLE)
$msg = [System.Security.SecurityElement]::Escape($env:JT_NOTIFY_MSG)
$url = [System.Security.SecurityElement]::Escape($env:JT_NOTIFY_URL)
$actionsXml = ""
if ($url -match '^https?://') {
    $actionsXml = "<actions><action content='Open Job Tracker' arguments='$url' activationType='protocol'/></actions>"
}
$xmlString = "<toast><visual><binding template='ToastGeneric'><text>$title</text><text>$msg</text></binding></visual>$actionsXml</toast>"
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($xmlString)
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
$appId = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
""".strip()

    env = dict(os.environ)
    env["JT_NOTIFY_TITLE"] = title or "Job Tracker"
    env["JT_NOTIFY_MSG"] = message or ""
    env["JT_NOTIFY_URL"] = url or ""

    try:
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                ps_script,
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _notify_windows(title: str, message: str, url: str) -> bool:
    try:
        from winotify import Notification  # type: ignore[import-not-found]

        toast = Notification(
            app_id="Job Tracker",
            title=title or "Job Tracker",
            msg=message or "",
        )
        if url and str(url).strip().lower().startswith(("http://", "https://")):
            toast.add_actions(label="Open Job Tracker", launch=url)
        toast.show()
        return True
    except Exception:
        return _notify_windows_powershell(title, message, url)


def _notify_linux(title: str, message: str) -> bool:
    if not shutil.which("notify-send"):
        return False
    try:
        proc = subprocess.run(
            ["notify-send", "--", title or "Job Tracker", message or ""],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.returncode == 0
    except Exception:
        return False


def send_notification(
    title: str,
    message: str,
    url: str = DEFAULT_APP_URL,
) -> bool:
    """Send a native OS desktop notification without ever raising an exception."""
    try:
        if sys.platform == "darwin":
            return _notify_macos(title, message)
        if sys.platform == "win32":
            return _notify_windows(title, message, url)
        return _notify_linux(title, message)
    except Exception:
        return False


def detect_webhook_provider(webhook_url: str) -> Literal["discord", "slack", "ntfy"]:
    """Detect webhook provider from URL host/path."""
    try:
        parsed = urlparse((webhook_url or "").strip())
    except ValueError:
        return "ntfy"

    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()
    if (
        host == "discord.com"
        or host.endswith(".discord.com")
        or host == "discordapp.com"
        or host.endswith(".discordapp.com")
    ) and "/webhooks/" in path:
        return "discord"
    if (
        host == "hooks.slack.com"
        or host.endswith(".hooks.slack.com")
        or host == "hooks.slack-gov.com"
        or host.endswith(".hooks.slack-gov.com")
    ):
        return "slack"
    return "ntfy"


def _mask_webhook_url(webhook_url: str) -> str:
    """Return a redacted URL preserving only scheme, hostname, and optional port (never userinfo)."""
    try:
        parsed = urlparse((webhook_url or "").strip())
    except ValueError:
        return "<webhook-url>"
    host = (parsed.hostname or "").strip()
    if parsed.scheme and host:
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port_part = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme}://{host}{port_part}/..."
    return "<webhook-url>"


def _scrub_webhook_secret(text: str, raw_url: str, masked: str) -> str:
    """Remove raw webhook URL, path tokens, and query strings from error strings."""
    cleaned = str(text or "")
    if not raw_url:
        return cleaned
    cleaned = cleaned.replace(raw_url, masked)
    try:
        parsed = urlparse(raw_url)
    except ValueError:
        return cleaned

    if parsed.path and len(parsed.path.strip("/")) >= 4:
        cleaned = cleaned.replace(parsed.path, "/...")
    for seg in parsed.path.split("/"):
        if len(seg) >= 8:
            cleaned = cleaned.replace(seg, "...")
    if parsed.query:
        cleaned = cleaned.replace(parsed.query, "...")
    return cleaned


def _format_webhook_body(message: str, jobs: Optional[list[dict[str, Any]]]) -> str:
    lines: list[str] = []
    base_msg = (message or "").strip()
    if base_msg:
        lines.append(base_msg)

    if jobs:
        ranked = sorted(
            jobs,
            key=lambda j: int(j.get("confidence_score", 0)),
            reverse=True,
        )[:5]
        job_lines: list[str] = []
        for job in ranked:
            score = int(job.get("confidence_score", 0))
            title = str(job.get("title") or "Untitled Role").strip()
            company = str(job.get("company") or "Unknown Company").strip()
            job_url = str(job.get("url") or "").strip()
            if job_url:
                job_lines.append(f"- [{score}%] {title} @ {company} — {job_url}")
            else:
                job_lines.append(f"- [{score}%] {title} @ {company}")
        if job_lines:
            if lines:
                lines.append("")
            lines.extend(job_lines)

    return "\n".join(lines).strip()


def send_webhook(
    webhook_url: str,
    title: str,
    message: str,
    url: str = DEFAULT_APP_URL,
    jobs: Optional[list[dict[str, Any]]] = None,
    *,
    timeout: int = 10,
) -> tuple[bool, str, str]:
    """Send a Discord, Slack, or ntfy webhook using stdlib ``urllib.request`` without raising."""
    raw_url = (webhook_url or "").strip()
    if not raw_url.lower().startswith(("http://", "https://")):
        return False, "ntfy", "Webhook URL must start with http:// or https://"

    try:
        parsed = urlparse(raw_url)
    except ValueError:
        return False, "ntfy", "Webhook URL must start with http:// or https://"
    if not parsed.netloc:
        return False, "ntfy", "Webhook URL must start with http:// or https://"

    provider = detect_webhook_provider(raw_url)
    masked = _mask_webhook_url(raw_url)

    is_real_transport = urlopen is _STDLIB_URLOPEN
    try:
        validate_public_http_url(raw_url, resolve_dns=is_real_transport)
    except ValueError as exc:
        safe_err = _scrub_webhook_secret(str(exc), raw_url, masked)
        return False, provider, f"Webhook URL rejected ({masked}): {safe_err}"

    safe_title = re.sub(r"[\r\n]+", " ", (title or "Job Tracker")).strip() or "Job Tracker"
    body = _format_webhook_body(message, jobs)

    try:
        if provider == "discord":
            content = f"**{safe_title}**\n{body}" if body else f"**{safe_title}**"
            data = json.dumps({"content": content[:1900]}).encode("utf-8")
            headers = {
                "Content-Type": "application/json",
                "User-Agent": WEBHOOK_USER_AGENT,
            }
        elif provider == "slack":
            text = f"*{safe_title}*\n{body}" if body else f"*{safe_title}*"
            data = json.dumps({"text": text}).encode("utf-8")
            headers = {
                "Content-Type": "application/json",
                "User-Agent": WEBHOOK_USER_AGENT,
            }
        else:
            data = (body or safe_title).encode("utf-8")
            headers = {
                "Title": safe_title,
                "Tags": "briefcase",
                "Content-Type": "text/plain; charset=utf-8",
                "User-Agent": WEBHOOK_USER_AGENT,
            }
            click_url = re.sub(r"[\r\n]+", "", (url or "").strip())
            if click_url.lower().startswith(("http://", "https://")):
                headers["Click"] = click_url

        req = Request(raw_url, data=data, headers=headers, method="POST")
        opener_fn = _NO_REDIRECT_OPENER.open if is_real_transport else urlopen
        with opener_fn(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None)
            if status is None and hasattr(resp, "getcode"):
                status = resp.getcode()
            status_code = int(status) if status is not None else 200
            if 200 <= status_code < 300:
                return True, provider, "Webhook delivered."
            return False, provider, f"Webhook delivery to {masked} failed: HTTP {status_code}"
    except HTTPError as exc:
        safe_err = _scrub_webhook_secret(f"HTTP {exc.code}", raw_url, masked)
        return False, provider, f"Webhook delivery to {masked} failed: {safe_err}"
    except URLError as exc:
        safe_err = _scrub_webhook_secret(str(exc.reason), raw_url, masked)
        return False, provider, f"Webhook delivery to {masked} failed: {safe_err}"
    except Exception as exc:
        safe_err = _scrub_webhook_secret(str(exc), raw_url, masked)
        return False, provider, f"Webhook delivery to {masked} failed: {safe_err}"
