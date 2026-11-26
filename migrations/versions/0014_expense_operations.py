"""Tenant-owned categories for operational cloud expenses."""
from alembic import op
import sqlalchemy as sa

revision = "0014_expense_operations"
down_revision = "0013_perm_backup_voucher"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if "expense_categories" not in inspector.get_table_names():
        op.create_table(
            "expense_categories",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("company_id", sa.BigInteger(), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_by_user_id", sa.BigInteger(), sa.ForeignKey("cloud_users.id")),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("company_id", "name"),
        )
        op.create_index("ix_expense_categories_company_id", "expense_categories", ["company_id"])
        op.create_index("ix_expense_categories_is_active", "expense_categories", ["is_active"])
        op.create_index("ix_expense_categories_created_by_user_id", "expense_categories", ["created_by_user_id"])
        op.create_index("ix_expense_categories_scope", "expense_categories", ["company_id", "is_active", "name"])


def downgrade():
    raise RuntimeError("Operational expense categories are retained; downgrade is intentionally unsupported")
