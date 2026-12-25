"""Batch lookups shared by the item, tracking and stock endpoints.

ERPNext lets only Item Managers open the Batch list, yet store staff pick
batches on every stock form: its own batch picker reads them without a Batch
permission. These helpers do the same, so the caller must first confirm the
user can read the Item, and `batch_quantities` checks the warehouse itself.
"""


def read_batches(frappe, **query) -> list[dict]:
    return frappe.get_all("Batch", **query)


def can_read_item(frappe, item_code: str) -> bool:
    return bool(
        frappe.get_list("Item", filters=[["name", "=", item_code]], fields=["name"], limit=1)
    )


def batch_quantities(frappe, item_code: str, warehouse: str) -> dict[str, float]:
    """Quantity per batch in one warehouse, empty when the user can't see it.

    ERPNext does the counting: since v15 stock entries keep batches in a
    Serial and Batch Bundle, not in the ledger's own ``batch_no``.
    """
    if not frappe.get_list("Warehouse", filters=[["name", "=", warehouse]], fields=["name"], limit=1):
        return {}
    get_batch_qty = frappe.get_attr("erpnext.stock.doctype.batch.batch.get_batch_qty")
    quantities: dict[str, float] = {}
    # for_stock_levels keeps expired batches in; callers decide on expiry.
    for row in get_batch_qty(item_code=item_code, warehouse=warehouse, for_stock_levels=True) or []:
        batch_no = row.get("batch_no")
        quantities[batch_no] = quantities.get(batch_no, 0.0) + float(row.get("qty") or 0)
    return {batch_no: qty for batch_no, qty in quantities.items() if qty > 0}
