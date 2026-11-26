"""Cloud-only vendor payables and draft/post purchase workflow."""
import csv,io,uuid
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from flask import Response,abort,flash,g,jsonify,redirect,render_template,request,session as browser_session,url_for
from sqlalchemy import case,func,or_,select
from sqlalchemy.exc import IntegrityError
from .models import (Branch,CloudPurchaseDraft,CloudPurchaseDraftLine,FinancialLine,FinancialProjection,Warehouse,
    InventoryAudit,InventoryCategory,MasterProjection,PurchasePostRequest,ReturnDocument,SecurityAudit,StockMovement,VendorLedgerEntry,VendorPaymentRequest,VendorPaymentAllocation,now_utc)
from .payment_methods import configured,validate,is_cash
from .cash_session_service import record as record_cash
from .presentation import display_datetime

WRITES={"OWNER","ADMIN","MANAGER"};ADMINS={"OWNER","ADMIN"};METHODS={"CASH","ONLINE","CHEQUE"}
class VendorError(ValueError):pass
def cash(v,label="amount"):
    try:r=Decimal(str(v or 0)).quantize(Decimal(".01"))
    except (InvalidOperation,TypeError,ValueError):raise VendorError("Invalid "+label)
    if not r.is_finite():raise VendorError("Invalid "+label)
    return r
def quantity(v,label="quantity"):
    try:r=Decimal(str(v or 0)).quantize(Decimal(".0001"))
    except (InvalidOperation,TypeError,ValueError):raise VendorError("Invalid "+label)
    if not r.is_finite():raise VendorError("Invalid "+label)
    return r
def payable(db,company,gid,ids=None):
    f=[VendorLedgerEntry.company_id==company,VendorLedgerEntry.vendor_global_id==gid]
    if ids is not None:f.append(VendorLedgerEntry.branch_id.in_(ids))
    debit,credit=db.execute(select(func.coalesce(func.sum(VendorLedgerEntry.debit),0),func.coalesce(func.sum(VendorLedgerEntry.credit),0)).where(*f)).one();return cash(credit)-cash(debit)

def purchase_returned(db, purchase):
    total=db.scalar(select(func.coalesce(func.sum(ReturnDocument.total_amount),0)).where(
        ReturnDocument.company_id==purchase.company_id,
        ReturnDocument.branch_id==purchase.branch_id,
        ReturnDocument.return_type=="PURCHASE_RETURN",
        ReturnDocument.original_global_id==purchase.global_id,
        ReturnDocument.status=="POSTED"
    ))
    return cash(total)

def purchase_outstanding(db, purchase):
    return max(
        cash(purchase.grand_total)-purchase_returned(db,purchase)-cash(purchase.amount_paid),
        Decimal("0")
    )

def register_vendor_routes(app,db,login_required,branch_ids,page_result,has_permission):
    def canwrite():
        if g.web_user.role not in WRITES:abort(403)
    def branches():return db().scalars(select(Branch).where(Branch.company_id==g.web_user.company_id,Branch.id.in_(branch_ids(g.web_user))).order_by(Branch.name)).all()
    def vendor(row_id=None,gid=None,lock=False,active=False):
        s=select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="VENDOR")
        s=s.where(MasterProjection.id==row_id) if row_id else s.where(MasterProjection.global_id==gid)
        if active:s=s.where(MasterProjection.is_active.is_(True))
        row=db().scalar(s.with_for_update() if lock else s)
        if not row:abort(404)
        return row
    def audit(action,row,branch=None,details=None):
        kind="VENDOR" if isinstance(row,MasterProjection) else "PURCHASE";reference=row.name if isinstance(row,MasterProjection) else row.purchase_number
        db().add(InventoryAudit(company_id=g.web_user.company_id,branch_id=branch,user_id=g.web_user.id,action=action,entity_type=kind,entity_global_id=row.global_id,details=details or {},created_at_utc=now_utc()))
        db().add(SecurityAudit(company_id=g.web_user.company_id,branch_id=branch,user_id=g.web_user.id,username=g.web_user.username,action=action,module=kind,entity_type=kind,entity_reference=reference,details=details or {},created_at_utc=now_utc()))
    def attrs(old=None):
        a=dict(old or {});name=request.form.get("name","").strip()[:250];phone=request.form.get("phone","").strip()[:40]
        if not name or not phone:raise VendorError("Vendor name and phone are required")
        a.update(vendor_code=request.form.get("vendor_code","").strip()[:80],phone=phone,mobile=phone,contact=request.form.get("contact_person","").strip()[:120],alternate_phone=request.form.get("alternate_phone","").strip()[:40],email=request.form.get("email","").strip()[:254],address=request.form.get("address","").strip()[:500],city=request.form.get("city","").strip()[:100],ntn=request.form.get("ntn","").strip()[:80],notes=request.form.get("notes","").strip()[:1000]);a.pop("outstanding",None);return name,a

    @app.get("/api/purchases/vendors")
    @login_required
    def purchase_vendor_search():
        q=request.args.get("q","").strip()[:120]
        if len(q)<2:return jsonify(items=[])
        m="%"+q+"%";rows=db().scalars(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="VENDOR",MasterProjection.is_active.is_(True),or_(MasterProjection.name.ilike(m),MasterProjection.attributes["phone"].as_string().ilike(m),MasterProjection.attributes["vendor_code"].as_string().ilike(m))).order_by(MasterProjection.name,MasterProjection.id).limit(20)).all()
        return jsonify(items=[{"id":x.global_id,"name":x.name,"detail":((x.attributes or {}).get("phone","")+" · "+(x.attributes or {}).get("vendor_code","")).strip(" ·")} for x in rows])

    @app.post("/api/purchases/vendors/quick-add")
    @login_required
    def purchase_vendor_quick_add():
        try:
            name=request.form.get("name","").strip()[:250]
            phone=request.form.get("phone","").strip()[:40]
            email=request.form.get("email","").strip()[:254]
            code=request.form.get("vendor_code","").strip()[:80]
            bid=int(request.form.get("branch_id",0))
            if not name:raise VendorError("Vendor name is required")
            if bid not in {b.id for b in branches()}:raise PermissionError()
            duplicate_filters=[func.lower(MasterProjection.name)==name.lower()]
            if phone:duplicate_filters.append(MasterProjection.attributes["phone"].as_string()==phone)
            if code:duplicate_filters.append(func.lower(MasterProjection.attributes["vendor_code"].as_string())==code.lower())
            duplicate=db().scalar(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,
                MasterProjection.entity_type=="VENDOR",or_(*duplicate_filters)))
            if duplicate:raise VendorError("A vendor with this name, mobile number, or code already exists")
            if not code:code="VEN-"+uuid.uuid4().hex[:8].upper()
            attributes={"vendor_code":code,"phone":phone,"mobile":phone,"contact":"","alternate_phone":"",
                "email":email,"address":"","city":"","ntn":"","notes":""}
            row=MasterProjection(company_id=g.web_user.company_id,branch_id=bid,entity_type="VENDOR",
                global_id=str(uuid.uuid4()),name=name,attributes=attributes,is_active=True,updated_at_utc=now_utc())
            db().add(row);db().flush();audit("VENDOR_CREATED",row,bid,{"source":"PURCHASE_QUICK_ADD"});db().commit()
            return jsonify(item={"id":row.global_id,"name":row.name,"detail":(" · ".join(x for x in (phone,code) if x)),"vendor_code":code})
        except PermissionError:db().rollback();abort(403)
        except (VendorError,ValueError,IntegrityError) as exc:
            db().rollback();return jsonify(error=str(getattr(exc,"orig",exc))),422

    @app.get("/api/purchases/products")
    @login_required
    def purchase_product_search():
        q=request.args.get("q","").strip()[:120]
        if len(q)<2:return jsonify(items=[])
        m="%"+q+"%";barcode=MasterProjection.attributes["barcode"].as_string();rows=db().scalars(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.product_type=="PRODUCT",MasterProjection.is_active.is_(True),or_(MasterProjection.name.ilike(m),barcode.ilike(m),MasterProjection.attributes["sku"].as_string().ilike(m),MasterProjection.attributes["code"].as_string().ilike(m),MasterProjection.attributes["category"].as_string().ilike(m))).order_by((barcode==q).desc(),MasterProjection.name,MasterProjection.id).limit(20)).all()
        return jsonify(items=[{"id":x.global_id,"name":x.name,"detail":((x.attributes or {}).get("barcode","")+" · "+(x.attributes or {}).get("category","General")).strip(" ·"),"purchase_rate":(x.attributes or {}).get("purchase_price",0),"sale_price":(x.attributes or {}).get("selling_price",0)} for x in rows])

    @app.post("/api/purchases/products/quick-add")
    @login_required
    def purchase_product_quick_add():
        try:
            product=app.extensions["kaanix_create_product_from_form"](request.form.get("branch_id"),allow_opening_stock=False,source="PURCHASE_QUICK_ADD")
            db().commit();a=product.attributes or {}
            return jsonify(item={"id":product.global_id,"name":product.name,"detail":(a.get("barcode","")+" · "+a.get("category","General")).strip(" ·"),"barcode":a.get("barcode",""),"purchase_rate":a.get("purchase_price",0),"sale_price":a.get("selling_price",0)})
        except PermissionError:db().rollback();abort(403)
        except (ValueError,IntegrityError) as exc:db().rollback();return jsonify(error=str(getattr(exc,"orig",exc))),422

    @app.get("/api/purchases/history")
    @login_required
    def purchase_product_history():
        gid=request.args.get("product_global_id","")[:36]
        if not gid:return jsonify(items=[])
        rows=db().execute(select(CloudPurchaseDraftLine,CloudPurchaseDraft,MasterProjection).join(CloudPurchaseDraft,CloudPurchaseDraftLine.purchase_id==CloudPurchaseDraft.id).join(MasterProjection,(MasterProjection.company_id==CloudPurchaseDraft.company_id)&(MasterProjection.entity_type=="VENDOR")&(MasterProjection.global_id==CloudPurchaseDraft.vendor_global_id)).where(CloudPurchaseDraft.company_id==g.web_user.company_id,CloudPurchaseDraft.branch_id.in_(branch_ids(g.web_user)),CloudPurchaseDraftLine.product_global_id==gid,CloudPurchaseDraft.status.in_(("POSTED","PARTIALLY_PAID","PAID"))).order_by(CloudPurchaseDraft.purchase_date.desc(),CloudPurchaseDraftLine.id.desc()).limit(50)).all()
        items=[]
        for line,purchase,vendor_row in rows:
            cost=Decimal(str(line.purchase_rate));sale=Decimal(str(line.sale_price or 0));margin=((sale-cost)*Decimal("100")/sale) if sale else None
            items.append({"date":purchase.purchase_date.date().isoformat(),"vendor":vendor_row.name,"quantity":str(line.quantity),"foc":str(line.foc_quantity or 0),"cost":str(line.purchase_rate),"sale_price":str(line.sale_price or 0),"discount_amount":str(line.discount_amount or 0),"margin_percent":str(margin.quantize(Decimal(".01"))) if margin is not None else ""})
        return jsonify(items=items)

    @app.get("/vendors",endpoint="vendors_page")
    @login_required
    def vendor_list():
        f=[MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="VENDOR"];q=request.args.get("q","").strip()[:120];status=request.args.get("active","");payable_filter=request.args.get("payable","")
        if q:
            m="%"+q+"%";f.append(or_(MasterProjection.name.ilike(m),MasterProjection.global_id.ilike(m),MasterProjection.attributes["phone"].as_string().ilike(m),MasterProjection.attributes["vendor_code"].as_string().ilike(m),MasterProjection.attributes["contact"].as_string().ilike(m)))
        if status=="active":f.append(MasterProjection.is_active.is_(True))
        elif status=="archived":f.append(MasterProjection.is_active.is_(False))
        ledger=select(
            VendorLedgerEntry.vendor_global_id,
            func.sum(VendorLedgerEntry.credit-VendorLedgerEntry.debit).label("outstanding")
        ).where(
            VendorLedgerEntry.company_id==g.web_user.company_id,
            VendorLedgerEntry.branch_id.in_(branch_ids(g.web_user))
        ).group_by(VendorLedgerEntry.vendor_global_id).subquery()
        stmt=select(MasterProjection).outerjoin(
            ledger,ledger.c.vendor_global_id==MasterProjection.global_id
        ).where(*f)
        count_stmt=select(func.count()).select_from(MasterProjection).outerjoin(
            ledger,ledger.c.vendor_global_id==MasterProjection.global_id
        ).where(*f)
        outstanding_expr=func.coalesce(ledger.c.outstanding,0)
        if payable_filter=="outstanding":
            stmt=stmt.where(outstanding_expr>0)
            count_stmt=count_stmt.where(outstanding_expr>0)
        elif payable_filter=="clear":
            stmt=stmt.where(outstanding_expr<=0)
            count_stmt=count_stmt.where(outstanding_expr<=0)
        result=page_result(
            db(),
            stmt.order_by(MasterProjection.name,MasterProjection.id),
            count_stmt
        )
        balances={x.global_id:payable(db(),g.web_user.company_id,x.global_id,branch_ids(g.web_user)) for x in result["rows"]}
        return render_template("vendors.html",result=result,balances=balances,can_write=g.web_user.role in WRITES)

    @app.route("/vendors/new",methods=["GET","POST"])
    @login_required
    def vendor_create():
        canwrite();bs=branches()
        if request.method=="GET":return render_template("vendor_form.html",vendor=None,branches=bs)
        try:
            name,a=attrs();bid=int(request.form.get("branch_id"));
            if bid not in {b.id for b in bs}:raise PermissionError()
            if not a["vendor_code"]:a["vendor_code"]="VEN-"+uuid.uuid4().hex[:8].upper()
            row=MasterProjection(company_id=g.web_user.company_id,branch_id=bid,entity_type="VENDOR",global_id=str(uuid.uuid4()),name=name,attributes=a,is_active=True,updated_at_utc=now_utc());db().add(row);db().flush();audit("VENDOR_CREATED",row,bid)
            opening=cash(request.form.get("opening_balance",0),"opening payable")
            if opening<0:raise VendorError("Opening payable cannot be negative")
            if opening:db().add(VendorLedgerEntry(company_id=g.web_user.company_id,branch_id=bid,vendor_global_id=row.global_id,entry_type="OPENING_BALANCE",reference="OPENING-"+row.global_id,description="Opening payable",debit=0,credit=opening,payment_method="",notes="",occurred_at_utc=now_utc(),created_at_utc=now_utc(),created_by_user_id=g.web_user.id));audit("VENDOR_OPENING_PAYABLE_CREATED",row,bid,{"amount":str(opening)})
            db().commit();return redirect(url_for("vendor_detail",row_id=row.id))
        except PermissionError:db().rollback();abort(403)
        except (VendorError,ValueError) as e:db().rollback();flash(str(e),"error");return render_template("vendor_form.html",vendor=None,branches=bs),422

    @app.route("/vendors/<int:row_id>/edit",methods=["GET","POST"])
    @login_required
    def vendor_edit(row_id):
        canwrite();row=vendor(row_id=row_id,lock=request.method=="POST");bs=branches()
        if request.method=="GET":return render_template("vendor_form.html",vendor=row,branches=bs)
        try:name,a=attrs(row.attributes);before={"name":row.name,"attributes":row.attributes};row.name=name;row.attributes=a;row.updated_at_utc=now_utc();audit("VENDOR_EDITED",row,details={"before":before,"after":a});db().commit();return redirect(url_for("vendor_detail",row_id=row.id))
        except VendorError as e:db().rollback();flash(str(e),"error");return render_template("vendor_form.html",vendor=row,branches=bs),422

    @app.post("/vendors/<int:row_id>/toggle")
    @login_required
    def vendor_toggle(row_id):canwrite();row=vendor(row_id=row_id,lock=True);row.is_active=not row.is_active;audit("VENDOR_REACTIVATED" if row.is_active else "VENDOR_ARCHIVED",row);db().commit();return redirect(url_for("vendor_detail",row_id=row.id))

    @app.get("/vendors/<int:row_id>")
    @login_required
    def vendor_detail(row_id):
        row=vendor(row_id=row_id);f=[VendorLedgerEntry.company_id==g.web_user.company_id,VendorLedgerEntry.vendor_global_id==row.global_id,VendorLedgerEntry.branch_id.in_(branch_ids(g.web_user))];result=page_result(db(),select(VendorLedgerEntry).where(*f).order_by(VendorLedgerEntry.occurred_at_utc.desc(),VendorLedgerEntry.id.desc()),select(func.count()).select_from(VendorLedgerEntry).where(*f));total_credit,total_debit=db().execute(select(func.coalesce(func.sum(VendorLedgerEntry.credit),0),func.coalesce(func.sum(VendorLedgerEntry.debit),0)).where(VendorLedgerEntry.company_id==g.web_user.company_id,VendorLedgerEntry.vendor_global_id==row.global_id)).one();open_bills=db().scalars(select(CloudPurchaseDraft).where(CloudPurchaseDraft.company_id==g.web_user.company_id,CloudPurchaseDraft.vendor_global_id==row.global_id,CloudPurchaseDraft.branch_id.in_(branch_ids(g.web_user)),CloudPurchaseDraft.status.in_(("POSTED","PARTIALLY_PAID"))).order_by(CloudPurchaseDraft.purchase_date,CloudPurchaseDraft.id)).all();return render_template("vendor_detail.html",vendor=row,result=result,branches=branches(),payment_methods=configured(db(),g.web_user.company_id),open_bills=open_bills,purchase_outstanding=lambda p: purchase_outstanding(db(),p),outstanding=cash(total_credit)-cash(total_debit),total_purchases=total_credit,total_payments=total_debit,can_write=g.web_user.role in WRITES,can_reverse=g.web_user.role in ADMINS)

    @app.get("/vendors/<int:row_id>/statement")
    @login_required
    def vendor_statement(row_id):
        row=vendor(row_id=row_id);f=[VendorLedgerEntry.company_id==g.web_user.company_id,VendorLedgerEntry.vendor_global_id==row.global_id,VendorLedgerEntry.branch_id.in_(branch_ids(g.web_user))];kind=request.args.get("entry_type","")
        if kind:f.append(VendorLedgerEntry.entry_type==kind)
        entries=db().scalars(select(VendorLedgerEntry).where(*f).order_by(VendorLedgerEntry.occurred_at_utc,VendorLedgerEntry.id)).all();balance=Decimal("0");rows=[]
        for entry in entries:balance+=cash(entry.credit)-cash(entry.debit);rows.append((entry,balance))
        return render_template("vendor_statement.html",vendor=row,rows=rows,closing=balance)

    @app.get("/vendors/<int:row_id>/statement.csv")
    @login_required
    def vendor_statement_csv(row_id):
        row=vendor(row_id=row_id);entries=db().scalars(select(VendorLedgerEntry).where(VendorLedgerEntry.company_id==g.web_user.company_id,VendorLedgerEntry.vendor_global_id==row.global_id,VendorLedgerEntry.branch_id.in_(branch_ids(g.web_user))).order_by(VendorLedgerEntry.occurred_at_utc,VendorLedgerEntry.id)).all();out=io.StringIO();w=csv.writer(out);w.writerow(["Date","Reference","Payment Method","Description","Debit","Credit","Balance"]);balance=Decimal("0")
        for e in entries:
            balance+=cash(e.credit)-cash(e.debit)
            method=e.payment_method or ("Credit Purchase" if e.entry_type=="PURCHASE" else "—")
            w.writerow([display_datetime(e.occurred_at_utc,"Asia/Karachi").replace(", "," - "),e.reference,method,e.description,e.debit,e.credit,balance])
        return Response(out.getvalue(),mimetype="text/csv",headers={"Content-Disposition":f'attachment; filename="{row.global_id}-vendor-statement.csv"'})

    @app.post("/vendors/<int:row_id>/payments")
    @login_required
    def vendor_payment(row_id):
        canwrite();row=vendor(row_id=row_id,lock=True,active=True);key=request.form.get("idempotency_key","")[:100];existing=db().scalar(select(VendorPaymentRequest).where(VendorPaymentRequest.company_id==g.web_user.company_id,VendorPaymentRequest.idempotency_key==key))
        if existing:return redirect(url_for("vendor_detail",row_id=row.id))
        try:
            bid=int(request.form.get("branch_id"));amount=cash(request.form.get("amount"));method=request.form.get("payment_method","CASH").upper()
            if bid not in branch_ids(g.web_user):raise PermissionError()
            if amount<=0 or amount>payable(db(),g.web_user.company_id,row.global_id):raise VendorError("Payment must be positive and cannot exceed outstanding payable")
            try:method=validate(db(),g.web_user.company_id,method,False)
            except ValueError as exc:raise VendorError(str(exc))
            selected_purchase_id=request.form.get("purchase_id","").strip()
            selected_bill=None
            if selected_purchase_id:
                try:selected_purchase_id=int(selected_purchase_id)
                except (TypeError,ValueError):raise VendorError("Invalid purchase bill")
                selected_bill=db().scalar(select(CloudPurchaseDraft).where(
                    CloudPurchaseDraft.id==selected_purchase_id,
                    CloudPurchaseDraft.company_id==g.web_user.company_id,
                    CloudPurchaseDraft.vendor_global_id==row.global_id,
                    CloudPurchaseDraft.branch_id.in_(branch_ids(g.web_user)),
                    CloudPurchaseDraft.status.in_(("POSTED","PARTIALLY_PAID"))
                ).with_for_update())
                if not selected_bill:raise VendorError("Selected purchase bill is not available for this vendor")
                selected_open=purchase_outstanding(db(),selected_bill)
                if selected_open<=0:raise VendorError("Selected purchase bill has no outstanding balance")
                if amount>selected_open:raise VendorError("Payment cannot exceed selected purchase bill outstanding")

            ref=request.form.get("reference","").strip()[:100] or "VPAY-"+uuid.uuid4().hex[:12].upper();entry=VendorLedgerEntry(company_id=g.web_user.company_id,branch_id=bid,vendor_global_id=row.global_id,entry_type="PAYMENT_MADE",reference=ref,description="Vendor payment",debit=amount,credit=0,payment_method=method,notes=request.form.get("notes","")[:1000],occurred_at_utc=now_utc(),created_at_utc=now_utc(),created_by_user_id=g.web_user.id);db().add(entry);db().flush();remaining=amount

            if selected_bill:
                db().add(VendorPaymentAllocation(company_id=g.web_user.company_id,purchase_id=selected_bill.id,payment_entry_id=entry.id,amount=amount))
                selected_bill.amount_paid=cash(selected_bill.amount_paid)+amount
                selected_bill.status="PAID" if purchase_outstanding(db(),selected_bill)<=0 else "PARTIALLY_PAID"
                remaining=Decimal("0")
            else:
                for bill in db().scalars(select(CloudPurchaseDraft).where(CloudPurchaseDraft.company_id==g.web_user.company_id,CloudPurchaseDraft.vendor_global_id==row.global_id,CloudPurchaseDraft.status.in_(("POSTED","PARTIALLY_PAID"))).order_by(CloudPurchaseDraft.purchase_date,CloudPurchaseDraft.id).with_for_update()):
                    open_amount=purchase_outstanding(db(),bill)
                    if open_amount<=0:continue
                    allocated=min(remaining,open_amount);db().add(VendorPaymentAllocation(company_id=g.web_user.company_id,purchase_id=bill.id,payment_entry_id=entry.id,amount=allocated));bill.amount_paid=cash(bill.amount_paid)+allocated;bill.status="PAID" if purchase_outstanding(db(),bill)<=0 else "PARTIALLY_PAID";remaining-=allocated
                    if remaining<=0:break
            db().add(VendorPaymentRequest(company_id=g.web_user.company_id,user_id=g.web_user.id,idempotency_key=key,ledger_entry_id=entry.id,created_at_utc=now_utc()));
            if is_cash(method) and not record_cash(db(),g.web_user,bid,"CASH_OUT",amount,"VENDOR_PAYMENT",entry.id,"Vendor payment",session_id=browser_session.get("active_pos_session_id")):raise VendorError("A current open POS Session for this branch is required for a Cash vendor payment")
            audit("VENDOR_PAYMENT_ALLOCATED",row,bid,{"amount":str(amount),"reference":ref});db().commit();return redirect(url_for("vendor_payment_receipt",row_id=row.id,entry_id=entry.id))
        except PermissionError:db().rollback();abort(403)
        except VendorError as e:db().rollback();flash(str(e),"error");return redirect(url_for("vendor_detail",row_id=row.id))

    @app.get("/vendors/<int:row_id>/payments/<int:entry_id>/receipt")
    @login_required
    def vendor_payment_receipt(row_id,entry_id):
        row=vendor(row_id=row_id)
        entry=db().scalar(select(VendorLedgerEntry).where(VendorLedgerEntry.id==entry_id,
            VendorLedgerEntry.company_id==g.web_user.company_id,VendorLedgerEntry.vendor_global_id==row.global_id,
            VendorLedgerEntry.branch_id.in_(branch_ids(g.web_user)),VendorLedgerEntry.entry_type=="PAYMENT_MADE"))
        if not entry:abort(404)
        credit,debit=db().execute(select(func.coalesce(func.sum(VendorLedgerEntry.credit),0),
            func.coalesce(func.sum(VendorLedgerEntry.debit),0)).where(
            VendorLedgerEntry.company_id==g.web_user.company_id,VendorLedgerEntry.vendor_global_id==row.global_id,
            or_(VendorLedgerEntry.occurred_at_utc<entry.occurred_at_utc,
                (VendorLedgerEntry.occurred_at_utc==entry.occurred_at_utc)&(VendorLedgerEntry.id<=entry.id)))).one()
        receipt_allocations=db().execute(
            select(VendorPaymentAllocation,CloudPurchaseDraft).join(
                CloudPurchaseDraft,CloudPurchaseDraft.id==VendorPaymentAllocation.purchase_id
            ).where(
                VendorPaymentAllocation.company_id==g.web_user.company_id,
                VendorPaymentAllocation.payment_entry_id==entry.id
            ).order_by(VendorPaymentAllocation.id)
        ).all()
        return render_template("vendor_payment_receipt.html",vendor=row,entry=entry,
            branch=db().get(Branch,entry.branch_id),balance_after=cash(credit)-cash(debit),
            receipt_allocations=receipt_allocations)

    @app.post("/vendors/<int:row_id>/ledger/<int:entry_id>/reverse")
    @login_required
    def vendor_payment_reverse(row_id,entry_id):
        if g.web_user.role not in ADMINS:abort(403)
        row=vendor(row_id=row_id,lock=True);reason=request.form.get("reason","").strip()[:500]
        if not reason:abort(422)
        original=db().scalar(select(VendorLedgerEntry).where(VendorLedgerEntry.id==entry_id,VendorLedgerEntry.company_id==g.web_user.company_id,VendorLedgerEntry.vendor_global_id==row.global_id,VendorLedgerEntry.entry_type=="PAYMENT_MADE").with_for_update())
        if not original:abort(404)
        if db().scalar(select(VendorLedgerEntry.id).where(VendorLedgerEntry.reversal_of_id==entry_id)):abort(422)
        if is_cash(original.payment_method) and not record_cash(db(),g.web_user,original.branch_id,"VENDOR_PAYMENT_REVERSAL",original.debit,"VENDOR_PAYMENT_REVERSAL",original.id,"Cash restored for reversed vendor payment",session_id=browser_session.get("active_pos_session_id")):
            db().rollback();abort(409,"A current open POS Session for this branch is required to reverse a Cash vendor payment")
        # Undo the original bill allocations in the same transaction as the
        # compensating ledger entry.  Financial/stock history is never deleted.
        allocations=db().scalars(select(VendorPaymentAllocation).where(VendorPaymentAllocation.company_id==g.web_user.company_id,VendorPaymentAllocation.payment_entry_id==original.id).with_for_update()).all()
        for allocation in allocations:
            bill=db().scalar(select(CloudPurchaseDraft).where(CloudPurchaseDraft.id==allocation.purchase_id,CloudPurchaseDraft.company_id==g.web_user.company_id).with_for_update())
            if bill:
                bill.amount_paid=max(Decimal("0"),cash(bill.amount_paid)-cash(allocation.amount))
                bill.status="PAID" if purchase_outstanding(db(),bill)<=0 else ("POSTED" if cash(bill.amount_paid)<=0 else "PARTIALLY_PAID")
            allocation.reversed_at_utc=now_utc()
        db().add(VendorLedgerEntry(company_id=g.web_user.company_id,branch_id=original.branch_id,vendor_global_id=row.global_id,entry_type="PAYMENT_REVERSAL",reference="VREV-"+uuid.uuid4().hex[:12].upper(),description="Payment reversal: "+original.reference,debit=0,credit=original.debit,payment_method=original.payment_method,notes=reason,occurred_at_utc=now_utc(),created_at_utc=now_utc(),created_by_user_id=g.web_user.id,reversal_of_id=original.id));audit("VENDOR_PAYMENT_REVERSED",row,original.branch_id,{"reason":reason});db().commit();return redirect(url_for("vendor_detail",row_id=row.id))

    def save_draft(row=None):
        bid=int(request.form.get("branch_id"));
        if bid not in branch_ids(g.web_user):raise PermissionError()
        try: warehouse_id=int(request.form.get("warehouse_id"))
        except (TypeError,ValueError):
            default=db().scalar(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==bid,Warehouse.is_active.is_(True),Warehouse.is_default.is_(True)))
            warehouse_id=default.id if default else None
        if warehouse_id is None:raise VendorError("Select an active receiving warehouse")
        wh=db().scalar(select(Warehouse).where(Warehouse.id==warehouse_id,Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==bid,Warehouse.is_active.is_(True)))
        if not wh:raise PermissionError()
        ven=vendor(gid=request.form.get("vendor_global_id"),active=True);products=request.form.getlist("product_global_id");quantities=request.form.getlist("quantity");focs=request.form.getlist("foc_quantity");rates=request.form.getlist("purchase_rate");sale_prices=request.form.getlist("sale_price");discounts=request.form.getlist("discount_percent")
        if not products or any(len(products)!=len(values) for values in (quantities,focs,rates,sale_prices,discounts)):raise VendorError("At least one valid purchase line is required")
        lines=[];subtotal=Decimal("0");line_discount_total=Decimal("0")
        for gid,q,f,r,s,d in zip(products,quantities,focs,rates,sale_prices,discounts):
            product=db().scalar(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.product_type=="PRODUCT",MasterProjection.global_id==gid,MasterProjection.is_active.is_(True)))
            qty=quantity(q);foc=quantity(f,"FOC quantity");rate=cash(r,"purchase rate");sale_price=cash(s,"sale price");discount_percent=cash(d,"line discount percent")
            gross=(qty*rate).quantize(Decimal(".01"))
            if not product or qty<0 or foc<0 or (qty+foc)<=0 or rate<0 or sale_price<0 or discount_percent<0 or discount_percent>100:raise VendorError("Invalid purchase line")
            discount_amount=(gross*discount_percent/Decimal("100")).quantize(Decimal(".01"))
            amount=gross-discount_amount;subtotal+=gross;line_discount_total+=discount_amount;lines.append((product,qty,foc,rate,sale_price,discount_amount,amount))
        # The historic header column remains; on new bills it records only the
        # total of line discounts, never an additional bill-level discount.
        discount=line_discount_total;paid=cash(request.form.get("amount_paid",0));grand=subtotal-discount
        if paid<0 or paid>grand:raise VendorError("Invalid amount paid")
        now=now_utc()
        if row is None:row=CloudPurchaseDraft(company_id=g.web_user.company_id,branch_id=bid,warehouse_id=warehouse_id,vendor_global_id=ven.global_id,global_id=str(uuid.uuid4()),purchase_number="PUR-"+now.strftime("%Y%m%d")+"-"+uuid.uuid4().hex[:8].upper(),created_by_user_id=g.web_user.id,created_at_utc=now,status="DRAFT")
        try:method=validate(db(),g.web_user.company_id,request.form.get("payment_method","CASH"),False)
        except ValueError as exc:raise VendorError(str(exc))
        row.branch_id=bid;row.warehouse_id=warehouse_id;row.vendor_global_id=ven.global_id;row.supplier_reference=request.form.get("supplier_reference","")[:100];row.purchase_date=now;row.notes=request.form.get("notes","")[:1000];row.discount=discount;row.amount_paid=paid;row.payment_method=method;row.subtotal=subtotal;row.grand_total=grand;row.updated_at_utc=now;db().add(row);db().flush();db().query(CloudPurchaseDraftLine).filter_by(purchase_id=row.id).delete()
        for p,q,f,r,s,da,a in lines:db().add(CloudPurchaseDraftLine(purchase_id=row.id,product_global_id=p.global_id,product_name=p.name,quantity=q,foc_quantity=f,purchase_rate=r,sale_price=s,discount_amount=da,line_amount=a))
        audit("PURCHASE_DRAFT_CREATED" if not row.posted_at_utc else "PURCHASE_DRAFT_EDITED",row,bid);db().commit();return row

    @app.route("/purchases/new",methods=["GET","POST"])
    @login_required
    def purchase_create():
        canwrite()
        if request.method=="POST":
            try:return redirect(url_for("purchase_detail_v4",row_id=save_draft().id))
            except PermissionError:db().rollback();abort(403)
            except VendorError as e:db().rollback();flash(str(e),"error")
        selected=vendor(gid=request.args.get("vendor_global_id")) if request.args.get("vendor_global_id") else None;return render_template("purchase_form.html",purchase=None,lines=[],branches=branches(),warehouses=db().scalars(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id.in_(branch_ids(g.web_user)),Warehouse.is_active.is_(True)).order_by(Warehouse.name)).all(),categories=db().scalars(select(InventoryCategory).where(InventoryCategory.company_id==g.web_user.company_id,InventoryCategory.is_active.is_(True)).order_by(InventoryCategory.name)).all(),can_quick_add=has_permission(g.web_user,"products.create"),can_quick_add_vendor=has_permission(g.web_user,"vendors.create"),vendors=[],products=[],selected_vendor=selected,payment_methods=configured(db(),g.web_user.company_id))

    @app.route("/purchases/<int:row_id>/edit",methods=["GET","POST"])
    @login_required
    def purchase_edit_v4(row_id):
        canwrite();row=db().scalar(select(CloudPurchaseDraft).where(CloudPurchaseDraft.id==row_id,CloudPurchaseDraft.company_id==g.web_user.company_id,CloudPurchaseDraft.branch_id.in_(branch_ids(g.web_user))).with_for_update())
        if not row:abort(404)
        if row.status!="DRAFT":abort(422,"Posted purchases are immutable")
        if request.method=="POST":
            try:return redirect(url_for("purchase_detail_v4",row_id=save_draft(row).id))
            except PermissionError:db().rollback();abort(403)
            except VendorError as e:db().rollback();flash(str(e),"error")
        lines=db().scalars(select(CloudPurchaseDraftLine).where(CloudPurchaseDraftLine.purchase_id==row.id)).all();return render_template("purchase_form.html",purchase=row,lines=lines,branches=branches(),warehouses=db().scalars(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id.in_(branch_ids(g.web_user)),Warehouse.is_active.is_(True)).order_by(Warehouse.name)).all(),categories=db().scalars(select(InventoryCategory).where(InventoryCategory.company_id==g.web_user.company_id,InventoryCategory.is_active.is_(True)).order_by(InventoryCategory.name)).all(),can_quick_add=has_permission(g.web_user,"products.create"),can_quick_add_vendor=has_permission(g.web_user,"vendors.create"),vendors=[],products=[],selected_vendor=vendor(gid=row.vendor_global_id),payment_methods=configured(db(),g.web_user.company_id))

    @app.post("/purchases/<int:row_id>/cancel")
    @login_required
    def purchase_cancel(row_id):
        """Cancel only an unposted draft; posted documents require a compensating return."""
        canwrite();row=db().scalar(select(CloudPurchaseDraft).where(CloudPurchaseDraft.id==row_id,CloudPurchaseDraft.company_id==g.web_user.company_id,CloudPurchaseDraft.branch_id.in_(branch_ids(g.web_user))).with_for_update())
        if not row:abort(404)
        if row.status!="DRAFT":abort(422,"Posted purchases are immutable; use a compensating purchase return.")
        row.status="CANCELLED";row.updated_at_utc=now_utc();audit("PURCHASE_DRAFT_CANCELLED",row,row.branch_id,{"purchase_number":row.purchase_number});db().commit();return redirect(url_for("purchases_page"))

    @app.get("/purchases",endpoint="purchases_page")
    @login_required
    def purchases_list():
        f=[CloudPurchaseDraft.company_id==g.web_user.company_id,CloudPurchaseDraft.branch_id.in_(branch_ids(g.web_user))];q=request.args.get("q","").strip()[:120];status=request.args.get("status","")
        if q:
            m="%"+q+"%"
            matching_vendor_ids=select(MasterProjection.global_id).where(
                MasterProjection.company_id==g.web_user.company_id,
                MasterProjection.entity_type=="VENDOR",
                MasterProjection.name.ilike(m),
            )
            f.append(or_(
                CloudPurchaseDraft.purchase_number.ilike(m),
                CloudPurchaseDraft.supplier_reference.ilike(m),
                CloudPurchaseDraft.global_id.ilike(m),
                CloudPurchaseDraft.vendor_global_id.in_(matching_vendor_ids),
            ))
        if status:f.append(CloudPurchaseDraft.status==status)
        from datetime import date
        date_from=request.args.get("date_from","").strip()
        date_to=request.args.get("date_to","").strip()
        try:
            if date_from:date_from=date.fromisoformat(date_from)
            if date_to:date_to=date.fromisoformat(date_to)
        except ValueError:
            abort(400,"Invalid purchase date filter")
        if date_from and date_to and date_from>date_to:
            abort(400,"From Date cannot be after To Date")
        if date_from:f.append(func.date(CloudPurchaseDraft.purchase_date)>=date_from)
        if date_to:f.append(func.date(CloudPurchaseDraft.purchase_date)<=date_to)
        latest_payment_activity=select(
            VendorPaymentAllocation.purchase_id,
            func.max(VendorPaymentAllocation.created_at_utc).label("latest_payment_at")
        ).where(
            VendorPaymentAllocation.company_id==g.web_user.company_id
        ).group_by(VendorPaymentAllocation.purchase_id).subquery()
        result=page_result(
            db(),
            select(CloudPurchaseDraft).outerjoin(
                latest_payment_activity,
                latest_payment_activity.c.purchase_id==CloudPurchaseDraft.id
            ).where(*f).order_by(
                case(
                    (latest_payment_activity.c.latest_payment_at>CloudPurchaseDraft.updated_at_utc,
                     latest_payment_activity.c.latest_payment_at),
                    else_=CloudPurchaseDraft.updated_at_utc
                ).desc(),
                CloudPurchaseDraft.id.desc()
            ),
            select(func.count()).select_from(CloudPurchaseDraft).where(*f)
        );names={v.global_id:v.name for v in db().scalars(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="VENDOR")).all()};return render_template("purchases.html",result=result,vendors=names,purchase_outstanding=lambda p: purchase_outstanding(db(),p),can_write=g.web_user.role in WRITES)

    @app.get("/purchases/<int:row_id>",endpoint="purchase_detail_v4")
    @login_required
    def purchase_detail(row_id):
        row=db().scalar(select(CloudPurchaseDraft).where(CloudPurchaseDraft.id==row_id,CloudPurchaseDraft.company_id==g.web_user.company_id,CloudPurchaseDraft.branch_id.in_(branch_ids(g.web_user))))
        if not row:abort(404)
        allocations=db().execute(select(VendorPaymentAllocation,VendorLedgerEntry).join(VendorLedgerEntry,VendorPaymentAllocation.payment_entry_id==VendorLedgerEntry.id).where(VendorPaymentAllocation.purchase_id==row.id).order_by(VendorPaymentAllocation.created_at_utc)).all()
        returned_amount=purchase_returned(db(),row)
        effective_outstanding=purchase_outstanding(db(),row)
        return render_template("purchase_detail_v4.html",purchase=row,lines=db().scalars(select(CloudPurchaseDraftLine).where(CloudPurchaseDraftLine.purchase_id==row.id)).all(),vendor=vendor(gid=row.vendor_global_id),allocations=allocations,returned_amount=returned_amount,effective_outstanding=effective_outstanding,can_post=g.web_user.role in WRITES and row.status=="DRAFT")

    @app.get("/purchases/<int:row_id>/print")
    @login_required
    def purchase_print(row_id):
        row=db().scalar(select(CloudPurchaseDraft).where(CloudPurchaseDraft.id==row_id,
            CloudPurchaseDraft.company_id==g.web_user.company_id,
            CloudPurchaseDraft.branch_id.in_(branch_ids(g.web_user))))
        if not row:abort(404)
        return render_template("purchase_print.html",purchase=row,
            lines=db().scalars(select(CloudPurchaseDraftLine).where(CloudPurchaseDraftLine.purchase_id==row.id).order_by(CloudPurchaseDraftLine.id)).all(),
            vendor=vendor(gid=row.vendor_global_id),branch=db().get(Branch,row.branch_id),
            warehouse=db().get(Warehouse,row.warehouse_id) if row.warehouse_id else None)

    @app.post("/purchases/<int:row_id>/post")
    @login_required
    def purchase_post(row_id):
        canwrite();key=request.form.get("idempotency_key","")[:100];row=db().scalar(select(CloudPurchaseDraft).where(CloudPurchaseDraft.id==row_id,CloudPurchaseDraft.company_id==g.web_user.company_id).with_for_update())
        if not row:abort(404)
        if row.branch_id not in branch_ids(g.web_user):abort(403)
        if row.status!="DRAFT":return redirect(url_for("purchase_detail_v4",row_id=row.id))
        if db().scalar(select(PurchasePostRequest.id).where(PurchasePostRequest.purchase_id==row.id)):return redirect(url_for("purchase_detail_v4",row_id=row.id))
        warehouse=db().scalar(select(Warehouse).where(Warehouse.id==row.warehouse_id,Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==row.branch_id,Warehouse.is_active.is_(True)).with_for_update()) if row.warehouse_id else None
        if not warehouse:abort(422,"The purchase receiving warehouse is unavailable")
        ven=vendor(gid=row.vendor_global_id,lock=True,active=True);lines=db().scalars(select(CloudPurchaseDraftLine).where(CloudPurchaseDraftLine.purchase_id==row.id).order_by(CloudPurchaseDraftLine.product_global_id).with_for_update()).all();now=now_utc();projected=[]
        for line in lines:
            product=db().scalar(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.product_type=="PRODUCT",MasterProjection.global_id==line.product_global_id).with_for_update())
            if not product:abort(422,"Purchase contains a non-inventory item")
            old=str((product.attributes or {}).get("purchase_price",0));a=dict(product.attributes or {});a["purchase_price"]=str(line.purchase_rate);product.attributes=a;product.updated_at_utc=now
            received=Decimal(str(line.quantity))+Decimal(str(line.foc_quantity or 0))
            db().add(StockMovement(company_id=g.web_user.company_id,branch_id=row.branch_id,warehouse_id=warehouse.id,event_id=row.global_id,product_global_id=line.product_global_id,movement_type="PURCHASE",quantity_delta=received,occurred_at_utc=now,metadata_json={"purchase_number":row.purchase_number,"purchase_rate":str(line.purchase_rate),"paid_quantity":str(line.quantity),"foc_quantity":str(line.foc_quantity or 0),"received_quantity":str(received),"sale_price":str(line.sale_price or 0),"discount_amount":str(line.discount_amount or 0),"vendor_global_id":ven.global_id,"warehouse_id":warehouse.id,"warehouse_name":warehouse.name}));data={"product_name":line.product_name,"quantity":str(line.quantity),"foc_quantity":str(line.foc_quantity or 0),"received_quantity":str(received),"purchase_rate":str(line.purchase_rate),"sale_price":str(line.sale_price or 0),"discount_amount":str(line.discount_amount or 0),"line_amount":str(line.line_amount)};projected.append(data);db().add(FinancialLine(company_id=g.web_user.company_id,parent_type="PURCHASE",parent_global_id=row.global_id,line_global_id=str(uuid.uuid4()),product_global_id=line.product_global_id,quantity=line.quantity,amount=line.line_amount,data=data));audit("PURCHASE_PRICE_UPDATED",row,row.branch_id,{"product_global_id":line.product_global_id,"from":old,"to":str(line.purchase_rate)})
        db().add(VendorLedgerEntry(company_id=g.web_user.company_id,branch_id=row.branch_id,vendor_global_id=ven.global_id,entry_type="PURCHASE",reference=row.purchase_number,description="Posted purchase bill",debit=0,credit=row.grand_total,payment_method="",notes=row.notes,occurred_at_utc=now,created_at_utc=now,created_by_user_id=g.web_user.id))
        if row.amount_paid:
            paid_entry=VendorLedgerEntry(company_id=g.web_user.company_id,branch_id=row.branch_id,vendor_global_id=ven.global_id,entry_type="PAYMENT_MADE",reference=row.purchase_number+"-PAID",description="Payment with purchase",debit=row.amount_paid,credit=0,payment_method=row.payment_method,notes=row.notes,occurred_at_utc=now,created_at_utc=now,created_by_user_id=g.web_user.id)
            db().add(paid_entry);db().flush();db().add(VendorPaymentAllocation(company_id=g.web_user.company_id,purchase_id=row.id,payment_entry_id=paid_entry.id,amount=row.amount_paid))
            if is_cash(row.payment_method) and not record_cash(db(),g.web_user,row.branch_id,"CASH_OUT",row.amount_paid,"PURCHASE_PAYMENT",paid_entry.id,"Cash payment with purchase",session_id=browser_session.get("active_pos_session_id")):
                db().rollback();abort(409,"A current open POS Session for this branch is required for a Cash purchase payment")
        status="PAID" if cash(row.amount_paid)==cash(row.grand_total) else "PARTIALLY_PAID" if row.amount_paid else "POSTED";db().add(FinancialProjection(company_id=g.web_user.company_id,branch_id=row.branch_id,entity_type="PURCHASE",global_id=row.global_id,status=status,document_number=row.purchase_number,amount=row.grand_total,projection={"vendor_global_id":ven.global_id,"vendor_name":ven.name,"supplier_reference":row.supplier_reference,"subtotal":str(row.subtotal),"discount":str(row.discount),"amount_paid":str(row.amount_paid),"amount_payable":str(cash(row.grand_total)-cash(row.amount_paid)),"payment_method":row.payment_method,"lines":projected},updated_at_utc=now));row.status=status;row.posted_at_utc=now;row.posted_by_user_id=g.web_user.id;db().add(PurchasePostRequest(company_id=g.web_user.company_id,purchase_id=row.id,idempotency_key=key,created_at_utc=now));audit("PURCHASE_POSTED",row,row.branch_id,{"total":str(row.grand_total)});db().commit();return redirect(url_for("purchase_detail_v4",row_id=row.id))

    @app.get("/outstanding-vendors")
    @login_required
    def outstanding_vendors():
        ids=branch_ids(g.web_user);selected=request.args.get("branch_id",type=int)
        if selected and selected not in ids:abort(403)
        if selected:ids=[selected]
        ledger=select(VendorLedgerEntry.vendor_global_id,func.sum(VendorLedgerEntry.credit-VendorLedgerEntry.debit).label("outstanding"),func.max(VendorLedgerEntry.occurred_at_utc).label("last")).where(VendorLedgerEntry.company_id==g.web_user.company_id,VendorLedgerEntry.branch_id.in_(ids)).group_by(VendorLedgerEntry.vendor_global_id).subquery();f=[MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="VENDOR",ledger.c.outstanding>0];q=request.args.get("q","")
        if q:f.append(or_(MasterProjection.name.ilike("%"+q+"%"),MasterProjection.attributes["phone"].as_string().ilike("%"+q+"%")))
        stmt=select(MasterProjection,ledger.c.outstanding,ledger.c.last).join(ledger,ledger.c.vendor_global_id==MasterProjection.global_id).where(*f)
        if request.args.get("format")=="csv":
            out=io.StringIO();writer=csv.writer(out);writer.writerow(["Vendor","Mobile","Current Payable","Last Ledger Activity"])
            for vendor,outstanding,last in db().execute(stmt.order_by(ledger.c.outstanding.desc())):
                last_display=display_datetime(last,"Asia/Karachi").replace(", "," - ") if last else ""
                values=[vendor.name,(vendor.attributes or {}).get("phone",""),outstanding,last_display];writer.writerow(["'"+str(v) if str(v).startswith(("=","+","-","@")) else v for v in values])
            return Response("\ufeff"+out.getvalue(),mimetype="text/csv",headers={"Content-Disposition":'attachment; filename="vendor-payables.csv"'})
        total=int(db().scalar(select(func.count()).select_from(stmt.subquery())) or 0);total_amount=db().scalar(select(func.coalesce(func.sum(ledger.c.outstanding),0)).select_from(MasterProjection).join(ledger,ledger.c.vendor_global_id==MasterProjection.global_id).where(*f)) or 0;page=max(1,request.args.get("page",1,type=int));per=request.args.get("per_page",25,type=int);per=per if per in {25,50,100} else 25;pages=max(1,(total+per-1)//per);page=min(page,pages);rows=db().execute(stmt.order_by(ledger.c.outstanding.desc(),MasterProjection.id).limit(per).offset((page-1)*per)).all();result={"rows":rows,"page":page,"pages":pages,"total":total,"per_page":per,"first":((page-1)*per+1 if total else 0),"last":min(page*per,total)};return render_template("outstanding_vendors.html",result=result,total=total_amount)
