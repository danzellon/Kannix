"""Tenant-scoped, immutable operational expenses built on FinancialProjection."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import uuid
from zoneinfo import ZoneInfo

from flask import abort, flash, g, redirect, render_template, request, session as browser_session, url_for
from sqlalchemy import func, or_, select

from .models import Branch, ExpenseCategory, FinancialProjection, MasterProjection, SaleDeliveryExpense, SecurityAudit, now_utc
from .cash_session_service import record as record_cash
from .payment_methods import configured,validate

MONEY = Decimal("0.01")


def register_expense_routes(app, db, login_required, branch_ids, page_result, has_permission):
    def allowed(right):
        if not has_permission(g.web_user, right):
            abort(403)

    def permitted_branches():
        return db().scalars(select(Branch).where(
            Branch.company_id == g.web_user.company_id,
            Branch.id.in_(branch_ids(g.web_user)),
            Branch.is_active.is_(True),
        ).order_by(Branch.name)).all()

    def scoped_expense(row_id):
        row = db().scalar(select(FinancialProjection).where(
            FinancialProjection.id == row_id,
            FinancialProjection.company_id == g.web_user.company_id,
            FinancialProjection.entity_type == "EXPENSE",
        ))
        if not row:
            abort(404)
        if row.branch_id not in branch_ids(g.web_user):
            abort(403)
        return row

    def audit(action, reference, branch_id, details=None):
        db().add(SecurityAudit(
            company_id=g.web_user.company_id, branch_id=branch_id, user_id=g.web_user.id,
            username=g.web_user.username, action=action, module="EXPENSE",
            entity_type="EXPENSE", entity_reference=reference,
            details=details or {}, created_at_utc=now_utc(),
        ))

    def categories(active_only=True):
        filters = [ExpenseCategory.company_id == g.web_user.company_id]
        if active_only:
            filters.append(ExpenseCategory.is_active.is_(True))
        return db().scalars(select(ExpenseCategory).where(*filters).order_by(ExpenseCategory.name)).all()

    def form_context(values=None, error=None):
        values = values or {}
        return dict(categories=categories(), branches=permitted_branches(), values=values,
                    payment_methods=[x["code"] for x in configured(db(),g.web_user.company_id)], error=error)

    def parse_money(value):
        try:
            amount = Decimal(str(value or "")).quantize(MONEY, rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError):
            return None
        return amount if amount > 0 else None

    @app.get("/expenses")
    @login_required
    def expenses_page():
        allowed("expenses.view")
        filters = [FinancialProjection.company_id == g.web_user.company_id,
                   FinancialProjection.entity_type == "EXPENSE",
                   FinancialProjection.branch_id.in_(branch_ids(g.web_user)),
                   or_(FinancialProjection.projection["source"].as_string().is_(None),
                       FinancialProjection.projection["source"].as_string() != "AUTOMATIC_DELIVERY_EXPENSE",
                       FinancialProjection.projection["payment_status"].as_string().in_(("PAID","OVERPAID")))]
        query = request.args.get("q", "").strip()[:120]
        branch_id = request.args.get("branch_id", type=int)
        if branch_id:
            if branch_id not in branch_ids(g.web_user):
                abort(403)
            filters.append(FinancialProjection.branch_id == branch_id)
        if query:
            match = "%" + query + "%"
            filters.append(or_(FinancialProjection.document_number.ilike(match),
                               FinancialProjection.projection["category"].as_string().ilike(match),
                               FinancialProjection.projection["description"].as_string().ilike(match),
                               FinancialProjection.projection["reference"].as_string().ilike(match)))
        result = page_result(db(), select(FinancialProjection).where(*filters).order_by(
            FinancialProjection.updated_at_utc.desc(), FinancialProjection.id.desc()),
            select(func.count()).select_from(FinancialProjection).where(*filters))
        delivery_filters=[
            SaleDeliveryExpense.company_id==g.web_user.company_id,
            FinancialProjection.branch_id.in_([branch_id] if branch_id else branch_ids(g.web_user)),
            FinancialProjection.status!="VOID",
            SaleDeliveryExpense.payment_status.in_(("UNPAID","PARTIAL")),
            SaleDeliveryExpense.outstanding_amount>0,
        ]
        try:delivery_page=max(1,int(request.args.get("delivery_page",1)))
        except (TypeError,ValueError):delivery_page=1
        delivery_per_page=25
        delivery_total=int(db().scalar(select(func.count()).select_from(SaleDeliveryExpense).join(
            FinancialProjection,FinancialProjection.id==SaleDeliveryExpense.sale_id).where(*delivery_filters)) or 0)
        delivery_pages=max(1,(delivery_total+delivery_per_page-1)//delivery_per_page);delivery_page=min(delivery_page,delivery_pages)
        unpaid_raw=db().execute(select(SaleDeliveryExpense,FinancialProjection).join(
            FinancialProjection,FinancialProjection.id==SaleDeliveryExpense.sale_id).where(
            *delivery_filters).order_by(SaleDeliveryExpense.created_at_utc,SaleDeliveryExpense.id).limit(
            delivery_per_page).offset((delivery_page-1)*delivery_per_page)).all()
        customer_ids={str((sale.projection or {}).get("customer_global_id") or "") for _,sale in unpaid_raw};customer_ids.discard("")
        customers={row.global_id:row for row in db().scalars(select(MasterProjection).where(
            MasterProjection.company_id==g.web_user.company_id,
            MasterProjection.entity_type=="CUSTOMER",
            MasterProjection.global_id.in_(customer_ids))).all()} if customer_ids else {}
        configured_zone=((g.get("company_settings").business or {}).get("timezone") if g.get("company_settings") else None) or "Asia/Karachi"
        try:zone=ZoneInfo(configured_zone)
        except Exception:zone=ZoneInfo("Asia/Karachi")
        today=datetime.now(zone).date();unpaid_deliveries=[]
        for obligation,sale in unpaid_raw:
            projection=sale.projection or {};customer=customers.get(str(projection.get("customer_global_id") or ""));created=obligation.created_at_utc
            if created.tzinfo is None:created=created.replace(tzinfo=timezone.utc)
            days=max(0,(today-created.astimezone(zone).date()).days);age="Today" if days==0 else "1 day" if days==1 else f"{days} days"
            unpaid_deliveries.append({"obligation":obligation,"sale":sale,"customer_name":customer.name if customer else projection.get("customer_name","Walk-in Customer"),"mobile":((customer.attributes or {}).get("mobile") or (customer.attributes or {}).get("contact") or "") if customer else projection.get("customer_phone","") or "","age":age})
        delivery_result={"rows":unpaid_deliveries,"page":delivery_page,"pages":delivery_pages,"total":delivery_total,
                         "per_page":delivery_per_page,"first":((delivery_page-1)*delivery_per_page+1 if delivery_total else 0),
                         "last":min(delivery_page*delivery_per_page,delivery_total)}
        return render_template("expenses.html", result=result, branches=permitted_branches(),
                               unpaid_deliveries=unpaid_deliveries,delivery_result=delivery_result,
                               can_create=has_permission(g.web_user, "expenses.create"),
                               can_void=has_permission(g.web_user, "expenses.void"))

    @app.route("/expenses/new", methods=["GET", "POST"])
    @login_required
    def expense_create():
        allowed("expenses.create")
        if request.method == "GET":
            correction = request.args.get("corrects", type=int)
            values = {}
            if correction:
                original = scoped_expense(correction)
                payload = original.projection or {}
                values = {"category_id": str(payload.get("category_id", "")),
                          "branch_id": str(original.branch_id), "date": str(payload.get("expense_date", "")),
                          "amount": str(original.amount), "payment_method": payload.get("payment_method", "CASH"),
                          "description": payload.get("description", ""), "reference": payload.get("reference", ""),
                          "corrects": str(original.id)}
            return render_template("expense_form.html", **form_context(values))

        values = {key: request.form.get(key, "").strip() for key in
                  ("category_id", "branch_id", "date", "amount", "payment_method", "description", "reference", "corrects")}
        category = db().get(ExpenseCategory, request.form.get("category_id", type=int))
        branch_id = request.form.get("branch_id", type=int)
        amount = parse_money(values["amount"])
        try:
            expense_date = datetime.fromisoformat(values["date"]).date()
        except ValueError:
            expense_date = None
        permitted = {b.id for b in permitted_branches()}
        if branch_id and branch_id not in permitted:
            abort(403)
        try:values["payment_method"]=validate(db(),g.web_user.company_id,values["payment_method"],False)
        except ValueError:return render_template("expense_form.html", **form_context(values, "Select an active payment method.")), 422
        if (not category or category.company_id != g.web_user.company_id or not category.is_active or
                branch_id not in permitted or not amount or not expense_date or
                not values["description"]):
            return render_template("expense_form.html", **form_context(values, "Complete all required fields with a valid amount, date, category and permitted branch.")), 422
        correction_of = None
        if values["corrects"]:
            correction_of = scoped_expense(int(values["corrects"]))
            if correction_of.status != "VOIDED":
                return render_template("expense_form.html", **form_context(values, "Void the original expense before recording its correction.")), 422
        reference = values["reference"][:100] or "EXP-" + datetime.now(timezone.utc).strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:8].upper()
        projection = {"source": "CLOUD_EXPENSE", "category_id": category.id, "category": category.name,
                      "expense_date": expense_date.isoformat(), "payment_method": values["payment_method"],
                      "description": values["description"][:1000], "reference": reference,
                      "created_by_cloud_user": g.web_user.display_name or g.web_user.username,
                      "created_at_utc": now_utc().isoformat()}
        if correction_of:
            projection["corrects_global_id"] = correction_of.global_id
        row = FinancialProjection(company_id=g.web_user.company_id, branch_id=branch_id, entity_type="EXPENSE",
                                  global_id=str(uuid.uuid4()), status="POSTED", document_number=reference,
                                  amount=amount, projection=projection, updated_at_utc=now_utc())
        db().add(row)
        if values["payment_method"]=="CASH" and not record_cash(db(),g.web_user,branch_id,"CASH_EXPENSE",amount,"EXPENSE",row.global_id,reference,session_id=browser_session.get("active_pos_session_id")):
            db().rollback();abort(409,"A current open POS Session for this branch is required for a Cash expense")
        audit("EXPENSE_CREATED", reference, branch_id, {"amount": str(amount), "category": category.name,
                                                          "correction_of": correction_of.global_id if correction_of else ""})
        db().commit()
        flash("Expense recorded.", "success")
        return redirect(url_for("expense_detail", row_id=row.id))

    @app.get("/expenses/<int:row_id>")
    @login_required
    def expense_detail(row_id):
        allowed("expenses.view")
        return render_template("expense_detail.html", row=scoped_expense(row_id),
                               can_void=has_permission(g.web_user, "expenses.void"))

    @app.post("/expenses/<int:row_id>/void")
    @login_required
    def expense_void(row_id):
        allowed("expenses.void")
        row = scoped_expense(row_id)
        reason = request.form.get("reason", "").strip()[:1000]
        payload = dict(row.projection or {})
        if payload.get("source") != "CLOUD_EXPENSE":
            abort(422, "Imported expenses are historical records and cannot be voided here.")
        if row.status != "POSTED" or not reason:
            flash("Only posted operational expenses with a reason can be voided.", "error")
            return redirect(url_for("expense_detail", row_id=row.id))
        now = now_utc()
        row.status = "VOIDED"
        row.projection = {**payload, "voided_at_utc": now.isoformat(), "voided_by_cloud_user": g.web_user.username,
                          "void_reason": reason}
        reversal = FinancialProjection(company_id=row.company_id, branch_id=row.branch_id, entity_type="EXPENSE_VOID",
                                       global_id=str(uuid.uuid4()), status="POSTED",
                                       document_number="VOID-" + row.document_number, amount=-Decimal(str(row.amount)),
                                       projection={"source": "CLOUD_EXPENSE_VOID", "voids_global_id": row.global_id,
                                                   "reason": reason, "expense_date": now.date().isoformat()}, updated_at_utc=now)
        db().add(reversal)
        audit("EXPENSE_VOIDED", row.document_number, row.branch_id, {"reason": reason, "amount": str(row.amount)})
        db().commit()
        flash("Expense voided. Its original record and an auditable reversal have been retained.", "success")
        return redirect(url_for("expense_detail", row_id=row.id))

    @app.route("/expenses/categories", methods=["GET", "POST"])
    @login_required
    def expense_categories():
        allowed("expenses.create")
        if request.method == "POST":
            name = request.form.get("name", "").strip()[:120]
            exists = db().scalar(select(ExpenseCategory.id).where(ExpenseCategory.company_id == g.web_user.company_id,
                                                                    func.lower(ExpenseCategory.name) == name.lower()))
            if not name or exists:
                flash("Enter a unique category name.", "error")
            else:
                db().add(ExpenseCategory(company_id=g.web_user.company_id, name=name,
                                         created_by_user_id=g.web_user.id, created_at_utc=now_utc()))
                audit("EXPENSE_CATEGORY_CREATED", name, None)
                db().commit()
                flash("Expense category created.", "success")
            return redirect(url_for("expense_categories"))
        return render_template("expense_categories.html", rows=categories(False))

    @app.post("/expenses/categories/<int:category_id>/toggle")
    @login_required
    def expense_category_toggle(category_id):
        allowed("expenses.create")
        category = db().get(ExpenseCategory, category_id)
        if not category or category.company_id != g.web_user.company_id:
            abort(404)
        category.is_active = not category.is_active
        audit("EXPENSE_CATEGORY_UPDATED", category.name, None, {"is_active": category.is_active})
        db().commit()
        return redirect(url_for("expense_categories"))
