from unittest.mock import patch

from bude_api.api import scan as scan_api


@patch("bude_api.api.scan.frappe")
def test_resolve_epc_uses_internal_reads_for_asset(mock_frappe):
    def get_list(doctype, **kwargs):
        if doctype == "Asset":
            return [{"name": "AST-001", "asset_name": "Tablet", "bude_epc": "EPC-1"}]
        return []

    mock_frappe.get_all.side_effect = get_list

    result = scan_api.resolve_epc("EPC-1")

    assert result["ok"] is True
    assert result["data"]["match_type"] == "asset"
    assert result["data"]["asset"]["name"] == "AST-001"
    mock_frappe.get_list.assert_not_called()


@patch("bude_api.api.scan.frappe")
def test_resolve_epc_uses_internal_reads_for_barcode(mock_frappe):
    def get_list(doctype, **kwargs):
        if doctype == "Item Barcode":
            return [{"parent": "ITEM-1"}]
        if doctype == "Item":
            filters = kwargs.get("filters") or []
            if ["item_code", "=", "ITEM-1"] in filters:
                return [{"name": "ITEM-1", "item_code": "ITEM-1"}]
        return []

    mock_frappe.get_all.side_effect = get_list

    result = scan_api.resolve_epc("BAR-1")

    assert result["ok"] is True
    assert result["data"]["match_type"] == "item"
    assert result["data"]["item"]["item_code"] == "ITEM-1"
    mock_frappe.get_list.assert_not_called()


@patch("bude_api.api.scan.frappe")
def test_resolve_epc_returns_unregistered_when_no_permission_visible_match(mock_frappe):
    mock_frappe.get_all.return_value = []
    mock_frappe.get_list.return_value = []

    result = scan_api.resolve_epc("UNKNOWN")

    assert result["ok"] is True
    assert result["data"]["match_type"] is None


@patch("bude_api.api.scan.frappe")
def test_resolve_epc_finds_a_serial_number(mock_frappe):
    mock_frappe.get_all.return_value = []
    mock_frappe.has_permission.return_value = True
    mock_frappe.get_list.return_value = [{"name": "SN-1", "item_code": "ITEM-1"}]

    result = scan_api.resolve_epc("SN-1")

    assert result["data"]["match_type"] == "serial"
    assert result["data"]["serial"]["name"] == "SN-1"


@patch("bude_api.api.scan.frappe")
def test_resolve_epc_hides_serials_from_users_without_access(mock_frappe):
    mock_frappe.get_all.return_value = []
    mock_frappe.has_permission.return_value = False

    result = scan_api.resolve_epc("SN-1")

    assert result["data"]["match_type"] is None
    mock_frappe.get_list.assert_not_called()


def _tags(mock_frappe, *, serials=(), items=(), denied=()):
    """Answer get_list like ERPNext would for these serial numbers and items."""

    def get_list(doctype, filters, **kwargs):
        rows = {"Serial No": serials, "Item": items}[doctype]
        field, _, values = filters[0]
        values = {value.upper() for value in values}  # MariaDB ignores case
        return [row for row in rows if (row.get(field) or "").upper() in values]

    mock_frappe.get_list.side_effect = get_list
    mock_frappe.has_permission.side_effect = lambda doctype, _: doctype not in denied


_DRILL = {"name": "DRILL", "item_name": "Drill", "has_serial_no": 1, "has_batch_no": 0}
_CABLE = {"name": "CABLE", "item_name": "Cable", "bude_epc": "E3"}
_SN1 = {"name": "SN-1", "item_code": "DRILL", "warehouse": "Stores - A", "bude_epc": "E1"}


@patch("bude_api.api.scan.frappe")
def test_resolve_epcs_handles_serial_item_and_unknown_tags_together(mock_frappe):
    _tags(mock_frappe, serials=[_SN1], items=[_DRILL, _CABLE])

    result = scan_api.resolve_epcs(["e1", "E3", "E9", "E3"])

    matches = {row["epc"]: row for row in result["data"]["matches"]}
    assert set(matches) == {"e1", "E3"} or set(matches) == {"E3"}
    assert matches["E3"]["item_code"] == "CABLE"
    assert matches["E3"]["serial_no"] is None
    # The app reads these with the user's rights, never around them.
    mock_frappe.get_all.assert_not_called()


@patch("bude_api.api.scan.frappe")
def test_resolve_epcs_returns_where_a_serial_number_is(mock_frappe):
    _tags(mock_frappe, serials=[_SN1], items=[_DRILL])

    result = scan_api.resolve_epcs('["E1"]')

    assert result["data"]["matches"] == [
        {
            "epc": "E1",
            "item_code": "DRILL",
            "item_name": "Drill",
            "has_serial_no": True,
            "has_batch_no": False,
            "serial_no": "SN-1",
            "batch_no": None,
            "warehouse": "Stores - A",
        }
    ]


@patch("bude_api.api.scan.frappe")
def test_resolve_epcs_hides_what_the_user_may_not_read(mock_frappe):
    _tags(mock_frappe, serials=[_SN1], items=[_DRILL], denied=["Serial No"])
    assert scan_api.resolve_epcs(["E1"])["data"]["matches"] == []

    # A serial number whose item is hidden from this user.
    _tags(mock_frappe, serials=[_SN1], items=[])
    assert scan_api.resolve_epcs(["E1"])["data"]["matches"] == []

    _tags(mock_frappe, serials=[_SN1], items=[_DRILL], denied=["Item"])
    assert scan_api.resolve_epcs(["E1"])["code"] == "PERMISSION_DENIED"


@patch("bude_api.api.scan.frappe")
def test_resolve_epcs_rejects_bad_or_oversized_lists(mock_frappe):
    for bad in ("not json", '{"a": 1}', [1, 2], None):
        assert scan_api.resolve_epcs(bad)["code"] == "VALIDATION_BAD_EPCS"
    assert scan_api.resolve_epcs([" "])["code"] == "VALIDATION_REQUIRED"
    too_many = [f"E{n}" for n in range(201)]
    assert scan_api.resolve_epcs(too_many)["code"] == "VALIDATION_TOO_MANY"
    mock_frappe.get_list.assert_not_called()
