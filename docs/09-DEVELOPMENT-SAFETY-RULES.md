# Development Safety Rules

## Normal UI scope

UI work normally belongs in:

- `app/web/templates/*.html`
- `app/web/static/dashboard.css`, `app.css`, `expense-voucher.css`
- Focused files under `app/web/static/*.js`
- Presentation-only context formatting after reviewed approval

## Approval-required scope

Obtain explicit review before changing route logic, permission maps, authentication/session handling, SQLAlchemy queries that affect scope, API payloads, models, migrations, sales/purchase totals, inventory movement, ledgers, payment allocation, POS sessions, returns, voids, backups, sync or deployment assets.

Accounting, stock, payments, permissions and authentication are protected because a small visual-looking change can alter money, stock balances, tenant isolation or audit evidence. Never move these calculations into browser JavaScript as the authoritative implementation.

## Non-negotiable environment rules

- No production database access for UI development.
- No VPS, cPanel, live client PC or live installation access without separate written approval.
- No deployment from a developer handover package.
- No real customer/vendor/product transaction data in fixtures or screenshots.
- No passwords, API tokens, private keys, database URLs or secrets in source control.
- Use only dummy companies, branches, users, products and transactions in a disposable local database.

## Change workflow

1. Create a focused branch/worktree from the approved handover baseline.
2. Record the intended screens and files before editing.
3. Preserve routes, permission conditions, field names and backend context keys.
4. Run static checks, then role/responsive browser checks against dummy data.
5. Review the diff for accidental model/migration/business changes.
6. Document files changed, visual behavior, checks run and anything untested.
7. Submit a patch/PR for review; do not deploy it.

For destructive actions, confirm the exact disposable target first. Never delete a broad folder, database or backup by wildcard. Keep the original handover ZIP unchanged and generate a newly named output package.

