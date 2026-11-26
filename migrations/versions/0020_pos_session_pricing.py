"""POS-session price mode.

Revision ID: 0020_pos_session_pricing
Revises: 0019_cash_sessions
"""
from alembic import op
import sqlalchemy as sa

revision="0020_pos_session_pricing"
down_revision="0019_cash_sessions"
branch_labels=None
depends_on=None

def upgrade():
    bind=op.get_bind();columns={c["name"] for c in sa.inspect(bind).get_columns("cash_sessions")}
    if "price_mode" not in columns:
        with op.batch_alter_table("cash_sessions") as batch:
            batch.add_column(sa.Column("price_mode",sa.String(20),nullable=False,server_default="RETAIL"))

def downgrade():
    with op.batch_alter_table("cash_sessions") as batch:
        batch.drop_column("price_mode")
