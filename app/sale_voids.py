"""Owner/Admin-only, atomic full-sale void workflow."""
import uuid
from decimal import Decimal,ROUND_HALF_UP
from flask import abort,flash,g,redirect,render_template,request,session as browser_session,url_for
from sqlalchemy import or_,select
from sqlalchemy.exc import IntegrityError
from .cash_session_service import record as record_cash
from .models import (CashSession,CashSessionMovement,CloudUser,CustomerLedgerEntry,FinancialLine,FinancialProjection,SaleDeliveryExpense,SalePaymentAllocation,SaleReceivableAllocation,SaleVoid,SaleVoidPayment,SecurityAudit,StockMovement,Warehouse,now_utc)
from .returns_web import sale_has_returns

CENT=Decimal(".01")
def money(value):return Decimal(str(value or 0)).quantize(CENT,rounding=ROUND_HALF_UP)
def signed_receivable(rows):return sum((money(x.amount) if x.allocation_type in {"CHARGE","CORRECTION_CHARGE","PAYMENT_REVERSAL"} else -money(x.amount) for x in rows),Decimal(0))

def register_sale_void_routes(app,db,login_required,branch_ids,has_permission):
 @app.route("/sales/<int:row_id>/void",methods=["GET","POST"])
 @login_required
 def sale_void(row_id):
  # This role gate is deliberately independent of the customizable permission table.
  if g.web_user.role not in {"OWNER","ADMIN"}:abort(403)
  sale=db().scalar(select(FinancialProjection).where(FinancialProjection.id==row_id,FinancialProjection.company_id==g.web_user.company_id,FinancialProjection.entity_type=="SALE").with_for_update())
  if not sale:abort(404)
  if sale.branch_id not in branch_ids(g.web_user):abort(403)
  existing=db().scalar(select(SaleVoid).where(SaleVoid.company_id==g.web_user.company_id,SaleVoid.sale_id==sale.id))
  if existing:return redirect(url_for("sale_detail",row_id=sale.id))
  if sale.status!="ACTIVE":abort(422,"Only an ACTIVE completed sale can be voided")
  if sale_has_returns(db(),sale):abort(409,"Void Sale is blocked because this sale has return history")
  projection=sale.projection or {}
  try:original_session_id=int(projection.get("pos_session_id"))
  except (TypeError,ValueError):abort(409,"This sale has no original POS Session and cannot be voided")
  original_session=db().scalar(select(CashSession).where(CashSession.id==original_session_id,CashSession.company_id==g.web_user.company_id,CashSession.branch_id==sale.branch_id,CashSession.status=="OPEN").with_for_update())
  if not original_session:abort(409,"The original POS Session has been closed or is unavailable; this sale can no longer be voided")
  if original_session.opened_by_user_id!=g.web_user.id and not has_permission(g.web_user,"pos_sessions.use_other"):abort(403,"Using the original shared POS Session is not permitted")
  if projection.get("discount_type") not in {None,"","NONE"} and money(projection.get("discount_amount"))>0:abort(409,"Legacy invoice-wide discounted sales cannot be voided safely")
  lines=db().scalars(select(FinancialLine).where(FinancialLine.company_id==g.web_user.company_id,FinancialLine.parent_type=="SALE",FinancialLine.parent_global_id==sale.global_id,FinancialLine.quantity>0).order_by(FinancialLine.id).with_for_update()).all()
  allocations=db().scalars(select(SalePaymentAllocation).where(SalePaymentAllocation.company_id==g.web_user.company_id,SalePaymentAllocation.sale_id==sale.id).order_by(SalePaymentAllocation.id).with_for_update()).all()
  if not allocations or sum((money(x.amount) for x in allocations),Decimal(0))!=money(sale.amount):abort(409,"This legacy sale has no safe normalized payment allocation and cannot be voided")
  obligation=db().scalar(select(SaleDeliveryExpense).where(SaleDeliveryExpense.company_id==g.web_user.company_id,SaleDeliveryExpense.sale_id==sale.id).with_for_update())
  product_lines=[x for x in lines if str((x.data or {}).get("line_type") or "PRODUCT")=="PRODUCT"]
  warehouses=db().scalars(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==sale.branch_id,Warehouse.is_active.is_(True)).order_by(Warehouse.name)).all()
  if request.method=="GET":return render_template("sale_void.html",sale=sale,lines=lines,allocations=allocations,warehouses=warehouses,needs_warehouse=bool(product_lines),idempotency_key=str(uuid.uuid4()))
  try:
   reason=str(request.form.get("reason") or "").strip()[:1000];key=str(request.form.get("idempotency_key") or "")[:100]
   if not reason:raise ValueError("A void reason is required")
   if request.form.get("confirmation")!="VOID":raise ValueError("Type VOID to confirm the full sale reversal")
   if not key:raise ValueError("The void request is missing its idempotency key")
   replay=db().scalar(select(SaleVoid).where(SaleVoid.company_id==g.web_user.company_id,SaleVoid.idempotency_key==key))
   if replay:
    if replay.sale_id!=sale.id:raise ValueError("That void request key belongs to another sale")
    return redirect(url_for("sale_detail",row_id=sale.id))
    if sale_has_returns(db(),sale):raise ValueError("Void Sale is blocked because this sale has return history")
    original_session=db().scalar(select(CashSession).where(CashSession.id==original_session_id,CashSession.company_id==g.web_user.company_id,CashSession.branch_id==sale.branch_id,CashSession.status=="OPEN").with_for_update())
    if not original_session:raise ValueError("The original POS Session has been closed or is unavailable; this sale can no longer be voided")
    if original_session.opened_by_user_id!=g.web_user.id and not has_permission(g.web_user,"pos_sessions.use_other"):raise PermissionError("Using the original shared POS Session is not permitted")
   warehouse=None
   if product_lines:
    warehouse=db().scalar(select(Warehouse).where(Warehouse.id==request.form.get("warehouse_id",type=int),Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==sale.branch_id,Warehouse.is_active.is_(True)).with_for_update())
    if not warehouse:raise ValueError("Select an active warehouse for restored stock")
   receivables=db().scalars(select(SaleReceivableAllocation).where(SaleReceivableAllocation.company_id==g.web_user.company_id,SaleReceivableAllocation.sale_id==sale.id).with_for_update()).all()
   settled=sum((money(x.amount) if x.allocation_type in {"PAYMENT","RETURN"} else -money(x.amount) if x.allocation_type=="PAYMENT_REVERSAL" else Decimal(0) for x in receivables),Decimal(0))
   if settled>0:raise ValueError("This credit sale has already been settled or returned and cannot be fully voided safely")
   credit=sum((money(x.amount) for x in allocations if x.payment_method=="CREDIT"),Decimal(0));outstanding=max(Decimal(0),signed_receivable(receivables))
   if credit:
    from .models import MasterProjection
    customer_row=db().scalar(select(MasterProjection).where(
     MasterProjection.company_id==g.web_user.company_id,
     MasterProjection.entity_type=="CUSTOMER",
     MasterProjection.global_id==projection.get("customer_global_id")).with_for_update())
    if not customer_row or not customer_row.is_active:
     raise ValueError("Reactivate customer before voiding a Credit / Udhar sale")
   if credit!=outstanding:raise ValueError("Credit history does not match the effective sale; void is blocked for review")
   cash=sum((money(x.amount) for x in allocations if x.payment_method=="CASH"),Decimal(0));active=original_session if cash else None
   provenance={}
   for line in product_lines:
    historical=db().execute(select(StockMovement.warehouse_id,Warehouse.name).outerjoin(Warehouse,Warehouse.id==StockMovement.warehouse_id).where(StockMovement.company_id==g.web_user.company_id,StockMovement.product_global_id==line.product_global_id,or_(StockMovement.event_id==sale.global_id,StockMovement.metadata_json["sale_global_id"].as_string()==sale.global_id))).all();provenance[str(line.id)]=[{"warehouse_id":wid,"warehouse_name":name} for wid,name in historical]
   now=now_utc();delivery_snapshot={"amount":str(obligation.amount),"paid_amount":str(obligation.paid_amount),"outstanding_amount":str(obligation.outstanding_amount),"overpaid_amount":str(obligation.overpaid_amount),"payment_status":obligation.payment_status} if obligation else None;snapshot={"sale_global_id":sale.global_id,"invoice":sale.document_number,"amount":str(sale.amount),"customer_global_id":projection.get("customer_global_id"),"projection":projection,"lines":[{"id":x.id,"product_global_id":x.product_global_id,"quantity":str(x.quantity),"amount":str(x.amount),"data":x.data or {}} for x in lines],"warehouse_provenance":provenance,"delivery":delivery_snapshot};payments=[{"method":x.payment_method,"amount":str(x.amount)} for x in allocations]
   void=SaleVoid(global_id=str(uuid.uuid4()),company_id=g.web_user.company_id,sale_id=sale.id,invoice_number=sale.document_number,reason=reason,effective_snapshot=snapshot,payment_snapshot=payments,effects={},cash_session_id=active.id if active else None,idempotency_key=key,created_by_user_id=g.web_user.id,created_at_utc=now);db().add(void);db().flush();effects={"stock":[],"payments":payments}
   for allocation in allocations:db().add(SaleVoidPayment(company_id=g.web_user.company_id,sale_void_id=void.id,payment_method=allocation.payment_method,amount=allocation.amount,created_at_utc=now))
   for line in product_lines:
    movement=StockMovement(company_id=g.web_user.company_id,branch_id=sale.branch_id,warehouse_id=warehouse.id,event_id=void.global_id,product_global_id=line.product_global_id,movement_type="SALE_VOID",quantity_delta=line.quantity,occurred_at_utc=now,metadata_json={"sale_global_id":sale.global_id,"invoice":sale.document_number,"sale_void_id":void.global_id,"reason":reason});db().add(movement);db().flush();effects["stock"].append(movement.id)
   if cash:
    if not record_cash(db(),g.web_user,sale.branch_id,"SALE_VOID_CASH_OUT",cash,"SALE_VOID",void.global_id,"Cash reversal for "+sale.document_number,session_id=active.id):raise ValueError("Active POS session was no longer available")
    db().flush();movement=db().scalar(select(CashSessionMovement).where(CashSessionMovement.company_id==g.web_user.company_id,CashSessionMovement.movement_type=="SALE_VOID_CASH_OUT",CashSessionMovement.reference_type=="SALE_VOID",CashSessionMovement.reference_id==void.global_id));void.cash_movement_id=movement.id;effects["cash"]={"amount":str(cash),"session_id":active.id,"movement_id":movement.id}
   if credit:
    customer_gid=projection.get("customer_global_id")
    if not customer_gid:raise ValueError("Credit sale customer is missing; void is blocked for review")
    ledger=CustomerLedgerEntry(company_id=g.web_user.company_id,branch_id=sale.branch_id,customer_global_id=customer_gid,entry_type="SALE_VOID",reference=sale.document_number+"-VOID",description="Full sale void credit cancellation",debit=0,credit=credit,payment_method="CREDIT",notes=reason,occurred_at_utc=now,created_at_utc=now,created_by_user_id=g.web_user.id);db().add(ledger);db().flush();fact=SaleReceivableAllocation(company_id=g.web_user.company_id,sale_id=sale.id,customer_global_id=customer_gid,allocation_type="VOID_CREDIT",amount=credit,ledger_entry_id=ledger.id,reference=ledger.reference,created_at_utc=now);db().add(fact);effects["credit"]={"amount":str(credit),"ledger_entry_id":ledger.id}
   if obligation:
    paid=money(obligation.paid_amount);old={"amount":str(obligation.amount),"paid":str(paid),"outstanding":str(obligation.outstanding_amount),"status":obligation.payment_status};obligation.amount=paid;obligation.outstanding_amount=0;obligation.overpaid_amount=paid;obligation.payment_status="OVERPAID" if paid else "CANCELLED";expense=db().get(FinancialProjection,obligation.expense_id)
    if expense:expense.amount=paid;expense.status="POSTED" if paid else "VOIDED";expense.projection={**(expense.projection or {}),"sale_void_id":void.global_id,"void_loss_amount":str(paid),"payment_status":obligation.payment_status};expense.updated_at_utc=now
    effects["delivery"]={"before":old,"paid_preserved":str(paid),"status":obligation.payment_status}
   sale.status="VOID";sale.projection={**projection,"voided":True,"void_id":void.global_id,"void_reason":reason,"voided_at_utc":now.isoformat(),"voided_by_user_id":g.web_user.id};sale.updated_at_utc=now;void.effects=effects
   db().add(SecurityAudit(company_id=g.web_user.company_id,branch_id=sale.branch_id,user_id=g.web_user.id,username=g.web_user.username,action="SALE_VOIDED",module="SALES",entity_type="SALE",entity_reference=sale.document_number,details={"reason":reason,"void_id":void.global_id,"effective_snapshot":snapshot,"effects":effects},created_at_utc=now));db().commit();flash("Sale voided with compensating stock and accounting entries.","success");return redirect(url_for("sale_detail",row_id=sale.id))
  except (ValueError,IntegrityError) as exc:
   db().rollback();flash(str(getattr(exc,"orig",exc)),"error");return redirect(url_for("sale_void",row_id=row_id))
