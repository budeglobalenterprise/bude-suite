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


def _device(device_id, device_name, platform, app) -> dict | None:
    """Apps before v2026.12.9 send none of this and get the user's shared key."""
    if not device_id:
        return None
    return {"device_id": device_id, "device_name": device_name, "platform": platform, "app": app}


@_whitelist(allow_guest=True)
def login(
    usr: str,
    pwd: str,
    device_id: str | None = None,
    device_name: str | None = None,
    platform: str | None = None,
    app: str | None = None,
) -> dict:
    try:
        session = _service.login(usr, pwd, _device(device_id, device_name, platform, app))
    except AuthError as exc:
        return failure(str(exc), code="AUTH_INVALID_CREDENTIALS")
    return success(session)


@_whitelist(allow_guest=True)
def google_config() -> dict:
    return success(_service.google_config())


@_whitelist(allow_guest=True)
def login_with_google(
    id_token: str,
    device_id: str | None = None,
    device_name: str | None = None,
    platform: str | None = None,
    app: str | None = None,
) -> dict:
    try:
        session = _service.login_with_google(
            id_token, _device(device_id, device_name, platform, app)
        )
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
    user_image = ""
    roles: list = []
    default_warehouse = ""
    if frappe is not None:
        full_name = frappe.db.get_value("User", user, "full_name")
        user_image = frappe.db.get_value("User", user, "user_image") or ""
        roles = frappe.get_roles(user)
        default_warehouse = default_warehouse_for(user)

    return success(
        {
            "user": user,
            "full_name": full_name,
            "user_image": user_image,
            "roles": roles,
            "default_warehouse": default_warehouse,
        }
    )


@_whitelist(allow_guest=False)
def validate_supervisor(usr: str, pwd: str, request_id: str | None = None, lines: list | None = None) -> dict:
    if frappe is None:
        return failure("Server unavailable.", code="AUTH_NO_SESSION")
    return approve(frappe, usr, pwd, request_id, lines)
