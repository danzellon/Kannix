"""Immutable sales and purchase return documents."""
from alembic import op
import sqlalchemy as sa

revision="0010_return_documents";down_revision="0009_cloud_administration";branch_labels=None;depends_on=None

def upgrade():
    bind=op.get_bind();tables=set(sa.inspect(bind).get_table_names())
    if "return_documents" not in tables:
        op.create_table("return_documents",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("branch_id",sa.BigInteger(),sa.ForeignKey("branches.id"),nullable=False),sa.Column("return_type",sa.String(20),nullable=False),sa.Column("global_id",sa.String(36),nullable=False,unique=True),sa.Column("return_number",sa.String(100),nullable=False),sa.Column("original_global_id",sa.String(36),nullable=False),sa.Column("party_global_id",sa.String(36)),sa.Column("reason",sa.Text(),nullable=False),sa.Column("total_amount",sa.Numeric(18,2),nullable=False),sa.Column("idempotency_key",sa.String(100),nullable=False),sa.Column("created_by_user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id"),nullable=False),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),sa.UniqueConstraint("company_id","return_number"),sa.UniqueConstraint("company_id","idempotency_key"))
        for name in ("company_id","branch_id","return_type","original_global_id","party_global_id","created_by_user_id"):op.create_index("ix_return_documents_"+name,"return_documents",[name])
        op.create_index("ix_returns_original","return_documents",["company_id","return_type","original_global_id"])
    if "return_lines" not in tables:
        op.create_table("return_lines",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("return_id",sa.BigInteger(),sa.ForeignKey("return_documents.id",ondelete="CASCADE"),nullable=False),sa.Column("original_line_id",sa.BigInteger(),nullable=False),sa.Column("product_global_id",sa.String(36),nullable=False),sa.Column("product_name",sa.String(250),nullable=False),sa.Column("quantity",sa.Numeric(18,4),nullable=False),sa.Column("unit_amount",sa.Numeric(18,2),nullable=False),sa.Column("line_amount",sa.Numeric(18,2),nullable=False),sa.UniqueConstraint("return_id","original_line_id"))
        for name in ("return_id","original_line_id","product_global_id"):op.create_index("ix_return_lines_"+name,"return_lines",[name])

def downgrade():raise RuntimeError("Return documents are immutable; downgrade is intentionally unsupported")
