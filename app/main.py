"""Flask/WSGI HTTP adapter for the KAANIX cloud synchronization core."""

import os
import secrets
import threading
import time
from datetime import datetime, timezone
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from flask import Flask, current_app, g, jsonify, request
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import BadRequest, HTTPException, RequestEntityTooLarge

from .database import create_database_engine, session_factory
from .models import Branch, Company, Device, MasterProjection, ReceivedEvent
from .schemas import EnrollmentRequest, EventRequest
from .service import SUPPORTED_VERSIONS, apply_event


passwords = PasswordHasher()


class APIError(Exception):
    def __init__(self, status, detail):
        super().__init__(str(detail))
        self.status = int(status)
        self.detail = detail


def _json_value(value):
    """Match FastAPI's ISO-8601 response encoding for protocol values."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _json_response(payload, status=200):
    return jsonify(_json_value(payload)), status


def _validated_json(model):
    if not request.is_json:
        raise APIError(415, "Content-Type must be application/json")
    try:
        value = request.get_json(silent=False)
    except BadRequest:
        raise APIError(400, "Malformed JSON")
    if not isinstance(value, dict):
        raise APIError(422, [{"type": "model_type", "loc": ["body"], "msg": "Input should be a valid object"}])
    try:
        return model.model_validate(value)
    except ValidationError as exc:
        detail = exc.errors(include_url=False)
        for error in detail:
            error["loc"] = ["body", *error.get("loc", ())]
        raise APIError(422, detail)


def _event_ack(event, already_processed, sequence_gap=None):
    result = {
        "event_id": event.event_id,
        "status": "ACKNOWLEDGED",
        "already_processed": bool(already_processed),
        "received_at_utc": event.received_at_utc,
        "device_sequence": event.device_sequence,
        "processing_result": event.processing_status,
    }
    if sequence_gap is not None:
        result["sequence_gap_detected"] = bool(sequence_gap)
    return result


def create_app(engine=None, enrollment_key=None, environment=None):
    engine = engine or create_database_engine()
    sessions = session_factory(engine)
    environment = (environment or os.environ.get("KAANIX_ENV", "development")).strip().lower()
    if environment not in {"test", "staging", "production", "development"}:
        raise RuntimeError("KAANIX_ENV must be test, staging, production, or development")

    app = Flask(__name__)
    app.config.update(
        ENVIRONMENT=environment,
        ENROLLMENT_KEY=enrollment_key if enrollment_key is not None else os.environ.get("KAANIX_ENROLLMENT_ADMIN_KEY", ""),
        MAX_CONTENT_LENGTH=max(1024, min(int(os.environ.get("KAANIX_MAX_REQUEST_BYTES", "2097152")), 10 * 1024 * 1024)),
        DEBUG=False,
        TESTING=environment == "test",
        PROPAGATE_EXCEPTIONS=False,
    )
    # Flask debug must never be activated by FLASK_DEBUG in hosted environments.
    if environment in {"staging", "production"}:
        app.debug = False
        app.config["DEBUG"] = False

    app.extensions["kaanix_engine"] = engine
    app.extensions["kaanix_sessions"] = sessions
    app.extensions["kaanix_rate_windows"] = {}
    app.extensions["kaanix_rate_lock"] = threading.Lock()
    app.extensions["kaanix_before_projection"] = None

    def session():
        if "kaanix_db_session" not in g:
            g.kaanix_db_session = sessions()
        return g.kaanix_db_session

    @app.teardown_request
    def close_session(_error=None):
        db_session = g.pop("kaanix_db_session", None)
        if db_session is not None:
            db_session.close()

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options","nosniff")
        response.headers.setdefault("X-Frame-Options","DENY")
        response.headers.setdefault("Referrer-Policy","no-referrer")
        response.headers.setdefault("Content-Security-Policy","default-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        if environment in {"staging","production"}:response.headers.setdefault("Strict-Transport-Security","max-age=31536000; includeSubDomains")
        return response

    def admin_authorized(value):
        expected = current_app.config["ENROLLMENT_KEY"]
        return bool(expected and value and secrets.compare_digest(value, expected))

    def limited(scope, limit, seconds=60):
        # Secondary, per-worker safety net only. Apache/cPanel/WAF must enforce
        # authoritative limits shared by all Passenger workers.
        client = request.remote_addr or "unknown"
        key = (scope, client)
        now = time.monotonic()
        windows = current_app.extensions["kaanix_rate_windows"]
        with current_app.extensions["kaanix_rate_lock"]:
            values = [stamp for stamp in windows.get(key, ()) if now - stamp < seconds]
            if len(values) >= limit:
                windows[key] = values
                return True
            values.append(now)
            windows[key] = values
        return False

    @app.before_request
    def request_safety():
        length = request.headers.get("Content-Length")
        if length:
            try:
                if int(length) > current_app.config["MAX_CONTENT_LENGTH"]:
                    raise APIError(413, "Request body too large")
            except ValueError:
                raise APIError(400, "Invalid Content-Length")
        if request.path == "/api/v1/enrollment/devices" and limited("enroll", 10):
            raise APIError(429, "Enrollment rate limit exceeded")
        if request.path == "/api/v1/sync/events" and limited("events", 600):
            raise APIError(429, "Event rate limit exceeded")

    def authenticated_device():
        authorization = request.headers.get("Authorization", "")
        parts = authorization.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
            raise APIError(401, "Device authentication required")
        device_id = request.headers.get("X-Kaanix-Device-ID", "")
        generation = request.headers.get("X-Kaanix-Device-Generation", "")
        try:
            UUID(device_id)
            UUID(generation)
        except (TypeError, ValueError, AttributeError):
            raise APIError(401, "Invalid device identity")
        db_session = session()
        device = db_session.scalar(select(Device).where(Device.global_id == device_id, Device.is_active.is_(True)))
        if not device or device.generation != generation:
            raise APIError(401, "Device is not enrolled for this generation")
        try:
            passwords.verify(device.secret_hash, parts[1])
        except VerifyMismatchError:
            raise APIError(401, "Invalid device credential")
        return device

    @app.errorhandler(APIError)
    def api_error(exc):
        return _json_response({"detail": exc.detail}, exc.status)

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_exc):
        return _json_response({"detail": "Request body too large"}, 413)

    @app.errorhandler(HTTPException)
    def http_error(exc):
        return _json_response({"detail": exc.description}, exc.code or 500)

    @app.errorhandler(Exception)
    def unexpected_error(exc):
        current_app.logger.exception("Unhandled KAANIX API error: %s", type(exc).__name__)
        return _json_response({"detail": "Internal server error"}, 500)

    @app.get("/health")
    def health():
        try:
            session().execute(text("SELECT 1"))
        except Exception:
            raise APIError(503, "Database unavailable")
        return _json_response({"status": "ok", "service": "kaanix-sync", "environment": environment})

    @app.post("/api/v1/enrollment/devices")
    def enroll():
        body = _validated_json(EnrollmentRequest)
        if not admin_authorized(request.headers.get("X-Kaanix-Enrollment-Key", "")):
            raise APIError(403, "Administrator enrollment authorization required")
        db_session = session()
        company = db_session.scalar(select(Company).where(Company.global_id == str(body.company_global_id)))
        if company is None:
            company = Company(global_id=str(body.company_global_id), name=body.company_name)
            db_session.add(company)
            db_session.flush()
        branch = db_session.scalar(select(Branch).where(Branch.company_id == company.id, Branch.global_id == str(body.branch_global_id)))
        if branch is None:
            branch = Branch(company_id=company.id, global_id=str(body.branch_global_id), name=body.branch_name)
            db_session.add(branch)
            db_session.flush()
        if db_session.scalar(select(Device).where(Device.global_id == str(body.device_global_id))):
            raise APIError(409, "Device is already enrolled; rotate it through an administrator")
        secret = secrets.token_urlsafe(32)
        device = Device(company_id=company.id, branch_id=branch.id, global_id=str(body.device_global_id),
                        name=body.device_name, secret_hash=passwords.hash(secret), generation=str(body.generation))
        db_session.add(device)
        db_session.commit()
        return _json_response({"device_global_id": device.global_id, "device_generation": device.generation,
                               "device_secret": secret}, 201)

    @app.post("/api/v1/admin/devices/<uuid:device_global_id>/rotate")
    def rotate_device(device_global_id):
        if not admin_authorized(request.headers.get("X-Kaanix-Enrollment-Key", "")):
            raise APIError(403, "Administrator authorization required")
        db_session = session()
        device = db_session.scalar(select(Device).where(Device.global_id == str(device_global_id)))
        if not device:
            raise APIError(404, "Device not found")
        secret = secrets.token_urlsafe(32)
        device.secret_hash = passwords.hash(secret)
        device.generation = str(__import__("uuid").uuid4())
        device.is_active = True
        db_session.commit()
        return _json_response({"device_global_id": device.global_id, "device_generation": device.generation,
                               "device_secret": secret})

    @app.post("/api/v1/admin/devices/<uuid:device_global_id>/revoke")
    def revoke_device(device_global_id):
        if not admin_authorized(request.headers.get("X-Kaanix-Enrollment-Key", "")):
            raise APIError(403, "Administrator authorization required")
        db_session = session()
        device = db_session.scalar(select(Device).where(Device.global_id == str(device_global_id)))
        if not device:
            raise APIError(404, "Device not found")
        device.is_active = False
        db_session.commit()
        return _json_response({"device_global_id": device.global_id, "status": "REVOKED"})

    @app.get("/api/v1/admin/diagnostics")
    def diagnostics():
        if not admin_authorized(request.headers.get("X-Kaanix-Enrollment-Key", "")):
            raise APIError(403, "Administrator authorization required")
        db_session = session()
        counts = {}
        for status in ("PROCESSING", "APPLIED"):
            counts[status.lower()] = db_session.scalar(select(func.count()).select_from(ReceivedEvent).where(
                ReceivedEvent.processing_status == status)) or 0
        counts["devices_active"] = db_session.scalar(select(func.count()).select_from(Device).where(
            Device.is_active.is_(True))) or 0
        return _json_response({"environment": environment, "event_counts": counts})

    @app.post("/api/v1/sync/events")
    def receive_event():
        body = _validated_json(EventRequest)
        device = authenticated_device()
        db_session = session()
        existing = db_session.scalar(select(ReceivedEvent).where(ReceivedEvent.event_id == str(body.event_id)))
        if existing:
            if existing.device_id != device.id:
                raise APIError(409, "Event ID belongs to another device")
            return _json_response(_event_ack(existing, True))
        if str(body.device_global_id) != device.global_id or str(body.device_generation) != device.generation:
            raise APIError(403, "Event device identity is not authorized")
        company = db_session.get(Company, device.company_id)
        branch = db_session.get(Branch, device.branch_id)
        if str(body.company_global_id) != company.global_id or str(body.branch_global_id) != branch.global_id:
            raise APIError(403, "Event tenant or branch is not authorized")
        versions = SUPPORTED_VERSIONS.get(body.event_type)
        if not versions:
            raise APIError(422, "Unsupported event type")
        if body.event_version not in versions:
            raise APIError(422, "Unsupported event version")
        sequence_owner = db_session.scalar(select(ReceivedEvent).where(
            ReceivedEvent.device_id == device.id, ReceivedEvent.device_sequence == body.device_sequence))
        if sequence_owner:
            if sequence_owner.event_id == str(body.event_id):
                return _json_response(_event_ack(sequence_owner, True))
            raise APIError(409, "Device sequence already belongs to another event; restore or clone detected")
        gap = body.device_sequence > device.last_sequence + 1
        event_row = ReceivedEvent(
            event_id=str(body.event_id), event_type=body.event_type, event_version=body.event_version,
            company_id=device.company_id, branch_id=device.branch_id, device_id=device.id,
            device_sequence=body.device_sequence, entity_type=body.entity_type,
            entity_global_id=str(body.entity_global_id), occurred_at_utc=body.occurred_at_utc.astimezone(timezone.utc),
            payload=body.payload, processing_status="PROCESSING", sequence_gap=gap,
        )
        try:
            db_session.add(event_row)
            db_session.flush()
            hook = current_app.extensions.get("kaanix_before_projection")
            if hook:
                hook(body)
            apply_event(db_session, body, event_row, device)
            event_row.processing_status = "APPLIED"
            device.last_sequence = max(device.last_sequence, body.device_sequence)
            db_session.commit()
        except IntegrityError as exc:
            db_session.rollback()
            # Another worker may have committed between our pre-check and insert.
            # Re-read after rollback and return the same idempotent ACK when the
            # event belongs to this authenticated device.
            winner = db_session.scalar(select(ReceivedEvent).where(ReceivedEvent.event_id == str(body.event_id)))
            if winner:
                if winner.device_id != device.id:
                    raise APIError(409, "Event ID belongs to another device")
                return _json_response(_event_ack(winner, True))
            sequence_owner = db_session.scalar(select(ReceivedEvent).where(
                ReceivedEvent.device_id == device.id, ReceivedEvent.device_sequence == body.device_sequence))
            if sequence_owner:
                if sequence_owner.event_id == str(body.event_id):
                    return _json_response(_event_ack(sequence_owner, True))
                raise APIError(409, "Device sequence already belongs to another event; restore or clone detected")
            raise APIError(422, "Event projection failed: " + str(exc))
        except ValueError as exc:
            db_session.rollback()
            raise APIError(422, "Event projection failed: " + str(exc))
        except Exception:
            db_session.rollback()
            raise APIError(503, "Event processing temporarily unavailable")
        return _json_response(_event_ack(event_row, False, gap))

    @app.get("/api/v1/masters/<entity_type>")
    def list_masters(entity_type):
        device = authenticated_device()
        rows = session().scalars(select(MasterProjection).where(
            MasterProjection.company_id == device.company_id,
            MasterProjection.entity_type == entity_type.upper())).all()
        return _json_response([{"global_id": row.global_id, "name": row.name, "is_active": row.is_active} for row in rows])

    return app
