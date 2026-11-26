"""Add backward-compatible purchase-bill line snapshots and FOC facts.

No existing purchase row is updated, deleted, or re-priced.  The non-null
defaults make pre-existing lines equivalent to Qty-only, no-discount lines.
"""
from alembic import op
import sqlalchemy as sa

revision="0031_purchase_line_foc_discount"
down_revision="0030_final_hardening"
branch_labels=None
depends_on=None

def upgrade():
    op.add_column("cloud_purchase_draft_lines",sa.Column("foc_quantity",sa.Numeric(18,4),nullable=False,server_default="0"))
    op.add_column("cloud_purchase_draft_lines",sa.Column("sale_price",sa.Numeric(18,2),nullable=False,server_default="0"))
    op.add_column("cloud_purchase_draft_lines",sa.Column("discount_amount",sa.Numeric(18,2),nullable=False,server_default="0"))

def downgrade():
    # Never silently discard line facts on a database that contains them.
    raise RuntimeError("Downgrade blocked: purchase line FOC and price snapshots are accounting facts.")
