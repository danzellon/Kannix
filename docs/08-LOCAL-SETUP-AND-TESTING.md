# Local Setup and Testing (Windows)

## Requirements

- Windows 10/11.
- Python 3.11 x64 from python.org with the launcher (`py`) enabled.
- Git if the package is tracked.
- A modern Chromium/Firefox browser.
- Node.js only for `node --check`; the application itself does not require Node.

Do not use Python 3.14 for this pinned dependency set. Do not use a database copied from a client.

## Create the environment

Open PowerShell in the package root:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If script execution is blocked, use `.\.venv\Scripts\python.exe` explicitly rather than changing machine-wide policy.

## Create a disposable SQLite schema

```powershell
$env:KAANIX_ENV = 'development'
$env:KAANIX_CLOUD_DATABASE_URL = 'sqlite:///kaanix-dev.sqlite3'
$env:KAANIX_SESSION_SECRET = 'replace-with-a-long-local-only-random-value'
python -m alembic upgrade head
python -m alembic current
```

The database file is disposable and must stay untracked. Confirm `current` reports `0031_purchase_line_foc_discount`.

### Synthetic data and local login

No supported seed command or synthetic fixture is present in this source. Consequently, a blank database has no verified local username/password. Do not invent a default password and do not import production data. Obtain the approved sanitized fixture/bootstrap from the project owner before authenticated browser testing. When provided, keep credentials local and rotate/discard them with the database.

## Start and stop

After an approved fixture is loaded:

```powershell
$env:FLASK_APP = 'app.web_app:create_web_app'
python -m flask run --host 127.0.0.1 --port 5000
```

Open `http://127.0.0.1:5000/login`. Stop with `Ctrl+C`. Python changes require a restart unless the Flask reloader is deliberately enabled. HTML/CSS/JS normally require a hard refresh (`Ctrl+F5`); cache-busting values are in `base.html`.

If the Flask CLI cannot load the factory in the local environment, use a short, untracked launcher that imports `create_web_app()` and calls `app.run(...)`; do not commit credentials or database paths.

## Static checks

```powershell
python -m compileall -q app
node --check app\web\static\navigation.js
git diff --check
```

Parse all Jinja templates without running the app:

```powershell
python -c "from pathlib import Path; from jinja2 import Environment; e=Environment(); [e.parse(p.read_text(encoding='utf-8-sig')) for p in Path('app/web/templates').glob('*.html')]; print('templates OK')"
```

The repository has no complete automated UI/business test suite. Perform role-by-role browser regression using dummy records after a fixture is available: Owner/Admin, Manager, Cashier and Accountant; desktop, tablet and mobile; light/dark; each accent; sale/purchase/session operations in a disposable DB only.

## Logs and troubleshooting

- Flask errors appear in the PowerShell console.
- `KAANIX_CLOUD_DATABASE_URL is required`: set the local SQLite URL in the same shell.
- Dependency build errors on Python 3.14: recreate the environment with Python 3.11.
- Duplicate `foc_quantity` during migration 0031: the disposable schema is not in the expected Alembic state. Preserve evidence, delete only the confirmed disposable DB, recreate it and rerun migrations. Never perform ad-hoc production DDL.
- `/health/ready` returns 503 after head migration: known hard-coded revision mismatch; see known issues.
- Login unavailable: expected on a blank schema because no seed fixture is shipped.
- CSS appears stale: hard refresh and verify the asset version in `base.html`.
- Route returns 403: verify the user role, branch access, per-user override and `ENDPOINT_RIGHTS`; do not weaken the permission check for convenience.

