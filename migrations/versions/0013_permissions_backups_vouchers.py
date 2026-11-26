"""Granular permissions, managed backup history and tenant vouchers."""
from alembic import op
import sqlalchemy as sa

revision="0013_perm_backup_voucher"
down_revision="0012_platform_admin"
branch_labels=None
depends_on=None

def upgrade():
    inspector=sa.inspect(op.get_bind())
    if "cloud_user_permissions" not in inspector.get_table_names():
        op.create_table("cloud_user_permissions",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id",ondelete="CASCADE"),nullable=False),sa.Column("permission",sa.String(80),nullable=False),sa.Column("allowed",sa.Boolean(),nullable=False),sa.UniqueConstraint("user_id","permission"))
        op.create_index("ix_cloud_user_permissions_user_id","cloud_user_permissions",["user_id"])
    if "cloud_backups" not in inspector.get_table_names():
        op.create_table("cloud_backups",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("backup_id",sa.String(64),nullable=False,unique=True),sa.Column("status",sa.String(16),nullable=False),sa.Column("database_path",sa.Text(),nullable=False,server_default=""),sa.Column("uploads_path",sa.Text(),nullable=False,server_default=""),sa.Column("metadata_path",sa.Text(),nullable=False,server_default=""),sa.Column("sha256",sa.String(129),nullable=False,server_default=""),sa.Column("size_bytes",sa.BigInteger(),nullable=False,server_default="0"),sa.Column("migration_revision",sa.String(64),nullable=False,server_default=""),sa.Column("release_identifier",sa.String(120),nullable=False,server_default=""),sa.Column("error_summary",sa.String(500),nullable=False,server_default=""),sa.Column("started_at_utc",sa.DateTime(timezone=True),nullable=False),sa.Column("completed_at_utc",sa.DateTime(timezone=True)),sa.Column("retention_expires_at_utc",sa.DateTime(timezone=True)))
        op.create_index("ix_cloud_backups_status","cloud_backups",["status"]);op.create_index("ix_cloud_backups_started_at_utc","cloud_backups",["started_at_utc"]);op.create_index("ix_cloud_backups_retention_expires_at_utc","cloud_backups",["retention_expires_at_utc"])
    if "voucher_types" not in inspector.get_table_names():
     op.create_table("voucher_types",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("name",sa.String(120),nullable=False),sa.Column("description",sa.Text(),nullable=False,server_default=""),sa.Column("validity_days",sa.Integer(),nullable=False,server_default="30"),sa.Column("default_value",sa.Numeric(18,2),nullable=False,server_default="0"),sa.Column("one_time_use",sa.Boolean(),nullable=False,server_default=sa.true()),sa.Column("is_active",sa.Boolean(),nullable=False,server_default=sa.true()),sa.UniqueConstraint("company_id","name"))
    if "ix_voucher_types_company_id" not in {x["name"] for x in sa.inspect(op.get_bind()).get_indexes("voucher_types")}:op.create_index("ix_voucher_types_company_id","voucher_types",["company_id"])
    if "vouchers" not in inspector.get_table_names():
     op.create_table("vouchers",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("voucher_type_id",sa.BigInteger(),sa.ForeignKey("voucher_types.id"),nullable=False),sa.Column("customer_global_id",sa.String(36),nullable=False),sa.Column("branch_id",sa.BigInteger(),sa.ForeignKey("branches.id"),nullable=False),sa.Column("voucher_number",sa.String(80),nullable=False),sa.Column("barcode",sa.String(120),nullable=False),sa.Column("status",sa.String(16),nullable=False,server_default="ISSUED"),sa.Column("valid_from_utc",sa.DateTime(timezone=True),nullable=False),sa.Column("expires_at_utc",sa.DateTime(timezone=True)),sa.Column("notes",sa.Text(),nullable=False,server_default=""),sa.Column("value",sa.Numeric(18,2),nullable=False,server_default="0"),sa.Column("issued_by_user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id"),nullable=False),sa.Column("redeemed_by_user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id")),sa.Column("redeemed_branch_id",sa.BigInteger(),sa.ForeignKey("branches.id")),sa.Column("redeemed_at_utc",sa.DateTime(timezone=True)),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),sa.UniqueConstraint("company_id","voucher_number"),sa.UniqueConstraint("company_id","barcode"))
     for name,cols in (("ix_vouchers_company_id",["company_id"]),("ix_vouchers_voucher_type_id",["voucher_type_id"]),("ix_vouchers_customer_global_id",["customer_global_id"]),("ix_vouchers_branch_id",["branch_id"]),("ix_vouchers_status",["status"]),("ix_vouchers_expires_at_utc",["expires_at_utc"]),("ix_voucher_scope_status_date",["company_id","status","created_at_utc","id"])):op.create_index(name,"vouchers",cols)
    if "vendor_payment_allocations" not in inspector.get_table_names():
     op.create_table("vendor_payment_allocations",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("purchase_id",sa.BigInteger(),sa.ForeignKey("cloud_purchase_drafts.id"),nullable=False),sa.Column("payment_entry_id",sa.BigInteger(),sa.ForeignKey("vendor_ledger_entries.id"),nullable=False),sa.Column("amount",sa.Numeric(18,2),nullable=False),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),sa.Column("reversed_at_utc",sa.DateTime(timezone=True)),sa.UniqueConstraint("payment_entry_id","purchase_id"))
     for name,col in (("ix_vendor_payment_allocations_company_id","company_id"),("ix_vendor_payment_allocations_purchase_id","purchase_id"),("ix_vendor_payment_allocations_payment_entry_id","payment_entry_id")):op.create_index(name,"vendor_payment_allocations",[col])
    elif "reversed_at_utc" not in {x["name"] for x in sa.inspect(op.get_bind()).get_columns("vendor_payment_allocations")}:
     op.add_column("vendor_payment_allocations",sa.Column("reversed_at_utc",sa.DateTime(timezone=True)))

def downgrade():
    raise RuntimeError("Permissions, backup history and vouchers are retained; downgrade is intentionally unsupported")
