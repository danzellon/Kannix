"""Bounded Phase 5 dashboard and report access-path indexes."""
from alembic import op
import sqlalchemy as sa

revision="0008_analytics_indexes";down_revision="0007_vendor_payables";branch_labels=None;depends_on=None

def upgrade():
    inspector=sa.inspect(op.get_bind())
    existing={index["name"] for table in ("financial_entities","financial_lines","stock_movements","master_entities") for index in inspector.get_indexes(table)}
    for name,table,columns in (
        ("ix_financial_report_scope","financial_entities",["company_id","branch_id","entity_type","updated_at_utc","id"]),
        ("ix_financial_lines_parent_report","financial_lines",["company_id","parent_type","parent_global_id","product_global_id"]),
        ("ix_stock_report_scope","stock_movements",["company_id","branch_id","product_global_id","movement_type","occurred_at_utc"]),
        ("ix_master_report_scope","master_entities",["company_id","entity_type","branch_id","is_active","global_id"]),
    ):
        if name not in existing:op.create_index(name,table,columns)

def downgrade():raise RuntimeError("Analytics index downgrade is intentionally unsupported")
