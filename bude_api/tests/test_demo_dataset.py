"""The demo content must be complete, and its loader's pure parts correct."""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from bude_api.services.hr import _mobile_shared as hr
from bude_api.services.inventory import items
from bude_api.services.sales import _mobile_shared as sales
from bude_api.services.sales_crm import provider

with patch.dict(sys.modules, {"frappe": sys.modules.get("frappe") or MagicMock()}):
    from bude_api.demo import cleanup, dataset


def test_files_only_point_at_records_that_exist():
    d = dataset.load_files()
    sales_, inv = d["sales"], d["inventory"]
    customers = {c["id"] for c in sales_["customers"]}
    parties = customers | {x["id"] for x in sales_["leads"]}
    for kind in ("sales_orders", "quotations", "invoices", "visits", "warranty_claims"):
        assert {r["customer"] for r in sales_[kind]} <= customers, kind
    assert {r["party"] for r in sales_["deals"]} <= parties
    assert {r["invoice"] for r in sales_["returns"]} <= {r["id"] for r in sales_["invoices"]}
    assert {r["supplier"] for r in inv["purchase_orders"]} <= {s["id"] for s in inv["suppliers"]}
    assert {t["customer"] for t in d["helpdesk"]["tickets"]} - {None} <= customers


def test_shortfall_is_what_stops_stock_going_negative():
    data = {
        "inventory": {
            "items": [{"item_code": "A", "opening_qty": 5}, {"item_code": "B", "opening_qty": 9}],
            "stock_moves": [
                {"day": -5, "item_code": "A", "qty": 4, "from_warehouse": "Stores", "to_warehouse": None},
                {"day": -1, "item_code": "A", "qty": 50, "from_warehouse": None, "to_warehouse": "Stores"},
            ],
            "stock_counts": [{"day": -2, "warehouse": "Stores", "lines": [
                {"item_code": "A", "counted_qty": 8, "system_qty": 9}]}],
        },
        "sales": {"sales_orders": [{"order_day": -4, "delivery_day": -3, "delivered_percent": 50,
                                    "lines": [{"item_code": "A", "qty": 6}]}]},
    }
    # 5 - 4 moved - 3 delivered - 1 lost in the count = 3 short; the later receipt is too late.
    assert dataset.stock_shortfalls(data) == {"A": 3}


def test_article_steps_become_a_numbered_list():
    assert dataset.article_html("Do this. 1. Open 2.5 mm key. 2. Close.") == (
        "<p>Do this.</p><ol><li>Open 2.5 mm key.</li><li>Close.</li></ol>")
    assert dataset.article_html("No steps.") == "<p>No steps.</p>"


def test_cleanup_undoes_newest_first(monkeypatch):
    removed = []
    cleaner = cleanup.DemoCleaner.__new__(cleanup.DemoCleaner)
    cleaner.manifest = {"order": [["Item", "I"], ["Stock Entry", "S"], ["Item", "J"]]}
    cleaner.report = {"deleted": {}, "warnings": []}
    monkeypatch.setattr(cleaner, "_delete_doc", lambda d, n, permanently: removed.append((d, n)) or True)
    monkeypatch.setattr(cleaner, "_delete_side_records", lambda *_: None)
    monkeypatch.setattr(cleanup, "DELETE_ORDER", [])
    try:
        cleaner.cleanup()
    except Exception:
        pass  # the report writing after the loop needs a site
    assert removed == [("Item", "J"), ("Stock Entry", "S"), ("Item", "I")]


def _meta(monkeypatch, module):
    # Real Frappe meta: only DocFields, never the standard columns.
    meta = SimpleNamespace(has_field=lambda f: f == "item_code")
    monkeypatch.setattr(module, "frappe", SimpleNamespace(get_meta=lambda _d: meta), raising=False)


def test_schema_filter_keeps_standard_columns(monkeypatch):
    for module in (hr, items, sales):
        _meta(monkeypatch, module)
        assert module._existing_fields("X", ["parent", "creation", "item_code", "nope"]) == [
            "parent", "creation", "item_code"], module.__name__


def test_standard_columns_are_never_writable():
    meta = SimpleNamespace(has_field=lambda f: f == "city")
    fake = SimpleNamespace(frappe=SimpleNamespace(get_meta=lambda _d: meta))
    fake.existing_fields = lambda d, f: provider.CrmProvider.existing_fields(fake, d, f)
    payload = {"city": "Coimbatore", "owner": "x", "docstatus": 1,
               "custom_fields": {"creation": "2020-01-01", "city": "Erode"}}
    assert provider.CrmProvider.writable_payload(fake, "Lead", payload) == {"city": "Erode"}


def test_loading_queues_no_email(monkeypatch):
    sent = []
    fake = MagicMock(sendmail=lambda **kw: sent.append(kw))
    fake.db.exists.return_value = False

    class Seeder:
        def __init__(self, *args):
            pass

        def seed_all(self):
            fake.sendmail(recipients=["someone@example.com"])
            return {"records": {}, "warnings": []}

    monkeypatch.setattr(dataset, "frappe", fake)
    monkeypatch.setattr(dataset, "DatasetSeeder", Seeder)
    monkeypatch.setattr(dataset, "require_write_guard", lambda **kw: None)
    dataset.run("BUDE-DEMO-TEST")
    assert sent == []
