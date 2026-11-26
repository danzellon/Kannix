"""Durable voucher issuance batches and per-voucher recipients."""
from alembic import op
import sqlalchemy as sa

revision="0016_voucher_batches"
down_revision="0015_warehouses"
branch_labels=None
depends_on=None

def upgrade():
    columns={c["name"] for c in sa.inspect(op.get_bind()).get_columns("vouchers")}
    if "batch_reference" not in columns:
        op.add_column("vouchers",sa.Column("batch_reference",sa.String(80),nullable=True));op.create_index("ix_vouchers_batch_reference","vouchers",["batch_reference"])
    if "issuance_mode" not in columns:op.add_column("vouchers",sa.Column("issuance_mode",sa.String(16),nullable=False,server_default="INDIVIDUAL"))
    if "recipient_details" not in columns:op.add_column("vouchers",sa.Column("recipient_details",sa.JSON(),nullable=False,server_default="{}"))
    indexes={i["name"] for i in sa.inspect(op.get_bind()).get_indexes("vouchers")}
    if "ix_vouchers_company_batch" not in indexes:op.create_index("ix_vouchers_company_batch","vouchers",["company_id","batch_reference"])

def downgrade():
    pass
