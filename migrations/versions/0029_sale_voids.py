"""Full-sale void journal and normalized payment reversals."""
from alembic import op
import sqlalchemy as sa

revision="0029_sale_voids"
down_revision="0028_sale_corrections"
branch_labels=None
depends_on=None

def upgrade():
 bind=op.get_bind();inspector=sa.inspect(bind)
 if "sale_voids" not in inspector.get_table_names():
  op.create_table("sale_voids",sa.Column("id",sa.BigInteger().with_variant(sa.Integer(),"sqlite"),primary_key=True),sa.Column("global_id",sa.String(36),nullable=False,unique=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("sale_id",sa.BigInteger(),sa.ForeignKey("financial_entities.id",ondelete="CASCADE"),nullable=False,unique=True),sa.Column("invoice_number",sa.String(100),nullable=False),sa.Column("reason",sa.Text(),nullable=False),sa.Column("effective_snapshot",sa.JSON(),nullable=False),sa.Column("payment_snapshot",sa.JSON(),nullable=False),sa.Column("effects",sa.JSON(),nullable=False),sa.Column("cash_session_id",sa.BigInteger(),sa.ForeignKey("cash_sessions.id")),sa.Column("cash_movement_id",sa.BigInteger(),sa.ForeignKey("cash_session_movements.id"),unique=True),sa.Column("idempotency_key",sa.String(100),nullable=False),sa.Column("created_by_user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id"),nullable=False),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),sa.UniqueConstraint("company_id","idempotency_key",name="uq_sale_void_idempotency"))
  op.create_index("ix_sale_voids_company_id","sale_voids",["company_id"]);op.create_index("ix_sale_voids_sale_id","sale_voids",["sale_id"])
 if "sale_void_payment_reversals" not in inspector.get_table_names():
  op.create_table("sale_void_payment_reversals",sa.Column("id",sa.BigInteger().with_variant(sa.Integer(),"sqlite"),primary_key=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("sale_void_id",sa.BigInteger(),sa.ForeignKey("sale_voids.id",ondelete="CASCADE"),nullable=False),sa.Column("payment_method",sa.String(30),nullable=False),sa.Column("amount",sa.Numeric(18,2),nullable=False),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),sa.CheckConstraint("amount > 0",name="ck_sale_void_payment_positive"),sa.UniqueConstraint("sale_void_id","payment_method",name="uq_sale_void_payment_method"))
  op.create_index("ix_sale_void_payment_reversals_company_id","sale_void_payment_reversals",["company_id"]);op.create_index("ix_sale_void_payment_reversals_sale_void_id","sale_void_payment_reversals",["sale_void_id"])
 if bind.dialect.name=="postgresql":
  op.drop_constraint("ck_sale_receivable_allocation_type","sale_receivable_allocations",type_="check");op.create_check_constraint("ck_sale_receivable_allocation_type","sale_receivable_allocations","allocation_type IN ('CHARGE','PAYMENT','RETURN','CORRECTION_CHARGE','CORRECTION_CREDIT','VOID_CREDIT')")

def downgrade():
 bind=op.get_bind()
 if bind.dialect.name=="postgresql":
  op.drop_constraint("ck_sale_receivable_allocation_type","sale_receivable_allocations",type_="check");op.create_check_constraint("ck_sale_receivable_allocation_type","sale_receivable_allocations","allocation_type IN ('CHARGE','PAYMENT','RETURN','CORRECTION_CHARGE','CORRECTION_CREDIT')")
 op.drop_table("sale_void_payment_reversals");op.drop_table("sale_voids")
