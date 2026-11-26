"""Auditable POS cash sessions and authoritative drawer movements.

Revision ID: 0019_cash_sessions
Revises: 0018_warehouse_integrity
"""
from alembic import op
import sqlalchemy as sa

revision="0019_cash_sessions";down_revision="0018_warehouse_integrity";branch_labels=None;depends_on=None

def upgrade():
 bind=op.get_bind();inspector=sa.inspect(bind)
 if not inspector.has_table("cash_sessions"):
  op.create_table("cash_sessions",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("global_id",sa.String(36),nullable=False,unique=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("branch_id",sa.BigInteger(),sa.ForeignKey("branches.id"),nullable=False),sa.Column("opened_by_user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id"),nullable=False),sa.Column("closed_by_user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id")),sa.Column("opened_at_utc",sa.DateTime(timezone=True),nullable=False),sa.Column("closed_at_utc",sa.DateTime(timezone=True)),sa.Column("business_date",sa.Date(),nullable=False),sa.Column("opening_cash",sa.Numeric(18,2),nullable=False),sa.Column("expected_cash",sa.Numeric(18,2),nullable=False),sa.Column("actual_cash",sa.Numeric(18,2)),sa.Column("difference",sa.Numeric(18,2)),sa.Column("status",sa.String(20),nullable=False),sa.Column("opening_note",sa.Text(),nullable=False),sa.Column("closing_note",sa.Text(),nullable=False),sa.Column("created_at_utc",sa.DateTime(timezone=True),nullable=False),sa.Column("updated_at_utc",sa.DateTime(timezone=True),nullable=False))
 existing={row["name"] for row in sa.inspect(bind).get_indexes("cash_sessions")}
 if "ix_cash_session_open_user_branch" not in existing:op.create_index("ix_cash_session_open_user_branch","cash_sessions",["company_id","branch_id","opened_by_user_id","status"])
 if "uq_cash_session_one_open_user_branch" not in existing:op.create_index("uq_cash_session_one_open_user_branch","cash_sessions",["company_id","branch_id","opened_by_user_id"],unique=True,postgresql_where=sa.text("status = 'OPEN'"),sqlite_where=sa.text("status = 'OPEN'"))
 if "ix_cash_sessions_branch_id" not in existing:op.create_index("ix_cash_sessions_branch_id","cash_sessions",["branch_id"])
 if "ix_cash_sessions_company_id" not in existing:op.create_index("ix_cash_sessions_company_id","cash_sessions",["company_id"])
 if not sa.inspect(bind).has_table("cash_session_movements"):
  op.create_table("cash_session_movements",sa.Column("id",sa.BigInteger(),primary_key=True),sa.Column("global_id",sa.String(36),nullable=False,unique=True),sa.Column("company_id",sa.BigInteger(),sa.ForeignKey("companies.id"),nullable=False),sa.Column("branch_id",sa.BigInteger(),sa.ForeignKey("branches.id"),nullable=False),sa.Column("session_id",sa.BigInteger(),sa.ForeignKey("cash_sessions.id"),nullable=False),sa.Column("user_id",sa.BigInteger(),sa.ForeignKey("cloud_users.id"),nullable=False),sa.Column("movement_type",sa.String(30),nullable=False),sa.Column("amount",sa.Numeric(18,2),nullable=False),sa.Column("reference_type",sa.String(40),nullable=False),sa.Column("reference_id",sa.String(100),nullable=False),sa.Column("description",sa.Text(),nullable=False),sa.Column("occurred_at_utc",sa.DateTime(timezone=True),nullable=False),sa.UniqueConstraint("company_id","movement_type","reference_type","reference_id"))
 if "ix_cash_session_movements_session_id" not in {row["name"] for row in sa.inspect(bind).get_indexes("cash_session_movements")}:op.create_index("ix_cash_session_movements_session_id","cash_session_movements",["session_id"])

def downgrade():op.drop_table("cash_session_movements");op.drop_table("cash_sessions")
