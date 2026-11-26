# Quick Reference — Screen to File

All paths are relative to the package root. Shared shell/style/behavior: `app/web/templates/base.html`, `app/web/static/dashboard.css`, `app/web/static/app.css`, `app/web/static/navigation.js`.

| Screen group | Template(s) | Route/controller |
|---|---|---|
| Login / Dashboard | `login.html`, `dashboard.html` | `app/web_app.py` |
| Sell / POS | `pos.html`, `offline_pos.html` | `app/web_app.py`; business service `app/cloud_pos.py` |
| POS Sessions | `cash_sessions.html`, `cash_session_detail.html`, `cash_session_print.html` | `app/cash_session_web.py`; service `app/cash_session_service.py` |
| Sales history/details | `financial_list.html`, `financial_detail.html` | `app/web_app.py` |
| Edit / Return / Void | `sale_edit.html`, `return_form.html`, `return_detail.html`, `sale_void.html` | `app/sale_corrections.py`, `app/returns_web.py`, `app/sale_voids.py` |
| Sale receipt | `sale_receipt.html` | `app/web_app.py` |
| Customers / Udhar | `customers.html`, `customer_form.html`, `customer_detail.html`, `outstanding_customers.html` | `app/customer_web.py` |
| Customer statements/receipts | `customer_statement.html`, `customer_payment_receipt.html` | `app/customer_web.py` |
| Products | `inventory_products.html`, `inventory_product_form.html`, `inventory_product_detail.html` | `app/inventory_web.py` |
| Categories / stock / audit | `inventory_categories.html`, `inventory_stock.html`, `inventory_history.html`, `inventory_audit.html` | `app/inventory_web.py` |
| Product import / barcodes | `inventory_import.html`, `barcode_manager.html`, `inventory_labels.html` | `app/inventory_web.py` |
| Warehouses / transfers | `warehouses.html`, `stock_transfer.html` | `app/warehouse_web.py` |
| Purchase Bills | `purchases.html`, `purchase_form.html`, `purchase_detail_v4.html`, `purchase_print.html` | `app/vendor_web.py` |
| Vendors / payables | `vendors.html`, `vendor_form.html`, `vendor_detail.html`, `outstanding_vendors.html` | `app/vendor_web.py` |
| Expenses | `expenses.html`, `expense_form.html`, `expense_detail.html`, `expense_categories.html` | `app/expense_web.py` |
| Vouchers | `vouchers.html`, `voucher_issue.html`, `voucher_verify.html`, `voucher_types.html`, `voucher_print.html` | `app/voucher_web.py` |
| Reports | `reports_index.html`, `analytics_report.html`, `profit_analysis.html`, `products_report.html`, `customer_invoices_report.html` | `app/analytics_web.py` |
| Appearance | `appearance.html` | `app/web_app.py` |
| Settings / branches / logs / system | `settings_*.html`, `branches_admin.html`, `activity_admin.html`, `system_info.html` | `app/admin_web.py` |
| Users / permissions | `users.html`, `user_permissions.html` | `app/web_app.py` |
| Data import | `migration_center.html`, `migration_preview.html` | `app/migration_web.py` |
| Platform admin | `platform_*.html` | `app/platform_web.py` |

For URLs and permissions, use `03-SCREEN-TO-FILE-MAPPING.md`. For route-access mismatches, read `10-KNOWN-ISSUES-AND-PENDING-WORK.md` before editing navigation.

