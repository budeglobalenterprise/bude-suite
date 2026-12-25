"""Versions of the apps installed on this server."""

from __future__ import annotations

try:
    from frappe.utils.change_log import get_versions
except ImportError:
    get_versions = None


def installed_versions() -> dict[str, str]:
    """Return {app: version}, or {} when they can't be read."""
    try:
        raw = get_versions()
    except Exception:
        return {}
    return {
        str(app): str(value.get("version") or value.get("branch") or "")
        for app, value in (raw or {}).items()
    }
