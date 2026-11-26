"""Enforce one branch default and safely backfill authoritative stock locations."""
from alembic import op
import sqlalchemy as sa

revision = "0018_warehouse_integrity"
down_revision = "0017_whatsapp_deliveries"
branch_labels = None
depends_on = None


def _value(metadata, name):
    return metadata.get(name) if isinstance(metadata, dict) else None


def upgrade():
    bind = op.get_bind()
    metadata = sa.MetaData()
    metadata.reflect(bind, only=["warehouses", "stock_movements", "cloud_purchase_drafts", "financial_entities"])
    warehouses = metadata.tables["warehouses"]
    movements = metadata.tables["stock_movements"]
    purchases = metadata.tables["cloud_purchase_drafts"]
    financial = metadata.tables["financial_entities"]

    # Deterministic and non-destructive: retain the lowest active default ID;
    # if all defaults are inactive, retain the lowest ID.  Every other record
    # and every unit of stock remains untouched.
    defaults = bind.execute(sa.select(warehouses.c.company_id, warehouses.c.branch_id).where(
        warehouses.c.is_default.is_(True)).group_by(warehouses.c.company_id, warehouses.c.branch_id).having(sa.func.count() > 1)).all()
    for company_id, branch_id in defaults:
        rows = bind.execute(sa.select(warehouses.c.id, warehouses.c.is_active).where(
            warehouses.c.company_id == company_id, warehouses.c.branch_id == branch_id,
            warehouses.c.is_default.is_(True)).order_by(warehouses.c.id)).all()
        keep = next((row.id for row in rows if row.is_active), rows[0].id)
        bind.execute(warehouses.update().where(warehouses.c.company_id == company_id,
            warehouses.c.branch_id == branch_id, warehouses.c.is_default.is_(True),
            warehouses.c.id != keep).values(is_default=False))

    inspector = sa.inspect(bind)
    if "uq_warehouse_default_per_branch" not in {item["name"] for item in inspector.get_indexes("warehouses")}:
        op.create_index("uq_warehouse_default_per_branch", "warehouses", ["company_id", "branch_id"],
            unique=True, sqlite_where=sa.text("is_default = 1"), postgresql_where=sa.text("is_default IS TRUE"))

    valid = {(row.id, row.company_id, row.branch_id) for row in bind.execute(
        sa.select(warehouses.c.id, warehouses.c.company_id, warehouses.c.branch_id))}
    purchase_by_event = {row.global_id: row.warehouse_id for row in bind.execute(
        sa.select(purchases.c.global_id, purchases.c.warehouse_id).where(purchases.c.warehouse_id.is_not(None)))}
    sale_by_number = {row.document_number: row.global_id for row in bind.execute(sa.select(
        financial.c.document_number, financial.c.global_id).where(financial.c.entity_type == "SALE"))}
    original_locations = {}
    for row in bind.execute(sa.select(movements.c.event_id, movements.c.product_global_id,
            movements.c.warehouse_id).where(movements.c.warehouse_id.is_not(None))):
        original_locations.setdefault((row.event_id, row.product_global_id), set()).add(row.warehouse_id)

    for row in bind.execute(sa.select(movements).where(movements.c.warehouse_id.is_(None))).mappings():
        meta = row.get("metadata_json") or {}
        candidates = set()
        explicit = _value(meta, "warehouse_id")
        try:
            if explicit is not None:candidates.add(int(explicit))
        except (TypeError, ValueError):pass
        if row["movement_type"] == "PURCHASE" and purchase_by_event.get(row["event_id"]):
            candidates.add(purchase_by_event[row["event_id"]])
        if row["movement_type"] == "PURCHASE_RETURN":
            original = _value(meta, "original_purchase")
            event = next((gid for number, gid in bind.execute(sa.select(purchases.c.purchase_number, purchases.c.global_id)) if number == original), None)
            candidates.update(original_locations.get((event, row["product_global_id"]), set()))
        if row["movement_type"] in {"SALE_RETURN", "RETURN"}:
            event = sale_by_number.get(_value(meta, "original_sale"))
            candidates.update(original_locations.get((event, row["product_global_id"]), set()))
        candidates = {wid for wid in candidates if (wid, row["company_id"], row["branch_id"]) in valid}
        if len(candidates) == 1:
            bind.execute(movements.update().where(movements.c.id == row["id"]).values(warehouse_id=next(iter(candidates))))


def downgrade():
    raise RuntimeError("Warehouse integrity history is retained; downgrade is intentionally unsupported")
