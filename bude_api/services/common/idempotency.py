"""Replay protection for writes that phones retry after a lost connection.

Results are stored on the standard Integration Request record. Only System
Managers may read that DocType, so lookups must bypass its permissions — a
permission-checked query finds nothing for real staff and the retry then writes
a second document. Bypassing is safe because every lookup is limited to rows the
same user created.
"""

import hashlib
import json
from contextlib import contextmanager
from contextvars import ContextVar

try:
    from frappe.utils.synchronization import filelock
except ImportError:  # tests run without Frappe
    filelock = None

from ...utils.response import success

_holding = ContextVar("bude_request_lock", default=False)


@contextmanager
def request_lock(frappe, request_id):
    """Let only one copy of a request run at a time.

    On a weak signal the phone gives up waiting and resends while the first copy
    is still being saved. Look for an earlier result inside this block.
    """
    request_id = str(request_id or "").strip()
    if not request_id or filelock is None or _holding.get():
        yield
        return
    # ponytail: 256 shared lock files instead of one per request, so the folder
    # cannot grow. Two unrelated requests may briefly wait for each other.
    key = hashlib.sha256(f"{frappe.session.user}|{request_id}".encode()).hexdigest()[:2]
    with filelock(f"bude_request_{key}"):
        # The database still shows this request the data from when it started.
        # Start again, or the result the first copy just saved stays invisible.
        frappe.db.rollback()
        token = _holding.set(True)
        try:
            yield
        finally:
            _holding.reset(token)


def find_result(frappe, service: str, request_id) -> dict | None:
    """The stored result of this user's earlier identical request, if any."""
    request_id = str(request_id or "").strip()
    if not request_id:
        return None
    rows = frappe.get_all(
        "Integration Request",
        filters=[
            ["integration_request_service", "=", service],
            ["request_id", "=", request_id],
            ["owner", "=", frappe.session.user],
            ["status", "=", "Completed"],
        ],
        fields=["output"],
        order_by="creation desc",
        limit_page_length=1,
    )
    if not isinstance(rows, (list, tuple)) or not rows:
        return None
    try:
        data = json.loads(rows[0].get("output") or "{}")
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def save_result(frappe, service: str, request_id, data) -> None:
    """Remember a finished request. Never fails the write that already happened."""
    request_id = str(request_id or "").strip()
    if not request_id:
        return
    try:
        frappe.get_doc(
            {
                "doctype": "Integration Request",
                "integration_request_service": service,
                "status": "Completed",
                "request_id": request_id,
                "request_description": service.rsplit(":", 1)[-1],
                "output": json.dumps(data, default=str),
            }
        ).insert(ignore_permissions=True)
        frappe.db.commit()
    except Exception:
        frappe.log_error(title="Bude: could not store request result")


def run_once(frappe, service: str, request_id, write) -> dict:
    """Run ``write`` unless this user already completed the same request.

    Only successes are remembered, so a rejected request can be fixed and resent.
    """
    with request_lock(frappe, request_id):
        earlier = find_result(frappe, service, request_id)
        if earlier is not None:
            return success(earlier)
        result = write()
        if isinstance(result, dict) and result.get("ok") is True:
            save_result(frappe, service, request_id, result.get("data") or {})
        return result


def is_yes(value) -> bool:
    """Phones send true, "true", 1 or "1", depending on the request format."""
    return str(value).strip().lower() in {"1", "true"}


def age_seconds(value, max_hours: float) -> float | None:
    """How long ago the phone captured this action. None when unusable.

    Phones send an age, not a clock time: a wrong phone clock or time zone then
    cancels out. Negative ages (clock moved back) count as "now".
    """
    try:
        age = float(value or 0)
    except (TypeError, ValueError):
        return None
    if age != age or age > max_hours * 3600:
        return None
    return max(age, 0.0)
