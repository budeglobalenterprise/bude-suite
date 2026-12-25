"""Public authentication endpoints.

The API path remains `bude_api.api.auth.*`; the AuthService implementation
stays in `bude_api.services.auth_service`.
"""

try:
    import frappe
except ImportError:
    frappe = None

from ..services.common.approvals import approve
from ..services.auth_service import AuthError, AuthService, default_warehouse_for
from ..utils.response import failure, success


def _whitelist(allow_guest: bool = False):
    if frappe is None:

        def decorator(fn):
            return fn

        return decorator
    return frappe.whitelist(allow_guest=allow_guest, methods=["POST", "GET"])


_service = AuthService()


@_whitelist(allow_guest=True)
def login(usr: str, pwd: str) -> dict:
    try:
        session = _service.login(usr, pwd)
    except AuthError as exc:
        return failure(str(exc), code="AUTH_INVALID_CREDENTIALS")
    return success(session)


@_whitelist(allow_guest=True)
def google_config() -> dict:
    return success(_service.google_config())


@_whitelist(allow_guest=True)
def login_with_google(id_token: str) -> dict:
    try:
        session = _service.login_with_google(id_token)
    except AuthError as exc:
        return failure(str(exc), code="AUTH_GOOGLE_DENIED")
    return success(session)


@_whitelist(allow_guest=False)
def logout() -> dict:
    _service.logout()
    return success(message="Logged out.")


@_whitelist(allow_guest=False)
def session_info() -> dict:
    user = _service.current_user()
    if user is None:
        return failure("No active session.", code="AUTH_NO_SESSION")

    full_name = None
    roles: list = []
    default_warehouse = ""
    if frappe is not None:
        full_name = frappe.db.get_value("User", user, "full_name")
        roles = frappe.get_roles(user)
        default_warehouse = default_warehouse_for(user)

    return success(
        {
            "user": user,
            "full_name": full_name,
            "roles": roles,
            "default_warehouse": default_warehouse,
        }
    )


@_whitelist(allow_guest=False)
def validate_supervisor(usr: str, pwd: str, request_id: str | None = None, lines: list | None = None) -> dict:
    if frappe is None:
        return failure("Server unavailable.", code="AUTH_NO_SESSION")
    return approve(frappe, usr, pwd, request_id, lines)
