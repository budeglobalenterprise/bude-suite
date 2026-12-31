from unittest.mock import patch

from bude_api.api import scan as scan_api


def _records(mock_frappe, visible=(), hidden=(), denied=()):
    """get_list sees `visible` (doctype, row) pairs, get_all sees `hidden` too."""

    def reader(pairs):
        def read(doctype, filters, **kwargs):
            field, _, value = filters[0]
            return [row for kind, row in pairs if kind == doctype and row.get(field) == value]

        return read

    mock_frappe.get_list.side_effect = reader(list(visible))
    mock_frappe.get_all.side_effect = reader([*visible, *hidden])
    mock_frappe.has_permission.side_effect = lambda doctype, _: doctype not in denied


@patch("bude_api.api.scan.frappe")
def test_resolve_epc_finds_asset_item_barcode_item_code_and_serial(mock_frappe):
    _records(
        mock_frappe,
        visible=[
            ("Asset", {"name": "AST-001", "bude_epc": "EPC-1"}),
            ("Item Barcode", {"parent": "ITEM-1", "barcode": "BAR-1"}),
            ("Item", {"name": "ITEM-1", "item_code": "ITEM-1", "bude_epc": "EPC-2"}),
            ("Serial No", {"name": "SN-1", "item_code": "ITEM-1", "bude_epc": "EPC-3"}),
        ],
    )

    def resolved(code):
        data = scan_api.resolve_epc(code)["data"]
        return data["match_type"], data[data["match_type"]]["name"]

    assert resolved("EPC-1") == ("asset", "AST-001")
    assert resolved("EPC-2") == ("item", "ITEM-1")
    assert resolved("EPC-3") == ("serial", "SN-1")
    assert resolved("BAR-1") == ("item", "ITEM-1")
    assert resolved("ITEM-1") == ("item", "ITEM-1")
    assert resolved("SN-1") == ("serial", "SN-1")
    assert scan_api.resolve_epc("UNKNOWN")["data"]["match_type"] is None


@patch("bude_api.api.scan.frappe")
def test_resolve_epc_reports_but_does_not_show_a_hidden_record(mock_frappe):
    hidden = [("Asset", {"name": "AST-SECRET", "bude_epc": "EPC-1"})]
    for denied in ((), ("Asset",)):  # hidden by a User Permission, then by role
        _records(mock_frappe, hidden=hidden, denied=denied)

        result = scan_api.resolve_epc("EPC-1")

        assert result["code"] == "PERMISSION_DENIED"
        assert "AST-SECRET" not in str(result)


@patch("bude_api.api.scan.frappe")
def test_resolve_epc_keeps_hidden_items_and_serials_unmatched(mock_frappe):
    _records(
        mock_frappe,
        hidden=[
            ("Item Barcode", {"parent": "ITEM-1", "barcode": "BAR-1"}),
            ("Item", {"name": "ITEM-1", "item_code": "ITEM-1"}),
            ("Serial No", {"name": "SN-1"}),
        ],
        denied=("Serial No",),
    )

    for code in ("BAR-1", "ITEM-1", "SN-1"):
        assert scan_api.resolve_epc(code)["data"]["match_type"] is None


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
