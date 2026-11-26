# Module and Function Reference

## UI route modules

| File | Responsibility | Important handlers/functions | Templates/models/dependencies |
|---|---|---|---|
| `app/web_app.py` | Retail app factory, login/session/CSRF, permissions, dashboard, POS APIs, sales, appearance and users | `create_web_app`, `business_profile`, `business_role_label`, `financial_page`; routes `login`, `dashboard`, `pos_page`, `pos_create_sale`, `sales_page`, `sale_detail`, `sale_receipt`, `users_page`, `user_permissions` | Most core models; registers all modular route files |
| `app/admin_web.py` | Settings and administration | `register_admin_routes`; settings, logo, branches, terminals, activity, system and backup handlers | settings/branch/activity/system templates; `CompanySettings`, `Branch`, terminal/audit/backup models |
| `app/analytics_web.py` | Reports, filters, aggregates and CSV/XLSX output | `register_analytics_routes`, `_period`, `_stream_csv`; all `/reports/*` handlers | `analytics_report.html`, `profit_analysis.html`, `products_report.html`, reports index; financial/inventory/ledger models |
| `app/inventory_web.py` | Products, masters, stock, audit, import/export, barcode labels | `register_inventory_routes`, `_decimal`, `_quantity` | inventory templates; product master, category/brand, stock and audit models |
| `app/customer_web.py` | Customers, statements, credit payments and receipts | `register_customer_routes` | customer templates; `MasterProjection`, `CustomerLedgerEntry`, payment request/allocation models |
| `app/vendor_web.py` | Vendors, purchase drafts/bills, posting, payables and payments | `register_vendor_routes`, `cash`, `quantity`, `payable`, `purchase_returned`, `purchase_outstanding` | vendor/purchase templates; purchase draft/line, vendor ledger, allocations, stock models |
| `app/expense_web.py` | Expense register, create/detail/void and categories | `register_expense_routes` | expense templates; financial entities, categories, audits and cash sessions |
| `app/voucher_web.py` | Voucher types, issue, batch, verify, redeem, cancel and print | `register_voucher_routes` | voucher templates; `Voucher`, `VoucherType`, audit models |
| `app/cash_session_web.py` | Open/activate/move/close/print POS sessions | `register_cash_session_routes`, `_summary_totals` | cash-session templates; `CashSession`, `CashSessionMovement` and service module |
| `app/warehouse_web.py` | Warehouse CRUD and stock transfers | `register_warehouse_routes` | warehouse/transfer templates; warehouse, stock and audit models |
| `app/returns_web.py` | Sale and purchase return documents | `register_return_routes`, `sale_has_returns`, `number` | return templates; return/financial/stock/cash/ledger models |
| `app/sale_corrections.py` | Controlled sale edits | `register_sale_correction_routes`, `snapshot`, `money` | `sale_edit.html`; sale, payment, stock, ledger, correction and audit models |
| `app/sale_voids.py` | Controlled full-sale void | `register_sale_void_routes`, `money`, `signed_receivable` | `sale_void.html`; void, payment, cash, stock and receivable models |
| `app/migration_web.py` | Import upload, validation, preview, application and error exports | `register_migration_routes`, parsing/normalization helpers | migration templates; import, master and financial models |
| `app/platform_web.py` | Separate internal platform administration | `register_platform_routes` | platform templates; company, branch, user, backup and platform-audit models |

## Sensitive business/service modules

| File | Responsibility | Important API | UI developer rule |
|---|---|---|---|
| `app/cloud_pos.py` | Validates and commits a sale, lines, stock, payments, receivables and session cash | `create_cloud_sale`, `SaleValidationError` | Do not change for visual work |
| `app/cash_session_service.py` | Resolves, opens and records cash-session movements | `resolve_open_session`, `open_session`, `record` | Accounting-sensitive |
| `app/customer_credit.py` | Customer ledger balances and payments | `ledger_balance`, `post_payment` | Accounting-sensitive |
| `app/sale_payments.py` | Normalizes and persists multi-method sale payment allocations | `allocation_values`, `persist_allocations`, `presentation_method` | Accounting-sensitive |
| `app/payment_methods.py` | Configured method validation and cash/credit classification | `configured`, `validate`, `is_cash`, `is_credit` | Payment-sensitive |
| `app/document_numbers.py` | Locked per-tenant document numbering | `next_document_number` | Audit-sensitive |
| `app/barcode_allocator.py` | Allocates unique product barcodes | `allocate_barcode` | Data-sensitive |
| `app/service.py` | Applies received sync events to master/financial/stock projections | `apply_event` | Sync/business-sensitive |
| `app/reconciliation.py` | Reconciles company projections | `reconcile_company` | Data-integrity-sensitive |
| `app/integrity_checks.py` | Executes company integrity checks | `run_company_checks` | Read before changing data logic |
| `app/backup_service.py` | Creates/verifies/retains backup records | `run_backup`, `verify_backup`, `cleanup_expired_backups` | Infrastructure-sensitive |
| `app/whatsapp_service.py` | Normalizes recipient and sends/retries receipt messages | `dispatch_sale_receipt`, `retry_sale_receipt` | External integration; secrets stay in environment |

## Data, API and presentation modules

| File | Purpose |
|---|---|
| `app/models.py` | All SQLAlchemy tables and `now_utc`; schema changes require a reviewed migration |
| `app/database.py` | Reads database URL, validates production, creates engine and session factory |
| `app/schemas.py` | `EnrollmentRequest` and `EventRequest` API validation |
| `app/main.py` | Flask sync receiver: health, enrollment, device administration, events and masters |
| `app/main_fastapi.py` | Preserved FastAPI adapter for the same receiver API |
| `app/customer_metrics.py` | Customer aggregate subqueries and metrics |
| `app/customer_invoices_report.py` | Builds customer-invoice report rows |
| `app/presentation.py` | Quantity/date/date-time presentation helpers |
| `app/localization.py` | Translation and localized HTML output |

## Static modules

| File | Functions/responsibility |
|---|---|
| `navigation.js` | Sidebar flyout placement/open/close, hover/tap, keyboard, mobile drawer, collapse persistence |
| `offline-pos.js` | Indexed/offline POS data and synchronization behavior |
| `offline-shell.js` / `pos-sw.js` | Offline shell/service worker |
| `autocomplete.js` | Shared autocomplete behavior |
| `date-input.js` | Date-input normalization |
| `visibility-toggle.js` | Password visibility buttons |
| `quick-vendor.js` | Purchase screen quick-vendor behavior |

For every browser URL and template, use `03-SCREEN-TO-FILE-MAPPING.md`. Do not move validation/calculation logic into templates or JavaScript.

