"""Immutable, compensating Cloud sales and purchase return workflows."""
import uuid
from urllib.parse import quote
from decimal import Decimal,InvalidOperation
from flask import abort,flash,g,redirect,render_template,request,session as browser_session,url_for
from sqlalchemy import func,select
from sqlalchemy.exc import IntegrityError
from .models import (CloudPurchaseDraft,CloudPurchaseDraftLine,CustomerLedgerEntry,FinancialLine,
 CashSession,CashSessionMovement,FinancialProjection,MasterProjection,ReturnDocument,ReturnLine,SaleReceivableAllocation,StockMovement,VendorLedgerEntry,Warehouse,now_utc)
from .cash_session_service import record as record_cash,resolve_open_session
from .sale_payments import allocation_values
from .document_numbers import next_document_number
from .payment_methods import configured as configured_payment_methods, validate as validate_payment

def sale_has_returns(session,sale):
 return bool(session.scalar(select(ReturnDocument.id).where(ReturnDocument.company_id==sale.company_id,ReturnDocument.return_type=="SALE_RETURN",ReturnDocument.original_global_id==sale.global_id,ReturnDocument.status=="POSTED").limit(1)))

def number(value):
 try:return Decimal(str(value or 0))
 except (InvalidOperation,TypeError,ValueError):raise ValueError("Invalid return quantity")

def register_return_routes(app,db,login_required,branch_ids):
 def returned(kind,original,line_id):
  return number(db().scalar(select(func.coalesce(func.sum(ReturnLine.quantity),0)).join(ReturnDocument,ReturnDocument.id==ReturnLine.return_id).where(ReturnDocument.company_id==g.web_user.company_id,ReturnDocument.return_type==kind,ReturnDocument.original_global_id==original,ReturnLine.original_line_id==line_id)))
 def quantities():
  ids=request.form.getlist("line_id");values=request.form.getlist("quantity");return {int(i):number(q) for i,q in zip(ids,values) if i.isdigit() and number(q)>0}
 def original_warehouse(event_id,product_gid,branch_id):
  ids=db().scalars(select(StockMovement.warehouse_id).where(StockMovement.company_id==g.web_user.company_id,
   StockMovement.branch_id==branch_id,StockMovement.event_id==event_id,
   StockMovement.product_global_id==product_gid).distinct()).all()
  resolved={value for value in ids if value is not None}
  if len(resolved)!=1 or any(value is None for value in ids):raise ValueError("The original transaction warehouse cannot be determined safely")
  warehouse_id=next(iter(resolved));row=db().scalar(select(Warehouse).where(Warehouse.id==warehouse_id,
   Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==branch_id).with_for_update())
  if not row:raise ValueError("The original transaction warehouse is unavailable")
  return row

 @app.route("/purchases/<int:row_id>/return",methods=["GET","POST"])
 @login_required
 def purchase_return(row_id):
  purchase=db().scalar(select(CloudPurchaseDraft).where(CloudPurchaseDraft.id==row_id,CloudPurchaseDraft.company_id==g.web_user.company_id).with_for_update())
  if not purchase:abort(404)
  if purchase.branch_id not in branch_ids(g.web_user):abort(403)
  if purchase.status=="DRAFT":abort(422,"Only posted purchases can be returned")
  lines=db().scalars(select(CloudPurchaseDraftLine).where(CloudPurchaseDraftLine.purchase_id==purchase.id).order_by(CloudPurchaseDraftLine.id).with_for_update()).all()
  warehouses={line.id:original_warehouse(purchase.global_id,line.product_global_id,purchase.branch_id) for line in lines}
  available=[]
  for line in lines:
   already=returned("PURCHASE_RETURN",purchase.global_id,line.id);stock=number(db().scalar(select(func.coalesce(func.sum(StockMovement.quantity_delta),0)).where(StockMovement.company_id==g.web_user.company_id,StockMovement.branch_id==purchase.branch_id,StockMovement.warehouse_id==warehouses[line.id].id,StockMovement.product_global_id==line.product_global_id)));available.append((line,max(Decimal("0"),min(number(line.quantity)-already,stock)),already))
  if request.method=="GET":return render_template("return_form.html",kind="Purchase",document=purchase.purchase_number,rows=available,action=url_for("purchase_return",row_id=row_id))
  try:
   key=request.form.get("idempotency_key","")[:100];existing=db().scalar(select(ReturnDocument).where(ReturnDocument.company_id==g.web_user.company_id,ReturnDocument.idempotency_key==key))
   if existing:return redirect(url_for("purchase_detail_v4",row_id=row_id))
   requested=quantities();reason=request.form.get("reason","").strip()[:1000]
   if not requested or not reason:raise ValueError("Select a quantity and provide a reason")
   limits={x.id:limit for x,limit,_ in available}
   if not requested.keys()<=limits.keys():raise ValueError("Selected lines are not returnable")
   chosen=[x for x in lines if x.id in requested]
   if not chosen:raise ValueError("Select a returnable product line")
   total=Decimal("0")
   for line in chosen:
    qty=requested[line.id]
    if qty<=0 or qty>limits[line.id]:raise ValueError("Return exceeds purchased, unreturned, or currently available stock")
    total+=qty*number(line.purchase_rate)
   now=now_utc();doc=ReturnDocument(company_id=g.web_user.company_id,branch_id=purchase.branch_id,return_type="PURCHASE_RETURN",global_id=str(uuid.uuid4()),return_number="PRET-"+now.strftime("%Y%m%d")+"-"+uuid.uuid4().hex[:8].upper(),original_global_id=purchase.global_id,party_global_id=purchase.vendor_global_id,reason=reason,total_amount=total,idempotency_key=key,created_by_user_id=g.web_user.id,created_at_utc=now);db().add(doc);db().flush()
   for line in chosen:
     qty=requested[line.id];amount=qty*number(line.purchase_rate);wh=warehouses[line.id];db().add(ReturnLine(return_id=doc.id,original_line_id=line.id,product_global_id=line.product_global_id,product_name=line.product_name,quantity=qty,unit_amount=line.purchase_rate,line_amount=amount));db().add(StockMovement(company_id=g.web_user.company_id,branch_id=purchase.branch_id,warehouse_id=wh.id,event_id=doc.global_id,product_global_id=line.product_global_id,movement_type="PURCHASE_RETURN",quantity_delta=-qty,occurred_at_utc=now,metadata_json={"original_purchase":purchase.purchase_number,"return_number":doc.return_number,"warehouse_id":wh.id,"warehouse_name":wh.name,"user_id":g.web_user.id,"reason":reason}))
   db().add(VendorLedgerEntry(company_id=g.web_user.company_id,branch_id=purchase.branch_id,vendor_global_id=purchase.vendor_global_id,entry_type="PURCHASE_RETURN",reference=doc.return_number,description="Return against "+purchase.purchase_number,debit=total,credit=0,payment_method="",notes=reason,occurred_at_utc=now,created_at_utc=now,created_by_user_id=g.web_user.id));db().add(FinancialProjection(company_id=g.web_user.company_id,branch_id=purchase.branch_id,entity_type="PURCHASE_RETURN",global_id=doc.global_id,status="ACTIVE",document_number=doc.return_number,amount=-total,projection={"original_global_id":purchase.global_id,"original_number":purchase.purchase_number,"vendor_global_id":purchase.vendor_global_id,"reason":reason},updated_at_utc=now));app.extensions["kaanix_admin_audit"]("PURCHASE_RETURNED","PURCHASE","RETURN",doc.return_number,{"original":purchase.purchase_number,"amount":str(total)},purchase.branch_id);db().commit();flash("Purchase return posted safely.","success");return redirect(url_for("purchase_detail_v4",row_id=row_id))
  except (ValueError,IntegrityError) as exc:db().rollback();flash(str(getattr(exc,"orig",exc)),"error");return redirect(url_for("purchase_return",row_id=row_id))

 @app.route("/sales/<int:row_id>/return",methods=["GET","POST"])
 @login_required
 def sale_return(row_id):
  sale=db().scalar(select(FinancialProjection).where(FinancialProjection.id==row_id,FinancialProjection.company_id==g.web_user.company_id,FinancialProjection.entity_type=="SALE").with_for_update())
  if not sale:abort(404)
  if sale.branch_id not in branch_ids(g.web_user):abort(403)
  if sale.status not in {"ACTIVE","COMPLETED"}:abort(422,"This sale is not eligible for return")
  all_lines=db().scalars(select(FinancialLine).where(FinancialLine.company_id==g.web_user.company_id,FinancialLine.parent_type=="SALE",FinancialLine.parent_global_id==sale.global_id).order_by(FinancialLine.id).with_for_update()).all()
  lines=[line for line in all_lines if str((line.data or {}).get("line_type") or "PRODUCT") in {"PRODUCT","SERVICE"}]
  all_available=[(line,max(Decimal("0"),number(line.quantity)-returned("SALE_RETURN",sale.global_id,line.id)),returned("SALE_RETURN",sale.global_id,line.id)) for line in lines]
  available=[row for row in all_available if row[1]>0]
  p=sale.projection or {};allocations=allocation_values(db(),sale);warehouses=db().scalars(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==sale.branch_id,Warehouse.is_active.is_(True)).order_by(Warehouse.name)).all()
  credit_facts=db().scalars(select(SaleReceivableAllocation).where(SaleReceivableAllocation.company_id==g.web_user.company_id,SaleReceivableAllocation.sale_id==sale.id)).all()
  credit_outstanding=max(Decimal("0"),sum((number(x.amount) if x.allocation_type in {"CHARGE","CORRECTION_CHARGE","PAYMENT_REVERSAL"} else -number(x.amount) for x in credit_facts),Decimal("0")))
  if request.method=="GET":return render_template("return_form.html",kind="Sale",document=sale.document_number,rows=available,action=url_for("sale_return",row_id=row_id),sale=sale,original_allocations=allocations,credit_outstanding=credit_outstanding,warehouses=warehouses,fully_returned=not available,payout_methods=[row for row in configured_payment_methods(db(),g.web_user.company_id) if row["code"] not in {"CREDIT","SPLIT"}])
  try:
   key=request.form.get("idempotency_key","")[:100];existing=db().scalar(select(ReturnDocument).where(ReturnDocument.company_id==g.web_user.company_id,ReturnDocument.idempotency_key==key))
   if not key:raise ValueError("Return idempotency key is required")
   if existing:return redirect(url_for("sale_return_detail",return_id=existing.id))
   requested=quantities();reason=request.form.get("reason","").strip()[:1000]
   if not requested or not reason:raise ValueError("Select a quantity and provide a reason")
   limits={x.id:limit for x,limit,_ in available}
   if not requested.keys()<=limits.keys():raise ValueError("Selected lines are not returnable")
   chosen=[x for x in lines if x.id in requested];total=Decimal("0");calculated=[]
   for line in chosen:
    qty=requested[line.id];data=line.data or {};line_type=str(data.get("line_type") or "PRODUCT")
    if qty<=0 or qty>limits[line.id]:raise ValueError("Return exceeds the sold quantity remaining")
    already_amount=number(db().scalar(select(func.coalesce(func.sum(ReturnLine.line_amount),0)).join(ReturnDocument,ReturnDocument.id==ReturnLine.return_id).where(ReturnDocument.company_id==g.web_user.company_id,ReturnDocument.return_type=="SALE_RETURN",ReturnDocument.original_global_id==sale.global_id,ReturnLine.original_line_id==line.id)))
    amount=(number(line.amount)-already_amount) if qty==limits[line.id] else ((number(line.amount)/number(line.quantity))*qty).quantize(Decimal(".01"));amount=max(Decimal("0"),amount)
    gross_unit=number(data.get("gross_unit_price",data.get("unit_price",line.amount/line.quantity)));cost_unit=number(data.get("historical_unit_cost",0));returned_cost=(cost_unit*qty).quantize(Decimal(".01")) if line_type=="PRODUCT" else Decimal("0")
    disposition=request.form.get("disposition_"+str(line.id),"NONE").upper()
    if line_type=="PRODUCT" and disposition not in {"RESTOCK","DAMAGED"}:raise ValueError("Choose Restock or Damaged for every Product")
    if line_type=="SERVICE":disposition="NONE"
    calculated.append((line,qty,line_type,amount,gross_unit,cost_unit,returned_cost,disposition));total+=amount
   total=total.quantize(Decimal(".01"));credit_applied=min(total,credit_outstanding);payout=(total-credit_applied).quantize(Decimal(".01"));method=str(request.form.get("payout_method") or "").upper()
   if credit_applied>0:
    from .models import MasterProjection
    customer_row=db().scalar(select(MasterProjection).where(
     MasterProjection.company_id==g.web_user.company_id,
     MasterProjection.entity_type=="CUSTOMER",
     MasterProjection.global_id==p.get("customer_global_id")).with_for_update())
    if not customer_row or not customer_row.is_active:
     raise ValueError("Reactivate customer before returning a Credit / Udhar sale")
   if payout>0:
    if method in {"","CREDIT","SPLIT"}:raise ValueError("Select a valid actual refund method")
    method=validate_payment(db(),g.web_user.company_id,method,False)
   else:method=None
   current=None
   if method=="CASH":
    original_session_id=p.get("pos_session_id");selected_session_id=browser_session.get("active_pos_session_id")
    current=resolve_open_session(db(),g.web_user,sale.branch_id,(original_session_id,selected_session_id))
    if not current:raise ValueError("An active POS Session for this branch is required for a Cash refund")
   now=now_utc();doc=ReturnDocument(company_id=g.web_user.company_id,branch_id=sale.branch_id,return_type="SALE_RETURN",global_id=str(uuid.uuid4()),return_number="SRET-"+next_document_number(db(),g.web_user.company_id,"SALE_RETURN"),original_global_id=sale.global_id,party_global_id=p.get("customer_global_id"),reason=reason,total_amount=total,credit_applied=credit_applied,payout_amount=payout,payout_method=method,pos_session_id=current.id if current else None,status="POSTED",policy_version="PHASE3",idempotency_key=key,created_by_user_id=g.web_user.id,created_at_utc=now);db().add(doc);db().flush()
   audit_lines=[]
   for line,qty,line_type,amount,gross_unit,cost_unit,returned_cost,disposition in calculated:
    warehouse=None;movement=None
    if line_type=="PRODUCT":
     wid=request.form.get("warehouse_"+str(line.id),type=int);warehouse=db().scalar(select(Warehouse).where(Warehouse.id==wid,Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==sale.branch_id,Warehouse.is_active.is_(True)))
     if not warehouse:raise ValueError("Select an active warehouse for each Product return")
     movement=StockMovement(company_id=g.web_user.company_id,branch_id=sale.branch_id,warehouse_id=warehouse.id,event_id=doc.global_id,product_global_id=line.product_global_id,movement_type="SALE_RETURN" if disposition=="RESTOCK" else "SALE_RETURN_DAMAGED",quantity_delta=qty if disposition=="RESTOCK" else 0,occurred_at_utc=now,metadata_json={"original_sale":sale.document_number,"return_number":doc.return_number,"disposition":disposition,"damaged_quantity":str(qty) if disposition=="DAMAGED" else "0","user_id":g.web_user.id,"reason":reason});db().add(movement);db().flush()
    data=line.data or {};rl=ReturnLine(return_id=doc.id,original_line_id=line.id,product_global_id=line.product_global_id,product_name=data.get("product_name",data.get("name","Item")),quantity=qty,unit_amount=(amount/qty).quantize(Decimal(".01")),line_amount=amount,line_type=line_type,gross_unit_amount=gross_unit,discount_percent=number(data.get("discount_percent",0)),discount_amount=max(Decimal("0"),(gross_unit*qty-amount).quantize(Decimal(".01"))),historical_unit_cost=cost_unit,returned_cost_amount=returned_cost,disposition=disposition,warehouse_id=warehouse.id if warehouse else None,stock_movement_id=movement.id if movement else None);db().add(rl);audit_lines.append({"line_id":line.id,"type":line_type,"quantity":str(qty),"amount":str(amount),"disposition":disposition})
   if credit_applied>0:
    if not p.get("customer_global_id"):raise ValueError("Sale-specific Credit cannot be reduced without a customer")
    ledger=CustomerLedgerEntry(company_id=g.web_user.company_id,branch_id=sale.branch_id,customer_global_id=p["customer_global_id"],entry_type="SALE_RETURN",reference=doc.return_number,description="Credit reduction against "+sale.document_number,debit=0,credit=credit_applied,payment_method="CREDIT",notes=reason,occurred_at_utc=now,created_at_utc=now,created_by_user_id=g.web_user.id);db().add(ledger);db().flush();db().add(SaleReceivableAllocation(company_id=g.web_user.company_id,sale_id=sale.id,customer_global_id=p["customer_global_id"],allocation_type="RETURN",amount=credit_applied,ledger_entry_id=ledger.id,return_id=doc.id,reference=doc.return_number,created_at_utc=now))
   projection=FinancialProjection(company_id=g.web_user.company_id,branch_id=sale.branch_id,entity_type="SALE_RETURN",global_id=doc.global_id,status="ACTIVE",document_number=doc.return_number,amount=-total,projection={"policy_version":"PHASE3","original_global_id":sale.global_id,"original_number":sale.document_number,"customer_global_id":p.get("customer_global_id"),"credit_applied":str(credit_applied),"payout_amount":str(payout),"payout_method":method,"reason":reason},updated_at_utc=now);db().add(projection)
   if method=="CASH" and payout>0:
    record_cash(db(),g.web_user,sale.branch_id,"CASH_REFUND",payout,"SALE_RETURN",doc.global_id,doc.return_number,session_id=current.id);db().flush();movement=db().scalar(select(CashSessionMovement).where(CashSessionMovement.company_id==g.web_user.company_id,CashSessionMovement.movement_type=="CASH_REFUND",CashSessionMovement.reference_type=="SALE_RETURN",CashSessionMovement.reference_id==doc.global_id));
    if not movement:raise ValueError("Cash refund movement could not be recorded")
    doc.cash_movement_id=movement.id
   app.extensions["kaanix_admin_audit"]("SALE_RETURNED","SALES","RETURN",doc.return_number,{"original":sale.document_number,"return_document":doc.return_number,"lines":audit_lines,"amount":str(total),"credit_applied":str(credit_applied),"payout_amount":str(payout),"payout_method":method,"pos_session_id":doc.pos_session_id,"cash_movement_id":doc.cash_movement_id,"processed_by":g.web_user.id,"processed_at":now.isoformat()},sale.branch_id);db().commit();flash("Sales return posted safely.","success");return redirect(url_for("sale_return_detail",return_id=doc.id))
  except (ValueError,IntegrityError) as exc:db().rollback();flash(str(getattr(exc,"orig",exc)),"error");return redirect(url_for("sale_return",row_id=row_id))

 @app.get("/sales/returns/<int:return_id>")
 @login_required
 def sale_return_detail(return_id):
  doc=db().scalar(select(ReturnDocument).where(ReturnDocument.id==return_id,ReturnDocument.company_id==g.web_user.company_id,ReturnDocument.return_type=="SALE_RETURN"));
  if not doc or doc.branch_id not in branch_ids(g.web_user):abort(404)
  lines=db().scalars(select(ReturnLine).where(ReturnLine.return_id==doc.id).order_by(ReturnLine.id)).all();user=db().get(__import__('app.models',fromlist=['CloudUser']).CloudUser,doc.created_by_user_id)
  customer=db().scalar(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="CUSTOMER",MasterProjection.global_id==doc.party_global_id)) if doc.party_global_id else None;mobile=str(((customer.attributes or {}).get("mobile") or (customer.attributes or {}).get("contact") or "") if customer else "").strip();digits="".join(x for x in mobile if x.isdigit());digits=("92"+digits[1:]) if digits.startswith("0") else digits
  message="Return "+doc.return_number+" against "+doc.original_global_id+"\n"+"\n".join(f"{x.product_name} x {x.quantity}: {x.line_amount}" for x in lines)+f"\nRefund value: {doc.total_amount}\nUdhar adjustment: {doc.credit_applied}\nPayout: {doc.payout_amount} {doc.payout_method or ''}"
  return render_template("return_detail.html",doc=doc,lines=lines,user=user,whatsapp_url=("https://wa.me/"+digits+"?text="+quote(message) if digits else None))
