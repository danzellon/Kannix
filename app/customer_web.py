"""Cloud-only customer master, Udhar ledger, payments, statements and outstanding view."""

import csv
import io
import uuid
from datetime import datetime, time, timezone
from decimal import Decimal

from flask import Response, abort, flash, g, jsonify, redirect, render_template, request, session as browser_session, url_for
from sqlalchemy import case, func, or_, select

from .customer_credit import CreditValidationError, ledger_balance, money, post_payment
from .customer_metrics import metrics_for_customers
from .payment_methods import configured,is_cash
from .cash_session_service import record as record_cash,resolve_open_session
from .models import (Branch, CustomerLedgerEntry, InventoryAudit, MasterProjection, SaleReceivableAllocation, SecurityAudit, Voucher, VoucherType, now_utc)

WRITE_ROLES={"OWNER","ADMIN","MANAGER"}; ADMIN_ROLES={"OWNER","ADMIN"}


def register_customer_routes(app, db, login_required, branch_ids, page_result):
    def branches():
        ids=branch_ids(g.web_user)
        return db().scalars(select(Branch).where(Branch.company_id==g.web_user.company_id,
            Branch.id.in_(ids)).order_by(Branch.name,Branch.id)).all()
    def writable():
        if g.web_user.role not in WRITE_ROLES:abort(403)
    def customer(row_id,lock=False,active=False):
        stmt=select(MasterProjection).where(MasterProjection.id==row_id,
            MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="CUSTOMER")
        if active:stmt=stmt.where(MasterProjection.is_active.is_(True))
        row=db().scalar(stmt.with_for_update() if lock else stmt)
        if not row:abort(404)
        return row
    def audit(action,row,branch_id=None,details=None):
        db().add(InventoryAudit(company_id=g.web_user.company_id,branch_id=branch_id,user_id=g.web_user.id,
            action=action,entity_type="CUSTOMER",entity_global_id=row.global_id,details=details or {},created_at_utc=now_utc()))
        db().add(SecurityAudit(company_id=g.web_user.company_id,branch_id=branch_id,user_id=g.web_user.id,
            username=g.web_user.username,action=action,module="CUSTOMER",entity_type="CUSTOMER",
            entity_reference=row.name,details=details or {},created_at_utc=now_utc()))
    def form_attributes(existing=None):
        old=dict(existing or {})
        name=request.form.get("name","").strip()[:250]
        mobile=request.form.get("mobile","").strip()[:40]
        if not name or not mobile:raise CreditValidationError("Customer name and mobile number are required")
        limit=money(request.form.get("credit_limit",0),"credit limit")
        if limit<0:raise CreditValidationError("Credit limit cannot be negative")
        old.update(customer_code=request.form.get("customer_code","").strip()[:80],mobile=mobile,contact=mobile,
            phone=mobile,alternate_phone=request.form.get("alternate_phone","").strip()[:40],
            email=request.form.get("email","").strip()[:254],address=request.form.get("address","").strip()[:500],
            city=request.form.get("city","").strip()[:100],notes=request.form.get("notes","").strip()[:1000],
            credit_limit=str(limit))
        old.pop("outstanding",None)
        return name,old

    @app.get("/customers",endpoint="customers_page")
    @login_required
    def customers_page_v3():
        filters=[MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="CUSTOMER"]
        q=request.args.get("q","").strip()[:120];status=request.args.get("active","")
        if q:
            match="%"+q+"%";filters.append(or_(MasterProjection.name.ilike(match),
                MasterProjection.global_id.ilike(match),MasterProjection.attributes["mobile"].as_string().ilike(match),
                MasterProjection.attributes["phone"].as_string().ilike(match),
                MasterProjection.attributes["customer_code"].as_string().ilike(match)))
        if status=="active":filters.append(MasterProjection.is_active.is_(True))
        elif status=="archived":filters.append(MasterProjection.is_active.is_(False))
        stmt=select(MasterProjection).where(*filters).order_by(MasterProjection.name,MasterProjection.id)
        result=page_result(db(),stmt,select(func.count()).select_from(MasterProjection).where(*filters))
        customer_ids=[row.global_id for row in result["rows"]]
        balances={row.global_id:Decimal(str(row.balance or 0)) for row in db().execute(select(
            CustomerLedgerEntry.customer_global_id.label("global_id"),
            (func.coalesce(func.sum(CustomerLedgerEntry.debit),0)-func.coalesce(func.sum(CustomerLedgerEntry.credit),0)).label("balance")
        ).where(CustomerLedgerEntry.company_id==g.web_user.company_id,
            CustomerLedgerEntry.customer_global_id.in_(customer_ids)).group_by(CustomerLedgerEntry.customer_global_id))} if customer_ids else {}
        metrics=metrics_for_customers(db(),g.web_user.company_id,branch_ids(g.web_user),customer_ids)
        return render_template("customers.html",result=result,balances=balances,metrics=metrics,can_write=g.web_user.role in WRITE_ROLES,can_archive=g.web_user.role in ADMIN_ROLES)

    @app.route("/customers/new",methods=["GET","POST"])
    @login_required
    def customer_create():
        writable();allowed=branches()
        return_to=request.values.get("return_to","")
        if not return_to.startswith("/") or return_to.startswith("//"):return_to=""
        if request.method=="GET":return render_template("customer_form.html",customer=None,branches=allowed,return_to=return_to)
        try:
            name,attrs=form_attributes();branch_id=int(request.form.get("branch_id"))
            if branch_id not in {b.id for b in allowed}:raise PermissionError("Branch is not permitted")
            if not attrs["customer_code"]:attrs["customer_code"]="CUS-"+uuid.uuid4().hex[:8].upper()
            attrs["created_at"]=now_utc().isoformat()
            row=MasterProjection(company_id=g.web_user.company_id,branch_id=branch_id,entity_type="CUSTOMER",
                global_id=str(uuid.uuid4()),name=name,attributes=attrs,is_active=True,updated_at_utc=now_utc())
            db().add(row);db().flush();audit("CUSTOMER_CREATED",row,branch_id,{"customer_code":attrs["customer_code"]})
            opening=money(request.form.get("opening_balance",0),"opening balance")
            if opening<0:raise CreditValidationError("Opening balance cannot be negative")
            if opening:
                db().add(CustomerLedgerEntry(company_id=g.web_user.company_id,branch_id=branch_id,
                    customer_global_id=row.global_id,entry_type="OPENING_BALANCE",reference="OPENING-"+row.global_id,
                    description="Opening Udhar balance",debit=opening,credit=0,payment_method="",notes="",
                    occurred_at_utc=now_utc(),created_at_utc=now_utc(),created_by_user_id=g.web_user.id))
                audit("CUSTOMER_OPENING_BALANCE_CREATED",row,branch_id,{"amount":str(opening)})
            db().commit()
            if return_to:
                separator="&" if "?" in return_to else "?"
                return redirect(f"{return_to}{separator}customer_global_id={row.global_id}")
            return redirect(url_for("customer_detail",row_id=row.id))
        except PermissionError as exc:db().rollback();abort(403,str(exc))
        except (CreditValidationError,ValueError) as exc:
            db().rollback();flash(str(exc),"error");return render_template("customer_form.html",customer=None,branches=allowed,return_to=return_to),422

    @app.post("/api/pos/customers",endpoint="pos_customer_create")
    @login_required
    def pos_customer_create():
        writable();payload=request.get_json(silent=True) or {};allowed=branches()
        try:
            name=str(payload.get("name","")).strip()[:250];mobile=str(payload.get("mobile","")).strip()[:40]
            if not name or not mobile:raise CreditValidationError("Customer name and mobile number are required")
            branch_id=int(payload.get("branch_id",0))
            if branch_id not in {b.id for b in allowed}:raise PermissionError("Branch is not permitted")
            code=str(payload.get("customer_code","")).strip()[:80] or "CUS-"+uuid.uuid4().hex[:8].upper()
            attrs={"customer_code":code,"mobile":mobile,"contact":mobile,"phone":mobile,
                "alternate_phone":"","email":str(payload.get("email","")).strip()[:254],"address":"",
                "city":"","notes":"","credit_limit":"0","created_at":now_utc().isoformat()}
            row=MasterProjection(company_id=g.web_user.company_id,branch_id=branch_id,entity_type="CUSTOMER",
                global_id=str(uuid.uuid4()),name=name,attributes=attrs,is_active=True,updated_at_utc=now_utc())
            db().add(row);db().flush();audit("CUSTOMER_CREATED",row,branch_id,{"customer_code":code,"source":"POS_QUICK_ADD"});db().commit()
            return jsonify(global_id=row.global_id,name=row.name,contact=mobile,mobile=mobile,email=attrs["email"],
                customer_code=code,outstanding=0,credit_limit=0),201
        except PermissionError as exc:db().rollback();return jsonify(error=str(exc)),403
        except (CreditValidationError,ValueError) as exc:db().rollback();return jsonify(error=str(exc)),422

    @app.route("/customers/<int:row_id>/edit",methods=["GET","POST"])
    @login_required
    def customer_edit(row_id):
        writable();row=customer(row_id,lock=request.method=="POST");allowed=branches()
        if request.method=="GET":return render_template("customer_form.html",customer=row,branches=allowed)
        try:
            before={"name":row.name,"attributes":dict(row.attributes or {})};name,attrs=form_attributes(row.attributes);attrs["created_at"]=(row.attributes or {}).get("created_at",row.updated_at_utc.isoformat())
            old_limit=str((row.attributes or {}).get("credit_limit",0));row.name=name;row.attributes=attrs;row.updated_at_utc=now_utc()
            audit("CUSTOMER_EDITED",row,details={"before":before,"after":{"name":name,"attributes":attrs}})
            if old_limit!=attrs["credit_limit"]:audit("CUSTOMER_CREDIT_LIMIT_CHANGED",row,details={"from":old_limit,"to":attrs["credit_limit"]})
            db().commit();return redirect(url_for("customer_detail",row_id=row.id))
        except CreditValidationError as exc:db().rollback();flash(str(exc),"error");return render_template("customer_form.html",customer=row,branches=allowed),422

    @app.post("/customers/<int:row_id>/toggle")
    @login_required
    def customer_toggle(row_id):
        if g.web_user.role not in ADMIN_ROLES:
            abort(403)
        row=customer(row_id,lock=True)
        if row.is_active:
            balance=ledger_balance(db(),g.web_user.company_id,row.global_id)
            if balance != Decimal("0"):
                db().rollback()
                flash("Cannot archive customer: outstanding or advance balance must be zero.","error")
                return redirect(url_for("customer_detail",row_id=row.id))
        row.is_active=not row.is_active
        row.updated_at_utc=now_utc()
        audit("CUSTOMER_REACTIVATED" if row.is_active else "CUSTOMER_ARCHIVED",row)
        db().commit()
        return redirect(url_for("customer_detail",row_id=row.id))

    def ledger_filters(row):
        filters=[CustomerLedgerEntry.company_id==g.web_user.company_id,
            CustomerLedgerEntry.customer_global_id==row.global_id,
            CustomerLedgerEntry.branch_id.in_(branch_ids(g.web_user))]
        branch=request.args.get("branch_id",type=int);kind=request.args.get("entry_type","").strip()[:40]
        if branch:
            if branch not in branch_ids(g.web_user):abort(403)
            filters.append(CustomerLedgerEntry.branch_id==branch)
        if kind:filters.append(CustomerLedgerEntry.entry_type==kind)
        for key,lower in (("date_from",True),("date_to",False)):
            raw=request.args.get(key,"")
            if raw:
                try:day=datetime.fromisoformat(raw).date()
                except ValueError:abort(422,"Invalid date")
                value=datetime.combine(day,time.min if lower else time.max,tzinfo=timezone.utc)
                filters.append(CustomerLedgerEntry.occurred_at_utc>=value if lower else CustomerLedgerEntry.occurred_at_utc<=value)
        return filters

    @app.get("/customers/<int:row_id>")
    @login_required
    def customer_detail(row_id):
        row=customer(row_id);filters=ledger_filters(row)
        stmt=select(CustomerLedgerEntry).where(*filters).order_by(CustomerLedgerEntry.occurred_at_utc.desc(),CustomerLedgerEntry.id.desc())
        result=page_result(db(),stmt,select(func.count()).select_from(CustomerLedgerEntry).where(*filters))
        running={}
        for entry in result["rows"]:
            debit_sum,credit_sum=db().execute(select(func.coalesce(func.sum(CustomerLedgerEntry.debit),0),
                func.coalesce(func.sum(CustomerLedgerEntry.credit),0)).where(
                CustomerLedgerEntry.company_id==g.web_user.company_id,
                CustomerLedgerEntry.customer_global_id==row.global_id,
                CustomerLedgerEntry.branch_id.in_(branch_ids(g.web_user)),
                or_(CustomerLedgerEntry.occurred_at_utc<entry.occurred_at_utc,
                    (CustomerLedgerEntry.occurred_at_utc==entry.occurred_at_utc)&(CustomerLedgerEntry.id<=entry.id)))).one()
            running[entry.id]=money(debit_sum)-money(credit_sum)
        visible=ledger_balance(db(),g.web_user.company_id,row.global_id,branch_ids(g.web_user))
        company_balance=ledger_balance(db(),g.web_user.company_id,row.global_id)
        credit_sales,payments_received,payment_reversals=db().execute(select(
            func.coalesce(func.sum(case((CustomerLedgerEntry.entry_type=="CREDIT_SALE",CustomerLedgerEntry.debit),else_=0)),0),
            func.coalesce(func.sum(case((CustomerLedgerEntry.entry_type=="PAYMENT_RECEIVED",CustomerLedgerEntry.credit),else_=0)),0),
            func.coalesce(func.sum(case((CustomerLedgerEntry.entry_type=="PAYMENT_REVERSAL",CustomerLedgerEntry.debit),else_=0)),0),
        ).where(CustomerLedgerEntry.company_id==g.web_user.company_id,
            CustomerLedgerEntry.customer_global_id==row.global_id)).one()
        limit=money((row.attributes or {}).get("credit_limit",0),"credit limit")
        customer_metrics=metrics_for_customers(db(),g.web_user.company_id,branch_ids(g.web_user),[row.global_id])[row.global_id]
        vouchers=db().execute(select(Voucher,VoucherType.name).join(VoucherType,Voucher.voucher_type_id==VoucherType.id).where(Voucher.company_id==g.web_user.company_id,Voucher.customer_global_id==row.global_id).order_by(Voucher.created_at_utc.desc()).limit(50)).all()
        return render_template("customer_detail.html",customer=row,result=result,running=running,branches=branches(),vouchers=vouchers,payment_methods=configured(db(),g.web_user.company_id),today=now_utc().date().isoformat(),
            outstanding=company_balance,visible_outstanding=visible,total_credit_sales=credit_sales,
            customer_metrics=customer_metrics,
            payments_received=max(Decimal("0"),money(payments_received)-money(payment_reversals)),
            credit_limit=limit,available=max(Decimal("0"),limit-company_balance) if limit else None,
            can_write=g.web_user.role in WRITE_ROLES,can_archive=g.web_user.role in ADMIN_ROLES,can_reverse=g.web_user.role in ADMIN_ROLES)

    @app.post("/customers/<int:row_id>/payments")
    @login_required
    def customer_payment(row_id):
        writable();row=customer(row_id)
        try:
            entry,duplicate=post_payment(db(),g.web_user,branch_ids(g.web_user),row.global_id,request.form)
            if not duplicate:
                if is_cash(entry.payment_method):
                    try:drawer=resolve_open_session(db(),g.web_user,entry.branch_id,(browser_session.get("active_pos_session_id"),))
                    except ValueError as exc:raise CreditValidationError(str(exc))
                    if not drawer or not record_cash(db(),g.web_user,entry.branch_id,"CASH_IN",entry.credit,"CUSTOMER_PAYMENT",entry.id,"Customer payment received",session_id=drawer.id):
                        raise CreditValidationError("A current open POS Session for this branch is required for a Cash customer payment")
                audit("CUSTOMER_PAYMENT_RECEIVED",row,entry.branch_id,{"amount":str(entry.credit),"reference":entry.reference})
                db().commit()
            flash("Payment already recorded." if duplicate else "Payment received.","success")
            return redirect(url_for("customer_payment_receipt",row_id=row.id,entry_id=entry.id))
        except PermissionError as exc:db().rollback();abort(403,str(exc))
        except CreditValidationError as exc:db().rollback();flash(str(exc),"error");return redirect(url_for("customer_detail",row_id=row.id))

    @app.get("/customers/<int:row_id>/payments/<int:entry_id>/receipt")
    @login_required
    def customer_payment_receipt(row_id,entry_id):
        row=customer(row_id)
        entry=db().scalar(select(CustomerLedgerEntry).where(
            CustomerLedgerEntry.id==entry_id,CustomerLedgerEntry.company_id==g.web_user.company_id,
            CustomerLedgerEntry.customer_global_id==row.global_id,
            CustomerLedgerEntry.branch_id.in_(branch_ids(g.web_user)),
            CustomerLedgerEntry.entry_type=="PAYMENT_RECEIVED"))
        if not entry:abort(404)
        debit,credit=db().execute(select(func.coalesce(func.sum(CustomerLedgerEntry.debit),0),
            func.coalesce(func.sum(CustomerLedgerEntry.credit),0)).where(
            CustomerLedgerEntry.company_id==g.web_user.company_id,
            CustomerLedgerEntry.customer_global_id==row.global_id,
            or_(CustomerLedgerEntry.occurred_at_utc<entry.occurred_at_utc,
                (CustomerLedgerEntry.occurred_at_utc==entry.occurred_at_utc)&(CustomerLedgerEntry.id<=entry.id)))).one()
        return render_template("customer_payment_receipt.html",customer=row,entry=entry,
            branch=db().get(Branch,entry.branch_id),balance_after=max(Decimal("0"),money(debit)-money(credit)))

    @app.post("/customers/<int:row_id>/ledger/<int:entry_id>/reverse")
    @login_required
    def customer_payment_reverse(row_id,entry_id):
        if g.web_user.role not in ADMIN_ROLES:abort(403)
        row=customer(row_id,lock=True)
        if not row.is_active:abort(409,"Reactivate customer before reversing a payment")
        reason=request.form.get("reason","").strip()[:500]
        if not reason:abort(422,"Reversal reason is required")
        original=db().scalar(select(CustomerLedgerEntry).where(CustomerLedgerEntry.id==entry_id,
            CustomerLedgerEntry.company_id==g.web_user.company_id,CustomerLedgerEntry.customer_global_id==row.global_id,
            CustomerLedgerEntry.entry_type=="PAYMENT_RECEIVED").with_for_update())
        if not original:abort(404)
        if db().scalar(select(CustomerLedgerEntry.id).where(CustomerLedgerEntry.reversal_of_id==original.id)):abort(422,"Payment is already reversed")
        reversal=CustomerLedgerEntry(company_id=g.web_user.company_id,branch_id=original.branch_id,
            customer_global_id=row.global_id,entry_type="PAYMENT_REVERSAL",reference="REV-"+uuid.uuid4().hex[:12].upper(),
            description="Payment reversal: "+original.reference,debit=original.credit,credit=0,
            payment_method=original.payment_method,notes=reason,occurred_at_utc=now_utc(),created_at_utc=now_utc(),
            created_by_user_id=g.web_user.id,reversal_of_id=original.id)
        if is_cash(original.payment_method) and not record_cash(db(),g.web_user,original.branch_id,"CUSTOMER_PAYMENT_REVERSAL",original.credit,"CUSTOMER_PAYMENT_REVERSAL",original.id,"Cash returned for reversed customer payment",session_id=browser_session.get("active_pos_session_id")):
            db().rollback();abort(409,"A current open POS Session for this branch is required to reverse a Cash customer payment")
        db().add(reversal);db().flush()
        applied=db().scalars(select(SaleReceivableAllocation).where(SaleReceivableAllocation.company_id==g.web_user.company_id,SaleReceivableAllocation.ledger_entry_id==original.id,SaleReceivableAllocation.allocation_type=="PAYMENT").with_for_update()).all()
        for fact in applied:
            db().add(SaleReceivableAllocation(company_id=g.web_user.company_id,sale_id=fact.sale_id,customer_global_id=fact.customer_global_id,allocation_type="PAYMENT_REVERSAL",amount=fact.amount,ledger_entry_id=reversal.id,reference=reversal.reference,created_at_utc=now_utc()))
        audit("CUSTOMER_PAYMENT_REVERSED",row,original.branch_id,
            {"original_reference":original.reference,"reason":reason});db().commit()
        return redirect(url_for("customer_detail",row_id=row.id))

    @app.get("/customers/<int:row_id>/statement")
    @login_required
    def customer_statement(row_id):
        row=customer(row_id);filters=ledger_filters(row)
        opening=Decimal("0");raw_from=request.args.get("date_from","")
        if raw_from:
            day=datetime.fromisoformat(raw_from).date();cutoff=datetime.combine(day,time.min,tzinfo=timezone.utc)
            prior=[CustomerLedgerEntry.company_id==g.web_user.company_id,
                CustomerLedgerEntry.customer_global_id==row.global_id,
                CustomerLedgerEntry.branch_id.in_(branch_ids(g.web_user)),CustomerLedgerEntry.occurred_at_utc<cutoff]
            selected_branch=request.args.get("branch_id",type=int)
            if selected_branch:prior.append(CustomerLedgerEntry.branch_id==selected_branch)
            debit_sum,credit_sum=db().execute(select(func.coalesce(func.sum(CustomerLedgerEntry.debit),0),
                func.coalesce(func.sum(CustomerLedgerEntry.credit),0)).where(*prior)).one()
            opening=money(debit_sum)-money(credit_sum)
        entries=db().scalars(select(CustomerLedgerEntry).where(*filters).order_by(
            CustomerLedgerEntry.occurred_at_utc,CustomerLedgerEntry.id)).all()
        balance=opening;rows=[]
        for entry in entries:
            balance+=money(entry.debit)-money(entry.credit);rows.append((entry,balance))
        return render_template("customer_statement.html",customer=row,rows=rows,opening=opening,closing=balance,branches=branches())

    @app.get("/customers/<int:row_id>/statement.csv")
    @login_required
    def customer_statement_csv(row_id):
        row=customer(row_id);opening=Decimal("0");raw_from=request.args.get("date_from","")
        if raw_from:
            day=datetime.fromisoformat(raw_from).date();cutoff=datetime.combine(day,time.min,tzinfo=timezone.utc);prior=[CustomerLedgerEntry.company_id==g.web_user.company_id,CustomerLedgerEntry.customer_global_id==row.global_id,CustomerLedgerEntry.branch_id.in_(branch_ids(g.web_user)),CustomerLedgerEntry.occurred_at_utc<cutoff];selected_branch=request.args.get("branch_id",type=int)
            if selected_branch:prior.append(CustomerLedgerEntry.branch_id==selected_branch)
            debit_sum,credit_sum=db().execute(select(func.coalesce(func.sum(CustomerLedgerEntry.debit),0),func.coalesce(func.sum(CustomerLedgerEntry.credit),0)).where(*prior)).one();opening=money(debit_sum)-money(credit_sum)
        entries=db().scalars(select(CustomerLedgerEntry).where(*ledger_filters(row)).order_by(
            CustomerLedgerEntry.occurred_at_utc,CustomerLedgerEntry.id)).all();out=io.StringIO();writer=csv.writer(out)
        writer.writerow(["Date","Reference","Description","Debit","Credit","Balance"]);balance=opening
        if raw_from:writer.writerow([raw_from,"OPENING","Opening balance before selected period","","",opening])
        for entry in entries:
            balance+=money(entry.debit)-money(entry.credit);writer.writerow([entry.occurred_at_utc.strftime("%d/%m/%Y %H:%M"),entry.reference,
                entry.description,entry.debit,entry.credit,balance])
        return Response(out.getvalue(),mimetype="text/csv",headers={"Content-Disposition":f'attachment; filename="{row.global_id}-statement.csv"'})

    @app.get("/outstanding-credit")
    @login_required
    def outstanding_customers():
        ids=branch_ids(g.web_user)
        selected=request.args.get("branch_id",type=int)
        if selected and selected not in ids:abort(403)
        if selected:ids=[selected]
        ledger=select(CustomerLedgerEntry.customer_global_id,
            func.sum(CustomerLedgerEntry.debit-CustomerLedgerEntry.credit).label("outstanding"),
            func.max(CustomerLedgerEntry.occurred_at_utc).label("last_activity")).where(
            CustomerLedgerEntry.company_id==g.web_user.company_id,
            CustomerLedgerEntry.branch_id.in_(ids)).group_by(CustomerLedgerEntry.customer_global_id).subquery()
        filters=[MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="CUSTOMER",ledger.c.outstanding>0]
        q=request.args.get("q","").strip()[:120]
        if q:
            match="%"+q+"%";filters.append(or_(MasterProjection.name.ilike(match),MasterProjection.attributes["mobile"].as_string().ilike(match),MasterProjection.attributes["customer_code"].as_string().ilike(match)))
        stmt=select(MasterProjection,ledger.c.outstanding,ledger.c.last_activity).join(ledger,ledger.c.customer_global_id==MasterProjection.global_id).where(*filters)
        if request.args.get("format")=="csv":
            out=io.StringIO();writer=csv.writer(out);writer.writerow(["Customer","Mobile","Credit Limit","Outstanding","Available Credit","Last Activity"])
            for customer,outstanding,last in db().execute(stmt.order_by(ledger.c.outstanding.desc())):
                attrs=customer.attributes or {};limit=money(attrs.get("credit_limit",0));values=[customer.name,attrs.get("mobile",attrs.get("contact","")),limit,outstanding,max(Decimal(0),limit-money(outstanding)) if limit else "No limit",last.strftime("%d/%m/%Y %H:%M") if last else "—"]
                writer.writerow(["'"+str(v) if str(v).startswith(("=","+","-","@")) else v for v in values])
            return Response("\ufeff"+out.getvalue(),mimetype="text/csv",headers={"Content-Disposition":'attachment; filename="customer-udhar.csv"'})
        total=int(db().scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        page=max(1,request.args.get("page",1,type=int));per=request.args.get("per_page",25,type=int);per=per if per in {25,50,100} else 25
        pages=max(1,(total+per-1)//per);page=min(page,pages);rows=db().execute(stmt.order_by(ledger.c.outstanding.desc(),MasterProjection.id).limit(per).offset((page-1)*per)).all()
        result={"rows":rows,"page":page,"pages":pages,"total":total,"per_page":per,"first":((page-1)*per+1 if total else 0),"last":min(page*per,total)}
        return render_template("outstanding_customers.html",result=result)
