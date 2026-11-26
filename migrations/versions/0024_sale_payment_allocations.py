"""Normalize sale payment allocations and backfill historical sales.

Revision ID: 0024_sale_payment_allocations
Revises: 0023_category_brand_links
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import uuid

from alembic import op
import sqlalchemy as sa


revision = "0024_sale_payment_allocations"
down_revision = "0023_category_brand_links"
branch_labels = None
depends_on = None

MONEY = Decimal("0.01")
ALEMBIC_VERSION_CAPACITY = 128


def _ensure_alembic_version_capacity(bind):
    """Allow this and later long revision IDs to be recorded on PostgreSQL."""
    if bind.dialect.name != "postgresql":
        return

    inspector = sa.inspect(bind)
    columns = {
        column["name"]: column
        for column in inspector.get_columns("alembic_version")
    }
    version_column = columns.get("version_num")
    if not version_column:
        return

    current_type = version_column["type"]
    current_capacity = getattr(current_type, "length", None)
    if current_capacity is None or current_capacity >= ALEMBIC_VERSION_CAPACITY:
        return

    op.alter_column(
        "alembic_version",
        "version_num",
        existing_type=current_type,
        type_=sa.String(ALEMBIC_VERSION_CAPACITY),
        existing_nullable=version_column.get("nullable", False),
    )


def _money(value, invoice):
    try:
        result = Decimal(str(value)).quantize(MONEY, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        raise RuntimeError(f"Invalid payment allocation amount for sale {invoice}")
    if not result.is_finite() or result <= 0:
        raise RuntimeError(f"Non-positive payment allocation for sale {invoice}")
    return result


def upgrade():
    bind = op.get_bind()
    # This must precede all revision work: Alembic records the next revision
    # only after upgrade() returns, and 0025's identifier exceeds VARCHAR(32).
    _ensure_alembic_version_capacity(bind)
    inspector = sa.inspect(bind)
    if "sale_payment_allocations" not in inspector.get_table_names():
        op.create_table(
            "sale_payment_allocations",
            sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True),
            sa.Column("global_id", sa.String(36), nullable=False, unique=True),
            sa.Column("company_id", sa.BigInteger(), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("sale_id", sa.BigInteger(), sa.ForeignKey("financial_entities.id", ondelete="CASCADE"), nullable=False),
            sa.Column("payment_method", sa.String(30), nullable=False),
            sa.Column("amount", sa.Numeric(18, 2), nullable=False),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint("amount > 0", name="ck_sale_payment_allocations_positive_amount"),
            sa.UniqueConstraint("sale_id", "payment_method", name="uq_sale_payment_allocations_sale_method"),
        )
        op.create_index("ix_sale_payment_allocations_company_id", "sale_payment_allocations", ["company_id"])
        op.create_index("ix_sale_payment_allocations_sale_id", "sale_payment_allocations", ["sale_id"])
        op.create_index("ix_sale_payment_allocations_company_sale", "sale_payment_allocations", ["company_id", "sale_id"])

    metadata = sa.MetaData()
    financial = sa.Table("financial_entities", metadata, autoload_with=bind)
    allocations = sa.Table("sale_payment_allocations", metadata, autoload_with=bind)
    existing = dict(bind.execute(sa.select(
        allocations.c.sale_id, sa.func.sum(allocations.c.amount)
    ).group_by(allocations.c.sale_id)).all())
    sales = bind.execute(sa.select(
        financial.c.id, financial.c.company_id, financial.c.document_number,
        financial.c.amount, financial.c.projection, financial.c.updated_at_utc,
    ).where(financial.c.entity_type == "SALE").order_by(financial.c.id)).mappings()

    for sale in sales:
        expected = Decimal(str(sale["amount"] or 0)).quantize(MONEY, rounding=ROUND_HALF_UP)
        if sale["id"] in existing:
            if Decimal(str(existing[sale["id"]])).quantize(MONEY, rounding=ROUND_HALF_UP) != expected:
                raise RuntimeError(f"Existing normalized allocations do not reconcile for sale {sale['document_number'] or sale['id']}")
            continue
        projection = sale["projection"] or {}
        raw = projection.get("payment_allocations") or []
        if not raw:
            method = str(projection.get("payment_method") or "").strip().upper()
            if not method or method == "SPLIT":
                raise RuntimeError(f"Cannot infer payment allocation for sale {sale['document_number'] or sale['id']}")
            raw = [{"method": method, "amount": sale["amount"]}]
        combined = {}
        invoice = sale["document_number"] or sale["id"]
        for item in raw:
            method = str((item or {}).get("method") or "").strip().upper()
            if not method or method == "SPLIT":
                raise RuntimeError(f"Invalid payment method in allocations for sale {invoice}")
            combined[method] = combined.get(method, Decimal("0")) + _money((item or {}).get("amount"), invoice)
        if sum(combined.values(), Decimal("0")) != expected:
            raise RuntimeError(f"Payment allocations do not reconcile for sale {invoice}")
        for method, amount in combined.items():
            bind.execute(allocations.insert().values(
                global_id=str(uuid.uuid4()), company_id=sale["company_id"], sale_id=sale["id"],
                payment_method=method, amount=amount, created_at_utc=sale["updated_at_utc"],
            ))


def downgrade():
    op.drop_table("sale_payment_allocations")
