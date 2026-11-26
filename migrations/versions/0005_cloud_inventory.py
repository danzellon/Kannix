"""Operational Cloud inventory categories, barcode registry and audit ledger."""

from alembic import op
import sqlalchemy as sa

revision = "0005_cloud_inventory"
down_revision = "0004_cloud_pos"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "inventory_categories" not in tables:
        op.create_table("inventory_categories",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("company_id", sa.BigInteger(), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("company_id", "name"))
        op.create_index("ix_inventory_categories_company_id", "inventory_categories", ["company_id"])
    if "product_barcodes" not in tables:
        op.create_table("product_barcodes",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("company_id", sa.BigInteger(), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("product_global_id", sa.String(36), nullable=False),
            sa.Column("barcode", sa.String(120), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("company_id", "barcode"),
            sa.UniqueConstraint("company_id", "product_global_id"))
        op.create_index("ix_product_barcodes_company_id", "product_barcodes", ["company_id"])
        op.create_index("ix_product_barcodes_lookup", "product_barcodes", ["company_id", "barcode", "is_active"])
    if "inventory_audit" not in tables:
        op.create_table("inventory_audit",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("company_id", sa.BigInteger(), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("branch_id", sa.BigInteger(), sa.ForeignKey("branches.id")),
            sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("cloud_users.id"), nullable=False),
            sa.Column("action", sa.String(50), nullable=False),
            sa.Column("entity_type", sa.String(30), nullable=False),
            sa.Column("entity_global_id", sa.String(36), nullable=False),
            sa.Column("details", sa.JSON(), nullable=False),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False))
        for name, columns in (("company_id",["company_id"]),("branch_id",["branch_id"]),
                ("user_id",["user_id"]),("action",["action"]),("entity_global_id",["entity_global_id"]),
                ("created_at_utc",["created_at_utc"])):
            op.create_index("ix_inventory_audit_"+name, "inventory_audit", columns)


def downgrade():
    raise RuntimeError("Cloud inventory downgrade is intentionally unsupported")
