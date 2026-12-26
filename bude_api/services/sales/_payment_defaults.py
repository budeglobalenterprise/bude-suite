"""Payment Entry values the ERPNext form fills in the browser, not on the server."""

from ...utils.response import failure


def complete_payment(frappe, doc_data: dict) -> dict | None:
    """Add the company, the account that receives the money and a reference date.

    Without ``paid_to`` ERPNext can't work out the exchange rate and rejects the
    payment with "Target Exchange Rate is mandatory", even in one currency.
    Returns a failure envelope, or None when ``doc_data`` is ready to insert.
    """
    company = doc_data.get("company")
    if not company and doc_data["references"]:
        invoice = doc_data["references"][0]["reference_name"]
        company = frappe.db.get_value("Sales Invoice", invoice, "company")
    company = company or frappe.defaults.get_user_default("Company")
    mode = doc_data["mode_of_payment"]
    account = company and frappe.db.get_value(
        "Mode of Payment Account", {"parent": mode, "company": company}, "default_account"
    )
    if not account:
        return failure(
            f"Mode of Payment '{mode}' has no default account"
            f"{f' for {company}' if company else ''}. Ask an accounts user to set it in ERPNext.",
            code="VALIDATION_PAYMENT_ACCOUNT",
        )
    doc_data["company"] = company
    doc_data["paid_to"] = account
    if doc_data.get("reference_no") and not doc_data.get("reference_date"):
        doc_data["reference_date"] = frappe.utils.today()
    return None
