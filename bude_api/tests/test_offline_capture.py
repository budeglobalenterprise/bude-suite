"""Work captured offline keeps its real time and is never written twice."""

import importlib
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from bude_api.api import hr as hr_api
from bude_api.api import sales_mobile as sales_api
from bude_api.services.common.idempotency import age_seconds, find_result, save_result

NOW = datetime(2026, 12, 28, 18, 0, 0)
HOUR = 3600


@pytest.mark.parametrize(
    ("value", "expected"),
    [(0, 0), (None, 0), ("90", 90), (-500, 0), (72 * HOUR, 72 * HOUR),
     (72 * HOUR + 1, None), ("soon", None), (float("nan"), None), (float("inf"), None)],
)
def test_age_seconds(value, expected):
    assert age_seconds(value, 72) == expected


def _hr(mock, punches=(), shift=None):
    mock.PermissionError = type("P", (Exception,), {})
    mock.ValidationError = type("V", (Exception,), {})
    mock.session.user = "alice@example.com"
    mock.get_roles.return_value = ["Employee"]
    mock.conf = {}
    mock.utils.now_datetime.return_value = NOW
    mock.utils.today.return_value = "2026-12-28"
    rows = {
        "Employee": [{"name": "EMP-001", "user_id": "alice@example.com"}],
        "Employee Checkin": list(punches),
        "Shift Assignment": [{"shift_type": "Day", "end_date": None}] if shift else [],
        "Shift Type": [shift] if shift else [],
    }
    mock.get_list.side_effect = lambda doctype, **kw: rows.get(doctype, [])
    doc = MagicMock()
    doc.name = "CHK-1"
    mock.get_doc.return_value = doc
    return doc


@patch("bude_api.api.hr.frappe")
def test_offline_punch_keeps_the_time_it_happened(mock):
    _hr(mock)
    assert hr_api.check_in("IN", age=9 * HOUR, client_request_id="abc")["ok"] is True
    payload = mock.get_doc.call_args.args[0]
    assert payload["time"] == datetime(2026, 12, 28, 9, 0, 0)
    assert payload["device_id"] == "bude-offline:abc"


@patch("bude_api.api.hr.frappe")
def test_live_punch_uses_server_time(mock):
    _hr(mock)
    hr_api.check_in("IN", age=30, client_request_id="abc")
    payload = mock.get_doc.call_args.args[0]
    assert payload["time"] == NOW
    assert payload["device_id"] == "bude-live:abc"


@patch("bude_api.api.hr.frappe")
def test_retry_returns_first_punch(mock):
    doc = _hr(mock, punches=[{"name": "CHK-FIRST", "log_type": "IN"}])
    result = hr_api.check_in("IN", age=5 * HOUR, client_request_id="abc")
    assert result["data"]["name"] == "CHK-FIRST"
    doc.insert.assert_not_called()


@patch("bude_api.api.hr.frappe")
def test_too_old_punch_is_refused(mock):
    doc = _hr(mock)
    result = hr_api.check_in("IN", age=100 * HOUR, client_request_id="abc")
    assert result["code"] == "HR_PUNCH_TOO_OLD"
    doc.insert.assert_not_called()


@pytest.mark.parametrize(("mode", "allowed"), [("Reject", False), ("Flag", True)])
def test_geofence_cannot_be_skipped_by_hiding_location(mode, allowed):
    shift = {
        "name": "Day",
        "bude_geofence_enabled": 1,
        "bude_geofence_latitude": 11.0,
        "bude_geofence_longitude": 77.0,
        "bude_geofence_radius_meters": 200,
        "bude_geofence_mode": mode,
    }
    with patch("bude_api.api.hr.frappe") as mock:
        _hr(mock, shift=shift)
        result = hr_api.check_in("IN")
    assert result["ok"] is allowed
    if not allowed:
        assert result["code"] == "HR_LOCATION_REQUIRED"


@patch("bude_api.api.sales_mobile.frappe")
def test_offline_visit_note_keeps_its_time(mock):
    mock.session.user = "rep@example.com"
    mock.get_roles.return_value = ["Sales User"]
    mock.get_list.return_value = [{"name": "CUST-001"}]
    mock.get_all.return_value = []
    mock.utils.now_datetime.return_value = NOW
    doc = MagicMock(docstatus=0)
    doc.name = "EV-1"
    mock.get_doc.return_value = doc
    result = sales_api.create_visit("CUST-001", notes="Met", age=2 * HOUR, client_request_id="v1")
    assert result["ok"] is True, result
    event = mock.get_doc.call_args_list[0].args[0]
    assert event["starts_on"] == datetime(2026, 12, 28, 16, 0, 0)


def test_results_are_private_to_the_user_who_made_them():
    store = []

    def get_all(doctype, filters, **kwargs):
        want = {field: value for field, _, value in filters}
        return [r for r in store if all(r.get(k) == v for k, v in want.items())]

    def get_doc(values):
        row = {**values, "owner": fake.session.user}
        return SimpleNamespace(insert=lambda ignore_permissions: store.append(row))

    fake = MagicMock(get_all=get_all, get_doc=get_doc)
    fake.session.user = "alice"
    save_result(fake, "svc:order", "r1", {"name": "SO-1"})
    assert find_result(fake, "svc:order", "r1") == {"name": "SO-1"}
    assert find_result(fake, "svc:invoice", "r1") is None
    fake.session.user = "bob"
    assert find_result(fake, "svc:order", "r1") is None


QUEUED_WRITES = [
    ("stock", "create_transfer", ([{"item_code": "A", "qty": 1}], "W1", "W2")),
    ("stock", "create_receipt", ([{"item_code": "A", "qty": 1}], "W1")),
    ("stock", "create_reconciliation", ([{"item_code": "A", "qty": 1}], "W1")),
    ("stock", "create_material_request", ([{"item_code": "A", "qty": 1}],)),
    ("exceptions", "report", ("shortage",)),
    ("sales_orders", "create_delivery_note", ("SO-1", "W1", [])),
    ("sales", "create_order", ("C", [])),
    ("assets", "create_asset_movement", ([], "Transfer")),
    ("assets", "create_asset_repair", ("AST-1",)),
    ("assets", "complete_maintenance_log", ("LOG-1",)),
    ("hr", "submit_expense_claim", ("Travel", 10)),
    ("hr", "apply_leave", ("Casual", "2026-12-28", "2026-12-28")),
    ("hr", "apply_employee_advance", (10, "Trip")),
    ("hr", "apply_travel_request", ("Domestic", "Trip")),
    ("hr", "apply_shift_request", ("Day", "2026-12-28", "2026-12-28")),
    ("hr", "submit_todo_request", ("Laptop",)),
    ("hr", "submit_tax_declaration", ("2026", 10)),
    ("hr", "submit_timesheet", ("Dev", "a", "b", 1)),
    ("helpdesk", "create_ticket", ("VPN", "down")),
    ("helpdesk", "reply", ("HD-1", "hi")),
]


@pytest.mark.parametrize(("module", "endpoint", "args"), QUEUED_WRITES)
def test_resent_queue_item_is_written_once(module, endpoint, args):
    api = importlib.import_module(f"bude_api.api.{module}")
    stored = []

    def get_doc(data):
        return SimpleNamespace(insert=lambda **kw: stored.append(data))

    def get_all(doctype, filters, **kw):
        want = {field: value for field, _, value in filters}
        assert want.pop("owner") == "alice@example.com"
        return [row for row in stored if all(row[k] == v for k, v in want.items())]

    with patch.object(api, "frappe") as mock, patch.object(api, "_call") as write:
        mock.session.user = "alice@example.com"
        mock.get_doc.side_effect = get_doc
        mock.get_all.side_effect = get_all
        write.return_value = {"ok": False, "code": "VALIDATION_X"}
        getattr(api, endpoint)(*args, client_request_id="op-1")
        assert stored == []  # a rejected request may be sent again

        write.return_value = {"ok": True, "data": {"name": "DOC-1"}}
        first = getattr(api, endpoint)(*args, client_request_id="op-1")
        again = getattr(api, endpoint)(*args, client_request_id="op-1")
        assert first["data"] == again["data"] == {"name": "DOC-1"}
        assert write.call_count == 2

        getattr(api, endpoint)(*args, client_request_id="op-2")
        getattr(api, endpoint)(*args)
        assert write.call_count == 4


@patch("bude_api.api.hr.frappe")
def test_offline_punch_uses_the_shift_of_the_day_it_happened(mock):
    _hr(mock, shift={"name": "Day"})
    hr_api.check_in("IN", age=20 * HOUR, client_request_id="abc")
    filters = next(
        call.kwargs["filters"]
        for call in mock.get_list.call_args_list
        if call.args[0] == "Shift Assignment"
    )
    assert ["start_date", "<=", "2026-12-27"] in filters


@patch("bude_api.api.hr.frappe")
def test_travel_requests_without_permission_say_what_to_ask_for(mock):
    _hr(mock)
    employee = [{"name": "EMP-001", "user_id": "alice@example.com"}]

    def get_list(doctype, **kwargs):
        if doctype == "Travel Request":
            raise mock.PermissionError
        return employee

    mock.get_list.side_effect = get_list
    result = hr_api.travel_requests()
    assert result["code"] == "PERMISSION_DENIED"
    assert "Employee Self Service" in result["message"]


def test_two_copies_at_once_are_written_once(monkeypatch):
    """The phone resends while the first copy is still being saved."""
    import threading
    import time
    from contextlib import contextmanager

    from bude_api.services.common import idempotency

    lock, stored, writes = threading.Lock(), [], []

    @contextmanager
    def filelock(_name):
        with lock:
            yield

    monkeypatch.setattr(idempotency, "filelock", filelock)
    fake = MagicMock()
    fake.session.user = "alice"
    fake.get_all.side_effect = lambda *a, **kw: list(stored)
    fake.get_doc.side_effect = lambda data: SimpleNamespace(insert=lambda **kw: stored.append(data))

    def write():
        writes.append(1)
        time.sleep(0.05)
        return {"ok": True, "data": {"name": "STE-1"}}

    results = []
    copies = [
        threading.Thread(
            target=lambda: results.append(idempotency.run_once(fake, "svc", "r1", write))
        )
        for _ in range(2)
    ]
    [copy.start() for copy in copies]
    [copy.join() for copy in copies]
    assert len(writes) == 1
    assert [r["data"]["name"] for r in results] == ["STE-1", "STE-1"]


def test_a_request_inside_a_request_does_not_wait_for_itself(monkeypatch):
    from contextlib import contextmanager

    from bude_api.services.common import idempotency

    names = []

    @contextmanager
    def filelock(name):
        names.append(name)
        yield

    monkeypatch.setattr(idempotency, "filelock", filelock)
    fake = MagicMock()
    with idempotency.request_lock(fake, "r1"), idempotency.request_lock(fake, "r1"):
        pass
    assert len(names) == 1


@pytest.mark.parametrize(("sent", "flagged"), [(True, True), ("1", True), (0, False), ("false", False)])
def test_a_faked_location_is_recorded_but_not_refused(sent, flagged):
    with patch("bude_api.api.hr.frappe") as mock:
        _hr(mock)
        result = hr_api.check_in("IN", 11.0, 77.0, accuracy=8.5, mock_location=sent)
        payload = mock.get_doc.call_args.args[0]
    assert result["ok"] is True
    # HRMS has no "accuracy" field: a value under that name is silently lost.
    assert payload["bude_accuracy"] == 8.5
    assert payload.get("bude_mock_location") == (1 if flagged else None)
