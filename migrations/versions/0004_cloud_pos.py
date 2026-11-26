"""Cloud POS idempotency and per-user appearance preferences."""

from alembic import op
import sqlalchemy as sa

revision = "0004_cloud_pos"
down_revision = "0003_cloud_dashboard_users"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("cloud_users")}
    if "theme_mode" not in columns:
        op.add_column("cloud_users", sa.Column("theme_mode", sa.String(10), nullable=False, server_default="light"))
    if "theme_accent" not in columns:
        op.add_column("cloud_users", sa.Column("theme_accent", sa.String(12), nullable=False, server_default="purple"))
    if "cloud_sale_requests" not in set(inspector.get_table_names()):
        op.create_table("cloud_sale_requests",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("company_id", sa.BigInteger(), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("cloud_users.id"), nullable=False),
            sa.Column("idempotency_key", sa.String(100), nullable=False),
            sa.Column("sale_global_id", sa.String(36), nullable=False),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("company_id", "idempotency_key"))
        op.create_index("ix_cloud_sale_requests_company_id", "cloud_sale_requests", ["company_id"])
        op.create_index("ix_cloud_sale_requests_user_id", "cloud_sale_requests", ["user_id"])


def downgrade():
    raise RuntimeError("Cloud POS downgrade is intentionally unsupported")
