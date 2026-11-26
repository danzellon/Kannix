"""Immutable customer receivables ledger and payment idempotency."""

from datetime import datetime, timezone
from decimal import Decimal

from alembic import op
import sqlalchemy as sa

revision = "0006_customer_receivables"
down_revision = "0005_cloud_inventory"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "customer_ledger_entries" not in tables:
        op.create_table("customer_ledger_entries",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("company_id", sa.BigInteger(), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("branch_id", sa.BigInteger(), sa.ForeignKey("branches.id"), nullable=False),
            sa.Column("customer_global_id", sa.String(36), nullable=False),
            sa.Column("entry_type", sa.String(40), nullable=False),
            sa.Column("reference", sa.String(100), nullable=False),
            sa.Column("description", sa.String(300), nullable=False, server_default=""),
            sa.Column("debit", sa.Numeric(18, 2), nullable=False, server_default="0"),
            sa.Column("credit", sa.Numeric(18, 2), nullable=False, server_default="0"),
            sa.Column("payment_method", sa.String(30), nullable=False, server_default=""),
            sa.Column("notes", sa.Text(), nullable=False, server_default=""),
            sa.Column("occurred_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_by_user_id", sa.BigInteger(), sa.ForeignKey("cloud_users.id")),
            sa.Column("reversal_of_id", sa.BigInteger(), sa.ForeignKey("customer_ledger_entries.id")),
            sa.UniqueConstraint("company_id", "entry_type", "reference"))
        for name, columns in (("company_id",["company_id"]),("branch_id",["branch_id"]),
                ("customer_global_id",["customer_global_id"]),("entry_type",["entry_type"]),
                ("occurred_at_utc",["occurred_at_utc"]),("created_by_user_id",["created_by_user_id"]),
                ("reversal_of_id",["reversal_of_id"])):
            op.create_index("ix_customer_ledger_entries_"+name,"customer_ledger_entries",columns)
        op.create_index("ix_customer_ledger_customer_date","customer_ledger_entries",
            ["company_id","customer_global_id","occurred_at_utc","id"])
    if "customer_payment_requests" not in tables:
        op.create_table("customer_payment_requests",
            sa.Column("id",sa.BigInteger(),primary_key=True),
            sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),
            sa.Column("user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id"),nullable=False),
            sa.Column("idempotency_key",sa.String(100),nullable=False),
            sa.Column("ledger_entry_id",sa.BigInteger(),sa.ForeignKey("customer_ledger_entries.id"),nullable=False),
            sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),
            sa.UniqueConstraint("company_id","idempotency_key"))
        op.create_index("ix_customer_payment_requests_company_id","customer_payment_requests",["company_id"])
        op.create_index("ix_customer_payment_requests_user_id","customer_payment_requests",["user_id"])

    # Preserve any pre-Phase-3 balance as one auditable snapshot entry. It is
    # intentionally not decomposed into guessed invoice allocations.
    bind = op.get_bind()
    masters = sa.table("master_entities",sa.column("company_id"),sa.column("branch_id"),
        sa.column("entity_type"),sa.column("global_id"),sa.column("name"),sa.column("attributes"))
    ledger = sa.table("customer_ledger_entries",sa.column("company_id"),sa.column("branch_id"),
        sa.column("customer_global_id"),sa.column("entry_type"),sa.column("reference"),
        sa.column("description"),sa.column("debit"),sa.column("credit"),sa.column("payment_method"),
        sa.column("notes"),sa.column("occurred_at_utc"),sa.column("created_at_utc"),sa.column("created_by_user_id"))
    now = datetime.now(timezone.utc)
    for row in bind.execute(sa.select(masters).where(masters.c.entity_type == "CUSTOMER")).mappings():
        attributes = row.get("attributes") or {}
        try: outstanding = Decimal(str(attributes.get("outstanding",0) or 0))
        except Exception: outstanding = Decimal("0")
        if outstanding > 0:
            bind.execute(ledger.insert().values(company_id=row["company_id"],branch_id=row["branch_id"],
                customer_global_id=row["global_id"],entry_type="LEGACY_OPENING",reference="LEGACY-"+row["global_id"],
                description="Pre-Phase-3 outstanding balance",debit=outstanding,credit=0,payment_method="",
                notes="Migrated from the previous customer balance projection",occurred_at_utc=now,
                created_at_utc=now,created_by_user_id=None))


def downgrade():
    raise RuntimeError("Customer receivables downgrade is intentionally unsupported")
