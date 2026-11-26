"""Tenant-scoped business document sequences.

Revision ID: 0021_document_sequences
Revises: 0020_pos_session_pricing
"""
from alembic import op
import sqlalchemy as sa

revision = "0021_document_sequences"
down_revision = "0020_pos_session_pricing"
branch_labels = None
depends_on = None


def upgrade():
    if "document_sequences" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "document_sequences",
            sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True),
            sa.Column("company_id", sa.BigInteger(), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("document_type", sa.String(40), nullable=False),
            sa.Column("next_value", sa.BigInteger(), nullable=False),
            sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("company_id", "document_type"),
        )
        op.create_index("ix_document_sequences_company_id", "document_sequences", ["company_id"])


def downgrade():
    op.drop_index("ix_document_sequences_company_id", table_name="document_sequences")
    op.drop_table("document_sequences")
