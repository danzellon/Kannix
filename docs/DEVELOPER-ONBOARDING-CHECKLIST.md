# Developer Onboarding Checklist

- [ ] Confirm this is `KAANIX-RETAIL-MASTER`, not the old Cloud POS source.
- [ ] Preserve the original handover ZIP and work in a branch/worktree.
- [ ] Read `01-PROJECT-OVERVIEW.md` and `09-DEVELOPMENT-SAFETY-RULES.md`.
- [ ] Install Python 3.11 and create `.venv`.
- [ ] Install `requirements.txt`; do not use Python 3.14 for this pinned stack.
- [ ] Use only `sqlite:///kaanix-dev.sqlite3` or another explicitly disposable local database.
- [ ] Run `alembic upgrade head` and confirm revision `0031_purchase_line_foc_discount`.
- [ ] Obtain an approved sanitized seed fixture; never copy production/client data.
- [ ] Locate the screen in `QUICK-REFERENCE-SCREEN-MAP.md` and verify its permission in `03-SCREEN-TO-FILE-MAPPING.md`.
- [ ] Reuse design-system classes in `dashboard.css`; avoid duplicate CSS.
- [ ] Do not change models, migrations, accounting, stock, payments, auth or permissions without approval.
- [ ] Test desktop expanded/collapsed navigation, hover flyouts, tablet tap and mobile drawer.
- [ ] Test light/dark plus purple, blue, red and green accents.
- [ ] Run Python compile/Jinja parse, `node --check` and `git diff --check`.
- [ ] Review the diff for route, form-name, calculation or permission changes.
- [ ] Record changed files, tests, screenshots and untested behavior.
- [ ] Submit for review; do not deploy to a VPS or live client.

