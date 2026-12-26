# Contributing to Bude Suite

Thanks for helping. Bug reports, setup feedback, documentation fixes and code are all welcome.

Questions before you start? [Join the Bude Suite community on WhatsApp](https://chat.whatsapp.com/KzGshLXYeaM9elVDAH1GaO).

## What you can work on

This repository contains the backend, `bude_api`, a Frappe app for ERPNext. The source of the four Flutter apps is not public, so app changes can't be made here. You can still report app bugs and request app features in [Issues](https://github.com/BUDEGlobalEnterprise/bude-suite/issues).

For anything larger than a small fix, open an issue first so we can agree on the approach before you spend time on it.

## Run the tests

You need Git and Python 3.10 or later. You don't need a Frappe bench, because the unit tests use stand-ins for Frappe.

```bash
git clone https://github.com/BUDEGlobalEnterprise/bude-suite.git
cd bude-suite
python -m venv .venv
```

Activate the environment:

- Linux or macOS: `source .venv/bin/activate`
- Windows PowerShell: `.venv\Scripts\Activate.ps1`

Then run:

```bash
python -m pip install pytest
python -m pytest
```

All tests should pass. Tests that need the private app source are skipped automatically.

## Try it on a real site

Use a test site, never a production one. Install the app on a Frappe bench that already has ERPNext 15 or 16:

```bash
bench get-app bude_api https://github.com/BUDEGlobalEnterprise/bude-suite.git
bench --site <test-site> install-app bude_api
bench restart
```

## Where things are

| Folder | What it holds |
|---|---|
| `bude_api/api/` | Public endpoints. Keep these thin. |
| `bude_api/services/` | Business logic |
| `bude_api/tests/` | Unit tests |
| `docs/` | Product, architecture and API documentation |

## Rules for code changes

- Store business data in standard ERPNext documents. Don't add a DocType without discussing it in an issue first.
- Respect the signed-in user's ERPNext permissions.
- Keep endpoints closed to guests unless there is a clear reason.
- Add or update a test when behaviour changes.
- Never commit passwords, keys or real customer data.

See the [development guidelines](docs/architecture/development-guidelines.md) and [API standards](docs/api-specifications/api-standards.md) for details.

## Open a pull request

1. Fork the repository and create a branch such as `fix/stock-transfer-error`.
2. Make one logical change.
3. Run `python -m pytest`.
4. Open a pull request that says what changed, why, and how you tested it.

By contributing, you agree that your work is released under this repository's [GPL-3.0 license](LICENSE).
