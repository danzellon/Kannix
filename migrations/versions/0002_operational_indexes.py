"""Operational indexes for stable newest-first event diagnostics and stock queries."""

from alembic import op

revision = "0002_operational_indexes"
down_revision = "0001_cloud_foundation"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_received_events_device_sequence", "received_events", ["device_id", "device_sequence"])
    op.create_index("ix_received_events_received_id", "received_events", ["received_at_utc", "id"])
    op.create_index("ix_stock_movements_product_occurred", "stock_movements", ["company_id", "product_global_id", "occurred_at_utc", "id"])


def downgrade():
    raise RuntimeError("Operational cloud downgrade is intentionally unsupported")
