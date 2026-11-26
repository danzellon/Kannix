"""KAANIX platform administration and subscription controls."""
from alembic import op
import sqlalchemy as sa

revision="0012_platform_admin";down_revision="0011_localization_import";branch_labels=None;depends_on=None

def upgrade():
    bind=op.get_bind();inspector=sa.inspect(bind);columns={c["name"] for c in inspector.get_columns("companies")}
    for name,column in (("subscription_status",sa.Column("subscription_status",sa.String(16),nullable=False,server_default="TRIAL")),("subscription_started_at_utc",sa.Column("subscription_started_at_utc",sa.DateTime(timezone=True))),("subscription_expires_at_utc",sa.Column("subscription_expires_at_utc",sa.DateTime(timezone=True))),("subscription_plan",sa.Column("subscription_plan",sa.String(80),nullable=False,server_default="")),("platform_notes",sa.Column("platform_notes",sa.Text(),nullable=False,server_default=""))):
        if name not in columns:op.add_column("companies",column)
    existing=set(inspector.get_table_names())
    if "platform_admins" not in existing:
        op.create_table("platform_admins",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("email",sa.String(254),nullable=False,unique=True),sa.Column("username",sa.String(80),nullable=False,unique=True),sa.Column("display_name",sa.String(160),nullable=False),sa.Column("password_hash",sa.Text(),nullable=False),sa.Column("is_active",sa.Boolean(),nullable=False,server_default=sa.true()),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),sa.Column("password_changed_at_utc",sa.DateTime(timezone=True),nullable=False),sa.Column("last_login_at_utc",sa.DateTime(timezone=True)))
    if "platform_audit" not in existing:
        op.create_table("platform_audit",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("platform_admin_id",sa.BigInteger(),sa.ForeignKey("platform_admins.id")),sa.Column("actor",sa.String(160),nullable=False),sa.Column("action",sa.String(60),nullable=False),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id")),sa.Column("details",sa.JSON(),nullable=False),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False))
    for name,table,columns in (("ix_companies_subscription_status","companies",["subscription_status"]),("ix_companies_subscription_expires","companies",["subscription_expires_at_utc"]),("ix_platform_audit_company_date","platform_audit",["company_id","created_at_utc","id"])):
        if name not in {x["name"] for x in inspector.get_indexes(table)}:op.create_index(name,table,columns)

def downgrade():raise RuntimeError("Platform audit and subscription records are retained; downgrade is intentionally unsupported")
