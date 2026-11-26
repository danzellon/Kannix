"""Read-only customer invoice report calculations."""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select

from .models import (
    FinancialLine,
    FinancialProjection,
    ReturnDocument,
    SaleReceivableAllocation,
)


def invoice_rows(session, sales):
    sales = list(sales)
    if not sales:
        return []

    sale_ids = [sale.id for sale in sales]
    sale_gids = [sale.global_id for sale in sales]
    company_id = sales[0].company_id

    facts = session.scalars(
        select(SaleReceivableAllocation).where(
            SaleReceivableAllocation.company_id == company_id,
            SaleReceivableAllocation.sale_id.in_(sale_ids),
        )
    ).all()

    by_sale = defaultdict(list)
    for fact in facts:
        by_sale[fact.sale_id].append(fact)

    returns = session.scalars(
        select(ReturnDocument).where(
            ReturnDocument.company_id == company_id,
            ReturnDocument.return_type == "SALE_RETURN",
            ReturnDocument.status == "POSTED",
            ReturnDocument.policy_version == "PHASE3",
            ReturnDocument.original_global_id.in_(sale_gids),
        )
    ).all()

    returned = defaultdict(lambda: Decimal("0"))
    for doc in returns:
        returned[doc.original_global_id] += Decimal(str(doc.total_amount))

    sale_lines = session.scalars(
        select(FinancialLine).where(
            FinancialLine.company_id == company_id,
            FinancialLine.parent_type == "SALE",
            FinancialLine.parent_global_id.in_(sale_gids),
        ).order_by(FinancialLine.id)
    ).all()

    lines_by_sale = defaultdict(list)
    for line in sale_lines:
        data = line.data or {}
        qty = Decimal(str(line.quantity or 0))
        if qty <= 0:
            continue
        rate = Decimal(str(
            data.get("gross_unit_price")
            or data.get("unit_price")
            or (Decimal(str(line.amount)) / qty)
        ))
        lines_by_sale[line.parent_global_id].append({
            "name": str(data.get("product_name") or "Item"),
            "type": str(data.get("line_type") or "PRODUCT").title(),
            "quantity": qty,
            "rate": rate,
            "discount": Decimal(str(data.get("line_discount") or 0)),
            "amount": Decimal(str(line.amount)),
        })

    rows = []
    for sale in sales:
        original = Decimal(str(sale.amount))
        adjusted = original - returned[sale.global_id]
        customer_gid = (sale.projection or {}).get("customer_global_id")
        if not customer_gid:
            raise ValueError(
                f"Invoice {sale.document_number} has no assigned customer"
            )
        credit_balance = sum(
            (
                Decimal(str(f.amount))
                if f.allocation_type in {
                    "CHARGE", "CORRECTION_CHARGE", "PAYMENT_REVERSAL"
                }
                else -Decimal(str(f.amount))
                for f in by_sale[sale.id]
                if f.customer_global_id == customer_gid
            ),
            Decimal("0"),
        )

        paid = adjusted - credit_balance
        if adjusted < 0 or paid < 0 or credit_balance < 0:
            raise ValueError(
                f"Invoice {sale.document_number} has inconsistent allocations"
            )

        status = (
            "Paid" if credit_balance == 0
            else "Unpaid" if paid == 0
            else "Partially Paid"
        )

        rows.append({
            "date": (sale.projection or {}).get("business_date", ""),
            "number": sale.document_number,
            "amount": adjusted,
            "paid": paid,
            "balance": credit_balance,
            "status": status,
            "items": lines_by_sale[sale.global_id],
        })

    return rows
