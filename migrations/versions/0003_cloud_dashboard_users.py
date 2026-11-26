"""Cloud dashboard users, branch grants, and database-backed login attempts."""

from alembic import op
import sqlalchemy as sa


revision = "0003_cloud_dashboard_users"
down_revision = "0002_operational_indexes"
branch_labels = None
depends_on = None


def upgrade():
    # 0001 uses current metadata for legacy clean installs, so guard explicit
    # creation while keeping this migration correct for existing databases.
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "cloud_users" not in existing:
        op.create_table("cloud_users",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("company_id", sa.BigInteger(), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("email", sa.String(254), nullable=False, unique=True),
            sa.Column("username", sa.String(80), nullable=False, unique=True),
            sa.Column("display_name", sa.String(160), nullable=False),
            sa.Column("password_hash", sa.Text(), nullable=False),
            sa.Column("role", sa.String(20), nullable=False),
            sa.Column("all_branches", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.Column("password_changed_at_utc", sa.DateTime(timezone=True), nullable=False))
        op.create_index("ix_cloud_users_company_id", "cloud_users", ["company_id"])
    if "cloud_user_branches" not in existing:
        op.create_table("cloud_user_branches",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("cloud_users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("branch_id", sa.BigInteger(), sa.ForeignKey("branches.id", ondelete="CASCADE"), nullable=False),
            sa.UniqueConstraint("user_id", "branch_id"))
        op.create_index("ix_cloud_user_branches_user_id", "cloud_user_branches", ["user_id"])
        op.create_index("ix_cloud_user_branches_branch_id", "cloud_user_branches", ["branch_id"])
    if "cloud_login_attempts" not in existing:
        op.create_table("cloud_login_attempts",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("identity", sa.String(254), nullable=False),
            sa.Column("remote_address", sa.String(64), nullable=False),
            sa.Column("succeeded", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("attempted_at_utc", sa.DateTime(timezone=True), nullable=False))
        op.create_index("ix_cloud_login_attempts_identity", "cloud_login_attempts", ["identity"])
        op.create_index("ix_cloud_login_attempts_remote_address", "cloud_login_attempts", ["remote_address"])
        op.create_index("ix_cloud_login_attempts_attempted_at_utc", "cloud_login_attempts", ["attempted_at_utc"])


def downgrade():
    raise RuntimeError("Cloud dashboard user downgrade is intentionally unsupported")
