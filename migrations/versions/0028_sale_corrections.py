"""Controlled sale corrections and delivery settlement balances."""
from alembic import op
import sqlalchemy as sa
revision="0028_sale_corrections"
down_revision="0027_sales_return_redesign"
branch_labels=None
depends_on=None

def upgrade():
 bind=op.get_bind();inspector=sa.inspect(bind)
 if "sale_corrections" not in inspector.get_table_names():
  op.create_table("sale_corrections",sa.Column("id",sa.BigInteger().with_variant(sa.Integer(),"sqlite"),primary_key=True),sa.Column("global_id",sa.String(36),nullable=False,unique=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("sale_id",sa.BigInteger(),sa.ForeignKey("financial_entities.id",ondelete="CASCADE"),nullable=False),sa.Column("version",sa.Integer(),nullable=False),sa.Column("reason",sa.Text(),nullable=False),sa.Column("before_snapshot",sa.JSON(),nullable=False),sa.Column("after_snapshot",sa.JSON(),nullable=False),sa.Column("effects",sa.JSON(),nullable=False),sa.Column("idempotency_key",sa.String(100),nullable=False),sa.Column("created_by_user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id"),nullable=False),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),sa.UniqueConstraint("sale_id","version",name="uq_sale_correction_version"),sa.UniqueConstraint("company_id","idempotency_key",name="uq_sale_correction_idempotency"))
  op.create_index("ix_sale_corrections_company_id","sale_corrections",["company_id"]);op.create_index("ix_sale_corrections_sale_id","sale_corrections",["sale_id"])
 if "sale_delivery_settlements" not in inspector.get_table_names():
  op.create_table("sale_delivery_settlements",sa.Column("id",sa.BigInteger().with_variant(sa.Integer(),"sqlite"),primary_key=True),sa.Column("global_id",sa.String(36),nullable=False,unique=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("delivery_expense_id",sa.BigInteger(),sa.ForeignKey("sale_delivery_expenses.id",ondelete="CASCADE"),nullable=False),sa.Column("amount",sa.Numeric(18,2),nullable=False),sa.Column("pos_session_id",sa.BigInteger(),sa.ForeignKey("cash_sessions.id"),nullable=False),sa.Column("cash_movement_id",sa.BigInteger(),sa.ForeignKey("cash_session_movements.id"),nullable=False,unique=True),sa.Column("paid_by_user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id"),nullable=False),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False));op.create_index("ix_sale_delivery_settlements_company_id","sale_delivery_settlements",["company_id"]);op.create_index("ix_sale_delivery_settlements_delivery_expense_id","sale_delivery_settlements",["delivery_expense_id"])
 cols={x["name"] for x in sa.inspect(bind).get_columns("sale_delivery_expenses")}
 if "paid_amount" not in cols:
  with op.batch_alter_table("sale_delivery_expenses") as b:
   b.drop_constraint("ck_sale_delivery_expenses_payment_status",type_="check");b.add_column(sa.Column("paid_amount",sa.Numeric(18,2),nullable=False,server_default="0"));b.add_column(sa.Column("outstanding_amount",sa.Numeric(18,2),nullable=False,server_default="0"));b.add_column(sa.Column("overpaid_amount",sa.Numeric(18,2),nullable=False,server_default="0"));b.create_check_constraint("ck_sale_delivery_expenses_payment_status","payment_status IN ('UNPAID','PAID','PARTIAL','OVERPAID','CANCELLED')")
  bind.execute(sa.text("UPDATE sale_delivery_expenses SET paid_amount=CASE WHEN payment_status='PAID' THEN amount ELSE 0 END, outstanding_amount=CASE WHEN payment_status='UNPAID' THEN amount ELSE 0 END"))
 # Expand the invoice-specific receivable journal for compensating corrections.
 if bind.dialect.name=="postgresql":
  op.drop_constraint("ck_sale_receivable_allocation_type","sale_receivable_allocations",type_="check");op.create_check_constraint("ck_sale_receivable_allocation_type","sale_receivable_allocations","allocation_type IN ('CHARGE','PAYMENT','RETURN','CORRECTION_CHARGE','CORRECTION_CREDIT')")

def downgrade():
 op.drop_table("sale_delivery_settlements")
 op.drop_table("sale_corrections")
 with op.batch_alter_table("sale_delivery_expenses") as b:
  b.drop_constraint("ck_sale_delivery_expenses_payment_status",type_="check");b.create_check_constraint("ck_sale_delivery_expenses_payment_status","payment_status IN ('UNPAID','PAID')");b.drop_column("overpaid_amount");b.drop_column("outstanding_amount");b.drop_column("paid_amount")
