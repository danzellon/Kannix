# Database Overview

## Configuration

`app/database.py` requires `KAANIX_CLOUD_DATABASE_URL`. SQLite URLs receive `check_same_thread=False`; other URLs use a bounded pool. In `KAANIX_ENV=production`, configuration validation requires PostgreSQL, `KAANIX_PRODUCTION_CONFIRMATION=production` and an absolute persistent upload directory.

Alembic is configured by `alembic.ini` and `migrations/env.py`; the current migration chain runs from `0001_cloud_foundation` through `0031_purchase_line_foc_discount`. Do not use `Base.metadata.create_all()` as a migration replacement.

## Main model groups

| Area | Tables/models | Key relationships |
|---|---|---|
| Tenant | `companies`, `branches`, `company_settings` | Most business rows carry `company_id`; operational rows commonly carry `branch_id` |
| Identity | `cloud_users`, `cloud_user_permissions`, `cloud_user_branches`, `cloud_login_attempts` | Users belong to a company; branch mappings and permission overrides reference a user |
| Platform | `platform_admins`, `platform_audit` | Separate internal identity and tenant-control audit |
| Devices/sync | `devices`, `received_events`, `cloud_terminals`, `security_audit` | Devices belong to company/branch; received events reference device and tenant |
| Masters | `master_entities`, `inventory_categories`, `inventory_brands`, `inventory_category_brands`, `inventory_manufacturers`, `product_barcodes` | Products/customers/vendors are projected in `master_entities`; normalized inventory masters are tenant-scoped |
| Sales | `financial_entities`, `financial_lines`, `sale_payment_allocations`, `cloud_sale_requests` | Sale header in financial entities, lines by parent global ID, payments by sale ID, request idempotency by company/key |
| Sale corrections | `sale_corrections`, `sale_voids`, `sale_void_payment_reversals` | Immutable before/after/effect records reference the original sale |
| Delivery | `sale_delivery_expenses`, `sale_delivery_settlements`, `whatsapp_deliveries` | Delivery expenses/settlements reference sale, cash session/movement and user |
| Customers | `customer_ledger_entries`, `customer_payment_requests`, `sale_receivable_allocations` | Ledger rows reference customer global ID; allocations link sale, ledger and return facts |
| Inventory | `stock_movements`, `inventory_audit`, `warehouses` | Movements reference company/branch/warehouse and product global ID |
| Purchases | `cloud_purchase_drafts`, `cloud_purchase_draft_lines`, `purchase_post_requests`, `vendor_payment_allocations` | Lines reference purchase draft; posting/payment idempotency references purchase |
| Vendors | `vendor_ledger_entries`, `vendor_payment_requests` | Vendor payable journal keyed by vendor global ID; requests reference resulting ledger row |
| Returns | `return_documents`, `return_lines` | Return document references original sale/purchase; lines reference warehouse/stock movement |
| Expenses | `expense_categories` plus EXPENSE rows in `financial_entities` | Expense route records financial entity and optional cash movement/category facts |
| Vouchers | `voucher_types`, `vouchers` | Voucher references type, issuing/redeeming user and branches |
| POS sessions | `cash_sessions`, `cash_session_movements` | Session belongs to company/branch/opening user; movements reference session/user |
| Import/backup | `migration_imports`, `migration_import_errors`, `cloud_backups` | Import errors cascade from import; backups record migration/release/checksum metadata |
| Numbering | `document_sequences` | Per-company document-type sequence |

Primary keys are numeric `id` values, frequently using a SQLite-compatible integer variant. Cross-system business identities use `global_id` strings. Foreign keys above are declared in `app/models.py`; many projection relationships intentionally use global identifiers rather than ORM relationship properties.

## Business relationship summary

- A company has branches, users, settings, warehouses and all operational data.
- Products, customers and vendors are master projections identified by global IDs.
- A sale is a `financial_entities` row with `financial_lines`; payments and customer-credit allocations point to the sale ID.
- A purchase bill is a `cloud_purchase_drafts` row with draft lines. Posting creates stock movements, financial projections and vendor-payable facts.
- Customer debit/credit facts are immutable ledger entries; vendor credit/debit facts use a parallel payable ledger.
- Stock is derived from movements by product, branch and warehouse. Returns, purchases, sales and adjustments produce movements.
- Cash handling is tied to an open POS session and immutable cash movements. Sale/return/void/expense operations can reference those facts.

## Local data and synthetic records

The repository does not contain real customer data. It also does not currently ship a verified synthetic-data fixture or a supported command that creates the first platform admin/tenant/owner in a blank database. Do not copy production data to solve this. A reviewed dummy-data bootstrap is pending; until then, schema-only local setup can be verified, while authenticated workflows require an approved sanitized fixture.

## Confirmed migration/readiness concerns

1. Migration `0031` unconditionally adds `foc_quantity`, `sale_price` and `discount_amount`. A database where one of these columns was manually/pre-created can fail with a duplicate-column error. Inspect and repair only in a disposable clone; do not edit production history casually.
2. `/health/ready` compares `alembic_version` to `0021_document_sequences`, although the migration head is `0031_purchase_line_foc_discount`. A fully upgraded database therefore reports migration required.
3. Some migrations deliberately block downgrade because accounting/audit facts must not be silently discarded.

Never place database URLs, passwords or customer records in this documentation or source control.

