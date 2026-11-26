"""Set-based customer order metrics derived from immutable sales and returns."""
from decimal import Decimal

from sqlalchemy import func, select

from .models import FinancialProjection, ReturnDocument


def metric_subqueries(company_id, branch_ids, begin=None, finish=None):
    customer_gid = FinancialProjection.projection["customer_global_id"].as_string()
    sale_filters = [
        FinancialProjection.company_id == company_id,
        FinancialProjection.branch_id.in_(list(branch_ids)),
        FinancialProjection.entity_type == "SALE",
        FinancialProjection.status != "VOID",
        customer_gid.isnot(None),
        customer_gid != "",
    ]
    return_filters = [
        ReturnDocument.company_id == company_id,
        ReturnDocument.branch_id.in_(list(branch_ids)),
        ReturnDocument.return_type == "SALE_RETURN",
        ReturnDocument.status == "POSTED",
        ReturnDocument.party_global_id.isnot(None),
    ]
    if begin is not None:
        sale_filters.append(FinancialProjection.updated_at_utc >= begin)
        return_filters.append(ReturnDocument.created_at_utc >= begin)
    if finish is not None:
        sale_filters.append(FinancialProjection.updated_at_utc < finish)
        return_filters.append(ReturnDocument.created_at_utc < finish)
    sales = select(
        customer_gid.label("customer_gid"),
        func.count(func.distinct(FinancialProjection.id)).label("orders"),
        func.coalesce(func.sum(FinancialProjection.amount), 0).label("original_purchases"),
        func.max(FinancialProjection.updated_at_utc).label("last_order"),
    ).where(*sale_filters).group_by(customer_gid).subquery()
    returns = select(
        ReturnDocument.party_global_id.label("customer_gid"),
        func.coalesce(func.sum(ReturnDocument.total_amount), 0).label("returned_value"),
    ).where(*return_filters).group_by(ReturnDocument.party_global_id).subquery()
    return sales, returns


def metrics_for_customers(session, company_id, branch_ids, customer_ids):
    ids=list(customer_ids)
    if not ids:
        return {}
    sales, returns = metric_subqueries(company_id, branch_ids)
    rows=session.execute(select(
        sales.c.customer_gid,
        sales.c.orders,
        sales.c.original_purchases,
        func.coalesce(returns.c.returned_value, 0),
        sales.c.last_order,
    ).outerjoin(returns, returns.c.customer_gid == sales.c.customer_gid).where(
        sales.c.customer_gid.in_(ids)
    )).all()
    result={gid:{"orders":0,"total_purchases":Decimal("0"),"last_order":None} for gid in ids}
    for gid,orders,original,returned,last_order in rows:
        result[gid]={
            "orders":int(orders or 0),
            "total_purchases":Decimal(str(original or 0))-Decimal(str(returned or 0)),
            "last_order":last_order,
        }
    return result
