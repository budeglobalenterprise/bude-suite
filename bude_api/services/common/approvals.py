"""Supervisor approval for large stock changes, enforced by the server.

Limits live in the site config; a missing or zero limit is off:

    "bude_approval_limits": {"transfer_qty": 100, "rejected_qty": 5, "count_variance": 20}

An approval covers one request from one operator with exactly the lines the
supervisor saw. `run_once` already saves each request id only once, so an
approval cannot be spent twice.
"""

import hashlib
import json

from ...utils.response import failure, success

APPROVAL_SECONDS = 60 * 60
MAX_FAILURES = 5
LOCK_SECONDS = 5 * 60


def _key(operator, request_id) -> str:
    return f"bude_approval:{operator}:{request_id}"


def _digest(lines) -> str:
    return hashlib.sha256(json.dumps(lines, sort_keys=True, default=str).encode()).hexdigest()


def approve(frappe, usr: str, pwd: str, request_id=None, lines=None) -> dict:
    """Check a supervisor's password without starting a session for them."""
    from frappe.auth import LoginAttemptTracker
    from frappe.utils.password import check_password

    usr = str(usr or "").strip()
    operator = frappe.session.user
    # Counted per operator and per supervisor, so neither trying many accounts
    # nor switching operator gives extra guesses. Separate from the login
    # counters: guessing here must not lock a supervisor out of ERPNext.
    trackers = [
        LoginAttemptTracker(
            key=f"bude_approval:{kind}:{name.lower()}",
            max_consecutive_login_attempts=MAX_FAILURES - 1,
            lock_interval=LOCK_SECONDS,
        )
        for kind, name in (("operator", operator), ("supervisor", usr))
    ]
    if not all(tracker.is_user_allowed() for tracker in trackers):
        return failure("Too many attempts. Try again in 5 minutes.", code="AUTH_TOO_MANY_ATTEMPTS")

    try:
        usr = check_password(usr, pwd) or usr
        allowed = bool(frappe.db.get_value("User", usr, "enabled")) and "Stock Manager" in frappe.get_roles(usr)
    except frappe.AuthenticationError:
        allowed = False
    if not allowed:
        for tracker in trackers:
            tracker.add_failure_attempt()
        # One message for every cause, so this cannot be used to test passwords.
        return failure(
            "Not approved. Check the username and password, and that the account is an active Stock Manager.",
            code="AUTH_INVALID_CREDENTIALS",
        )
    for tracker in trackers:
        tracker.add_success_attempt()

    if request_id:
        frappe.cache.set_value(
            _key(operator, request_id),
            {"approver": usr, "lines": _digest(lines)},
            expires_in_sec=APPROVAL_SECONDS,
        )
    return success({"user": usr, "is_supervisor": True})


def check_approval(frappe, metric: str, quantity, request_id, lines) -> tuple[str | None, dict | None]:
    """(note naming the approver, error). `quantity` is called only when needed."""
    if request_id:
        stored = frappe.cache.get_value(_key(frappe.session.user, request_id), expires=True)
        if isinstance(stored, dict) and stored.get("lines") == _digest(lines):
            return f"Approved by {stored['approver']}", None

    limits = frappe.conf.get("bude_approval_limits")
    if isinstance(limits, str):  # `bench set-config` without -p stores text
        limits = json.loads(limits)
    limit = float(limits.get(metric) or 0) if isinstance(limits, dict) else 0
    if limit <= 0:
        return None, None
    amount = quantity()
    if amount <= limit:
        return None, None
    return None, failure(
        f"Quantity {amount:g} is above the limit of {limit:g}. A Stock Manager must approve it.",
        code="APPROVAL_REQUIRED",
    )
