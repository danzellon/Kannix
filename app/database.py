import os
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


def database_url():
    value = os.environ.get("KAANIX_CLOUD_DATABASE_URL", "").strip()
    if not value:
        raise RuntimeError("KAANIX_CLOUD_DATABASE_URL is required")
    return value


def validate_production_configuration():
    """Refuse an ambiguous or non-persistent production database/upload setup."""
    if os.environ.get("KAANIX_ENV", "development").strip().lower() != "production":
        return
    if os.environ.get("KAANIX_PRODUCTION_CONFIRMATION", "").strip() != "production":
        raise RuntimeError("KAANIX_PRODUCTION_CONFIRMATION=production is required in production")
    url = database_url().lower()
    if not url.startswith(("postgresql://", "postgresql+psycopg://")):
        raise RuntimeError("Production requires a PostgreSQL KAANIX_CLOUD_DATABASE_URL")
    upload_dir = os.environ.get("KAANIX_UPLOAD_DIR", "").strip()
    if not upload_dir or not Path(upload_dir).is_absolute():
        raise RuntimeError("Production requires an absolute persistent KAANIX_UPLOAD_DIR")


def create_database_engine(url=None):
    if url is None:
        validate_production_configuration()
        url = database_url()
    kwargs = {"pool_pre_ping": True, "pool_recycle": _pool_setting("KAANIX_DB_POOL_RECYCLE", 300, 30, 3600)}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        # Passenger creates one engine (and therefore one pool) per worker process.
        # Conservative defaults keep a shared-hosting account from multiplying a
        # large connection pool by its worker count. Operators may tune these only
        # after confirming the PostgreSQL connection ceiling.
        kwargs.update({
            "pool_size": _pool_setting("KAANIX_DB_POOL_SIZE", 1, 1, 10),
            "max_overflow": _pool_setting("KAANIX_DB_MAX_OVERFLOW", 1, 0, 10),
            "pool_timeout": _pool_setting("KAANIX_DB_POOL_TIMEOUT", 10, 1, 60),
        })
    return create_engine(url, **kwargs)


def _pool_setting(name, default, minimum, maximum):
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        raise RuntimeError(name + " must be an integer")
    if value < minimum or value > maximum:
        raise RuntimeError(name + f" must be between {minimum} and {maximum}")
    return value


def session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)
