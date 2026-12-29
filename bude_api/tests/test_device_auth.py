"""One key per device: a lost phone is cut off without touching the others."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from bude_api.services.auth_service import AuthService
from bude_api.services.common import device_auth

NOW = datetime(2026, 12, 29, 12, 0, 0)
PHONE = {"device_id": "and_1", "device_name": "Galaxy A54", "platform": "android", "app": "hr"}


class AuthenticationError(Exception):
    pass


@pytest.fixture
def frappe():
    with patch.object(device_auth, "frappe") as mock:
        mock.AuthenticationError = AuthenticationError
        mock.session.user = "alice@example.com"
        mock.utils.now_datetime.return_value = NOW
        mock.db.exists.return_value = True
        mock.db.get_value.return_value = None
        mock.get_all.return_value = []
        mock.generate_hash.side_effect = ["key", "secret"]
        yield mock


def _headers(frappe, source=device_auth.DOCTYPE):
    sent = {"Authorization": "token key:secret", "Frappe-Authorization-Source": source}
    frappe.get_request_header.side_effect = lambda name, default=None: sent.get(name, default)


def _rows(frappe, enabled=1, last_seen=NOW):
    device = SimpleNamespace(name="DEV-1", last_seen=last_seen)
    frappe.db.get_value.side_effect = lambda doctype, *a, **kw: (
        enabled if doctype == "User" else device
    )


def test_a_device_gets_its_own_key(frappe):
    assert device_auth.issue_key("alice@example.com", PHONE) == {
        "api_key": "key",
        "api_secret": "secret",
        "auth_source": "Bude Device",
    }
    saved = frappe.new_doc.return_value.update.call_args.args[0]
    assert (saved["user"], saved["app"], saved["enabled"]) == ("alice@example.com", "hr", 1)


def test_signing_in_again_reuses_the_row(frappe):
    frappe.db.get_value.return_value = "DEV-1"
    device_auth.issue_key("alice@example.com", PHONE)
    frappe.get_doc.assert_called_once_with("Bude Device", "DEV-1")
    frappe.new_doc.assert_not_called()


@pytest.mark.parametrize("change", [{"device_id": ""}, {"app": "other"}, "not migrated"])
def test_falls_back_to_the_users_key(frappe, change):
    if change == "not migrated":
        frappe.db.exists.return_value = False
        change = {}
    assert device_auth.issue_key("alice@example.com", {**PHONE, **change}) is None
    frappe.new_doc.assert_not_called()


@patch("bude_api.services.auth_service.frappe")
def test_older_apps_still_get_the_users_key(mock_frappe):
    user = MagicMock(api_key="user-key")
    user.get_password.return_value = "user-secret"
    assert AuthService()._keys(user, None) == {
        "api_key": "user-key",
        "api_secret": "user-secret",
    }


def test_a_disabled_user_is_refused(frappe):
    _headers(frappe)
    _rows(frappe, enabled=0)
    with pytest.raises(AuthenticationError):
        device_auth.enforce()


def test_other_requests_are_left_alone(frappe):
    _headers(frappe, source=None)
    device_auth.enforce()
    frappe.db.get_value.assert_not_called()


@pytest.mark.parametrize(("minutes", "writes"), [(5, 0), (90, 1)])
def test_last_seen_is_written_once_an_hour(frappe, minutes, writes):
    _headers(frappe)
    _rows(frappe, last_seen=NOW - timedelta(minutes=minutes))
    device_auth.enforce()
    assert frappe.db.set_value.call_count == writes


def test_sign_out_removes_only_this_device(frappe):
    _headers(frappe)
    _rows(frappe)
    device_auth.sign_out()
    assert frappe.delete_doc.call_args.args == ("Bude Device", "DEV-1")
