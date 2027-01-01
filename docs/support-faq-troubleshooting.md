# Support FAQ and troubleshooting

This guide collects common questions and first checks for the Bude Suite backend. It complements the README, CONTRIBUTING.md, and the documentation in this folder.

## Getting support

Search existing issues before opening a new one. Include the app area involved, such as Inventory, HR, Sales, or Helpdesk, the endpoint or screen, your Frappe and ERPNext versions, the exact error text, and steps to reproduce the problem with sample data.

Remove passwords, API keys, tokens, employee records, customer data, and production URLs from logs and screenshots. For security concerns, use the private reporting route in the repository if one is listed, and avoid posting exploit details publicly.

## FAQ

### What does this repository provide?

It provides the Frappe and ERPNext backend, `bude_api`, for the Bude Inventory, HR, Sales, and Helpdesk mobile apps.

### Where should backend code and tests go?

Backend code lives in `bude_api`. Follow nearby modules and the contribution guide for tests, naming, and API conventions.

### How should configuration be handled?

Use `.env.example` as the template for local configuration and keep real secrets in your environment, not in Git. Never commit production credentials.

### Which Python tooling is used?

The repository includes `pyproject.toml`, `requirements.txt`, and `uv.lock`. Follow the README and CONTRIBUTING.md for the supported setup and test commands.

## Troubleshooting

### The mobile app cannot reach the backend

Confirm the backend site is running, the app points to the correct host, and the user has permission for the requested doctype or method. Check server logs for the first error and note the endpoint without sharing tokens.

### Login or permission errors

Verify the user exists, is enabled, and has the roles required for the app area. Test with a sample user rather than an administrator account so permission gaps are visible.

### An API response is missing fields

Check the doctype, field permissions, and whether the record is in the expected state. Compare the response with a known sample record and include a redacted example in the report.

### Tests fail locally

Run the single failing test first, confirm dependencies match the lock file, and note whether the failure also happens on a clean checkout. Include the command and first failure.

### Data looks stale in the app

Refresh the relevant list, check whether the backend record changed, and look for background job or cache errors. Note timestamps so server and app behaviour can be compared.
