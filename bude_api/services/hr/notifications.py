"""Grouped mobile endpoints: notifications."""

from ._mobile_shared import *  # noqa: F401,F403
from ..admin.notification_devices import register_device, unregister_device

# Records people handle in the Inventory, Sales and Helpdesk apps. HR listed their
# notifications too, and tapping one there led nowhere.
_OTHER_APPS_DOCTYPES = [
    "CRM Deal",
    "CRM Lead",
    "Customer",
    "Delivery Note",
    "HD Ticket",
    "Issue",
    "Item",
    "Lead",
    "Material Request",
    "Opportunity",
    "Purchase Order",
    "Purchase Receipt",
    "Quotation",
    "Sales Invoice",
    "Sales Order",
    "Stock Entry",
    "Stock Reconciliation",
]


def notifications(limit: int = 50) -> dict:
    denied = _require_hr_role()
    if denied:
        return denied
    user = getattr(getattr(frappe, "session", None), "user", None)
    fields = _notification_fields()
    rows = frappe.get_list(
        "Notification Log",
        filters=[["for_user", "=", user], ["document_type", "not in", _OTHER_APPS_DOCTYPES]],
        fields=fields,
        order_by="creation desc",
        limit_page_length=max(1, min(int(limit), 100)),
    )
    return success([_notification_payload(row) for row in rows])

def notification_detail(name: str) -> dict:
    row, error = _owned_notification(name)
    if error:
        return error
    return success(_notification_payload(row))

def mark_notification_read(name: str) -> dict:
    row, error = _owned_notification(name)
    if error:
        return error
    try:
        frappe.db.set_value("Notification Log", name, "read", 1)
        frappe.db.commit()
    except frappe.PermissionError:
        frappe.db.rollback()
        return failure("You do not have permission for this action.", code="PERMISSION_DENIED")
    return success({"name": name, "read": True})

def register_push_token(token: str, platform: str = "", device_id: str = "") -> dict:
    """Add this phone to the same device list the push sender reads."""
    denied = _require_hr_role()
    if denied:
        return denied
    return register_device(token, device_id, platform, app="hr")

def clear_push_token(token: str = "", device_id: str = "") -> dict:
    denied = _require_hr_role()
    if denied:
        return denied
    # Without an id, unregister_device drops every phone this user has.
    if not (device_id or "").strip():
        return failure("Device id is required.", code="HR_PUSH_TOKEN_REQUIRED")
    return unregister_device(device_id)
