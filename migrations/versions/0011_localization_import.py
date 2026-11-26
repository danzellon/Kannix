"""Cloud localization and tenant-safe migration jobs."""
from alembic import op
import sqlalchemy as sa

revision="0011_localization_import";down_revision="0010_return_documents";branch_labels=None;depends_on=None

def upgrade():
    bind=op.get_bind();inspector=sa.inspect(bind);tables=set(inspector.get_table_names())
    if "language" not in {c["name"] for c in inspector.get_columns("cloud_users")}:
        op.add_column("cloud_users",sa.Column("language",sa.String(5),nullable=False,server_default="en"))
    if "migration_imports" not in tables:
        op.create_table("migration_imports",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("public_id",sa.String(36),nullable=False,unique=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("branch_id",sa.BigInteger(),sa.ForeignKey("branches.id")),sa.Column("scope_key",sa.String(40),nullable=False),sa.Column("import_type",sa.String(40),nullable=False),sa.Column("source_name",sa.String(255),nullable=False),sa.Column("content_hash",sa.String(64),nullable=False),sa.Column("mapping",sa.JSON(),nullable=False),sa.Column("source_rows",sa.JSON(),nullable=False),sa.Column("status",sa.String(20),nullable=False),sa.Column("total_count",sa.Integer(),nullable=False),sa.Column("valid_count",sa.Integer(),nullable=False),sa.Column("warning_count",sa.Integer(),nullable=False),sa.Column("error_count",sa.Integer(),nullable=False),sa.Column("applied_count",sa.Integer(),nullable=False),sa.Column("created_by_user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id"),nullable=False),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),sa.Column("applied_at_utc",sa.DateTime(timezone=True)),sa.UniqueConstraint("company_id","scope_key","import_type","content_hash",name="uq_migration_replay"))
        for n in ("company_id","branch_id","import_type","status"):op.create_index("ix_migration_imports_"+n,"migration_imports",[n])
        op.create_index("ix_migration_history","migration_imports",["company_id","created_at_utc","id"])
    if "migration_import_errors" not in tables:
        op.create_table("migration_import_errors",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("import_id",sa.BigInteger(),sa.ForeignKey("migration_imports.id",ondelete="CASCADE"),nullable=False),sa.Column("row_number",sa.Integer(),nullable=False),sa.Column("severity",sa.String(10),nullable=False),sa.Column("message",sa.Text(),nullable=False),sa.Column("source_row",sa.JSON(),nullable=False))
        op.create_index("ix_migration_import_errors_import_id","migration_import_errors",["import_id"])

def downgrade():raise RuntimeError("Migration/import audit records are retained; downgrade is intentionally unsupported")
