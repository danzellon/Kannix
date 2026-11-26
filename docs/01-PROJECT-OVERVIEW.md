# KAANIX Retail Master — Project Overview

## Purpose

KAANIX Retail Master is a multi-tenant retail and pet-shop point-of-sale application. It provides browser-based selling, customer credit, inventory, warehouses, purchase bills, vendor payables, expenses, vouchers, reports, POS cash sessions, user permissions and administration. The same repository also contains the one-way desktop-to-cloud synchronization receiver and a platform-administration area.

This guide describes the current source in this package. It does not describe the older Cloud POS project.

## Technology stack

| Layer | Current technology |
|---|---|
| Language | Python 3.11+ is the documented and dependency-compatible runtime |
| Web UI | Flask 3.1.2, Jinja2 templates, HTML5, CSS and plain JavaScript |
| Validation/API | Pydantic 2.11.7 |
| ORM/database | SQLAlchemy 2.0.43 and Alembic 1.16.4 |
| Production database | PostgreSQL 15+ through psycopg 3.2.9 |
| Disposable local database | SQLite through SQLAlchemy; not for production |
| Authentication | Server-side session, Argon2 password hashes, CSRF token validation |
| Import/export | openpyxl 3.1–3.x, CSV helpers |
| Barcode/images | python-barcode 0.16.1 and Pillow 12.3.0 |
| Deployment assets | Dockerfile, systemd/nginx examples and PostgreSQL role example |

The pinned versions are in `requirements.txt`. Use Python 3.11; Python 3.14 is not a supported setup for the pinned binary dependencies.

## Architecture

The application is a server-rendered Flask system:

1. `app.web_app.create_web_app()` creates the retail browser application.
2. It creates or receives a SQLAlchemy engine and opens one scoped database session per request.
3. `before_request` loads the signed-in user, enforces subscription state, CSRF and endpoint permissions.
4. Route modules query SQLAlchemy models and pass Python objects/dictionaries to Jinja templates.
5. Templates extend `app/web/templates/base.html` and generate the final HTML.
6. `base.html` loads the shared styles and JavaScript from `app/web/static/`.
7. Form submissions and JSON APIs call Python services that own sales, stock, payment and session rules.

The synchronization receiver is separate but shares models and services. `app.main.create_app()` exposes the Flask sync API. `app/main_fastapi.py` is a preserved compatibility/rollback adapter, not the primary Retail Master UI entry point.

## Database modes

`KAANIX_CLOUD_DATABASE_URL` selects the database. A URL beginning with `sqlite` enables SQLite-specific connection options. Production validation rejects anything other than PostgreSQL and also requires an explicit production confirmation and persistent upload directory.

SQLite is suitable only for an isolated, disposable developer database. Production PostgreSQL uses conservative connection-pool defaults. Both database types use the same SQLAlchemy models and Alembic chain. Never point a UI-development environment at a client or production database.

## Frontend/backend relationship

A route normally calls `render_template("name.html", key=value, ...)`. Jinja renders values with `{{ ... }}` and conditional/loop logic with `{% ... %}`. The shared context processor exposes the current user, company settings, permission helper `can(...)`, formatting helpers and pagination helpers.

Shared assets are loaded in `base.html`:

```html
<script defer src="{{ url_for('static', filename='navigation.js') }}"></script>
<link rel="stylesheet" href="{{ url_for('static', filename='dashboard.css') }}">
<link rel="stylesheet" href="{{ url_for('static', filename='app.css') }}">
```

Page-specific scripts are generally inline in their template. Offline POS uses `offline-pos.js`, `offline-shell.js` and `pos-sw.js`. Expense/voucher print styling is in `expense-voucher.css`.

## Authentication and permissions

Retail login is `/login`; platform administration has a separate `/platform/login`. Passwords use Argon2. State-changing requests require the session CSRF value. Tenant and branch filters are applied in route code.

Business profiles are Owner/Admin, Manager, Cashier and Accountant. Internally they map to roles and presets; per-user allow/deny overrides are stored in `cloud_user_permissions`. The endpoint-to-capability policy is `ENDPOINT_RIGHTS` in `app/web_app.py`. New or mismatched endpoints currently fall back to `__authenticated__`; see `10-KNOWN-ISSUES-AND-PENDING-WORK.md` before adding routes.

## Startup flow

1. Activate a Python 3.11 virtual environment and install `requirements.txt`.
2. Set an isolated `KAANIX_CLOUD_DATABASE_URL` and a development session secret.
3. Run `alembic upgrade head` against only the disposable database.
4. Start Flask with the `create_web_app` factory.
5. The factory validates configuration, creates the engine/session factory, registers core routes, then registers inventory, customers, vendors/purchases, expenses, analytics, warehouses, returns, corrections, voids, vouchers, POS sessions, settings, migration and platform routes.
6. A request loads the user and company, checks CSRF/permission rules, queries data, renders Jinja and returns HTML.
7. Stop the development server with `Ctrl+C`.

Production startup and deployment are intentionally outside this handover workflow.

