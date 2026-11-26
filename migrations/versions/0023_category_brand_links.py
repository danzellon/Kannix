"""Category to brand relationships.

Revision ID: 0023_category_brand_links
Revises: 0022_inventory_product_masters
"""

from alembic import op
import sqlalchemy as sa


revision = "0023_category_brand_links"
down_revision = "0022_inventory_product_masters"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())

    if "inventory_category_brands" not in inspector.get_table_names():
        op.create_table(
            "inventory_category_brands",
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
            sa.Column(
                "category_id",
                sa.BigInteger(),
                sa.ForeignKey("inventory_categories.id"),
                nullable=False,
            ),
            sa.Column(
                "brand_id",
                sa.BigInteger(),
                sa.ForeignKey("inventory_brands.id"),
                nullable=False,
            ),
            sa.Column(
                "created_at_utc",
                sa.DateTime(timezone=True),
                nullable=False,
            ),
            sa.UniqueConstraint(
                "company_id",
                "category_id",
                "brand_id",
                name="uq_inventory_category_brands_company_category_brand",
            ),
        )

        op.create_index(
            "ix_inventory_category_brands_company_id",
            "inventory_category_brands",
            ["company_id"],
        )
        op.create_index(
            "ix_inventory_category_brands_category_id",
            "inventory_category_brands",
            ["category_id"],
        )
        op.create_index(
            "ix_inventory_category_brands_brand_id",
            "inventory_category_brands",
            ["brand_id"],
        )


def downgrade():
    inspector = sa.inspect(op.get_bind())

    if "inventory_category_brands" in inspector.get_table_names():
        op.drop_index(
            "ix_inventory_category_brands_brand_id",
            table_name="inventory_category_brands",
        )
        op.drop_index(
            "ix_inventory_category_brands_category_id",
            table_name="inventory_category_brands",
        )
        op.drop_index(
            "ix_inventory_category_brands_company_id",
            table_name="inventory_category_brands",
        )
        op.drop_table("inventory_category_brands")
