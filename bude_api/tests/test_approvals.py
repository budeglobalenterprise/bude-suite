"""Large stock changes need a supervisor, and the server decides."""

import sys
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest

from bude_api.api import auth as auth_api
from bude_api.api import stock as stock_api

LINES = [{"item_code": "A", "qty": 12}]


class _AuthError(Exception):
    pass


@pytest.fixture
def site():
    """One fake site: cache, users, stock, and Frappe's attempt tracker."""
    cache, failures = {}, {}

    class Tracker:
        def __init__(self, key, max_consecutive_login_attempts, lock_interval):
            self.key, self.max = key, max_consecutive_login_attempts

        def is_user_allowed(self):
            return failures.get(self.key, 0) <= self.max

        def add_failure_attempt(self):
            failures[self.key] = failures.get(self.key, 0) + 1

        def add_success_attempt(self):
            failures.pop(self.key, None)

    def check_password(user, pwd):
        if pwd != "right":
            raise _AuthError
        return user

    frappe = MagicMock()
    frappe.AuthenticationError = _AuthError
    frappe.ValidationError = type("V", (Exception,), {})
    frappe.PermissionError = type("P", (Exception,), {})
    frappe.session.user = "operator@example.com"
    frappe.conf = {"bude_approval_limits": {"transfer_qty": 10, "rejected_qty": 2, "count_variance": 3}}
    frappe.cache.set_value.side_effect = lambda key, value, expires_in_sec: cache.update({key: value})
    frappe.cache.get_value.side_effect = lambda key, expires=False: cache.get(key)
    frappe.get_roles.side_effect = lambda user=None: (
        ["Stock User"] if user in (None, "operator@example.com") else ["Stock Manager"]
    )
    frappe.db.get_value.side_effect = lambda doctype, name, field: name != "left@example.com"
    frappe.get_list.side_effect = lambda doctype, **kw: {
        "Warehouse": [{"name": "W1", "company": "C"}, {"name": "W2", "company": "C"}],
        "Item": [{"item_code": "A", "name": "A"}],
        "Purchase Order": [{"name": "PO-1", "supplier": "S", "company": "C"}],
        "Purchase Order Item": [{"name": "L1", "item_code": "A", "qty": 50}],
    }.get(doctype, [])
    frappe.get_all.side_effect = lambda doctype, **kw: (
        [{"item_code": "A", "actual_qty": 20}] if doctype == "Bin" else []
    )
    frappe.doc = frappe.get_doc.return_value
    frappe.doc.name, frappe.doc.docstatus = "DOC-1", 1

    auth_module, password_module = ModuleType("frappe.auth"), ModuleType("frappe.utils.password")
    auth_module.LoginAttemptTracker = Tracker
    password_module.check_password = check_password
    modules = {
        "frappe": frappe, "frappe.auth": auth_module,
        "frappe.utils": frappe.utils, "frappe.utils.password": password_module,
    }
    with (
        patch.dict(sys.modules, modules),
        patch.object(auth_api, "frappe", frappe),
        patch.object(stock_api, "frappe", frappe),
    ):
        yield frappe


def _approve(usr="boss@example.com", pwd="right", request_id="op-1", lines=LINES):
    return auth_api.validate_supervisor(usr, pwd, request_id, lines)


def _transfer(lines=LINES, request_id="op-1"):
    return stock_api.create_transfer(lines, "W1", "W2", client_request_id=request_id)


def test_over_limit_work_is_refused_until_approved(site):
    assert _transfer()["code"] == "APPROVAL_REQUIRED"
    site.doc.submit.assert_not_called()

    assert _approve()["data"]["is_supervisor"] is True
    assert _transfer()["ok"] is True
    site.doc.add_comment.assert_called_once_with("Comment", "Approved by boss@example.com")


def test_receipts_and_counts_have_their_own_limits(site):
    rejected = [{"item_code": "A", "qty": 5, "rejected_qty": 3, "rejected_warehouse": "W2"}]
    counted = [{"item_code": "A", "qty": 16}]  # 20 in stock
    receipt = lambda: stock_api.create_receipt(rejected, "W1", "PO-1", client_request_id="r-1")
    count = lambda: stock_api.create_reconciliation(counted, "W1", client_request_id="c-1")
    assert receipt()["code"] == count()["code"] == "APPROVAL_REQUIRED"

    _approve(request_id="r-1", lines=rejected)
    _approve(request_id="c-1", lines=counted)
    assert receipt()["ok"] and count()["ok"]
    assert stock_api.create_reconciliation([{"item_code": "A", "qty": 18}], "W1")["ok"] is True


@pytest.mark.parametrize(
    "change",
    [
        {"lines": [{"item_code": "A", "qty": 900}]},  # edited after approval
        {"request_id": "op-2"},  # another operation
        {"request_id": None},
    ],
)
def test_approval_covers_only_what_was_approved(site, change):
    _approve()
    assert _transfer(**change)["code"] == "APPROVAL_REQUIRED"


def test_approval_belongs_to_the_operator_who_asked(site):
    _approve()
    site.session.user = "other@example.com"
    assert _transfer()["code"] == "APPROVAL_REQUIRED"


def test_phone_cannot_claim_its_own_approval(site):
    site.get_all.side_effect = lambda *a, **kw: []
    lines = [{**LINES[0], "approved_by": "boss@example.com"}]
    assert _transfer(lines)["code"] == "APPROVAL_REQUIRED"


@pytest.mark.parametrize("limits", [None, {}, {"transfer_qty": 0}, {"transfer_qty": 12}, '{"transfer_qty": 50}'])
def test_within_or_without_a_limit_no_approval_is_needed(site, limits):
    site.conf = {"bude_approval_limits": limits}
    assert _transfer()["ok"] is True


def test_limit_saved_as_text_still_applies(site):
    site.conf = {"bude_approval_limits": '{"transfer_qty": 5}'}
    assert _transfer()["code"] == "APPROVAL_REQUIRED"


@pytest.mark.parametrize(
    ("usr", "pwd"),
    [("boss@example.com", "wrong"), ("operator@example.com", "right"), ("left@example.com", "right")],
)
def test_every_refusal_looks_the_same(site, usr, pwd):
    reply = _approve(usr, pwd)
    assert reply["code"] == "AUTH_INVALID_CREDENTIALS"
    assert reply["message"] == _approve("nobody@example.com", "wrong")["message"]
    assert _transfer()["code"] == "APPROVAL_REQUIRED"


def test_guessing_is_stopped_per_supervisor_and_per_operator(site):
    for _ in range(5):
        assert _approve(pwd="wrong")["code"] == "AUTH_INVALID_CREDENTIALS"
    site.session.user = "second@example.com"
    assert _approve()["code"] == "AUTH_TOO_MANY_ATTEMPTS"  # same supervisor
    site.session.user = "operator@example.com"
    assert _approve("boss2@example.com")["code"] == "AUTH_TOO_MANY_ATTEMPTS"  # same operator
