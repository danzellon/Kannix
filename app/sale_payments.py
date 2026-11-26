"""Canonical read/write compatibility layer for sale payment allocations."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import uuid

from sqlalchemy import select

from .models import SalePaymentAllocation, now_utc

MONEY = Decimal("0.01")


class PaymentAllocationError(ValueError):
    pass


def _money(value):
    try:
        amount = Decimal(str(value)).quantize(MONEY, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        raise PaymentAllocationError("Invalid sale payment allocation amount")
    if not amount.is_finite() or amount <= 0:
        raise PaymentAllocationError("Sale payment allocation must be greater than zero")
    return amount


def _normalized(values, sale_total):
    combined = {}
    for value in values:
        method = str((value or {}).get("method") or "").strip().upper()
        if not method or method == "SPLIT":
            raise PaymentAllocationError("Invalid sale payment allocation method")
        combined[method] = combined.get(method, Decimal("0")) + _money((value or {}).get("amount"))
    rows = [{"method": method, "amount": amount.quantize(MONEY)} for method, amount in combined.items()]
    expected = Decimal(str(sale_total or 0)).quantize(MONEY, rounding=ROUND_HALF_UP)
    if not rows or sum((row["amount"] for row in rows), Decimal("0")) != expected:
        raise PaymentAllocationError("Sale payment allocations do not match the sale total")
    return rows


def allocation_values(session, sale):
    """Return canonical allocations: normalized table, JSON, then safe legacy single payment."""
    stored = session.scalars(select(SalePaymentAllocation).where(
        SalePaymentAllocation.company_id == sale.company_id,
        SalePaymentAllocation.sale_id == sale.id,
    ).order_by(SalePaymentAllocation.id)).all()
    if stored:
        return _normalized(
            [{"method": row.payment_method, "amount": row.amount} for row in stored], sale.amount
        )
    projection = sale.projection or {}
    legacy = projection.get("payment_allocations") or []
    if legacy:
        return _normalized(legacy, sale.amount)
    method = str(projection.get("payment_method") or "").strip().upper()
    if not method or method == "SPLIT":
        raise PaymentAllocationError("Sale payment allocation cannot be determined safely")
    return _normalized([{"method": method, "amount": sale.amount}], sale.amount)


def allocation_map(session, sales):
    """Bulk canonical reader for report/list paths."""
    sales = list(sales)
    if not sales:
        return {}
    by_id = {sale.id: [] for sale in sales}
    rows = session.scalars(select(SalePaymentAllocation).where(
        SalePaymentAllocation.company_id == sales[0].company_id,
        SalePaymentAllocation.sale_id.in_(by_id),
    ).order_by(SalePaymentAllocation.id)).all()
    for row in rows:
        by_id[row.sale_id].append({"method": row.payment_method, "amount": Decimal(str(row.amount))})
    result = {}
    for sale in sales:
        result[sale.id] = _normalized(by_id[sale.id], sale.amount) if by_id[sale.id] else allocation_values(session, sale)
    return result


def persist_allocations(session, sale, values):
    """Persist allocations in the caller's sale transaction."""
    rows = _normalized(values, sale.amount)
    now = now_utc()
    for row in rows:
        session.add(SalePaymentAllocation(
            global_id=str(uuid.uuid4()), company_id=sale.company_id, sale_id=sale.id,
            payment_method=row["method"], amount=row["amount"], created_at_utc=now,
        ))
    return rows


def presentation_method(allocations):
    return allocations[0]["method"] if len(allocations) == 1 else "SPLIT"
