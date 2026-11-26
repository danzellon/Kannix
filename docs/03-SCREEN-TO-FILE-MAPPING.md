# Screen-to-File Mapping

JavaScript is `navigation.js` plus any template-inline script unless another file is named. Shared CSS is `dashboard.css` and `app.css`. “Authenticated fallback” means the endpoint currently has no matching `ENDPOINT_RIGHTS` key and receives the global authenticated-only default; this is a security review item, not the intended final policy.

| Module | Screen | Browser URL | HTML template | Python route file | JavaScript | Main CSS classes | Required permission |
|---|---|---|---|---|---|---|---|
| Login | Retail login | `/login` | `login.html` | `app/web_app.py` | visibility-toggle | login-shell, login-card | Public |
| Overview | Dashboard | `/` | `dashboard.html` | `app/web_app.py` | shared | metrics, split, panel | `dashboard.view` |
| Sales | Sell / POS | `/pos` | `pos.html` | `app/web_app.py` | template inline, offline-pos | pos-shell, product-grid, bill-panel | `sales.create` |
| Sales | Offline POS shell | `/offline-pos-shell` | `offline_pos.html` | `app/web_app.py` | offline-shell | offline-shell | `sales.create` |
| Sales | POS Sessions | `/pos-sessions` | `cash_sessions.html` | `app/cash_session_web.py` | inline | session-grid, metrics | `pos_sessions.view` |
| Sales | POS Session detail | `/pos-sessions/<id>` | `cash_session_detail.html` | `app/cash_session_web.py` | inline | session-summary, session-movement-form | `pos_sessions.view` plus action checks |
| Sales | POS Session print | `/pos-sessions/<id>/print` | `cash_session_print.html` | `app/cash_session_web.py` | none | print layout | `pos_sessions.view` |
| Sales | Sales History | `/sales` | `financial_list.html` | `app/web_app.py` | inline | filter-bar, table-panel | `sales.view` |
| Sales | Sale details | `/sales/<id>` | `financial_detail.html` | `app/web_app.py` | inline | detail-grid, panel | `sales.view` |
| Sales | Edit sale | `/sales/<id>/edit` | `sale_edit.html` | `app/sale_corrections.py` | inline | inventory-form, table-panel | `sales.edit` |
| Sales | Sale return | `/sales/<id>/return` | `return_form.html` | `app/returns_web.py` | inline | return-form | `sales.return` |
| Sales | Return details | `/sales/returns/<id>` | `return_detail.html` | `app/returns_web.py` | none | panel, table-panel | `sales.view` |
| Sales | Void sale | `/sales/<id>/void` | `sale_void.html` | `app/sale_voids.py` | inline | danger, panel | `sales.void` (Owner/Admin only) |
| Sales | Receipt | `/sales/<id>/receipt` | `sale_receipt.html` | `app/web_app.py` | print | receipt | `sales.print` |
| Customers | Customer list | `/customers` | `customers.html` | `app/customer_web.py` | inline | metrics, filter-bar, table-panel | Authenticated fallback; intended `customers.view` |
| Customers | New/edit customer | `/customers/new`, `/customers/<id>/edit` | `customer_form.html` | `app/customer_web.py` | inline | inventory-form, form-grid | `customers.create` / `customers.edit` |
| Customers | Customer detail | `/customers/<id>` | `customer_detail.html` | `app/customer_web.py` | inline | metrics, ledger | `customers.view` |
| Customers | Statement | `/customers/<id>/statement` | `customer_statement.html` | `app/customer_web.py` | none | statement | `customers.view` |
| Customers | Payment receipt | `/customers/<id>/payments/<entry>/receipt` | `customer_payment_receipt.html` | `app/customer_web.py` | none | receipt | `customers.view` |
| Customers | Customer Udhar | `/outstanding-credit` | `outstanding_customers.html` | `app/customer_web.py` | inline | metrics, table-panel | `credit.manage` |
| Inventory | Products | `/products` | `inventory_products.html` | `app/inventory_web.py` | inline | inventory-metrics, filter-bar | `products.view` |
| Inventory | New/edit product | `/products/new`, `/products/<id>/edit` | `inventory_product_form.html` | `app/inventory_web.py` | inline | inventory-form, form-grid | `products.create` / `products.edit` |
| Inventory | Product details | `/products/<id>` | `inventory_product_detail.html` | `app/inventory_web.py` | inline | metrics, panel | `products.view` |
| Inventory | Categories & Brands | `/categories` | `inventory_categories.html` | `app/inventory_web.py` | inline | master-list, panel | `categories.view`; POST `categories.create` |
| Inventory | Stock overview | `/stock` | `inventory_stock.html` | `app/inventory_web.py` | inline | metrics, table-panel | `stock.view` |
| Inventory | Stock history | `/stock/history` | `inventory_history.html` | `app/inventory_web.py` | inline | filter-bar, table-panel | `stock.view` |
| Inventory | Inventory audit | `/inventory/audit` | `inventory_audit.html` | `app/inventory_web.py` | none | panel, table-panel | `stock.view` |
| Inventory | Product import | `/products/import` | `inventory_import.html` | `app/inventory_web.py` | none | inventory-form | `import.manage` |
| Inventory | Barcodes | `/barcodes` | `barcode_manager.html` | `app/inventory_web.py` | inline | barcode-manager | `products.view` |
| Inventory | Barcode labels | POST `/products/barcode-labels` | `inventory_labels.html` | `app/inventory_web.py` | print | label-sheet | `products.view` |
| Warehouses | Warehouses | `/warehouses` | `warehouses.html` | `app/warehouse_web.py` | inline | panel, table-panel | `warehouse.view` |
| Warehouses | Stock transfer | `/stock/transfers` | `stock_transfer.html` | `app/warehouse_web.py` | inline | inventory-form | `stock.transfer` |
| Purchases | Purchase Bills | `/purchases` | `purchases.html` | `app/vendor_web.py` | inline | metrics, filter-bar, table-panel | Authenticated fallback; intended `purchases.view` |
| Purchases | New/edit purchase | `/purchases/new`, `/purchases/<id>/edit` | `purchase_form.html` | `app/vendor_web.py` | inline, quick-vendor | purchase-entry, purchase-lines | `purchases.create` / `purchases.edit` |
| Purchases | Purchase details | `/purchases/<id>` | `purchase_detail_v4.html` | `app/vendor_web.py` | inline | purchase-detail, metrics | Authenticated fallback; intended `purchases.view` |
| Purchases | Purchase print | `/purchases/<id>/print` | `purchase_print.html` | `app/vendor_web.py` | print | receipt | `purchases.view` |
| Purchases | Purchase return | `/purchases/<id>/return` | `return_form.html` | `app/returns_web.py` | inline | return-form | `purchases.return` |
| Vendors | Vendors | `/vendors` | `vendors.html` | `app/vendor_web.py` | inline | metrics, table-panel | Authenticated fallback; intended `vendors.view` |
| Vendors | New/edit vendor | `/vendors/new`, `/vendors/<id>/edit` | `vendor_form.html` | `app/vendor_web.py` | inline | inventory-form | `vendors.create` / `vendors.edit` |
| Vendors | Vendor detail | `/vendors/<id>` | `vendor_detail.html` | `app/vendor_web.py` | inline | metrics, ledger | `vendors.view` |
| Vendors | Vendor statement | `/vendors/<id>/statement` | `vendor_statement.html` | `app/vendor_web.py` | none | statement | `vendors.view` |
| Vendors | Payment receipt | `/vendors/<id>/payments/<entry>/receipt` | `vendor_payment_receipt.html` | `app/vendor_web.py` | none | receipt | `vendors.view` |
| Vendors | Vendor Payables | `/outstanding-vendors` | `outstanding_vendors.html` | `app/vendor_web.py` | inline | metrics, table-panel | `purchases.view` |
| Expenses | Expense Register | `/expenses` | `expenses.html` | `app/expense_web.py` | inline | metrics, table-panel | `expenses.view` |
| Expenses | New expense | `/expenses/new` | `expense_form.html` | `app/expense_web.py` | inline | expense-form | `expenses.create` |
| Expenses | Expense detail | `/expenses/<id>` | `expense_detail.html` | `app/expense_web.py` | none | panel | `expenses.view` |
| Expenses | Categories | `/expenses/categories` | `expense_categories.html` | `app/expense_web.py` | inline | master-list | `expenses.create` |
| Vouchers | Voucher Register | `/vouchers` | `vouchers.html` | `app/voucher_web.py` | inline | filter-bar, table-panel | `vouchers.view` |
| Vouchers | Issue vouchers | `/vouchers/issue` | `voucher_issue.html`, `voucher_issued.html` | `app/voucher_web.py` | inline | voucher-form | `vouchers.issue` |
| Vouchers | Batch details | `/vouchers/batches/<key>` | `voucher_batch_detail.html` | `app/voucher_web.py` | inline | metrics, table-panel | `vouchers.view` |
| Vouchers | Verify/redeem | `/vouchers/verify` | `voucher_verify.html` | `app/voucher_web.py` | inline | verify-card | `vouchers.verify` |
| Vouchers | Voucher types | `/vouchers/types` | `voucher_types.html` | `app/voucher_web.py` | inline | master-list | `vouchers.manage_types` |
| Vouchers | Voucher print | `/vouchers/<id>/print`, `/vouchers/print-batch` | `voucher_print.html` | `app/voucher_web.py` | print | voucher-print | `vouchers.print` |
| Reports | Reports overview | `/reports` | `reports_index.html` | `app/analytics_web.py` | none | report-cards | `reports.view` |
| Reports | Sales | `/reports/sales` | `analytics_report.html` | `app/analytics_web.py` | inline | analytics-kpis, analytics-grid | `reports.view` |
| Reports | Profit | `/reports/profit` | `profit_analysis.html` | `app/analytics_web.py` | inline | analytics-kpis | `reports.view` |
| Reports | Products | `/reports/products` | `products_report.html` | `app/analytics_web.py` | inline | analytics-filters, table-panel | `reports.view` |
| Reports | Customer invoices | `/reports/customer-invoices` | `customer_invoices_report.html` | `app/analytics_web.py` | inline | analytics-filters | Authenticated fallback; intended `reports.view` |
| Reports | Other analytics | `/reports/top-items`, `/reports/sales-by-supplier`, `/reports/payments`, `/reports/top-customers`, `/reports/customer-udhar`, `/reports/vendor-payables`, `/reports/expenses`, `/reports/purchases`, `/reports/stock` | `analytics_report.html` | `app/analytics_web.py` | inline | analytics-kpis, analytics-grid | `reports.view` |
| Appearance | Theme/language | `/settings/appearance` | `appearance.html` | `app/web_app.py` | inline | appearance-panel, theme-choices | Authenticated |
| Administration | Settings overview | `/settings` | `settings_index.html` | `app/admin_web.py` | none | report-cards | `settings.manage` |
| Administration | Settings section | `/settings/<section>` | `settings_section.html` | `app/admin_web.py` | inline | inventory-form | `settings.manage` |
| Administration | Payment methods | `/settings/payment-methods` | `payment_methods.html` | `app/admin_web.py` | inline | panel, table-panel | `settings.manage` |
| Administration | Branches | `/settings/branches` | `branches_admin.html` | `app/admin_web.py` | inline | panel, table-panel | `branches.manage` |
| Administration | Users | `/users` | `users.html` | `app/web_app.py` | inline | user-modal, table-panel | `users.manage` |
| Administration | User permissions | `/users/<id>/permissions` | `user_permissions.html` | `app/web_app.py` | inline | permission-grid | `users.manage` |
| Administration | Activity Logs | `/settings/activity` | `activity_admin.html` | `app/admin_web.py` | none | table-panel | `activity.view` |
| Administration | System Information | `/settings/system` | `system_info.html` | `app/admin_web.py` | none | metrics, panel | `system.view` |
| Administration | Data Import | `/settings/import` | `migration_center.html` | `app/migration_web.py` | inline | panel, table-panel | `import.manage` |
| Administration | Import preview | `/settings/import/<id>` | `migration_preview.html` | `app/migration_web.py` | inline | panel, table-panel | `import.manage` |
| Platform | Platform login/dashboard | `/platform/login`, `/platform` | `platform_login.html`, `platform_dashboard.html` | `app/platform_web.py` | shared | login-card, metrics | Separate platform session |
| Platform | Client create/detail | `/platform/clients/new`, `/platform/clients/<id>` | `platform_client_form.html`, `platform_client_detail.html` | `app/platform_web.py` | inline | inventory-form | Platform admin |
| Platform | Backups | `/platform/backups` | `platform_backups.html` | `app/platform_web.py` | none | table-panel | Platform admin |

Static/API-only routes are listed in `05-MODULE-AND-FUNCTION-REFERENCE.md`. Templates `_pagination.html` and `_report_header.html` are shared partials, not standalone screens.

