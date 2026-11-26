"""Preserved FastAPI/ASGI adapter for the VPS rollback path."""

import os
import secrets
import time
from datetime import timezone
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from .database import create_database_engine, session_factory
from .models import Branch, Company, Device, MasterProjection, ReceivedEvent, now_utc
from .schemas import EnrollmentRequest, EventRequest
from .service import SUPPORTED_VERSIONS, apply_event


passwords = PasswordHasher()
bearer = HTTPBearer(auto_error=False)


def create_app(engine=None, enrollment_key=None, environment=None):
    engine = engine or create_database_engine()
    sessions = session_factory(engine)
    environment = (environment or os.environ.get("KAANIX_ENV", "development")).strip().lower()
    if environment not in {"test", "staging", "production", "development"}:
        raise RuntimeError("KAANIX_ENV must be test, staging, production, or development")
    app = FastAPI(title="KAANIX Cloud Sync API", version="1.0.0", docs_url=None, redoc_url=None)
    app.state.engine = engine
    app.state.sessions = sessions
    app.state.enrollment_key = enrollment_key or os.environ.get("KAANIX_ENROLLMENT_ADMIN_KEY", "")
    app.state.environment = environment
    app.state.max_request_bytes = max(1024, min(int(os.environ.get("KAANIX_MAX_REQUEST_BYTES", "2097152")), 10 * 1024 * 1024))
    app.state.rate_windows = {}
    app.state.before_projection = None

    def admin_authorized(value):
        return bool(app.state.enrollment_key and value and secrets.compare_digest(value, app.state.enrollment_key))

    def limited(scope, request, limit, seconds=60):
        # Per-process safety net. The reverse proxy is the authoritative distributed limiter.
        forwarded = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
        client = forwarded or (request.client.host if request.client else "unknown")
        key = (scope, client); now = time.monotonic()
        values = [stamp for stamp in app.state.rate_windows.get(key, ()) if now - stamp < seconds]
        if len(values) >= limit:
            app.state.rate_windows[key] = values
            return True
        values.append(now); app.state.rate_windows[key] = values
        return False

    @app.middleware("http")
    async def request_safety(request: Request, call_next):
        length = request.headers.get("content-length")
        if length:
            try:
                if int(length) > app.state.max_request_bytes:
                    return JSONResponse({"detail": "Request body too large"}, status_code=413)
            except ValueError:
                return JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)
        if request.url.path == "/api/v1/enrollment/devices" and limited("enroll", request, 10):
            return JSONResponse({"detail": "Enrollment rate limit exceeded"}, status_code=429)
        if request.url.path == "/api/v1/sync/events" and limited("events", request, 600):
            return JSONResponse({"detail": "Event rate limit exceeded"}, status_code=429)
        return await call_next(request)

    def session_dep():
        session = sessions()
        try: yield session
        finally: session.close()

    def authenticated_device(
        credentials: HTTPAuthorizationCredentials = Depends(bearer),
        x_kaanix_device_id: str = Header(default=""),
        x_kaanix_device_generation: str = Header(default=""),
        session=Depends(session_dep),
    ):
        if not credentials or credentials.scheme.lower() != "bearer":
            raise HTTPException(401, "Device authentication required")
        try:
            UUID(x_kaanix_device_id); UUID(x_kaanix_device_generation)
        except Exception:
            raise HTTPException(401, "Invalid device identity")
        device = session.scalar(select(Device).where(Device.global_id == x_kaanix_device_id, Device.is_active.is_(True)))
        if not device or device.generation != x_kaanix_device_generation:
            raise HTTPException(401, "Device is not enrolled for this generation")
        try: passwords.verify(device.secret_hash, credentials.credentials)
        except VerifyMismatchError: raise HTTPException(401, "Invalid device credential")
        return device

    @app.get("/health")
    def health(session=Depends(session_dep)):
        try:
            session.execute(text("SELECT 1"))
        except Exception:
            raise HTTPException(503, "Database unavailable")
        return {"status": "ok", "service": "kaanix-sync", "environment": app.state.environment}

    @app.post("/api/v1/enrollment/devices", status_code=201)
    def enroll(body: EnrollmentRequest, x_kaanix_enrollment_key: str = Header(default=""), session=Depends(session_dep)):
        if not admin_authorized(x_kaanix_enrollment_key):
            raise HTTPException(403, "Administrator enrollment authorization required")
        company = session.scalar(select(Company).where(Company.global_id == str(body.company_global_id)))
        if company is None:
            company = Company(global_id=str(body.company_global_id), name=body.company_name); session.add(company); session.flush()
        branch = session.scalar(select(Branch).where(Branch.company_id == company.id, Branch.global_id == str(body.branch_global_id)))
        if branch is None:
            branch = Branch(company_id=company.id, global_id=str(body.branch_global_id), name=body.branch_name); session.add(branch); session.flush()
        existing = session.scalar(select(Device).where(Device.global_id == str(body.device_global_id)))
        if existing:
            raise HTTPException(409, "Device is already enrolled; rotate it through an administrator")
        secret = secrets.token_urlsafe(32)
        device = Device(company_id=company.id, branch_id=branch.id, global_id=str(body.device_global_id),
            name=body.device_name, secret_hash=passwords.hash(secret), generation=str(body.generation))
        session.add(device); session.commit()
        return {"device_global_id": device.global_id, "device_generation": device.generation, "device_secret": secret}

    @app.post("/api/v1/admin/devices/{device_global_id}/rotate")
    def rotate_device(device_global_id: UUID, x_kaanix_enrollment_key: str = Header(default=""), session=Depends(session_dep)):
        if not admin_authorized(x_kaanix_enrollment_key):
            raise HTTPException(403, "Administrator authorization required")
        device = session.scalar(select(Device).where(Device.global_id == str(device_global_id)))
        if not device:
            raise HTTPException(404, "Device not found")
        secret = secrets.token_urlsafe(32)
        device.secret_hash = passwords.hash(secret)
        device.generation = str(__import__("uuid").uuid4())
        device.is_active = True
        session.commit()
        return {"device_global_id": device.global_id, "device_generation": device.generation, "device_secret": secret}

    @app.post("/api/v1/admin/devices/{device_global_id}/revoke")
    def revoke_device(device_global_id: UUID, x_kaanix_enrollment_key: str = Header(default=""), session=Depends(session_dep)):
        if not admin_authorized(x_kaanix_enrollment_key):
            raise HTTPException(403, "Administrator authorization required")
        device = session.scalar(select(Device).where(Device.global_id == str(device_global_id)))
        if not device:
            raise HTTPException(404, "Device not found")
        device.is_active = False
        session.commit()
        return {"device_global_id": device.global_id, "status": "REVOKED"}

    @app.get("/api/v1/admin/diagnostics")
    def diagnostics(x_kaanix_enrollment_key: str = Header(default=""), session=Depends(session_dep)):
        if not admin_authorized(x_kaanix_enrollment_key):
            raise HTTPException(403, "Administrator authorization required")
        counts = {}
        for status in ("PROCESSING", "APPLIED"):
            counts[status.lower()] = session.scalar(select(func.count()).select_from(ReceivedEvent).where(ReceivedEvent.processing_status == status)) or 0
        counts["devices_active"] = session.scalar(select(func.count()).select_from(Device).where(Device.is_active.is_(True))) or 0
        return {"environment": app.state.environment, "event_counts": counts}

    @app.post("/api/v1/sync/events")
    def receive_event(body: EventRequest, request: Request, device=Depends(authenticated_device), session=Depends(session_dep)):
        existing = session.scalar(select(ReceivedEvent).where(ReceivedEvent.event_id == str(body.event_id)))
        if existing:
            if existing.device_id != device.id:
                raise HTTPException(409, "Event ID belongs to another device")
            return {"event_id": existing.event_id, "status": "ACKNOWLEDGED", "already_processed": True,
                    "received_at_utc": existing.received_at_utc, "device_sequence": existing.device_sequence,
                    "processing_result": existing.processing_status}
        if str(body.device_global_id) != device.global_id or str(body.device_generation) != device.generation:
            raise HTTPException(403, "Event device identity is not authorized")
        company = session.get(Company, device.company_id); branch = session.get(Branch, device.branch_id)
        if str(body.company_global_id) != company.global_id or str(body.branch_global_id) != branch.global_id:
            raise HTTPException(403, "Event tenant or branch is not authorized")
        versions = SUPPORTED_VERSIONS.get(body.event_type)
        if not versions: raise HTTPException(422, "Unsupported event type")
        if body.event_version not in versions: raise HTTPException(422, "Unsupported event version")
        sequence_owner = session.scalar(select(ReceivedEvent).where(
            ReceivedEvent.device_id == device.id, ReceivedEvent.device_sequence == body.device_sequence))
        if sequence_owner: raise HTTPException(409, "Device sequence already belongs to another event; restore or clone detected")
        gap = body.device_sequence > device.last_sequence + 1
        event_row = ReceivedEvent(event_id=str(body.event_id), event_type=body.event_type,
            event_version=body.event_version, company_id=device.company_id, branch_id=device.branch_id,
            device_id=device.id, device_sequence=body.device_sequence, entity_type=body.entity_type,
            entity_global_id=str(body.entity_global_id), occurred_at_utc=body.occurred_at_utc.astimezone(timezone.utc),
            payload=body.payload, processing_status="PROCESSING", sequence_gap=gap)
        try:
            session.add(event_row); session.flush()
            if app.state.before_projection: app.state.before_projection(body)
            apply_event(session, body, event_row, device)
            event_row.processing_status = "APPLIED"
            device.last_sequence = max(device.last_sequence, body.device_sequence)
            session.commit()
        except (ValueError, IntegrityError) as exc:
            session.rollback()
            raise HTTPException(422, "Event projection failed: " + str(exc))
        except Exception:
            session.rollback()
            raise HTTPException(503, "Event processing temporarily unavailable")
        return {"event_id": event_row.event_id, "status": "ACKNOWLEDGED", "already_processed": False,
                "received_at_utc": event_row.received_at_utc, "device_sequence": event_row.device_sequence,
                "processing_result": event_row.processing_status, "sequence_gap_detected": gap}

    @app.get("/api/v1/masters/{entity_type}")
    def list_masters(entity_type: str, device=Depends(authenticated_device), session=Depends(session_dep)):
        rows = session.scalars(select(MasterProjection).where(
            MasterProjection.company_id == device.company_id,
            MasterProjection.entity_type == entity_type.upper())).all()
        return [{"global_id": row.global_id, "name": row.name, "is_active": row.is_active} for row in rows]

    return app


def application():
    return create_app()
