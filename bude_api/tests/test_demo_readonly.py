import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from bude_api import hooks

with patch.dict(sys.modules, {"frappe": sys.modules.get("frappe") or MagicMock()}):
    from bude_api.services.common import demo_readonly

READ = "/api/method/bude_api.api.items.search"
WRITE = "/api/method/bude_api.api.hr.check_in"


class Denied(Exception):
    pass


def _request(path, method="GET", user="demo@budeglobal.in", **form):
    with patch.object(demo_readonly, "frappe") as frappe:
        frappe.PermissionError = Denied
        frappe.throw.side_effect = Denied
        frappe.session.user = user
        frappe.form_dict = form
        frappe.request = SimpleNamespace(path=path, method=method)
        demo_readonly.enforce()


def test_it_runs_after_token_sign_in():
    # before_request runs too early: token users still look like Guest there.
    assert hooks.auth_hooks == [
        "bude_api.services.common.device_auth.enforce",
        "bude_api.services.common.demo_readonly.enforce",
    ]
    assert not hasattr(hooks, "before_request")


@pytest.mark.parametrize(
    "path,method,form",
    [
        (READ, "GET", {}),
        (READ, "POST", {}),
        ("/api/method/logout", "POST", {}),
        ("/api/method/bude_api.api.notifications.register_device", "POST", {}),
        ("/api/method/bude_api.api.hr.clear_push_token", "POST", {}),
        ("/api/resource/Item", "GET", {}),
        ("/api/resource/Stock%20Entry/X", "GET", {}),
        ("/", "GET", {}),
        ("/app", "GET", {}),
        ("/desk/item", "GET", {}),
    ],
)
def test_the_demo_account_can_read(path, method, form):
    _request(path, method, **form)


def test_the_manager_demo_account_is_read_only_too():
    manager = "demo.manager@budeglobal.in"
    _request(READ, user=manager)
    # Lists every real user's name and email to a stock manager.
    users = "/api/method/bude_api.api.admin_onboarding.users"
    for path, method in ((WRITE, "POST"), (users, "GET")):
        with pytest.raises(Denied):
            _request(path, method, user=manager)


@pytest.mark.parametrize(
    "path,method,form",
    [
        (WRITE, "POST", {}),
        (WRITE, "GET", {}),
        (WRITE.replace("/api/", "/api/v1/"), "POST", {}),
        ("/api/v2/document/ToDo", "POST", {}),
        ("/api/v2/method/bude_api.api.hr.check_in", "POST", {}),
        ("/api/resource/ToDo", "POST", {}),
        ("/api/resource/Item/X", "GET", {"run_method": "save"}),
        ("/api/resource/User", "GET", {}),
        ("/api/resource/Employee%20Checkin", "GET", {}),
        ("/api/resource/Contact", "GET", {}),
        ("/", "POST", {"cmd": "bude_api.api.hr.check_in"}),
        (READ, "POST", {"cmd": "frappe.client.insert"}),
        ("/contact", "POST", {}),
        ("/printview", "GET", {"doctype": "Salary Slip"}),
        ("/printview.html", "GET", {}),
        ("//printview", "GET", {}),
        ("/private/files/a.pdf", "GET", {}),
        ("/app", "POST", {}),
    ],
)
def test_the_demo_account_cannot_write(path, method, form):
    with pytest.raises(Denied):
        _request(path, method, **form)


def test_other_users_are_not_restricted():
    _request(WRITE, "POST", user="staff@example.com")
