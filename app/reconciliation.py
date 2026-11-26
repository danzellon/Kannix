"""Read-only Cloud accounting/inventory reconciliation checks."""
from decimal import Decimal
from sqlalchemy import func,select
from .models import (CloudPurchaseDraft,CloudPurchaseDraftLine,CustomerLedgerEntry,FinancialLine,
 FinancialProjection,StockMovement,VendorLedgerEntry)

def reconcile_company(session,company_id):
    issues=[]
    # A displayed stock quantity is defined by this same immutable movement sum;
    # flag impossible NULL product identities rather than mutating anything.
    for product,quantity in session.execute(select(StockMovement.product_global_id,func.sum(StockMovement.quantity_delta)).where(StockMovement.company_id==company_id).group_by(StockMovement.product_global_id)):
        if not product:issues.append({"area":"stock","reference":"missing-product","actual":str(quantity)})
    sales=session.scalars(select(FinancialProjection).where(FinancialProjection.company_id==company_id,FinancialProjection.entity_type=="SALE")).all()
    for sale in sales:
        lines=Decimal(str(session.scalar(select(func.coalesce(func.sum(FinancialLine.amount),0)).where(FinancialLine.company_id==company_id,FinancialLine.parent_type=="SALE",FinancialLine.parent_global_id==sale.global_id)) or 0))
        if lines!=Decimal(str(sale.amount)):issues.append({"area":"sales","reference":sale.document_number,"expected":str(sale.amount),"actual":str(lines)})
    purchases=session.scalars(select(CloudPurchaseDraft).where(CloudPurchaseDraft.company_id==company_id)).all()
    for purchase in purchases:
        lines=Decimal(str(session.scalar(select(func.coalesce(func.sum(CloudPurchaseDraftLine.line_amount),0)).where(CloudPurchaseDraftLine.purchase_id==purchase.id)) or 0))
        # Legacy bills store a header discount outside their line amounts.  New
        # bills store each line net of its line discount, while retaining the
        # header total only for historical/report compatibility.
        line_discounts=Decimal(str(session.scalar(select(func.coalesce(func.sum(CloudPurchaseDraftLine.discount_amount),0)).where(CloudPurchaseDraftLine.purchase_id==purchase.id)) or 0))
        expected=lines if line_discounts else lines-Decimal(str(purchase.discount or 0))
        if expected!=Decimal(str(purchase.grand_total)):issues.append({"area":"purchases","reference":purchase.purchase_number,"expected":str(expected),"actual":str(purchase.grand_total)})
    # Ledger balances are returned for independent UI comparisons by callers.
    customer_total=session.execute(select(func.coalesce(func.sum(CustomerLedgerEntry.debit-CustomerLedgerEntry.credit),0)).where(CustomerLedgerEntry.company_id==company_id)).scalar_one()
    vendor_total=session.execute(select(func.coalesce(func.sum(VendorLedgerEntry.credit-VendorLedgerEntry.debit),0)).where(VendorLedgerEntry.company_id==company_id)).scalar_one()
    return {"ok":not issues,"issues":issues,"customer_receivables":str(customer_total),"vendor_payables":str(vendor_total)}
