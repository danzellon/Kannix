"""Branch-owned warehouses and immutable movement location backfill."""
from alembic import op
import sqlalchemy as sa

revision = "0015_warehouses"
down_revision = "0014_expense_operations"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "warehouses" not in inspector.get_table_names():
        op.create_table("warehouses",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("company_id", sa.BigInteger(), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("branch_id", sa.BigInteger(), sa.ForeignKey("branches.id"), nullable=False),
            sa.Column("name", sa.String(160), nullable=False),
            sa.Column("code", sa.String(50), nullable=False),
            sa.Column("warehouse_type", sa.String(30), nullable=False, server_default="MAIN"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("address", sa.Text(), nullable=False, server_default=""),
            sa.Column("notes", sa.Text(), nullable=False, server_default=""),
            sa.Column("created_by_user_id", sa.BigInteger(), sa.ForeignKey("cloud_users.id")),
            sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("company_id", "branch_id", "code"),
        )
        op.create_index("ix_warehouse_scope", "warehouses", ["company_id", "branch_id", "is_active", "name"])
    columns = {c["name"] for c in sa.inspect(bind).get_columns("stock_movements")}
    if "warehouse_id" not in columns:
        op.add_column("stock_movements", sa.Column("warehouse_id", sa.BigInteger(), nullable=True))
        op.create_foreign_key("fk_stock_movements_warehouse", "stock_movements", "warehouses", ["warehouse_id"], ["id"])
        op.create_index("ix_stock_movements_warehouse_id", "stock_movements", ["warehouse_id"])
    for table in ("cloud_purchase_drafts", "cloud_terminals"):
        columns = {c["name"] for c in sa.inspect(bind).get_columns(table)}
        if "warehouse_id" not in columns and table == "cloud_purchase_drafts":
            op.add_column(table, sa.Column("warehouse_id", sa.BigInteger(), nullable=True))
            op.create_foreign_key("fk_purchase_warehouse", table, "warehouses", ["warehouse_id"], ["id"])
            op.create_index("ix_purchase_warehouse_id", table, ["warehouse_id"])
        if "default_warehouse_id" not in columns and table == "cloud_terminals":
            op.add_column(table, sa.Column("default_warehouse_id", sa.BigInteger(), nullable=True))
            op.create_foreign_key("fk_terminal_default_warehouse", table, "warehouses", ["default_warehouse_id"], ["id"])
            op.create_index("ix_terminal_default_warehouse_id", table, ["default_warehouse_id"])

    # No stock quantities are changed: every existing branch ledger is assigned
    # exactly one Main Warehouse, preserving all historical branch/product sums.
    now = bind.execute(sa.text("SELECT CURRENT_TIMESTAMP")).scalar()
    branches = bind.execute(sa.text("SELECT id, company_id FROM branches")).mappings().all()
    for branch in branches:
        params = {"company_id": branch["company_id"], "branch_id": branch["id"]}
        warehouse_id = bind.execute(sa.text("SELECT id FROM warehouses WHERE company_id=:company_id AND branch_id=:branch_id AND code='MAIN'"), params).scalar()
        if warehouse_id is None:
            bind.execute(sa.text("INSERT INTO warehouses (company_id,branch_id,name,code,warehouse_type,is_active,is_default,address,notes,created_at_utc,updated_at_utc) VALUES (:company_id,:branch_id,'Main Warehouse','MAIN', 'MAIN',:is_active,:is_default,'','',:now,:now)").bindparams(
                sa.bindparam("is_active", type_=sa.Boolean()),
                sa.bindparam("is_default", type_=sa.Boolean()),
            ), {**params, "is_active": True, "is_default": True, "now": now})
            warehouse_id = bind.execute(sa.text("SELECT id FROM warehouses WHERE company_id=:company_id AND branch_id=:branch_id AND code='MAIN'"), params).scalar()
        scoped = {**params, "warehouse_id": warehouse_id}
        bind.execute(sa.text("UPDATE stock_movements SET warehouse_id=:warehouse_id WHERE company_id=:company_id AND branch_id=:branch_id AND warehouse_id IS NULL"), scoped)
        bind.execute(sa.text("UPDATE cloud_purchase_drafts SET warehouse_id=:warehouse_id WHERE company_id=:company_id AND branch_id=:branch_id AND warehouse_id IS NULL"), scoped)
        bind.execute(sa.text("UPDATE cloud_terminals SET default_warehouse_id=:warehouse_id WHERE company_id=:company_id AND branch_id=:branch_id AND default_warehouse_id IS NULL"), scoped)


def downgrade():
    raise RuntimeError("Warehouse ledger locations are retained; downgrade is intentionally unsupported")
