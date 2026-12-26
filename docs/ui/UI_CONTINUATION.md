# UI continuation handoff

Last updated: 2026-08-12

## Start here before changing backend UI

1. Pull the latest `main` branch and confirm the Bude UI checkpoint is present.
2. Do not replace the Frappe theme files or hook entries. Extend them through the
   existing variables and component rules:
   - `bude_api/public/css/bude_theme.css`
   - `bude_api/public/css/bude_web_theme.css`
   - `bude_api/hooks.py`
3. Run the backend branding and health tests before and after backend UI work:

   ```bash
   .venv/bin/pytest -q \
     bude_api/tests/test_branding.py \
     bude_api/tests/test_health.py
   ```

4. On a Frappe bench, rebuild assets and clear the cache after CSS changes:

   ```bash
   bench build --app bude_api
   bench clear-cache
   ```

## Current UI foundation

Paths below that start with `mobile-app/` or `shared/` are in the separate mobile
app repository. Those folders do not exist in this repository, which holds the
`bude_api` backend and its docs.

- Company name: **Bude Global Enterprises**.
- Shared Flutter layout primitives live in
  `mobile-app/access_control/lib/src/ui/bude_layout.dart`.
- Colors, typography, cards, fields, buttons, navigation, sheets, dialogs, and
  light/dark behavior are centralized in each Flutter app's `core/theme` files.
- The design rules are documented in `shared/branding/DESIGN_SYSTEM.md`.
- The extended reference gallery is generated from
  `mobile-app/tools/screenshotter/mock-suite.html`.
- Live screens use signed-in Frappe users and actual ERP records. The South
  Indian names in the screenshot gallery are fictional presentation fixtures,
  not production data.

## Functional layouts already migrated

- Inventory: dashboard, stock catalogue, analytics, reports, assets, warehouses,
  and settings; scan, transfer, and cycle-count flows retain their operational
  components and real queue logic.
- HR: dashboard, attendance, leave, manager summary, notifications, profile,
  expenses, requests, shift roster, salary, and settings.
- Sales: dashboard, customers, customer 360, field day, visits, manager tools,
  CRM workspaces, new order/cart, collections, setup doctor, and settings.
- Helpdesk: support pulse, ticket list/detail, new ticket, agent queue, channels,
  automation, setup health, and settings.
- Frappe Desk and web pages: shared Bude theme and company branding through app
  hooks.

The migrated pages keep their real providers, navigation, searches, filters,
refresh actions, validations, offline queues, submissions, uploads, approvals,
and payment actions. Do not replace them with hard-coded mock data.

## Accessibility and responsive guardrails

- Shared layout tests cover a 320 px phone, 1.6x text, RTL, tablet, dark mode,
  and Android minimum tap targets.
- Every app-local `AppCard`/`AppListItem` copy has the same narrow RTL,
  large-text, dark-mode, and tap-target contract.
