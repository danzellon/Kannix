"""Read-only financial integrity diagnostics for staging and support audits."""
from decimal import Decimal
from sqlalchemy import func,select
from .models import (FinancialLine,FinancialProjection,ReturnDocument,ReturnLine,SaleDeliveryExpense,SaleDeliverySettlement,SalePaymentAllocation,SaleReceivableAllocation,SaleVoid)

POSITIVE_RECEIVABLE={"CHARGE","CORRECTION_CHARGE","PAYMENT_REVERSAL"}

def run_company_checks(session,company_id):
 """Return anomaly dictionaries without mutating or repairing any record."""
 issues=[]
 sales=session.scalars(select(FinancialProjection).where(FinancialProjection.company_id==company_id,FinancialProjection.entity_type=="SALE")).all()
 for sale in sales:
  allocations=session.scalars(select(SalePaymentAllocation).where(SalePaymentAllocation.company_id==company_id,SalePaymentAllocation.sale_id==sale.id)).all()
  if allocations:
   allocated=sum((Decimal(str(row.amount)) for row in allocations),Decimal(0))
   if allocated!=Decimal(str(sale.amount)):issues.append({"code":"PAYMENT_TOTAL_MISMATCH","sale_id":sale.id,"invoice":sale.document_number,"expected":str(sale.amount),"actual":str(allocated)})
  facts=session.scalars(select(SaleReceivableAllocation).where(SaleReceivableAllocation.company_id==company_id,SaleReceivableAllocation.sale_id==sale.id)).all()
  outstanding=sum((Decimal(str(row.amount)) if row.allocation_type in POSITIVE_RECEIVABLE else -Decimal(str(row.amount)) for row in facts),Decimal(0))
  if outstanding<0:issues.append({"code":"NEGATIVE_INVOICE_RECEIVABLE","sale_id":sale.id,"invoice":sale.document_number,"amount":str(outstanding)})
  if sale.status=="VOID" and outstanding!=0:issues.append({"code":"VOID_ACTIVE_RECEIVABLE","sale_id":sale.id,"invoice":sale.document_number,"amount":str(outstanding)})
  sold={row.id:Decimal(str(row.quantity)) for row in session.scalars(select(FinancialLine).where(FinancialLine.company_id==company_id,FinancialLine.parent_type=="SALE",FinancialLine.parent_global_id==sale.global_id)).all()}
  returned=dict(session.execute(select(ReturnLine.original_line_id,func.sum(ReturnLine.quantity)).join(ReturnDocument,ReturnDocument.id==ReturnLine.return_id).where(ReturnDocument.company_id==company_id,ReturnDocument.return_type=="SALE_RETURN",ReturnDocument.original_global_id==sale.global_id,ReturnDocument.status=="POSTED").group_by(ReturnLine.original_line_id)).all())
  for line_id,quantity in returned.items():
   if Decimal(str(quantity))>sold.get(line_id,Decimal(0)):issues.append({"code":"RETURN_EXCEEDS_EFFECTIVE_QUANTITY","sale_id":sale.id,"line_id":line_id,"sold":str(sold.get(line_id,0)),"returned":str(quantity)})
 deliveries=session.scalars(select(SaleDeliveryExpense).where(SaleDeliveryExpense.company_id==company_id)).all()
 for row in deliveries:
  amount=Decimal(str(row.amount));paid=Decimal(str(row.paid_amount));outstanding=Decimal(str(row.outstanding_amount));overpaid=Decimal(str(row.overpaid_amount))
  if outstanding!=max(Decimal(0),amount-paid) or overpaid!=max(Decimal(0),paid-amount):issues.append({"code":"DELIVERY_BALANCE_MISMATCH","delivery_id":row.id,"amount":str(amount),"paid":str(paid),"outstanding":str(outstanding),"overpaid":str(overpaid)})
  if paid>0 and not row.cash_movement_id and not session.scalar(select(SaleDeliverySettlement.id).where(SaleDeliverySettlement.delivery_expense_id==row.id).limit(1)):issues.append({"code":"DELIVERY_PAID_WITHOUT_SETTLEMENT","delivery_id":row.id,"paid":str(paid)})
 void_sale_ids=session.scalars(select(SaleVoid.sale_id).where(SaleVoid.company_id==company_id)).all()
 if len(void_sale_ids)!=len(set(void_sale_ids)):issues.append({"code":"DUPLICATE_SALE_VOID"})
 return issues
