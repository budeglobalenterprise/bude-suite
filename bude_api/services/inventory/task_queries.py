"""Grouped inventory.warehouse_tasks endpoints: task_queries."""

from ._warehouse_tasks_shared import *  # noqa: F401,F403

def list_open(limit: int = 100, company: str | None = None) -> dict:
    if frappe is None:
        return failure("Frappe not available.", code="ENV_NO_FRAPPE")

    try:
        limit = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        return failure("limit must be an integer.", code="VALIDATION_BAD_LIMIT")

    company = (company or "").strip() or None
    try:
        todos = _todos_by_reference()
    except frappe.PermissionError:
        return permission_denied()
    tasks = _cycle_count_tasks(todos)
    # Few roles may read every source (Asset Maintenance needs a manufacturing
    # role), so one the user can't open is left out instead of hiding the rest.
    for source in (_purchase_order_tasks, _sales_order_tasks, _asset_maintenance_tasks):
        try:
            tasks.extend(source(todos, company=company))
        except frappe.PermissionError:
            continue
    tasks.sort(key=_task_sort_key)
    return success(tasks[:limit])
