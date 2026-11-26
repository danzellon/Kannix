# KAANIX Retail Master — Developer Handbook

This consolidated handbook is the onboarding entry point for the current Retail Master source. The numbered chapters in this folder contain the exhaustive tables and examples; this document brings the complete working model together in one place.

## 1. Product and architecture

KAANIX Retail Master is a multi-tenant browser POS for selling, POS cash sessions, customers and Udhar, inventory and warehouses, purchase bills and vendors, expenses, vouchers, reporting, appearance and administration. It also includes a one-way sync receiver and separate platform administration.

The supported stack is Python 3.11+, Flask 3.1.2, Jinja, plain JavaScript/CSS, SQLAlchemy 2.0.43, Alembic 1.16.4, Pydantic 2.11.7 and PostgreSQL 15+ in production. SQLite is supported only for disposable development. See [Project Overview](01-PROJECT-OVERVIEW.md).

`app.web_app.create_web_app()` assembles the retail UI. It creates a database session per request, loads the signed-in user/company, validates CSRF, applies endpoint permission and tenant/branch scope, and invokes a route. Routes query models, call sensitive services, then render templates. `base.html` supplies the top bar/sidebar and loads shared assets.

## 2. Where code lives

- `app/web/templates/`: server-rendered screens, inline page behavior and print layouts.
- `app/web/static/dashboard.css`: primary design system and responsive navigation.
- `app/web/static/navigation.js`: sidebar hover/tap/collapse/drawer behavior.
- `app/*_web.py`: modular page routes.
- `app/web_app.py`: factory, auth, permission map, POS/sales/users.
- `app/models.py`: database schema models.
- `app/cloud_pos.py`, `cash_session_service.py`, credit/payment/return/void modules: sensitive business rules.
- `migrations/versions/`: 31 ordered Alembic migrations.

The full source tree and per-file UI guidance are in [Folder Structure](02-FOLDER-STRUCTURE.md); functions and dependencies are in [Module Reference](05-MODULE-AND-FUNCTION-REFERENCE.md).

## 3. Screen map

The retail landing page is `/`. Sales includes `/pos`, `/pos-sessions`, `/sales`, sale details/edit/return/void/receipt, customers and outstanding credit. Inventory includes products, categories/brands, stock, history, audit, import, barcodes, warehouses and transfers. Purchases includes bills, create/edit/detail/print/return, vendors and payables. Expenses and vouchers have register/create/detail or issue/verify/type workflows. Reports provide sales, supplier, profit, items, customers, payments, expense, purchase, product, invoice, stock, Udhar and payables views. Administration covers business/POS/receipt/inventory/credit/purchase settings, payment methods, branches, users/permissions, activity, system and import.

Use [Screen-to-File Mapping](03-SCREEN-TO-FILE-MAPPING.md) for every verified URL, template, route file, CSS class and permission. Use [Quick Reference](QUICK-REFERENCE-SCREEN-MAP.md) during day-to-day UI work.

## 4. UI system

Roboto is applied to UI controls and tables, with Segoe UI/Arial fallback. Body attributes select light/dark and purple/blue/red/green accents. Reusable variables drive surfaces, text, primary states, controls, cards and navigation.

The sidebar is 228px expanded and 72px collapsed on desktop. Fine-pointer hover opens a compact attached flyout immediately; smaller groups are one column and long groups use `.nav-flyout-wide` with two columns. Touch uses tap. At 760px and below, navigation becomes an off-canvas drawer and flyouts are one-column in-flow lists with no horizontal page overflow. Keyboard arrows and Escape are supported.

KPI cards use `.metrics` with compact 62px minimum height; report cards use `.report-cards` with compact 68px minimum height. Primary actions use `.action-button`/`.primary`, secondary actions use `.action-secondary`, and destructive actions use `.action-danger`/`.danger`. Table headings are `#000` in light mode and light text in dark mode. See [UI Design System](04-UI-DESIGN-SYSTEM.md) for exact current CSS.

## 5. Authentication and permissions

Retail and platform sessions are separate. Retail password hashes use Argon2; state-changing requests require CSRF. Business profiles map to underlying roles/presets: Owner/Admin (`ROLE_DEFAULT`), Manager (`STORE_MANAGER`), Cashier (`CASHIER`) and Accountant (`ACCOUNTANT`). Per-user overrides can allow or deny named capabilities.

`ENDPOINT_RIGHTS` maps Flask endpoint names to capabilities. Owner/Admin has sensitive administrative access; `sales.void` is restricted to admin roles. Branch scope is enforced separately. Never hide a link as a substitute for backend authorization.

Known mismatch: the permission hook defaults an unmapped endpoint to authenticated access. Actual names `customers_page_v3`, `vendor_list`, `purchases_list`, `purchase_detail` and `customer_invoices_report` lack matching explicit keys. See [Known Issues](10-KNOWN-ISSUES-AND-PENDING-WORK.md).

## 6. Data model

Companies own branches, settings, users, warehouses and all business records. Master projections represent products/customers/vendors. Financial entities and lines represent sales/legacy finance; sales link payment allocations, receivable allocations, corrections, voids and delivery facts. Purchase drafts own purchase lines and create stock/payable facts when posted. Customer and vendor ledgers are immutable journals. Stock is derived from movements. POS cash sessions own cash movements. Returns reference their original document and stock/cash effects.

The current migration head is `0031_purchase_line_foc_discount`. It adds FOC quantity, sale price and discount amount to purchase lines. Details and relationships are in [Database Overview](06-DATABASE-OVERVIEW.md).

## 7. UI development workflow

Locate the screen in the mapping, identify its template/route/permission, and search for an existing component before adding CSS. Preserve form field names and Jinja permission conditions. Keep calculations and validation in Python services. Test all theme modes/accents, expanded/collapsed navigation, desktop hover, tablet tap, mobile drawer, keyboard behavior and print layouts when applicable.

Practical file/class guidance for products, purchase bills, sales, POS, receipts, forms and components is in [Common UI Tasks](07-COMMON-UI-TASKS.md).

## 8. Local setup

Use Python 3.11, a project `.venv`, `pip install -r requirements.txt`, and an isolated URL such as `sqlite:///kaanix-dev.sqlite3`. Run `python -m alembic upgrade head` and verify `python -m alembic current`. Never use production/customer data.

The source does not ship a supported synthetic fixture or first-user bootstrap, so authenticated testing from a blank database requires an approved sanitized fixture. Do not invent default credentials. Static checks include Python compilation, Jinja parsing, `node --check` and `git diff --check`. Complete commands and troubleshooting are in [Local Setup and Testing](08-LOCAL-SETUP-AND-TESTING.md).

## 9. Safety

Routine UI work stays in templates and static assets. Models, migrations, permissions, authentication, tenant/branch queries, sales/purchase totals, stock, ledgers, payments, POS sessions, returns, voids, sync and deployment require explicit approval. Do not access production databases, VPS/cPanel or live client installations. Do not commit secrets or real customer data. Submit changes for review and do not deploy from this package. See [Development Safety Rules](09-DEVELOPMENT-SAFETY-RULES.md).

## 10. Known issues and pending work

- Migration 0031 can hit duplicate columns when a database was pre-mutated outside the expected chain.
- `/health/ready` expects revision 0021 although head is 0031.
- Route endpoint/right-name mismatches require an access-control audit and tests.
- Automated business/permission/browser coverage and a supported synthetic fixture are missing.
- Offline POS, WhatsApp and PostgreSQL-specific behavior require integration testing.
- Complete subscription packages and Central Portal integration are future requirements, not completed features.

Read [Known Issues](10-KNOWN-ISSUES-AND-PENDING-WORK.md) before migration, route, permission or platform work. Complete the [Onboarding Checklist](DEVELOPER-ONBOARDING-CHECKLIST.md) before the first change.

