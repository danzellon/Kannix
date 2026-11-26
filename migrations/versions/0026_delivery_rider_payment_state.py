"""Separate delivery expense recognition from rider cash settlement.

Revision ID: 0026_delivery_rider_payment_state
Revises: 0025_product_types_delivery_expenses
"""
from alembic import op
import sqlalchemy as sa

revision="0026_delivery_rider_payment_state"
down_revision="0025_product_types_delivery_expenses"
branch_labels=None
depends_on=None


def upgrade():
    bind=op.get_bind()
    columns={row["name"] for row in sa.inspect(bind).get_columns("sale_delivery_expenses")}
    added="amount" not in columns
    if added:
        with op.batch_alter_table("sale_delivery_expenses") as batch:
            batch.add_column(sa.Column("amount",sa.Numeric(18,2),nullable=True))
            batch.add_column(sa.Column("payment_status",sa.String(20),nullable=True))
            batch.add_column(sa.Column("paid_at_utc",sa.DateTime(timezone=True),nullable=True))
            batch.add_column(sa.Column("paid_by_user_id",sa.BigInteger(),nullable=True))
            batch.add_column(sa.Column("pos_session_id",sa.BigInteger(),nullable=True))
            batch.alter_column("cash_movement_id",existing_type=sa.BigInteger(),nullable=True)
            batch.create_foreign_key("fk_delivery_paid_by_user","cloud_users",["paid_by_user_id"],["id"])
            batch.create_foreign_key("fk_delivery_paid_pos_session","cash_sessions",["pos_session_id"],["id"])
    bind.execute(sa.text("""UPDATE sale_delivery_expenses
        SET amount=(SELECT amount FROM financial_entities WHERE financial_entities.id=sale_delivery_expenses.expense_id),
            payment_status=CASE WHEN cash_movement_id IS NULL THEN 'UNPAID' ELSE 'PAID' END,
            paid_at_utc=(SELECT occurred_at_utc FROM cash_session_movements WHERE cash_session_movements.id=sale_delivery_expenses.cash_movement_id),
            paid_by_user_id=(SELECT user_id FROM cash_session_movements WHERE cash_session_movements.id=sale_delivery_expenses.cash_movement_id),
            pos_session_id=(SELECT session_id FROM cash_session_movements WHERE cash_session_movements.id=sale_delivery_expenses.cash_movement_id)"""))
    if added:
        with op.batch_alter_table("sale_delivery_expenses") as batch:
            batch.alter_column("amount",existing_type=sa.Numeric(18,2),nullable=False)
            batch.alter_column("payment_status",existing_type=sa.String(20),nullable=False)
            batch.create_check_constraint("ck_sale_delivery_expenses_payment_status","payment_status IN ('UNPAID','PAID')")


def downgrade():
    # Downgrade is intentionally blocked while unpaid obligations exist because
    # revision 0025 requires every row to have a cash movement.
    bind=op.get_bind()
    unpaid=bind.execute(sa.text("SELECT COUNT(*) FROM sale_delivery_expenses WHERE cash_movement_id IS NULL")).scalar()
    if unpaid:raise RuntimeError("Cannot downgrade while unpaid delivery obligations exist")
    with op.batch_alter_table("sale_delivery_expenses") as batch:
        batch.drop_constraint("ck_sale_delivery_expenses_payment_status",type_="check")
        batch.drop_constraint("fk_delivery_paid_pos_session",type_="foreignkey")
        batch.drop_constraint("fk_delivery_paid_by_user",type_="foreignkey")
        batch.alter_column("cash_movement_id",existing_type=sa.BigInteger(),nullable=False)
        batch.drop_column("pos_session_id")
        batch.drop_column("paid_by_user_id")
        batch.drop_column("paid_at_utc")
        batch.drop_column("payment_status")
        batch.drop_column("amount")
