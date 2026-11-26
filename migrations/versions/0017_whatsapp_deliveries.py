"""Durable idempotent WhatsApp receipt deliveries."""
from alembic import op
import sqlalchemy as sa
revision="0017_whatsapp_deliveries"
down_revision="0016_voucher_batches"
branch_labels=None
depends_on=None
def upgrade():
    inspector=sa.inspect(op.get_bind())
    if "whatsapp_deliveries" not in inspector.get_table_names():
      op.create_table("whatsapp_deliveries",
        sa.Column("id",sa.Integer(),primary_key=True),sa.Column("company_id",sa.Integer(),sa.ForeignKey("companies.id"),nullable=False),
        sa.Column("branch_id",sa.Integer(),sa.ForeignKey("branches.id"),nullable=False),sa.Column("sale_id",sa.Integer(),sa.ForeignKey("financial_entities.id"),nullable=False),
        sa.Column("invoice_number",sa.String(100),nullable=False),sa.Column("destination_mobile",sa.String(40),nullable=False),
        sa.Column("status",sa.String(40),nullable=False),sa.Column("attempt_count",sa.Integer(),nullable=False,server_default="0"),
        sa.Column("provider",sa.String(80),nullable=False,server_default=""),sa.Column("provider_message_id",sa.String(160)),sa.Column("safe_error",sa.String(500)),
        sa.Column("idempotency_key",sa.String(160),nullable=False),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at_utc",sa.DateTime(timezone=True),nullable=False),sa.Column("sent_at_utc",sa.DateTime(timezone=True)),
        sa.UniqueConstraint("company_id","idempotency_key"))
    existing={index["name"] for index in sa.inspect(op.get_bind()).get_indexes("whatsapp_deliveries")}
    for name,columns in (("ix_whatsapp_deliveries_company_id",["company_id"]),("ix_whatsapp_deliveries_branch_id",["branch_id"]),("ix_whatsapp_deliveries_sale_id",["sale_id"]),("ix_whatsapp_deliveries_status",["status"]),("ix_whatsapp_delivery_sale",["company_id","sale_id"])):
      if name not in existing:op.create_index(name,"whatsapp_deliveries",columns)
def downgrade():op.drop_table("whatsapp_deliveries")
