"""Asset reports follow the signed-in user's ERPNext read permissions."""

from unittest.mock import patch

from bude_api.api import reports as reports_api


def _allow(mock_frappe, *readable):
    mock_frappe.session.user = "someone@example.com"
    mock_frappe.utils.add_days.return_value = "2026-06-01"
    mock_frappe.has_permission.side_effect = lambda doctype, ptype="read": doctype in readable


@patch("bude_api.api.reports.frappe")
def test_reports_are_refused_without_read_permission(mock_frappe):
    _allow(mock_frappe)

    for result in (
        reports_api.asset_summary(),
        reports_api.asset_register(),
        reports_api.maintenance_history(),
        reports_api.asset_utilization(),
    ):
        assert result["code"] == "PERMISSION_DENIED"
    mock_frappe.get_list.assert_not_called()
    mock_frappe.get_all.assert_not_called()


@patch("bude_api.api.reports.frappe")
def test_summary_and_register_use_the_permission_aware_query(mock_frappe):
    _allow(mock_frappe, "Asset")
    mock_frappe.get_list.side_effect = lambda *a, **k: [
        {"status": "In Maintenance", "value_after_depreciation": 800, "purchase_amount": 1000}
    ]

    summary = reports_api.asset_summary()["data"]
    register = reports_api.asset_register()["data"]

    assert summary["total_value"] == 800 and summary["in_maintenance"] == 1
    assert summary["upcoming_maintenance"] is None
    assert register[0]["gross_purchase_amount"] == 1000
    assert {c.args[0] for c in mock_frappe.get_list.call_args_list} == {"Asset"}
    mock_frappe.get_all.assert_not_called()


@patch("bude_api.api.reports.frappe")
def test_history_leaves_out_repairs_the_user_cannot_read(mock_frappe):
    _allow(mock_frappe, "Asset Maintenance Log")
    mock_frappe.get_list.return_value = [{"name": "LOG-1", "asset_name": "AST-1", "task": "Oil"}]

    rows = reports_api.maintenance_history()["data"]

    assert [row["type"] for row in rows] == ["maintenance"]
    assert [c.args[0] for c in mock_frappe.get_list.call_args_list] == ["Asset Maintenance Log"]


@patch("bude_api.api.reports.frappe")
def test_utilization_counts_only_readable_movements(mock_frappe):
    _allow(mock_frappe, "Asset Movement")
    mock_frappe.get_list.return_value = [{"name": "MOV-1", "transaction_date": "2026-06-02"}]
    mock_frappe.get_all.return_value = [
        {"parent": "MOV-1", "asset": "AST-1"}, {"parent": "MOV-1", "asset": "AST-2"}
    ]

    rows = reports_api.asset_utilization()["data"]

    assert [(row["asset"], row["moves"]) for row in rows] == [("AST-1", 1), ("AST-2", 1)]
    assert mock_frappe.get_all.call_args.kwargs["filters"] == [["parent", "in", ["MOV-1"]]]
