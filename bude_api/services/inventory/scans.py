"""RFID/barcode resolution endpoints.

    GET/POST /api/method/bude_api.api.scan.resolve_epc    (auth required)
    GET/POST /api/method/bude_api.api.scan.resolve_epcs   (auth required)

Resolves a scanned EPC (or barcode) to a record, trying in order:
Asset.bude_epc → Serial No.bude_epc → Item.bude_epc → Item Barcode → item code
→ serial number.
All reads use standard ERPNext DocTypes + the bude_epc Custom Field.
"""

import json

try:
    import frappe
except ImportError:
    frappe = None

from ...utils.response import failure, success
from ..common.permissions import permission_denied

_ITEM_FIELDS = [
    "name",
    "item_code",
    "item_name",
    "description",
    "stock_uom",
    "has_batch_no",
    "has_serial_no",
    "create_new_batch",
    "image",
    "disabled",
]

_ASSET_FIELDS = [
    "name",
    "asset_name",
    "item_code",
    "asset_category",
    "location",
    "custodian",
    "status",
    "bude_epc",
]

_SERIAL_FIELDS = [
    "name",
    "item_code",
    "item_name",
    "warehouse",
    "status",
    "batch_no",
    "bude_epc",
]


MAX_EPCS = 200


def _whitelist(allow_guest: bool = False):
    if frappe is None:

        def decorator(fn):
            return fn

        return decorator
    return frappe.whitelist(allow_guest=allow_guest, methods=["GET", "POST"])


def _readable(doctype: str, filters: list, fields: list[str]) -> dict | None:
    """The first match this user's own ERPNext permissions let them read."""
    if not frappe.has_permission(doctype, "read"):
        return None
    rows = frappe.get_list(doctype, filters=filters, fields=fields, limit=1)
    return rows[0] if rows else None


@_whitelist()
def resolve_epc(epc: str) -> dict:
    """Resolve a scanned EPC to an asset, serial, or item.

    Returns {match_type, asset?|serial?|item?}. match_type is null when the
    tag isn't registered anywhere — the client can then offer to bind it.
    Reads follow the user's own ERPNext permissions.
    """
    epc = (epc or "").strip()
    if not epc:
        return failure("epc is required.", code="VALIDATION_REQUIRED")
    if frappe is None:
        return failure("Frappe not available.", code="ENV_NO_FRAPPE")

    # A tag stays with one record, so a tag on a record this user may not see is
    # reported as such: "not registered" would invite them to bind it again.
    for match_type, doctype, fields in (
        ("asset", "Asset", _ASSET_FIELDS),
        ("serial", "Serial No", _SERIAL_FIELDS),
        ("item", "Item", _ITEM_FIELDS),
    ):
        tagged = [["bude_epc", "=", epc]]
        record = _readable(doctype, tagged, fields)
        if record:
            return success({"match_type": match_type, match_type: record})
        if frappe.get_all(doctype, filters=tagged, fields=["name"], limit=1):
            return permission_denied(
                "This tag belongs to a record you do not have permission to see."
            )

    # Fallback: a plain barcode stored on the Item Barcode child table, which
    # has no permissions of its own. The Item read below decides.
    barcode_rows = frappe.get_all(
        "Item Barcode", filters=[["barcode", "=", epc]], fields=["parent"], limit=1
    )
    # Then a typed item code — the Lookup box offers "EPC, barcode, or item
    # code", and without this an item code was offered for binding as a tag.
    for item_code in [row["parent"] for row in barcode_rows] + [epc]:
        item = _readable("Item", [["item_code", "=", item_code]], _ITEM_FIELDS)
        if item:
            return success({"match_type": "item", "item": item})

    # Last: a typed or scanned serial number.
    serial = _readable("Serial No", [["name", "=", epc]], _SERIAL_FIELDS)
    if serial:
        return success({"match_type": "serial", "serial": serial})

    return success({"match_type": None})


@_whitelist()
def resolve_epcs(epcs) -> dict:
    """What a batch of RFID tags is attached to, for counting stock.

    `epcs` is a list, or a JSON list, of at most MAX_EPCS tags. Returns
    {"matches": [{epc, item_code, item_name, has_serial_no, has_batch_no,
    serial_no, batch_no, warehouse}]}. serial_no, batch_no and warehouse are
    None for a tag attached to an item instead of one serial number.

    Reads follow the user's own ERPNext permissions. A tag that is unknown, or
    on a record this user may not see, is left out of `matches`.
    """
    if isinstance(epcs, str):
        try:
            epcs = json.loads(epcs)
        except ValueError:
            epcs = None
    if not isinstance(epcs, list) or not all(isinstance(epc, str) for epc in epcs):
        return failure("epcs must be a list of tags.", code="VALIDATION_BAD_EPCS")
    # Compared in upper case: databases differ in whether "ab" matches "AB".
    wanted = {epc.strip().upper(): epc.strip() for epc in epcs if epc.strip()}
    if not wanted:
        return failure("epcs is required.", code="VALIDATION_REQUIRED")
    if len(wanted) > MAX_EPCS:
        return failure(f"Send at most {MAX_EPCS} tags at a time.", code="VALIDATION_TOO_MANY")
    if frappe is None:
        return failure("Frappe not available.", code="ENV_NO_FRAPPE")
    if not frappe.has_permission("Item", "read"):
        return failure("You are not allowed to read items.", code="PERMISSION_DENIED")

    serials = []
    if frappe.has_permission("Serial No", "read"):
        serials = frappe.get_list(
            "Serial No",
            filters=[["bude_epc", "in", list(wanted.values())]],
            fields=_SERIAL_FIELDS,
            limit=0,
        )
    fields = ["name", "item_name", "has_batch_no", "has_serial_no", "bude_epc"]
    tagged_items = frappe.get_list(
        "Item",
        filters=[["bude_epc", "in", list(wanted.values())]],
        fields=fields,
        limit=0,
    )
    items = {item["name"]: item for item in tagged_items}
    missing = {serial["item_code"] for serial in serials} - set(items)
    if missing:
        for item in frappe.get_list(
            "Item", filters=[["name", "in", sorted(missing)]], fields=fields, limit=0
        ):
            items[item["name"]] = item

    matches: dict = {}

    def add(epc, item, serial=None):
        key = (epc or "").strip().upper()
        # A serial number wins over an item, as in resolve_epc.
        if item is None or key not in wanted or key in matches:
            return
        serial = serial or {}
        matches[key] = {
            "epc": wanted[key],
            "item_code": item["name"],
            "item_name": item.get("item_name"),
            "has_serial_no": bool(item.get("has_serial_no")),
            "has_batch_no": bool(item.get("has_batch_no")),
            "serial_no": serial.get("name"),
            "batch_no": serial.get("batch_no"),
            "warehouse": serial.get("warehouse"),
        }

    for serial in serials:
        add(serial.get("bude_epc"), items.get(serial["item_code"]), serial)
    for item in tagged_items:
        add(item.get("bude_epc"), item)
    return success({"matches": list(matches.values())})
