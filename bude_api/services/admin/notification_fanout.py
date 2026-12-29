"""Grouped admin.notifications endpoints: notification_fanout."""

from ._notifications_shared import *  # noqa: F401,F403
from ..hr._mobile_shared import _notification_category_route, _plain_text
from ..hr.notifications import _OTHER_APPS_DOCTYPES
from .notification_devices import revoke_registered_device

# Handled only in the HR app; the other apps have no screen to open for them.
_HR_DOCTYPES = {
    "Attendance", "Attendance Request", "Compensatory Leave Request", "Employee Advance",
    "Employee Checkin", "Employee Grievance", "Expense Claim", "Leave Application",
    "Payroll Entry", "Salary Slip", "Shift Assignment", "Shift Request", "Training Event",
    "Travel Request",
}

def _payload_for_device(row: dict, category: str, app: str | None) -> dict | None:
    """The message for one phone, or None when its app cannot show this record."""
    doctype = row.get("document_type") or ""
    if doctype in (_OTHER_APPS_DOCTYPES if app == "hr" else _HR_DOCTYPES):
        return None
    payload = _payload_for_log(row, category)
    note = payload["notification"]
    note["title"] = _plain_text(note["title"])
    note["body"] = _plain_text(note["body"])
    if app == "hr":
        payload["data"]["route"] = _notification_category_route(
            doctype, row.get("document_name") or "", note["title"], note["body"]
        )[1]
    return payload

def _is_dead_token(exc: Exception) -> bool:
    """Firebase answers 404 UNREGISTERED once the app is uninstalled."""
    try:
        return getattr(exc, "code", None) == 404 and b"UNREGISTERED" in exc.read()
    except Exception:
        return False

def fan_out_notification_logs(limit: int | None = None, dry_run: bool = False) -> dict:
    """Send routeable Notification Log rows to registered FCM device tokens.

    This is intentionally isolated behind `_send_fcm_message` so unit tests do
    not need a Firebase project. Production benches provide `fcm_server_key`
    through `site_config.json` or monkey-patch the sender to a service-account
    implementation.
    """
    if frappe is None:
        return failure("Frappe not available.", code="ENV_NO_FRAPPE")
    page = parse_page(limit, 0, default_limit=100, max_limit=200)
    if not isinstance(page, Page):
        return page

    rows = frappe.get_list(
        "Notification Log",
        fields=[
            "name",
            "for_user",
            "subject",
            "email_content",
            "document_type",
            "document_name",
        ],
        # Older ones would all go out at once when Firebase is first set up, or
        # after the cache that remembers what was sent is cleared.
        filters=[["creation", ">", frappe.utils.add_to_date(None, hours=-1)]],
        order_by="creation desc",
        limit_page_length=page.limit,
    )
    sent = _sent_logs()
    delivered = 0
    failed = 0
    skipped = 0
    attempts = []
    for row in rows:
        name = row.get("name")
        user = row.get("for_user")
        if not name or not user or name in sent:
            skipped += 1
            continue
        category = _category_for(row)
        if not _preferences(user).get(category, True):
            skipped += 1
            continue
        targets = [
            (device_id, device["token"], payload)
            for device_id, device in _devices(user).items()
            if (device.get("token") or "").strip()
            and (payload := _payload_for_device(row, category, device.get("app")))
        ]
        if not targets:
            skipped += 1
            continue
        log_failed = reached = False
        for device_id, token, payload in targets:
            attempts.append({"notification_log": name, "token": _token_preview(token)})
            if not _as_bool(dry_run):
                try:
                    _send_fcm_message(token, payload)
                except Exception as exc:
                    if _is_dead_token(exc):
                        revoke_registered_device(user, device_id)
                        continue
                    failed += 1
                    log_failed = True
                    continue
            delivered += 1
            reached = True
        # Retrying after one phone got it would repeat the message there.
        if reached or not log_failed:
            sent.add(name)
    if not _as_bool(dry_run):
        _cache_set(_sent_logs_key(), {"names": sorted(sent)})
    return success({
        "delivered": delivered,
        "failed": failed,
        "skipped": skipped,
        "attempts": attempts,
        "dry_run": _as_bool(dry_run),
    })
