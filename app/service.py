from datetime import timezone
from decimal import Decimal

from sqlalchemy import delete, select

from .models import FinancialLine, FinancialProjection, MasterProjection, SecurityAudit, StockMovement, Warehouse, now_utc


MASTER_TYPES = {
    "PRODUCT_CREATED": ("PRODUCT", True), "PRODUCT_UPDATED": ("PRODUCT", True),
    "PRODUCT_ARCHIVED": ("PRODUCT", False), "PRODUCT_REACTIVATED": ("PRODUCT", True),
    "CUSTOMER_CREATED": ("CUSTOMER", True), "CUSTOMER_UPDATED": ("CUSTOMER", True),
    "CUSTOMER_ARCHIVED": ("CUSTOMER", False), "CUSTOMER_REACTIVATED": ("CUSTOMER", True),
    "VENDOR_CREATED": ("VENDOR", True), "VENDOR_UPDATED": ("VENDOR", True),
    "VENDOR_ARCHIVED": ("VENDOR", False), "VENDOR_REACTIVATED": ("VENDOR", True),
}
FINANCIAL_TYPES = {
    "SALE_CREATED", "SALE_RETURNED", "SALE_VOIDED", "SALE_CORRECTED",
    "CUSTOMER_PAYMENT_CREATED", "PURCHASE_CREATED", "PURCHASE_UPDATED",
    "PURCHASE_CANCELLED", "VENDOR_PAYMENT_CREATED", "EXPENSE_CREATED",
    "EXPENSE_VOIDED", "EXPENSE_CORRECTED", "STOCK_ADJUSTED",
    "LOAN_CREATED", "LOAN_PAYMENT_CREATED", "LOAN_VOIDED",
}
SUPPORTED_VERSIONS = {event: {1} for event in set(MASTER_TYPES) | (FINANCIAL_TYPES - {"PURCHASE_UPDATED", "SALE_VOIDED", "LOAN_VOIDED"})}
SUPPORTED_VERSIONS.update({"PURCHASE_UPDATED": {2}, "SALE_VOIDED": {2}, "LOAN_VOIDED": {2}})


def _number(payload, *names):
    for name in names:
        if name in payload:
            try: return Decimal(str(payload[name] or 0))
            except Exception: return Decimal("0")
    return Decimal("0")


def _upsert_master(session, event, device):
    entity_type, active = MASTER_TYPES[event.event_type]
    row = session.scalar(select(MasterProjection).where(
        MasterProjection.company_id == device.company_id,
        MasterProjection.entity_type == entity_type,
        MasterProjection.global_id == str(event.entity_global_id),
    ))
    if row is None:
        row = MasterProjection(company_id=device.company_id, branch_id=device.branch_id,
            entity_type=entity_type, global_id=str(event.entity_global_id), name="",
            attributes={}, is_active=active)
        session.add(row)
    payload = dict(event.payload)
    payload.pop("stock_quantity", None)
    payload.pop("opening_quantity", None)
    row.name = str(payload.get("name") or row.name or "")
    row.attributes = payload
    row.is_active = active
    row.updated_at_utc = now_utc()


def _replace_lines(session, event, device, parent_type, parent_gid, lines):
    session.execute(delete(FinancialLine).where(
        FinancialLine.company_id == device.company_id,
        FinancialLine.parent_type == parent_type,
        FinancialLine.parent_global_id == parent_gid,
    ))
    for index, line in enumerate(lines):
        line_gid = str(line.get("line_global_id") or f"{parent_gid}:{index}")
        session.add(FinancialLine(company_id=device.company_id, parent_type=parent_type,
            parent_global_id=parent_gid, line_global_id=line_gid,
            product_global_id=line.get("product_global_id"), quantity=_number(line, "quantity", "quantity_returned"),
            amount=_number(line, "net_amount", "line_total", "refund_amount"), data=dict(line)))


def _movement(session, event_row, device, product_gid, movement_type, delta, metadata):
    if not product_gid or Decimal(str(delta or 0)) == 0:
        return
    warehouse_id = metadata.get("warehouse_id") if isinstance(metadata, dict) else None
    warehouse = session.scalar(select(Warehouse).where(Warehouse.id == warehouse_id,
        Warehouse.company_id == device.company_id, Warehouse.branch_id == device.branch_id,
        Warehouse.is_active.is_(True))) if warehouse_id else None
    if warehouse is None:
        defaults = session.scalars(select(Warehouse).where(Warehouse.company_id == device.company_id,
            Warehouse.branch_id == device.branch_id, Warehouse.is_active.is_(True),
            Warehouse.is_default.is_(True)).order_by(Warehouse.id).limit(2)).all()
        if len(defaults) != 1:
            raise ValueError("Exactly one active default warehouse is required for synchronized stock movements")
        warehouse = defaults[0]
    session.add(StockMovement(company_id=device.company_id, branch_id=device.branch_id,
        warehouse_id=warehouse.id,
        event_id=event_row.event_id, product_global_id=str(product_gid),
        movement_type=movement_type, quantity_delta=Decimal(str(delta)),
        occurred_at_utc=event_row.occurred_at_utc, metadata_json=metadata))


def _upsert_financial(session, event, event_row, device):
    payload = dict(event.payload)
    entity_type = str(event.entity_type).upper()
    gid = str(event.entity_global_id)
    row = session.scalar(select(FinancialProjection).where(
        FinancialProjection.company_id == device.company_id,
        FinancialProjection.entity_type == entity_type,
        FinancialProjection.global_id == gid,
    ))
    if row is None:
        row = FinancialProjection(company_id=device.company_id, branch_id=device.branch_id,
            entity_type=entity_type, global_id=gid, status="ACTIVE", projection={})
        session.add(row)
    row.projection = payload
    row.document_number = str(payload.get("invoice_number") or payload.get("purchase_number") or payload.get("payment_number") or "")
    row.amount = _number(payload, "net_total", "grand_total", "amount", "total_amount")
    if event.event_type.endswith("VOIDED") or event.event_type == "PURCHASE_CANCELLED": row.status = "VOIDED"
    elif event.event_type.endswith("RETURNED"): row.status = "RETURNED"
    else: row.status = str(payload.get("status") or "ACTIVE")
    row.updated_at_utc = now_utc()
    readable={"SALE_CREATED":"SALE_COMPLETED","SALE_RETURNED":"SALE_RETURNED","SALE_VOIDED":"SALE_VOIDED",
        "SALE_CORRECTED":"SALE_CORRECTED","PURCHASE_CREATED":"PURCHASE_CREATED","PURCHASE_UPDATED":"PURCHASE_UPDATED",
        "PURCHASE_CANCELLED":"PURCHASE_CANCELLED"}.get(event.event_type)
    if readable:
        reference=row.document_number or str(event.entity_global_id)
        session.add(SecurityAudit(company_id=device.company_id,branch_id=device.branch_id,user_id=None,
            username=device.name,action=readable,module="SALES" if event.event_type.startswith("SALE") else "PURCHASE",
            entity_type=entity_type,entity_reference=reference,details={"document":reference,"amount":str(row.amount),
            "source":"Synced terminal","terminal":device.name},created_at_utc=now_utc()))

    lines = payload.get("lines") or []
    if event.event_type in ("SALE_CREATED", "PURCHASE_CREATED", "PURCHASE_UPDATED"):
        _replace_lines(session, event, device, entity_type, gid, lines)
    if event.event_type == "SALE_CREATED":
        for line in lines: _movement(session,event_row,device,line.get("product_global_id"),"SALE",-_number(line,"quantity"),dict(line))
    elif event.event_type == "SALE_RETURNED":
        for line in lines: _movement(session,event_row,device,line.get("product_global_id"),"RETURN",_number(line,"quantity_returned"),dict(line))
    elif event.event_type == "SALE_VOIDED":
        for line in payload.get("stock_reversals",[]): _movement(session,event_row,device,line.get("product_global_id"),"SALE_VOID",_number(line,"quantity"),dict(line))
    elif event.event_type == "PURCHASE_CREATED":
        for line in lines: _movement(session,event_row,device,line.get("product_global_id"),"PURCHASE",_number(line,"quantity"),dict(line))
    elif event.event_type == "PURCHASE_UPDATED":
        for line in payload.get("stock_deltas",[]): _movement(session,event_row,device,line.get("product_global_id"),"PURCHASE_UPDATE",_number(line,"quantity_delta"),dict(line))
    elif event.event_type == "PURCHASE_CANCELLED":
        for line in lines: _movement(session,event_row,device,line.get("product_global_id"),"PURCHASE_CANCEL",-_number(line,"quantity"),dict(line))
    elif event.event_type == "STOCK_ADJUSTED":
        _movement(session,event_row,device,payload.get("product_global_id"),"ADJUSTMENT",_number(payload,"quantity_delta"),payload)
    elif event.event_type == "LOAN_CREATED":
        _movement(session,event_row,device,payload.get("product_global_id"),"LOAN",-_number(payload,"quantity"),payload)
    elif event.event_type == "LOAN_VOIDED":
        _movement(session,event_row,device,payload.get("product_global_id"),"LOAN_VOID",_number(payload,"stock_quantity_restored"),payload)


def apply_event(session, event, event_row, device):
    if event.event_type in MASTER_TYPES:
        _upsert_master(session, event, device)
    elif event.event_type in FINANCIAL_TYPES:
        _upsert_financial(session, event, event_row, device)
    else:
        raise ValueError("Unsupported event type")
