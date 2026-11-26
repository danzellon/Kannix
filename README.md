# KAANIX Retail Master

Developer handover documentation is indexed at [docs/README.md](docs/README.md). Start with the project overview, screen-to-file mapping, UI design system and safety rules.

The technical notes below describe the preserved synchronization receiver and deployment prerequisites; they are not authorization to access or deploy to production.

## Preserved synchronization receiver notes

This remains a one-way POS-to-cloud synchronization receiver. It provides no customer dashboard and no cloud-to-POS editing.

Production requirements:

- Python 3.11+
- PostgreSQL 15+
- Environment variable `KAANIX_CLOUD_DATABASE_URL`
- A high-entropy `KAANIX_ENROLLMENT_ADMIN_KEY` available only to administrators
- HTTPS termination through cPanel/Apache or a maintained reverse proxy
- A WSGI server such as cPanel Passenger
- Explicit `KAANIX_ENV=staging` or `KAANIX_ENV=production`

Install and migrate:

```text
python -m pip install -r requirements.txt
set KAANIX_CLOUD_DATABASE_URL=postgresql+psycopg://...
alembic upgrade head
set KAANIX_ENV=staging
flask --app app.main:create_app run
```

The Flask development server is for local disposable testing only. Production and staging use
the WSGI callable in `passenger_wsgi.py`; Flask debug mode must never be enabled there. See
`CPANEL_DEPLOYMENT.md` for the deployment prerequisites. The previous FastAPI/ASGI adapter is
preserved in `app/main_fastapi.py`, with its dependencies in `requirements-vps-fastapi.txt`,
for the VPS rollback path.

The reverse proxy must expose only HTTPS publicly. Never disable TLS certificate validation on POS clients.

## Preserved VPS staging deployment

The nginx/systemd templates in `deploy/` are retained for the FastAPI VPS escape path. They
deliberately use a dedicated Unix account, `/opt/kaanix-cloud`,
`/etc/kaanix-cloud/staging.env`, `/var/log/kaanix-cloud`, loopback port 8018 and a dedicated
hostname. Replace the `.invalid` hostname and certificate paths; do not paste another
application's credentials or overwrite another vhost. Run Alembic with a separately held
migration role, then run the service with a non-superuser runtime role limited to the KAANIX
database/schema. A deployment is not validated until `alembic current`, two consecutive
`alembic upgrade head` runs, and `/health/ready` through verified HTTPS all succeed.

Recommended production backup is a daily encrypted `pg_dump --format=custom` with at least
14 daily and 3 monthly copies in separate storage. Test restore into a disposable database
quarterly and run Alembic/current plus projection checks there. Never claim backup readiness
from file creation alone.

Cloud logs rotate daily/at 10 MB for 14 files using `deploy/logrotate.conf`. Desktop sync logs
rotate at 5 MB with five backups. Neither logger records bearer secrets, enrollment keys, or
event payloads. Acknowledged desktop events are retained in Phase 8; cleanup requires a later
cloud-checkpoint and restore-safe policy.

Desktop rollout defaults to `KAANIX_SYNC_STAGE=master`. Set it to `financial` only after that enrolled staging device has passed master synchronization validation against the deployed service.

Enrollment is administrator-controlled through `POST /api/v1/enrollment/devices`. The returned device secret is shown once; the server retains only an Argon2 hash. Company, branch, device UUIDs and a new device generation are supplied during authorized enrollment.

Moving KAANIX to another physical computer requires administrator enrollment/credential transfer. Copying the SQLite database alone does not copy the Windows credential-store secret and therefore cannot authenticate.
