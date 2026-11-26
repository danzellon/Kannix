"""Sales return redesign and invoice-specific receivable allocations."""
from alembic import op
import sqlalchemy as sa

revision="0027_sales_return_redesign"
down_revision="0026_delivery_rider_payment_state"
branch_labels=None
depends_on=None

def upgrade():
    bind=op.get_bind();inspector=sa.inspect(bind)
    if "credit_applied" not in {c["name"] for c in inspector.get_columns("return_documents")}:
        with op.batch_alter_table("return_documents") as b:
            b.add_column(sa.Column("credit_applied",sa.Numeric(18,2),nullable=False,server_default="0"));b.add_column(sa.Column("payout_amount",sa.Numeric(18,2),nullable=False,server_default="0"));b.add_column(sa.Column("payout_method",sa.String(30)));b.add_column(sa.Column("pos_session_id",sa.BigInteger()));b.add_column(sa.Column("cash_movement_id",sa.BigInteger()));b.add_column(sa.Column("status",sa.String(20),nullable=False,server_default="POSTED"));b.add_column(sa.Column("policy_version",sa.String(20),nullable=False,server_default="LEGACY"));b.create_foreign_key("fk_return_pos_session","cash_sessions",["pos_session_id"],["id"]);b.create_foreign_key("fk_return_cash_movement","cash_session_movements",["cash_movement_id"],["id"]);b.create_unique_constraint("uq_return_cash_movement",["cash_movement_id"])
    if "line_type" not in {c["name"] for c in sa.inspect(bind).get_columns("return_lines")}:
        with op.batch_alter_table("return_lines") as b:
            b.add_column(sa.Column("line_type",sa.String(20),nullable=False,server_default="PRODUCT"));b.add_column(sa.Column("gross_unit_amount",sa.Numeric(18,2),nullable=False,server_default="0"));b.add_column(sa.Column("discount_percent",sa.Numeric(7,4),nullable=False,server_default="0"));b.add_column(sa.Column("discount_amount",sa.Numeric(18,2),nullable=False,server_default="0"));b.add_column(sa.Column("historical_unit_cost",sa.Numeric(18,2),nullable=False,server_default="0"));b.add_column(sa.Column("returned_cost_amount",sa.Numeric(18,2),nullable=False,server_default="0"));b.add_column(sa.Column("disposition",sa.String(20),nullable=False,server_default="NONE"));b.add_column(sa.Column("warehouse_id",sa.BigInteger()));b.add_column(sa.Column("stock_movement_id",sa.BigInteger()));b.create_foreign_key("fk_return_line_warehouse","warehouses",["warehouse_id"],["id"]);b.create_foreign_key("fk_return_line_stock_movement","stock_movements",["stock_movement_id"],["id"]);b.create_unique_constraint("uq_return_line_stock_movement",["stock_movement_id"])
    if "sale_receivable_allocations" not in inspector.get_table_names():
        op.create_table("sale_receivable_allocations",sa.Column("id",sa.BigInteger().with_variant(sa.Integer(),"sqlite"),primary_key=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("sale_id",sa.BigInteger(),sa.ForeignKey("financial_entities.id",ondelete="CASCADE"),nullable=False),sa.Column("customer_global_id",sa.String(36),nullable=False),sa.Column("allocation_type",sa.String(20),nullable=False),sa.Column("amount",sa.Numeric(18,2),nullable=False),sa.Column("ledger_entry_id",sa.BigInteger(),sa.ForeignKey("customer_ledger_entries.id")),sa.Column("return_id",sa.BigInteger(),sa.ForeignKey("return_documents.id")),sa.Column("reference",sa.String(100),nullable=False),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),sa.CheckConstraint("allocation_type IN ('CHARGE','PAYMENT','RETURN')",name="ck_sale_receivable_allocation_type"),sa.CheckConstraint("amount > 0",name="ck_sale_receivable_positive"),sa.UniqueConstraint("company_id","sale_id","allocation_type","reference",name="uq_sale_receivable_reference"))
        for col in ("company_id","sale_id","customer_global_id"):op.create_index("ix_sale_receivable_allocations_"+col,"sale_receivable_allocations",[col])

def downgrade():
    op.drop_table("sale_receivable_allocations")
    with op.batch_alter_table("return_lines") as b:
        b.drop_constraint("uq_return_line_stock_movement",type_="unique");b.drop_constraint("fk_return_line_stock_movement",type_="foreignkey");b.drop_constraint("fk_return_line_warehouse",type_="foreignkey")
        for c in ("stock_movement_id","warehouse_id","disposition","returned_cost_amount","historical_unit_cost","discount_amount","discount_percent","gross_unit_amount","line_type"):b.drop_column(c)
    with op.batch_alter_table("return_documents") as b:
        b.drop_constraint("uq_return_cash_movement",type_="unique");b.drop_constraint("fk_return_cash_movement",type_="foreignkey");b.drop_constraint("fk_return_pos_session",type_="foreignkey")
        for c in ("policy_version","status","cash_movement_id","pos_session_id","payout_method","payout_amount","credit_applied"):b.drop_column(c)
