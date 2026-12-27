from unittest.mock import patch

from bude_api.api import companies as companies_api


@patch("bude_api.api.companies.frappe")
def test_list_companies_returns_rows(mock_frappe):
    mock_frappe.get_list.return_value = [
        {"name": "Acme Inc", "company_name": "Acme Inc", "default_currency": "USD", "country": "United States"},
        {"name": "Acme Gulf", "company_name": "Acme Gulf", "default_currency": "AED", "country": "UAE"},
    ]
    mock_frappe.defaults.get_user_default.return_value = "Acme Gulf"

    result = companies_api.list_companies()

    assert result["ok"] is True
    assert len(result["data"]) == 2
    assert result["data"][0]["name"] == "Acme Inc"
    assert [c["is_default"] for c in result["data"]] == [False, True]


@patch("bude_api.api.companies.frappe")
def test_list_companies_respects_limit(mock_frappe):
    mock_frappe.get_list.return_value = []

    companies_api.list_companies(limit=5)

    mock_frappe.get_list.assert_called_once()
    _, kwargs = mock_frappe.get_list.call_args
    assert kwargs["limit"] == 5
