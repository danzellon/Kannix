"""Inventory brand and manufacturer masters.

Revision ID: 0022_inventory_product_masters
Revises: 0021_document_sequences
"""
from alembic import op
import sqlalchemy as sa

revision = "0022_inventory_product_masters"
down_revision = "0021_document_sequences"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    tables = inspector.get_table_names()

    if "inventory_brands" not in tables:
        op.create_table(
            "inventory_brands",
            sa.Column(
                "id",
                sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
                primary_key=True,
            ),
            sa.Column(
                "company_id",
                sa.BigInteger(),
                sa.ForeignKey("companies.id"),
                nullable=False,
            ),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("company_id", "name"),
        )
        op.create_index(
            "ix_inventory_brands_company_id",
            "inventory_brands",
            ["company_id"],
        )

    if "inventory_manufacturers" not in tables:
        op.create_table(
            "inventory_manufacturers",
            sa.Column(
                "id",
                sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
                primary_key=True,
            ),
            sa.Column(
                "company_id",
                sa.BigInteger(),
                sa.ForeignKey("companies.id"),
                nullable=False,
            ),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("company_id", "name"),
        )
        op.create_index(
            "ix_inventory_manufacturers_company_id",
            "inventory_manufacturers",
            ["company_id"],
        )


def downgrade():
    inspector = sa.inspect(op.get_bind())
    tables = inspector.get_table_names()

    if "inventory_manufacturers" in tables:
        op.drop_index(
            "ix_inventory_manufacturers_company_id",
            table_name="inventory_manufacturers",
        )
        op.drop_table("inventory_manufacturers")

    if "inventory_brands" in tables:
        op.drop_index(
            "ix_inventory_brands_company_id",
            table_name="inventory_brands",
        )
        op.drop_table("inventory_brands")
