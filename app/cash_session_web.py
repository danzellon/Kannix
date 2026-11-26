import uuid
from decimal import Decimal,InvalidOperation
from flask import abort,flash,g,redirect,render_template,request,session as browser_session,url_for
from sqlalchemy import func,select
from .cash_session_service import open_session,record,money
from .models import Branch,CashSession,CashSessionMovement,CloudUser,CloudUserPermission,FinancialProjection,SecurityAudit,now_utc
from .sale_payments import allocation_map

SUMMARY_TYPES={
 "CASH_SALE":{"CASH_SALE"},
 "CASH_REFUND":{"CASH_REFUND"},
 "CASH_EXPENSE":{"CASH_EXPENSE"},
 "CASH_IN":{"CASH_IN","SALE_CORRECTION_IN","VENDOR_PAYMENT_REVERSAL"},
 "CASH_OUT":{"CASH_OUT","SALE_VOID_CASH_OUT","SALE_CORRECTION_OUT","CUSTOMER_PAYMENT_REVERSAL"},
}

def _summary_totals(movements):
 return {label:sum((Decimal(str(row.amount)) for row in movements if row.movement_type in kinds),Decimal("0")) for label,kinds in SUMMARY_TYPES.items()}

def register_cash_session_routes(app,db,login_required,branch_ids,page_result,has_permission):
 def cost_allowed():return has_permission(g.web_user,"pos_sessions.cost_price")
 def audit(action,row,details=None):db().add(SecurityAudit(company_id=g.web_user.company_id,branch_id=row.branch_id,user_id=g.web_user.id,username=g.web_user.username,action=action,module="POS_SESSIONS",entity_type="CASH_SESSION",entity_reference=row.global_id,details=details or {},created_at_utc=now_utc()))
 def scoped(row_id,other_permission=None):
  row=db().scalar(select(CashSession).where(CashSession.id==row_id,CashSession.company_id==g.web_user.company_id).with_for_update())
  if not row:abort(404)
  if row.branch_id not in branch_ids(g.web_user):abort(403)
  if not has_permission(g.web_user,"pos_sessions.view_all") and row.opened_by_user_id!=g.web_user.id:abort(403)
  if other_permission and row.opened_by_user_id!=g.web_user.id and not has_permission(g.web_user,other_permission):abort(403)
  return row
 @app.get("/pos-sessions")
 @login_required
 def pos_sessions():
  f=[CashSession.company_id==g.web_user.company_id,CashSession.branch_id.in_(branch_ids(g.web_user))]
  if not has_permission(g.web_user,"pos_sessions.view_all"):f.append(CashSession.opened_by_user_id==g.web_user.id)
  status=request.args.get("status","");branch=request.args.get("branch_id",type=int);cashier=request.args.get("cashier_id",type=int);date=request.args.get("date","")
  if status:f.append(CashSession.status==status)
  if branch:
   if branch not in branch_ids(g.web_user):abort(403)
   f.append(CashSession.branch_id==branch)
  if cashier:f.append(CashSession.opened_by_user_id==cashier)
  if date:
   from datetime import date as date_type
   try:
    business_date=date_type.fromisoformat(date)
   except ValueError:
    abort(422,"Invalid business date")
   f.append(CashSession.business_date==business_date)
  result=page_result(db(),select(CashSession).where(*f).order_by(CashSession.opened_at_utc.desc(),CashSession.id.desc()),select(func.count()).select_from(CashSession).where(*f),per_page=25);users={u.id:u.display_name for u in db().scalars(select(CloudUser).where(CloudUser.company_id==g.web_user.company_id)).all()};branches=db().scalars(select(Branch).where(Branch.company_id==g.web_user.company_id,Branch.id.in_(branch_ids(g.web_user))).order_by(Branch.name)).all();return render_template("cash_sessions.html",result=result,users=users,branches=branches,branch_names={b.id:b.name for b in branches},allow_cost=cost_allowed())
 @app.post("/pos-sessions/open")
 @login_required
 def pos_session_open():
  bid=request.form.get("branch_id",type=int)
  if bid not in branch_ids(g.web_user):abort(403)
  mode=request.form.get("price_mode","RETAIL").upper()
  if mode=="COST" and not cost_allowed():abort(403,"Cost price mode is not permitted")
  try:row=open_session(db(),g.web_user,bid,request.form.get("opening_cash"),request.form.get("opening_note","").strip(),mode);browser_session["active_pos_session_id"]=row.id;browser_session["active_branch_id"]=row.branch_id;audit("POS_SESSION_OPENED",row,{"opening_cash":str(row.opening_cash),"price_mode":mode});db().commit();flash("POS session opened and activated.","success");return redirect(url_for("pos_page"))
  except ValueError as exc:db().rollback();abort(422,str(exc))
 @app.get("/pos-sessions/<int:row_id>")
 @login_required
 def pos_session_detail(row_id):
  row=scoped(row_id);movements=db().scalars(select(CashSessionMovement).where(CashSessionMovement.session_id==row.id).order_by(CashSessionMovement.occurred_at_utc.desc(),CashSessionMovement.id.desc())).all();totals=_summary_totals(movements);sales=db().scalars(select(FinancialProjection).where(FinancialProjection.company_id==row.company_id,FinancialProjection.entity_type=="SALE",FinancialProjection.projection["pos_session_id"].as_integer()==row.id)).all();noncash={};
  allocations=allocation_map(db(),sales)
  current_cash_sales=Decimal("0")
  for sale in sales:
   for allocation in allocations[sale.id]:
    method=allocation["method"]
    if method=="CASH":
     current_cash_sales+=allocation["amount"]
    else:
     noncash[method]=noncash.get(method,Decimal("0"))+allocation["amount"]
  totals["CASH_SALE"]=current_cash_sales
  sale_numbers={sale.global_id:sale.document_number for sale in sales};movement_references={m.id:(sale_numbers.get(m.reference_id,m.description) if m.reference_type=="SALE" else m.reference_id) for m in movements}
  own=row.opened_by_user_id==g.web_user.id
  return render_template("cash_session_detail.html",row=row,movements=movements,totals=totals,noncash=noncash,movement_references=movement_references,cashier=db().get(CloudUser,row.opened_by_user_id),branch=db().get(Branch,row.branch_id),can_activate=row.status=="OPEN" and (own or has_permission(g.web_user,"pos_sessions.use_other")),can_move=row.status=="OPEN" and (own or has_permission(g.web_user,"pos_sessions.cash_movement_other")),can_close=row.status=="OPEN" and (own or has_permission(g.web_user,"pos_sessions.close_other")),is_active=browser_session.get("active_pos_session_id")==row.id)
 @app.get("/pos-sessions/<int:row_id>/print")
 @login_required
 def pos_session_print(row_id):
  row=scoped(row_id);movements=db().scalars(select(CashSessionMovement).where(CashSessionMovement.session_id==row.id).order_by(CashSessionMovement.occurred_at_utc.desc(),CashSessionMovement.id.desc())).all();totals=_summary_totals(movements);sales=db().scalars(select(FinancialProjection).where(FinancialProjection.company_id==row.company_id,FinancialProjection.entity_type=="SALE",FinancialProjection.projection["pos_session_id"].as_integer()==row.id)).all();noncash={}
  allocations=allocation_map(db(),sales)
  current_cash_sales=Decimal("0")
  for sale in sales:
   for allocation in allocations[sale.id]:
    method=allocation["method"]
    if method=="CASH":
     current_cash_sales+=allocation["amount"]
    else:
     noncash[method]=noncash.get(method,Decimal("0"))+allocation["amount"]
  totals["CASH_SALE"]=current_cash_sales
  sale_numbers={sale.global_id:sale.document_number for sale in sales};movement_references={m.id:(sale_numbers.get(m.reference_id,m.description) if m.reference_type=="SALE" else m.reference_id) for m in movements}
  return render_template("cash_session_print.html",row=row,movements=movements,totals=totals,noncash=noncash,movement_references=movement_references,cashier=db().get(CloudUser,row.opened_by_user_id),branch=db().get(Branch,row.branch_id))
 @app.post("/pos-sessions/<int:row_id>/activate")
 @login_required
 def pos_session_activate(row_id):
  row=scoped(row_id,"pos_sessions.use_other")
  if row.opened_by_user_id==g.web_user.id and not has_permission(g.web_user,"pos_sessions.open"):abort(403)
  if row.status!="OPEN":abort(409,"Closed sessions cannot be activated")
  browser_session["active_pos_session_id"]=row.id
  browser_session["active_branch_id"]=row.branch_id
  flash("POS session activated.","success")
  return redirect(url_for("pos_page"))
 @app.post("/pos-sessions/<int:row_id>/movement")
 @login_required
 def pos_session_movement(row_id):
  row=scoped(row_id,"pos_sessions.cash_movement_other")
  if row.opened_by_user_id==g.web_user.id and not has_permission(g.web_user,"pos_sessions.cash_movement"):abort(403)
  if row.status!="OPEN":abort(409,"Closed sessions are immutable")
  kind=request.form.get("movement_type","");reason=request.form.get("reason","").strip()
  if kind not in {"CASH_IN","CASH_OUT"} or not reason:abort(422)
  try:record(db(),g.web_user,row.branch_id,kind,request.form.get("amount"),"MANUAL",uuid.uuid4(),reason,session_id=row.id);audit("POS_SESSION_"+kind,row,{"amount":request.form.get("amount"),"reason":reason});db().commit();return redirect(url_for("pos_session_detail",row_id=row.id))
  except ValueError as exc:db().rollback();abort(422,str(exc))
 @app.post("/pos-sessions/<int:row_id>/close")
 @login_required
 def pos_session_close(row_id):
  row=scoped(row_id,"pos_sessions.close_other")
  if row.opened_by_user_id==g.web_user.id and not has_permission(g.web_user,"pos_sessions.close"):abort(403)
  if row.status!="OPEN":abort(409,"Closed sessions are immutable")
  try:
   actual=money(request.form.get("actual_cash"));row.actual_cash=actual;row.difference=actual-Decimal(str(row.expected_cash));row.closing_note=request.form.get("closing_note","").strip()[:1000];row.status="CLOSED";row.closed_by_user_id=g.web_user.id;row.closed_at_utc=row.updated_at_utc=now_utc();audit("POS_SESSION_CLOSED",row,{"opening_cash":str(row.opening_cash),"expected_cash":str(row.expected_cash),"actual_cash":str(actual),"difference":str(row.difference)});db().commit();
   if browser_session.get("active_pos_session_id")==row.id:browser_session.pop("active_pos_session_id",None)
   return redirect(url_for("pos_session_detail",row_id=row.id))
  except ValueError as exc:db().rollback();abort(422,str(exc))
