"""Restore invoice receivables when customer payments are reversed."""
from alembic import op

revision="0030_final_hardening"
down_revision="0029_sale_voids"
branch_labels=None
depends_on=None

OLD="allocation_type IN ('CHARGE','PAYMENT','RETURN','CORRECTION_CHARGE','CORRECTION_CREDIT','VOID_CREDIT')"
NEW="allocation_type IN ('CHARGE','PAYMENT','PAYMENT_REVERSAL','RETURN','CORRECTION_CHARGE','CORRECTION_CREDIT','VOID_CREDIT')"

def upgrade():
 with op.batch_alter_table("sale_receivable_allocations") as batch:
  batch.drop_constraint("ck_sale_receivable_allocation_type",type_="check")
  batch.create_check_constraint("ck_sale_receivable_allocation_type",NEW)

def downgrade():
 # Downgrade is intentionally blocked if PAYMENT_REVERSAL facts exist by the
 # restored check constraint; no accounting data is silently discarded.
 with op.batch_alter_table("sale_receivable_allocations") as batch:
  batch.drop_constraint("ck_sale_receivable_allocation_type",type_="check")
  batch.create_check_constraint("ck_sale_receivable_allocation_type",OLD)
