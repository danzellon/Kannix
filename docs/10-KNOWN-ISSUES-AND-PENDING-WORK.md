# Known Issues and Pending Work

## Confirmed defects

### Migration 0031 duplicate-column risk

`migrations/versions/0031_purchase_line_foc_discount.py` unconditionally adds `foc_quantity`, `sale_price` and `discount_amount` to `cloud_purchase_draft_lines`. If a database already contains one from manual/pre-release initialization, Alembic can fail with a duplicate-column error. This is a migration-readiness defect; do not “fix” a live database without a reviewed state-reconciliation plan.

### Readiness revision mismatch

`app/web_app.py:readiness` reports ready only when `alembic_version == "0021_document_sequences"`. The actual head is `0031_purchase_line_foc_discount`. A correctly upgraded database can therefore return HTTP 503 `migration_required`.

### Route-access permission mapping mismatches

The global hook uses `ENDPOINT_RIGHTS.get(request.endpoint, "__authenticated__")`. The following verified endpoint function names are not mapped under their actual names, even though similarly intended keys exist:

| Actual endpoint | Route | Intended capability/evidence |
|---|---|---|
| `customers_page_v3` | `/customers` | Map contains `customers_page: customers.view` |
| `vendor_list` | `/vendors` | Map contains `vendors_page: vendors.view` |
| `purchases_list` | `/purchases` | Map contains `purchases_page: purchases.view` |
| `purchase_detail` | `/purchases/<id>` | Map contains `purchase_detail_v4: purchases.view` |
| `customer_invoices_report` | `/reports/customer-invoices` | No explicit mapping; expected `reports.view` |

These routes still require authentication and route code applies tenant/branch filters, but named capability enforcement is not explicit. Audit all registered endpoints against `ENDPOINT_RIGHTS` and add regression tests before changing policy.

## Untested or incomplete coverage

- No comprehensive automated business, permission, browser or responsive test suite is shipped.
- No supported synthetic fixture/first-user bootstrap is shipped, preventing reproducible authenticated testing from a blank database.
- Full sale, return, edit, void, purchase posting, vendor/customer settlement, voucher and POS-session workflows were not executed against a database during documentation.
- Offline POS/service-worker behavior and WhatsApp delivery require dedicated integration tests.
- PostgreSQL-specific migration, locking and query behavior cannot be proven by SQLite-only testing.
- FastAPI rollback adapter parity should be independently verified if it remains operationally relevant.

## Future requirements

### Subscription package implementation

Basic company subscription status, dates, plan text and platform controls exist, but a complete subscription-package/entitlement implementation is not present. Future work must define packages, limits, billing/renewal behavior, enforcement and audit semantics before UI is added.

### Central Portal integration

No completed Central Portal integration was found. Treat it as future architecture work requiring API contracts, authentication, tenant mapping, error/retry handling and security review. Do not simulate it by coupling UI templates directly to an external service.

## Purchase Bills status

The current source includes FOC quantity, sale-price snapshot, discount amount, margin display, total calculations and received quantity (`paid quantity + FOC`) in purchase workflows. The purchase list ordering uses a database-portable `CASE` expression instead of `greatest`. These are present in source but require migration and end-to-end database testing after the migration defects are resolved.

