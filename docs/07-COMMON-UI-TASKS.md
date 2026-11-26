# Common UI Tasks

These are location guides, not instructions to bypass review. Preserve Jinja permission conditions, form names, URLs and backend validation.

1. **Change sidebar colors** — edit final `.sidebar`, `.nav-main` and `.nav-flyout` rules near the end of `app/web/static/dashboard.css`. Prefer changing accent variables. Test all accents and dark mode.
2. **Add/reorganize a permitted menu** — edit the authenticated sidebar in `app/web/templates/base.html`. Reuse `can('permission')`, `url_for(...)`, `data-nav-item`, `.nav-main` and `.nav-flyout`. Confirm the route is explicitly mapped in `ENDPOINT_RIGHTS` before exposing it.
3. **Modify a flyout** — markup is in `base.html`; placement/hover/tap is in `navigation.js`; dimensions and one/two-column behavior are `.nav-flyout`, `.nav-flyout-wide` and `.flyout-links` in `dashboard.css`.
4. **Change dashboard card dimensions** — adjust shared `.metrics`, `.metrics article,.metrics>a`, `.metrics span` and `.metrics strong`. Do not add dashboard-only copies unless the component is genuinely different.
5. **Modify report cards** — use `.report-cards` and `.report-cards>a`; the overview markup is `reports_index.html` and settings overview also uses the pattern.
6. **Change button appearance** — use `.action-button`/`.primary`, `.action-secondary` and `.action-danger`/`.danger`. Check links and buttons because both are styled as actions.
7. **Modify a table heading** — change `<th>` text in the specific template. Global heading color/weight/padding is the final `th` rule in `dashboard.css`; light mode is `#000`.
8. **Change Products screen** — markup: `inventory_products.html`; route/query/filter data: `inventory_web.py:products_page`; shared filters/cards/tables: `dashboard.css`. Do not change stock calculations for layout work.
9. **Modify Purchase Bill layout** — `purchase_form.html`, `purchase_detail_v4.html`, `purchase_print.html` and `purchases.html`. `vendor_web.py` owns validation, totals, FOC receipt quantity, posting and ordering. Keep field names `quantity`, `foc_quantity`, `purchase_rate`, `sale_price`, `discount_percent` unchanged unless backend work is approved.
10. **Modify Sales screen** — list: `financial_list.html`; detail: `financial_detail.html`; route/filter context: `web_app.py:financial_page`, `sales_page`, `sale_detail`. Preserve edit/return/void/receipt permission conditions.
11. **Modify POS interface** — `pos.html` and `.pos-*` CSS classes. APIs and calculations are in `web_app.py` and `cloud_pos.py`; offline behavior is in `offline-pos.js`. Never duplicate price/payment logic in presentation code.
12. **Change receipt layout** — sale: `sale_receipt.html`; purchase: `purchase_print.html`; customer/vendor payments have their own receipt templates. Test print CSS and avoid changing calculation expressions.
13. **Make a form responsive** — reuse `.form-grid`, `.inventory-form`, `.compact-form`, `.filter-bar` and the existing `760px` rules. Test 360px width without horizontal page overflow.
14. **Add a frontend component** — first search `dashboard.css` and templates for an existing pattern. Add semantic markup to a template and a narrowly named shared class; keep behavior in a focused static JS module if more than a few lines.
15. **Test UI locally** — use the isolated SQLite setup from `08-LOCAL-SETUP-AND-TESTING.md`; run template parsing, Python compilation/AST checks, `node --check`, then browser checks at desktop/tablet/mobile widths. Never use production credentials or data.

### Dependency checklist for any screen change

- Template and any included partials.
- Route context keys and permission gate.
- Shared CSS cascade, including final override rules.
- Inline/page JavaScript and shared `navigation.js`.
- Light/dark and four accents.
- Keyboard navigation, print view if relevant, and mobile overflow.
- No changes to numeric/form names consumed by backend code.

