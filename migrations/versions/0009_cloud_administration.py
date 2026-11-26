"""Phase 6 company settings, branch/user controls, terminals and security audit."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision="0009_cloud_administration";down_revision="0008_analytics_indexes";branch_labels=None;depends_on=None
JSON=sa.JSON().with_variant(postgresql.JSONB(),"postgresql")

def upgrade():
    bind=op.get_bind();inspector=sa.inspect(bind);tables=set(inspector.get_table_names())
    branch_columns={c["name"] for c in inspector.get_columns("branches")}
    for column in (sa.Column("code",sa.String(40),nullable=False,server_default=""),sa.Column("phone",sa.String(50),nullable=False,server_default=""),sa.Column("address",sa.Text(),nullable=False,server_default=""),sa.Column("city",sa.String(100),nullable=False,server_default=""),sa.Column("is_active",sa.Boolean(),nullable=False,server_default=sa.true())):
        if column.name not in branch_columns: op.add_column("branches",column)
    if "ux_branches_company_code" not in {i["name"] for i in sa.inspect(bind).get_indexes("branches")}:
        op.create_index("ux_branches_company_code","branches",["company_id","code"],unique=True,postgresql_where=sa.text("code <> ''"),sqlite_where=sa.text("code <> ''"))
    user_columns={c["name"] for c in inspector.get_columns("cloud_users")}
    for column in (sa.Column("permission_preset",sa.String(20),nullable=False,server_default="ROLE_DEFAULT"),sa.Column("last_login_at_utc",sa.DateTime(timezone=True)),sa.Column("last_logout_at_utc",sa.DateTime(timezone=True))):
        if column.name not in user_columns: op.add_column("cloud_users",column)
    if "company_settings" not in tables:
        op.create_table("company_settings",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False,unique=True),sa.Column("business",JSON,nullable=False),sa.Column("pos",JSON,nullable=False),sa.Column("receipt",JSON,nullable=False),sa.Column("inventory",JSON,nullable=False),sa.Column("credit",JSON,nullable=False),sa.Column("purchase",JSON,nullable=False),sa.Column("updated_at_utc",sa.DateTime(timezone=True),nullable=False),sa.Column("updated_by_user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id")));op.create_index("ix_company_settings_company_id","company_settings",["company_id"])
    if "cloud_terminals" not in tables:
        op.create_table("cloud_terminals",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("terminal_uuid",sa.String(36),nullable=False),sa.Column("name",sa.String(160),nullable=False),sa.Column("assigned_user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id")),sa.Column("branch_id",sa.BigInteger(),sa.ForeignKey("branches.id"),nullable=False),sa.Column("is_active",sa.Boolean(),nullable=False),sa.Column("last_seen_at_utc",sa.DateTime(timezone=True),nullable=False),sa.Column("last_sync_at_utc",sa.DateTime(timezone=True)),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),sa.UniqueConstraint("company_id","terminal_uuid"))
        for name in ("company_id","assigned_user_id","branch_id","is_active"):op.create_index("ix_cloud_terminals_"+name,"cloud_terminals",[name])
    if "security_audit" not in tables:
        op.create_table("security_audit",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("branch_id",sa.BigInteger(),sa.ForeignKey("branches.id")),sa.Column("user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id")),sa.Column("username",sa.String(160),nullable=False),sa.Column("action",sa.String(60),nullable=False),sa.Column("module",sa.String(40),nullable=False),sa.Column("entity_type",sa.String(40),nullable=False),sa.Column("entity_reference",sa.String(120),nullable=False),sa.Column("details",JSON,nullable=False),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False))
        for name in ("company_id","branch_id","user_id","action","module","entity_reference","created_at_utc"):op.create_index("ix_security_audit_"+name,"security_audit",[name])
        op.create_index("ix_security_audit_scope_date","security_audit",["company_id","created_at_utc","id"])

def downgrade():raise RuntimeError("Cloud administration downgrade is intentionally unsupported")
