"""One sign-in key per device, so a lost phone can be cut off on its own.

Frappe can check a key that belongs to a record other than User: the app names
the DocType in the `Frappe-Authorization-Source` header, and Frappe signs in the
person in that record's `user` field. A disabled record is refused.
"""

try:
    import frappe
except ImportError:
    frappe = None

DOCTYPE = "Bude Device"
APPS = ("inventory", "hr", "sales", "helpdesk")
# The public demo logins are shared, so without a limit the list grows forever.
MAX_DEVICES = 50
SEEN_EVERY_SECONDS = 3600


def issue_key(user: str, device: dict) -> dict | None:
    """A new key for this device, or None when the app must use the user's key:
    it did not say which device it is, or this site has not been migrated yet."""
    device_id = str(device.get("device_id") or "").strip()[:140]
    app = device.get("app")
    if not device_id or app not in APPS or not frappe.db.exists("DocType", DOCTYPE):
        return None
    name = frappe.db.get_value(DOCTYPE, {"user": user, "device_id": device_id, "app": app})
    doc = frappe.get_doc(DOCTYPE, name) if name else frappe.new_doc(DOCTYPE)
    api_key, api_secret = frappe.generate_hash(length=20), frappe.generate_hash(length=40)
    doc.update(
        {
            "user": user,
            "app": app,
            "enabled": 1,
            "device_id": device_id,
            "device_name": str(device.get("device_name") or "").strip()[:140] or "Unknown device",
            "platform": str(device.get("platform") or "").strip()[:140],
            "last_seen": frappe.utils.now_datetime(),
            "api_key": api_key,
            "api_secret": api_secret,
        }
    )
    doc.save(ignore_permissions=True)
    _drop_oldest(user)
    frappe.db.commit()
    return {"api_key": api_key, "api_secret": api_secret, "auth_source": DOCTYPE}


def _drop_oldest(user: str) -> None:
    for name in frappe.get_all(
        DOCTYPE,
        filters={"user": user},
        order_by="last_seen desc",
        limit_start=MAX_DEVICES,
        limit_page_length=MAX_DEVICES,
        pluck="name",
    ):
        frappe.delete_doc(DOCTYPE, name, ignore_permissions=True, force=True)


def _this_device() -> dict | None:
    if frappe.get_request_header("Frappe-Authorization-Source") != DOCTYPE:
        return None
    key = str(frappe.get_request_header("Authorization") or "").partition(" ")[2].partition(":")[0]
    if not key:
        return None
    return frappe.db.get_value(
        DOCTYPE,
        {"api_key": key, "user": frappe.session.user},
        ["name", "last_seen"],
        as_dict=True,
    )


def enforce() -> None:
    """In hooks.py's `auth_hooks`: runs once Frappe has accepted the key."""
    if frappe.get_request_header("Frappe-Authorization-Source") != DOCTYPE:
        return
    # Frappe checks this for a user's own key, but not for a device's.
    if not frappe.db.get_value("User", frappe.session.user, "enabled"):
        raise frappe.AuthenticationError
    device = _this_device()
    if not device:
        return
    now = frappe.utils.now_datetime()
    if device.last_seen and (now - device.last_seen).total_seconds() < SEEN_EVERY_SECONDS:
        return
    frappe.db.set_value(DOCTYPE, device.name, "last_seen", now, update_modified=False)
    frappe.db.commit()  # Frappe throws away writes made during a GET.


def sign_out() -> None:
    """The list shows devices that are signed in, so this one leaves it."""
    device = _this_device()
    if device:
        frappe.delete_doc(DOCTYPE, device.name, ignore_permissions=True, force=True)
