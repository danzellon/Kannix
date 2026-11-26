"""KAANIX cloud tenant, device, event-ledger and projection foundation."""

from alembic import op
from app.database import Base
from app import models  # noqa: F401

revision = "0001_cloud_foundation"
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    Base.metadata.create_all(bind=op.get_bind())

def downgrade():
    raise RuntimeError("Production cloud foundation downgrade is intentionally unsupported")
