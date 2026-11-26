# Folder Structure

Generated from the current package. `.git`, `.venv`, caches, bytecode, screenshots and generated handover ZIP files are excluded.

```text
KAANIX-RETAIL-MASTER/
├── app/
│   ├── web/
│   │   ├── static/
│   │   │   ├── app.css
│   │   │   ├── dashboard.css
│   │   │   ├── expense-voucher.css
│   │   │   ├── navigation.js
│   │   │   ├── autocomplete.js
│   │   │   ├── date-input.js
│   │   │   ├── visibility-toggle.js
│   │   │   ├── offline-pos.js
│   │   │   ├── offline-shell.js
│   │   │   ├── pos-sw.js
│   │   │   ├── quick-vendor.js
│   │   │   ├── manifest.json
│   │   │   └── kaanix-pos-logo.png
│   │   └── templates/                 (all Jinja screens and partials)
│   ├── web_app.py                     (retail UI factory, auth, permissions, POS/sales/users)
│   ├── admin_web.py                   (settings, branches, terminals, activity, system)
│   ├── analytics_web.py               (reports and exports)
│   ├── inventory_web.py               (products, categories, stock, imports, barcodes)
│   ├── customer_web.py                (customers, credit, statements, payments)
│   ├── vendor_web.py                  (vendors, purchase bills, vendor payments)
│   ├── expense_web.py                 (expenses and categories)
│   ├── voucher_web.py                 (voucher lifecycle)
│   ├── cash_session_web.py            (POS session screens/actions)
│   ├── warehouse_web.py               (warehouses and transfers)
│   ├── returns_web.py                 (sale/purchase returns)
│   ├── sale_corrections.py            (sale editing/corrections)
│   ├── sale_voids.py                  (sale void workflow)
│   ├── platform_web.py                (internal platform admin UI)
│   ├── migration_web.py               (data import workflow)
│   ├── main.py                        (Flask sync API)
│   ├── main_fastapi.py                (preserved FastAPI adapter)
│   ├── models.py                      (SQLAlchemy model definitions)
│   ├── database.py                    (engine and session setup)
│   ├── schemas.py                     (Pydantic API schemas)
│   ├── service.py                     (sync-event application)
│   ├── cloud_pos.py                   (sale creation business service)
│   ├── cash_session_service.py        (cash-session rules)
│   ├── customer_credit.py             (customer ledger/payment rules)
│   ├── sale_payments.py               (sale payment allocation rules)
│   ├── payment_methods.py             (payment configuration/validation)
│   ├── document_numbers.py            (tenant document sequences)
│   ├── barcode_allocator.py           (barcode assignment)
│   ├── customer_metrics.py            (customer aggregates)
│   ├── customer_invoices_report.py    (invoice report rows)
│   ├── presentation.py                (display formatting)
│   ├── localization.py                (translation/localized HTML)
│   ├── reconciliation.py              (company reconciliation)
│   ├── integrity_checks.py            (database integrity checks)
│   ├── backup_service.py              (backup metadata and verification)
│   └── whatsapp_service.py            (receipt message delivery)
├── migrations/
│   ├── env.py
│   └── versions/
│       ├── 0001_cloud_foundation.py
│       ├── ...
│       └── 0031_purchase_line_foc_discount.py
├── db-init/
│   └── 01-create-runtime.sh
├── deploy/
│   ├── kaanix-cloud.service
│   ├── nginx-staging.conf
│   ├── logrotate.conf
│   └── postgresql-roles.sql.example
├── docs/                             (this developer handbook)
├── alembic.ini
├── Dockerfile
├── requirements.txt
└── README.md
```

## UI developer routing guide

| Path | Type | Purpose | Normally changed for UI work? |
|---|---|---|---|
| `app/web/templates/` | Frontend | Jinja page markup and page-local scripts | Yes |
| `app/web/static/dashboard.css` | Frontend | Primary design system, navigation and responsive layout | Yes, carefully |
| `app/web/static/app.css` | Frontend | Supplemental page/responsive rules | Sometimes |
| `app/web/static/navigation.js` | Frontend | Sidebar hover, tap, collapse and keyboard behavior | Yes, with desktop/mobile tests |
| Other `app/web/static/*.js` | Frontend | Focused controls/offline POS | Only for the corresponding feature |
| `app/*_web.py` | Backend/controller | Routes, queries, validation and template data | Only with approval when data behavior changes |
| `app/web_app.py` | Security/controller | App factory, auth, permissions, POS and core routes | Approval required except reviewed presentation-only context changes |
| `app/models.py` | Database/business | Persistent schema model | No for ordinary UI work |
| `app/cloud_pos.py`, ledger/payment/session services | Business logic | Accounting, stock and money behavior | No without explicit approval |
| `migrations/` | Database | Schema evolution | No without explicit approval and migration review |
| `deploy/`, `db-init/`, `Dockerfile` | Deployment | Server/database runtime | No for UI work |

The template folder currently contains 82 HTML files. Key templates are mapped in `03-SCREEN-TO-FILE-MAPPING.md`; print templates and partials are included there where relevant.

