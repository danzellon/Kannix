"""Product types and transactionally linked delivery expenses.

Revision ID: 0025_product_types_delivery_expenses
Revises: 0024_sale_payment_allocations
"""
from alembic import op
import sqlalchemy as sa

revision="0025_product_types_delivery_expenses"
down_revision="0024_sale_payment_allocations"
branch_labels=None
depends_on=None


def upgrade():
    bind=op.get_bind();inspector=sa.inspect(bind)
    columns={row["name"] for row in inspector.get_columns("master_entities")}
    if "product_type" not in columns:
        op.add_column("master_entities",sa.Column("product_type",sa.String(20),nullable=True))
        op.create_check_constraint("ck_master_entities_product_type","master_entities","product_type IS NULL OR product_type IN ('PRODUCT','SERVICE','DELIVERY')")
        op.create_index("ix_master_entities_product_type","master_entities",["product_type"])
    bind.execute(sa.text("UPDATE master_entities SET product_type='PRODUCT' WHERE entity_type='PRODUCT' AND product_type IS NULL"))
    if "sale_delivery_expenses" not in inspector.get_table_names():
        op.create_table("sale_delivery_expenses",
            sa.Column("id",sa.BigInteger().with_variant(sa.Integer(),"sqlite"),primary_key=True),
            sa.Column("global_id",sa.String(36),nullable=False,unique=True),
            sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),
            sa.Column("sale_id",sa.BigInteger(),sa.ForeignKey("financial_entities.id",ondelete="CASCADE"),nullable=False),
            sa.Column("sale_line_id",sa.BigInteger(),sa.ForeignKey("financial_lines.id",ondelete="CASCADE"),nullable=False,unique=True),
            sa.Column("expense_id",sa.BigInteger(),sa.ForeignKey("financial_entities.id"),nullable=False,unique=True),
            sa.Column("cash_movement_id",sa.BigInteger(),sa.ForeignKey("cash_session_movements.id"),nullable=False,unique=True),
            sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),
            sa.UniqueConstraint("sale_id",name="uq_sale_delivery_expenses_sale"))
        op.create_index("ix_sale_delivery_expenses_company_id","sale_delivery_expenses",["company_id"])
        op.create_index("ix_sale_delivery_expenses_sale_id","sale_delivery_expenses",["sale_id"])


def downgrade():
    op.drop_table("sale_delivery_expenses")
    op.drop_index("ix_master_entities_product_type",table_name="master_entities")
    op.drop_constraint("ck_master_entities_product_type","master_entities",type_="check")
    op.drop_column("master_entities","product_type")
