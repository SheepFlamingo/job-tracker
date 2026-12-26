"""Cross-platform native OS notification helper (Windows, macOS, Linux)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

DEFAULT_APP_URL = "http://localhost:8000"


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
if ($url) {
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
        if url:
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
            ["notify-send", title or "Job Tracker", message or ""],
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
