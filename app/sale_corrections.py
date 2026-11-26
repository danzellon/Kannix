"""Controlled correction of sale customer and payment facts only."""
import uuid
from decimal import Decimal,InvalidOperation,ROUND_HALF_UP
from flask import abort,flash,g,jsonify,redirect,render_template,request,url_for
from sqlalchemy import func,or_,select
from sqlalchemy.exc import IntegrityError
from .models import (CashSession,CashSessionMovement,CustomerLedgerEntry,FinancialLine,FinancialProjection,MasterProjection,
 SaleCorrection,SalePaymentAllocation,SaleReceivableAllocation,SecurityAudit,now_utc)
from .returns_web import sale_has_returns
from .payment_methods import configured,validate
from .cash_session_service import record as record_cash

CENT=Decimal(".01")
def money(v):
 try:return Decimal(str(v or 0)).quantize(CENT,rounding=ROUND_HALF_UP)
 except (InvalidOperation,TypeError,ValueError):raise ValueError("Invalid monetary value")
def snapshot(sale,lines,allocations):
 p=sale.projection or {};return {"customer_global_id":p.get("customer_global_id"),"customer_name":p.get("customer_name"),"total":str(sale.amount),"lines":[{"id":x.id,"product_global_id":x.product_global_id,"quantity":str(x.quantity),"amount":str(x.amount),"data":x.data or {}} for x in lines],"payments":[{"method":x.payment_method,"amount":str(x.amount)} for x in allocations]}

def register_sale_correction_routes(app,db,login_required,branch_ids,has_permission):
 def original_session(sale):
  raw=(sale.projection or {}).get("pos_session_id")
  try:sid=int(raw)
  except (TypeError,ValueError):raise ValueError("This sale has no original POS Session and cannot be corrected")
  row=db().scalar(select(CashSession).where(CashSession.id==sid,CashSession.company_id==g.web_user.company_id,CashSession.branch_id==sale.branch_id,CashSession.status=="OPEN").with_for_update())
  if not row:raise ValueError("The original POS Session has been closed or is unavailable; this sale can no longer be corrected")
  if row.opened_by_user_id!=g.web_user.id and not has_permission(g.web_user,"pos_sessions.use_other"):raise PermissionError("Using the original shared POS Session is not permitted")
  return row
 def sale(row_id,lock=False):
  row=db().scalar(select(FinancialProjection).where(FinancialProjection.id==row_id,FinancialProjection.company_id==g.web_user.company_id,FinancialProjection.entity_type=="SALE").with_for_update() if lock else select(FinancialProjection).where(FinancialProjection.id==row_id,FinancialProjection.company_id==g.web_user.company_id,FinancialProjection.entity_type=="SALE"))
  if not row:abort(404)
  if row.branch_id not in branch_ids(g.web_user):abort(403)
  return row
 def customer(gid):
  if not gid:return None
  return db().scalar(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="CUSTOMER",MasterProjection.global_id==gid,MasterProjection.is_active.is_(True)).with_for_update())

 @app.get("/api/sales/customers")
 @login_required
 def sale_correction_customer_search():
  query=request.args.get("q","").strip()[:120]
  if len(query)<2:return jsonify(items=[])
  m="%"+query+"%";rows=db().scalars(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="CUSTOMER",MasterProjection.is_active.is_(True),or_(MasterProjection.name.ilike(m),MasterProjection.attributes["mobile"].as_string().ilike(m),MasterProjection.attributes["phone"].as_string().ilike(m),MasterProjection.attributes["customer_code"].as_string().ilike(m))).order_by(MasterProjection.name,MasterProjection.id).limit(20)).all()
  return jsonify(items=[{"id":x.global_id,"name":x.name,"detail":" · ".join(v for v in ((x.attributes or {}).get("mobile") or (x.attributes or {}).get("phone",""),(x.attributes or {}).get("customer_code","")) if v)} for x in rows])

 @app.route("/sales/<int:row_id>/edit",methods=["GET","POST"])
 @login_required
 def sale_edit(row_id):
  row=sale(row_id,lock=request.method=="POST")
  if row.status!="ACTIVE":abort(422,"Only ACTIVE completed sales may be corrected")
  if sale_has_returns(db(),row):abort(409,"Edit Sale is blocked because this sale has return history")
  try:original=original_session(row)
  except PermissionError:abort(403)
  except ValueError as exc:abort(409,str(exc))
  projection=row.projection or {}
  lines=db().scalars(select(FinancialLine).where(FinancialLine.company_id==g.web_user.company_id,FinancialLine.parent_type=="SALE",FinancialLine.parent_global_id==row.global_id).order_by(FinancialLine.id).with_for_update()).all()
  allocations=db().scalars(select(SalePaymentAllocation).where(SalePaymentAllocation.company_id==g.web_user.company_id,SalePaymentAllocation.sale_id==row.id).order_by(SalePaymentAllocation.id).with_for_update()).all()
  if not allocations or sum((money(x.amount) for x in allocations),Decimal(0))!=money(row.amount):abort(409,"This legacy sale has no safe normalized payment allocation and cannot be corrected")
  current_customer=customer(projection.get("customer_global_id"))
  corrections=db().scalars(select(SaleCorrection).where(SaleCorrection.company_id==g.web_user.company_id,SaleCorrection.sale_id==row.id).order_by(SaleCorrection.version.desc())).all()
  if request.method=="GET":return render_template("sale_edit.html",sale=row,current_customer=current_customer,allocations=allocations,payment_methods=[x for x in configured(db(),g.web_user.company_id) if x["code"]!="SPLIT"])
  try:
   forbidden={"product_global_id","warehouse_id"}
   if forbidden.intersection(request.form.keys()) or any(k.startswith(("qty_","price_","discount_")) for k in request.form.keys()):raise ValueError("Correct Sale cannot modify items, quantities, prices, discounts, warehouse, or stock. Void and create a new sale instead.")
   key=str(request.form.get("idempotency_key") or "")[:100];reason=str(request.form.get("reason") or "").strip()[:1000]
   if not key or not reason:raise ValueError("A Correction Reason and idempotency key are required")
   existing=db().scalar(select(SaleCorrection).where(SaleCorrection.company_id==g.web_user.company_id,SaleCorrection.idempotency_key==key))
   if existing:return redirect(url_for("sale_detail",row_id=row_id))
   if sale_has_returns(db(),row):raise ValueError("Edit Sale is blocked because this sale has return history")
   original=original_session(row);before=snapshot(row,lines,allocations)
   customer_gid=str(request.form.get("customer_global_id") or "").strip() or None;new_customer=customer(customer_gid)
   if customer_gid and not new_customer and customer_gid!=projection.get("customer_global_id"):raise ValueError("Selected customer is unavailable")
   methods=request.form.getlist("payment_method");amounts=request.form.getlist("payment_amount")
   if len(methods)!=len(allocations) or len(amounts)!=len(allocations):raise ValueError("Payment allocation structure cannot be changed during a sale correction")
   new_alloc=[]
   for method,amount in zip(methods,amounts):
    amount=money(amount)
    if amount<=0:raise ValueError("Active payment allocations must be greater than zero")
    new_alloc.append((validate(db(),g.web_user.company_id,method,False),amount))
   if len({method for method,_ in new_alloc})!=len(new_alloc):raise ValueError("Payment allocation structure cannot be collapsed during a sale correction")
   if sum((amount for _,amount in new_alloc),Decimal(0))!=money(row.amount):raise ValueError("Corrected payment allocations must equal the original frozen sale total")
   credit=sum((amount for method,amount in new_alloc if method=="CREDIT"),Decimal(0));old_credit=sum((money(x.amount) for x in allocations if x.payment_method=="CREDIT"),Decimal(0));old_customer=projection.get("customer_global_id")
   if credit and not new_customer:raise ValueError("Credit / Udhar requires a customer")
   if old_customer and (old_credit!=credit or customer_gid!=old_customer):
    previous_customer=db().scalar(select(MasterProjection).where(
     MasterProjection.company_id==g.web_user.company_id,
     MasterProjection.entity_type=="CUSTOMER",
     MasterProjection.global_id==old_customer).with_for_update())
    if previous_customer and not previous_customer.is_active:
     raise ValueError("Reactivate the original customer before changing their Credit / Udhar")
   facts=db().scalars(select(SaleReceivableAllocation).where(SaleReceivableAllocation.company_id==g.web_user.company_id,SaleReceivableAllocation.sale_id==row.id).with_for_update()).all();settled=sum((money(x.amount) if x.allocation_type in {"PAYMENT","RETURN"} else -money(x.amount) if x.allocation_type=="PAYMENT_REVERSAL" else Decimal(0) for x in facts),Decimal(0))
   if settled and (credit!=old_credit or customer_gid!=old_customer):raise ValueError("This sale has settled Credit and cannot safely change Customer or Credit")
   old_cash=sum((money(x.amount) for x in allocations if x.payment_method=="CASH"),Decimal(0));new_cash=sum((amount for method,amount in new_alloc if method=="CASH"),Decimal(0));cash_delta=new_cash-old_cash
   version=(corrections[0].version+1) if corrections else 1;now=now_utc();correction=SaleCorrection(global_id=str(uuid.uuid4()),company_id=g.web_user.company_id,sale_id=row.id,version=version,reason=reason,before_snapshot=before,after_snapshot={},effects={},idempotency_key=key,created_by_user_id=g.web_user.id,created_at_utc=now);db().add(correction);db().flush();effects={"stock":[],"cash":None,"credit":None}
   for allocation in allocations:db().delete(allocation)
   db().flush()
   for method,amount in new_alloc:db().add(SalePaymentAllocation(global_id=str(uuid.uuid4()),company_id=g.web_user.company_id,sale_id=row.id,payment_method=method,amount=amount,created_at_utc=now))
   if old_credit!=credit or old_customer!=customer_gid:
    if old_credit and old_customer:
     entry=CustomerLedgerEntry(company_id=g.web_user.company_id,branch_id=row.branch_id,customer_global_id=old_customer,entry_type="SALE_CORRECTION_CREDIT",reference=f"{row.document_number}-C{version}-OLD",description="Sale correction Credit reversal",debit=0,credit=old_credit,payment_method="CREDIT",notes=reason,occurred_at_utc=now,created_at_utc=now,created_by_user_id=g.web_user.id);db().add(entry);db().flush();db().add(SaleReceivableAllocation(company_id=g.web_user.company_id,sale_id=row.id,customer_global_id=old_customer,allocation_type="CORRECTION_CREDIT",amount=old_credit,ledger_entry_id=entry.id,reference=entry.reference,created_at_utc=now))
    if credit:
     entry=CustomerLedgerEntry(company_id=g.web_user.company_id,branch_id=row.branch_id,customer_global_id=customer_gid,entry_type="SALE_CORRECTION_CHARGE",reference=f"{row.document_number}-C{version}-NEW",description="Corrected sale Credit",debit=credit,credit=0,payment_method="CREDIT",notes=reason,occurred_at_utc=now,created_at_utc=now,created_by_user_id=g.web_user.id);db().add(entry);db().flush();db().add(SaleReceivableAllocation(company_id=g.web_user.company_id,sale_id=row.id,customer_global_id=customer_gid,allocation_type="CORRECTION_CHARGE",amount=credit,ledger_entry_id=entry.id,reference=entry.reference,created_at_utc=now))
    effects["credit"]={"from":str(old_credit),"to":str(credit),"customer_from":old_customer,"customer_to":customer_gid}
   if cash_delta:
    kind="SALE_CORRECTION_IN" if cash_delta>0 else "SALE_CORRECTION_OUT";record_cash(db(),g.web_user,row.branch_id,kind,abs(cash_delta),"SALE_CORRECTION",correction.global_id,f"Correction for {row.document_number}",session_id=original.id);db().flush();movement=db().scalar(select(CashSessionMovement).where(CashSessionMovement.company_id==g.web_user.company_id,CashSessionMovement.reference_type=="SALE_CORRECTION",CashSessionMovement.reference_id==correction.global_id));effects["cash"]={"delta":str(cash_delta),"movement_id":movement.id,"session_id":original.id}
   row.projection={**projection,"customer_global_id":customer_gid,"customer_name":new_customer.name if new_customer else "Walk-in Customer","payment_method":new_alloc[0][0] if len(new_alloc)==1 else "SPLIT","payment_allocations":[{"method":method,"amount":str(amount)} for method,amount in new_alloc],"corrected":True,"correction_version":version};row.updated_at_utc=now
   db().flush();after_alloc=db().scalars(select(SalePaymentAllocation).where(SalePaymentAllocation.sale_id==row.id)).all();correction.after_snapshot=snapshot(row,lines,after_alloc);correction.effects=effects
   db().add(SecurityAudit(company_id=g.web_user.company_id,branch_id=row.branch_id,user_id=g.web_user.id,username=g.web_user.username,action="SALE_CORRECTED",module="SALES",entity_type="SALE",entity_reference=row.document_number,details={"version":version,"reason":reason,"before":before,"after":correction.after_snapshot,"effects":effects},created_at_utc=now));db().commit();flash("Sale corrected safely.","success");return redirect(url_for("sale_detail",row_id=row.id))
  except (ValueError,IntegrityError) as exc:db().rollback();flash(str(getattr(exc,"orig",exc)),"error");return redirect(url_for("sale_edit",row_id=row_id))
