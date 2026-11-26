"""Bounded, tenant/branch-scoped Phase 5 business analytics and exports."""
import csv, io, math, os
from openpyxl import Workbook
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from flask import Response, abort, g, has_request_context, render_template, request, stream_with_context
from sqlalchemy import Date, Numeric, and_, case, cast, func, literal_column, or_, select

from .models import (Branch, CloudPurchaseDraft, CloudPurchaseDraftLine, CloudUser, CustomerLedgerEntry, FinancialLine,
    FinancialProjection, MasterProjection, ReturnDocument, ReturnLine, SalePaymentAllocation, StockMovement, VendorLedgerEntry)
from .sale_payments import allocation_map
from .customer_metrics import metric_subqueries

SIZES={25,50,100}

def _display_quantity(value):
    rendered=format(Decimal(str(value or 0)),"f").rstrip("0").rstrip(".")
    return rendered or "0"

def _zone():
    configured=((g.get("company_settings").business or {}).get("timezone") if has_request_context() and g.get("company_settings") else None)
    try:return ZoneInfo(configured or os.environ.get("KAANIX_BUSINESS_TIMEZONE","Asia/Karachi"))
    except Exception:return ZoneInfo("Asia/Karachi")

def _period():
    zone=_zone();today=datetime.now(zone).date();kind=request.args.get("period","today")
    if kind not in {"today","yesterday","last7","week","month","last_month","year","custom"}:kind="today"
    starts={"today":today,"yesterday":today-timedelta(days=1),"last7":today-timedelta(days=6),
        "week":today-timedelta(days=today.weekday()),"month":today.replace(day=1),
        "year":today.replace(month=1,day=1)}
    if kind=="last_month":
        end=today.replace(day=1)-timedelta(days=1);start=end.replace(day=1)
    elif kind=="custom":
        try:start=date.fromisoformat(request.args.get("from",""));end=date.fromisoformat(request.args.get("to",""))
        except ValueError:abort(422,"Valid custom date range required")
    else:start=starts.get(kind,today);end=today if kind not in {"yesterday"} else start
    if start>end or (end-start).days>3660:abort(422,"Invalid date range")
    begin=datetime.combine(start,time.min,zone).astimezone(timezone.utc)
    finish=datetime.combine(end+timedelta(days=1),time.min,zone).astimezone(timezone.utc)
    return {"key":kind,"start":start,"end":end,"begin":begin,"finish":finish,
        "label":start.strftime("%d %b %Y") if start==end else f"{start:%d %b %Y} – {end:%d %b %Y}","timezone":str(zone)}

def _csv_value(value):
    text=str(value if value is not None else "")
    return "'"+text if text.startswith(("=","+","-","@")) else text

def _csv_response(name,headers,rows):
    stream=io.StringIO(newline="");writer=csv.writer(stream);writer.writerow(headers)
    for row in rows:writer.writerow([_csv_value(value) for value in row])
    response=Response("\ufeff"+stream.getvalue(),mimetype="text/csv")
    response.headers["Content-Disposition"]=f'attachment; filename="{name}.csv"';return response

def _stream_csv(name,headers,rows):
    def generate():
        out=io.StringIO(newline="");writer=csv.writer(out);writer.writerow(headers);yield "\ufeff"+out.getvalue()
        for row in rows:
            out.seek(0);out.truncate(0);writer.writerow([_csv_value(value) for value in row]);yield out.getvalue()
    response=Response(stream_with_context(generate()),mimetype="text/csv")
    response.headers["Content-Disposition"]=f'attachment; filename="{name}.csv"';return response

def register_analytics_routes(app,db,branch_ids,login_required):
    def can_view_cost():
        return bool(app.extensions["kaanix_has_permission"](g.web_user,"products.cost_price"))
    def redact_cost(headers, rows):
        if can_view_cost(): return headers,rows
        keep=[index for index,label in enumerate(headers) if not any(token in label.upper() for token in ("COST","PROFIT","MARGIN"))]
        return [headers[index] for index in keep],[[row[index] for index in keep] for row in rows]
    def redact_summary(summary):
        if can_view_cost(): return summary
        return {label:value for label,value in summary.items() if not any(token in label.upper() for token in ("COST","PROFIT","MARGIN","OPERATING RESULT"))}
    def branches():
        ids=branch_ids(g.web_user);return db().scalars(select(Branch).where(Branch.company_id==g.web_user.company_id,Branch.id.in_(ids)).order_by(Branch.name)).all()
    def scope(model,period=None):
        ids=branch_ids(g.web_user);chosen=request.args.get("branch_id",type=int)
        if chosen and chosen not in ids:abort(403)
        filters=[model.company_id==g.web_user.company_id,model.branch_id.in_([chosen] if chosen else ids)]
        if period:filters += [model.updated_at_utc>=period["begin"],model.updated_at_utc<period["finish"]]
        return filters,chosen
    def expense_scope(period):
        """Expense periods follow the recorded business date, not edit/import time.

        Legacy imported records without ``expense_date`` retain their historical
        updated-date behaviour as a compatibility fallback.
        """
        filters,_=scope(FinancialProjection,None)
        source=FinancialProjection.projection["source"].as_string()
        payment_status=FinancialProjection.projection["payment_status"].as_string()
        filters.append(or_(source.is_(None),source!="AUTOMATIC_DELIVERY_EXPENSE",payment_status.in_(("PAID","OVERPAID"))))
        stored=FinancialProjection.projection["expense_date"].as_string()
        if db().get_bind().dialect.name=="postgresql":
            # PostgreSQL requires both COALESCE arguments and comparison bounds
            # to share a date type.  SQLite's date() remains the portable test
            # implementation and returns ISO date text for its comparisons.
            recorded=func.coalesce(cast(stored,Date),cast(FinancialProjection.updated_at_utc,Date))
            start,end=period["start"],period["end"]
        else:
            recorded=func.coalesce(func.date(stored),func.date(FinancialProjection.updated_at_utc))
            start,end=period["start"].isoformat(),period["end"].isoformat()
        filters += [recorded>=start,recorded<=end]
        return filters
    def paging(total):
        size=request.args.get("per_page",25,type=int);size=size if size in SIZES else 25
        pages=max(1,math.ceil(total/size));page=min(max(1,request.args.get("page",1,type=int)),pages)
        return {"page":page,"pages":pages,"per_page":size,"total":total,"first":((page-1)*size+1 if total else 0),"last":min(page*size,total),"rows":[]}
    def render(title,kind,result,period,summary=None,columns=None,rows=None,note="",**extra):
        columns,rows=redact_cost(columns or [],rows or [])
        result["rows"]=rows
        selected=request.args.get("branch_id",type=int);branch_rows=branches()
        return render_template("analytics_report.html",title=title,kind=kind,result=result,period=period,
            summary=redact_summary(summary or {}),columns=columns,branches=branch_rows,selected_branch=selected,
            report_branch_name=next((b.name for b in branch_rows if b.id==selected),""),note=note,**extra)
    def line_cost_expr():
        stored=cast(FinancialLine.data["cost_amount"].as_string(),Numeric(18,2))
        unit=cast(FinancialLine.data["historical_unit_cost"].as_string(),Numeric(18,2))*FinancialLine.quantity
        legacy=cast(FinancialLine.data["purchase_rate"].as_string(),Numeric(18,2))*FinancialLine.quantity
        return func.coalesce(stored,unit,legacy)
    def sale_costs():
        cost=line_cost_expr()
        return select(FinancialLine.parent_global_id.label("gid"),func.sum(cost).label("cost"),
            func.sum(case((cost.is_(None),1),else_=0)).label("missing")).where(
            FinancialLine.company_id==g.web_user.company_id,FinancialLine.parent_type=="SALE").group_by(FinancialLine.parent_global_id).subquery()
    def return_filters(period=None):
        ids=branch_ids(g.web_user);chosen=request.args.get("branch_id",type=int);allowed=[chosen] if chosen else ids
        f=[ReturnDocument.company_id==g.web_user.company_id,ReturnDocument.return_type=="SALE_RETURN",ReturnDocument.status=="POSTED",ReturnDocument.branch_id.in_(allowed),ReturnDocument.policy_version=="PHASE3"]
        if period:f.extend([ReturnDocument.created_at_utc>=period["begin"],ReturnDocument.created_at_utc<period["finish"]])
        return f
    def return_values(period=None):
        f=return_filters(period)
        revenue,cost=db().execute(select(func.coalesce(func.sum(ReturnLine.line_amount),0),func.coalesce(func.sum(ReturnLine.returned_cost_amount),0)).join(ReturnDocument,ReturnDocument.id==ReturnLine.return_id).where(*f)).one()
        return Decimal(str(revenue or 0)),Decimal(str(cost or 0)),f
    def return_totals_by_sale(period=None,session=None):
        active=session or db();filters=return_filters(period)
        rows=active.execute(select(ReturnDocument.original_global_id,func.coalesce(func.sum(ReturnLine.line_amount),0),func.coalesce(func.sum(ReturnLine.returned_cost_amount),0)).join(ReturnLine,ReturnLine.return_id==ReturnDocument.id).where(*filters).group_by(ReturnDocument.original_global_id)).all()
        return {gid:(Decimal(str(revenue or 0)),Decimal(str(cost or 0))) for gid,revenue,cost in rows}
    def local_timestamp(value):
        if value is None:return ""
        if value.tzinfo is None:value=value.replace(tzinfo=timezone.utc)
        return value.astimezone(_zone()).strftime("%d/%m/%Y %H:%M")

    def dashboard_context():
        p=_period();filters,_=scope(FinancialProjection,p);sales=filters+[FinancialProjection.entity_type=="SALE",FinancialProjection.status!="VOID"]
        costs=sale_costs();revenue=func.coalesce(func.sum(FinancialProjection.amount),0)
        cogs=func.coalesce(func.sum(costs.c.cost),0);count=func.count(FinancialProjection.id)
        totals=db().execute(select(revenue,count,cogs,func.coalesce(func.sum(costs.c.missing),0)).select_from(FinancialProjection).outerjoin(
            costs,costs.c.gid==FinancialProjection.global_id).where(*sales)).one()
        returned_revenue,returned_cost,_=return_values(p)
        expenses=db().scalar(select(func.coalesce(func.sum(FinancialProjection.amount),0)).where(*expense_scope(p),FinancialProjection.entity_type=="EXPENSE",FinancialProjection.status!="VOIDED")) or 0
        purchases=db().scalar(select(func.coalesce(func.sum(FinancialProjection.amount),0)).where(*filters,FinancialProjection.entity_type=="PURCHASE")) or 0
        ids=branch_ids(g.web_user);chosen=request.args.get("branch_id",type=int)
        if chosen and chosen not in ids:abort(403)
        selected=[chosen] if chosen else ids
        credit=db().scalar(select(func.coalesce(func.sum(CustomerLedgerEntry.debit-CustomerLedgerEntry.credit),0)).where(CustomerLedgerEntry.company_id==g.web_user.company_id,CustomerLedgerEntry.branch_id.in_(selected))) or 0
        payable=db().scalar(select(func.coalesce(func.sum(VendorLedgerEntry.credit-VendorLedgerEntry.debit),0)).where(VendorLedgerEntry.company_id==g.web_user.company_id,VendorLedgerEntry.branch_id.in_(selected))) or 0
        stock=select(StockMovement.product_global_id,func.sum(StockMovement.quantity_delta).label("qty")).where(StockMovement.company_id==g.web_user.company_id,StockMovement.branch_id.in_(selected)).group_by(StockMovement.product_global_id).subquery()
        qty=func.coalesce(stock.c.qty,0);current_cost=func.coalesce(cast(MasterProjection.attributes["purchase_price"].as_string(),Numeric(18,2)),0);selling=func.coalesce(cast(MasterProjection.attributes["selling_price"].as_string(),Numeric(18,2)),0);low_level=func.coalesce(cast(MasterProjection.attributes["low_stock_level"].as_string(),Numeric(18,4)),0)
        inv_cost,inv_retail,low,out=db().execute(select(func.coalesce(func.sum(qty*current_cost),0),func.coalesce(func.sum(qty*selling),0),func.coalesce(func.sum(case((and_(qty>0,qty<=low_level),1),else_=0)),0),func.coalesce(func.sum(case((qty<=0,1),else_=0)),0)).select_from(MasterProjection).outerjoin(stock,stock.c.product_global_id==MasterProjection.global_id).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.product_type=="PRODUCT",MasterProjection.is_active.is_(True))).one()
        net_revenue=Decimal(str(totals[0]))-returned_revenue;net_cogs=Decimal(str(totals[2]))-returned_cost
        metric={"today_sales":net_revenue,"gross_profit":net_revenue-net_cogs,"expenses":expenses,
            "net_result":net_revenue-net_cogs-Decimal(str(expenses)),"purchases":purchases,"sale_count":totals[1],
            "average_sale":Decimal(str(totals[0]))/totals[1] if totals[1] else 0,"missing_cost_lines":totals[3],
            "outstanding_credit":credit,"outstanding_payables":payable,"inventory_cost":inv_cost,"inventory_retail":inv_retail,"low_stock":low,"out_stock":out}
        day=func.date(FinancialProjection.updated_at_utc)
        trend=db().execute(select(day.label("day"),func.sum(FinancialProjection.amount)).where(*sales).group_by(day).order_by(day).limit(370)).all()
        normalized=db().execute(select(SalePaymentAllocation.payment_method,func.sum(SalePaymentAllocation.amount)).join(FinancialProjection,FinancialProjection.id==SalePaymentAllocation.sale_id).where(*sales).group_by(SalePaymentAllocation.payment_method)).all()
        has_allocation=select(SalePaymentAllocation.id).where(SalePaymentAllocation.sale_id==FinancialProjection.id).exists();legacy_method=FinancialProjection.projection["payment_method"].as_string();legacy=db().execute(select(legacy_method,func.sum(FinancialProjection.amount)).where(*sales,~has_allocation).group_by(legacy_method)).all();payment_totals={}
        for method,amount in [*normalized,*legacy]:payment_totals[method or "UNKNOWN"]=payment_totals.get(method or "UNKNOWN",Decimal(0))+Decimal(str(amount or 0))
        payments=list(payment_totals.items());recent=db().scalars(select(FinancialProjection).where(*sales).order_by(FinancialProjection.updated_at_utc.desc()).limit(6)).all()
        drilldown={"period":p["key"]}
        if p["key"]=="custom":drilldown.update({"from":p["start"].isoformat(),"to":p["end"].isoformat()})
        if chosen:drilldown["branch_id"]=chosen
        return {"metrics":metric,"period":p,"branches":branches(),"selected_branch":chosen,"drilldown":drilldown,"trend":[[str(x),float(y)] for x,y in trend],"payments":[[x or "UNKNOWN",float(y)] for x,y in payments],"recent_sales":recent}

    app.extensions["kaanix_dashboard_context"]=dashboard_context

    @app.get("/reports")
    @login_required
    def reports_index():return render_template("reports_index.html")



    @app.get("/reports/customer-invoices/customer-search")
    @login_required
    def customer_invoices_customer_search():
        from flask import jsonify
        from sqlalchemy import func

        query = request.args.get("q", "").strip()[:80]
        if len(query) < 2:
            return jsonify([])

        pattern = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

        customers = db().scalars(
            select(MasterProjection).where(
                MasterProjection.company_id == g.web_user.company_id,
                MasterProjection.entity_type == "CUSTOMER",
                (
                    MasterProjection.name.ilike(pattern, escape="\\")
                    | MasterProjection.attributes["mobile"].as_string().ilike(pattern, escape="\\")
                ),
            ).order_by(MasterProjection.name).limit(10)
        ).all()

        return jsonify([
            {
                "id": customer.global_id,
                "name": customer.name,
                "mobile": str((customer.attributes or {}).get("mobile") or ""),
            }
            for customer in customers
        ])

    @app.get("/reports/customer-invoices")
    @login_required
    def customer_invoices_report():
        from .customer_invoices_report import invoice_rows
        from datetime import date
        customer_id = request.args.get("customer_id", "").strip()
        start_text = request.args.get("from", "")
        end_text = request.args.get("to", "")
        today = datetime.now(ZoneInfo('Asia/Karachi')).date()
        try:
            start = date.fromisoformat(start_text) if start_text else today.replace(day=1)
            end = date.fromisoformat(end_text) if end_text else today
        except ValueError:
            abort(422, "Invalid date")
        if start > end or (end-start).days > 3660:
            abort(422, "Invalid date range")
        ids = branch_ids(g.web_user)
        selected = db().scalar(select(MasterProjection).where(
            MasterProjection.company_id == g.web_user.company_id,
            MasterProjection.entity_type == "CUSTOMER",
            MasterProjection.global_id == customer_id,
        )) if customer_id else None
        customers = []
        if customer_id and selected is None:
            abort(404)
        rows = []
        if selected and ids:
            sales = db().scalars(select(FinancialProjection).where(
                FinancialProjection.company_id == g.web_user.company_id,
                FinancialProjection.branch_id.in_(ids),
                FinancialProjection.entity_type == "SALE",
                FinancialProjection.status.notin_(["VOID", "VOIDED"]),
                FinancialProjection.projection["customer_global_id"].as_string() == customer_id,
            )).all()
            sales = [
                sale for sale in sales
                if start.isoformat() <= str((sale.projection or {}).get("business_date", "")) <= end.isoformat()
            ]
            rows = invoice_rows(db(), sales)
            rows.sort(key=lambda r: (r["date"], r["number"]))
        totals = {
            key: sum((row[key] for row in rows), Decimal("0"))
            for key in ("amount", "paid", "balance")
        }
        return render_template(
            "customer_invoices_report.html",
            title="Customer Invoices",
            customers=customers,
            selected=selected,
            rows=rows,
            totals=totals,
            start=start,
            end=end,
        )

    @app.get("/reports/sales")
    @login_required
    def sales_report():
        p=_period();filters,_=scope(FinancialProjection,p);filters.extend([FinancialProjection.entity_type=="SALE",FinancialProjection.status!="VOID"])
        q=request.args.get("q","").strip()[:120];payment=request.args.get("payment","")[:30]
        if payment:
            normalized=select(SalePaymentAllocation.id).where(
                SalePaymentAllocation.sale_id==FinancialProjection.id,
                SalePaymentAllocation.company_id==g.web_user.company_id,
                SalePaymentAllocation.payment_method==payment.upper()).exists()
            any_normalized=select(SalePaymentAllocation.id).where(
                SalePaymentAllocation.sale_id==FinancialProjection.id,
                SalePaymentAllocation.company_id==g.web_user.company_id).exists()
            filters.append(or_(normalized,and_(~any_normalized,FinancialProjection.projection["payment_method"].as_string()==payment.upper())))
        if q:
            m="%"+q+"%";matching_sales=select(FinancialLine.parent_global_id).where(FinancialLine.company_id==g.web_user.company_id,FinancialLine.parent_type=="SALE",or_(FinancialLine.data["product_name"].as_string().ilike(m),FinancialLine.data["barcode"].as_string().ilike(m)))
            filters.append(or_(FinancialProjection.document_number.ilike(m),FinancialProjection.global_id.ilike(m),FinancialProjection.projection["customer_name"].as_string().ilike(m),FinancialProjection.projection["payment_method"].as_string().ilike(m),FinancialProjection.global_id.in_(matching_sales)))
        costs=sale_costs();base=select(FinancialProjection,costs.c.cost,costs.c.missing).outerjoin(costs,costs.c.gid==FinancialProjection.global_id).where(*filters)
        total=int(db().scalar(select(func.count()).select_from(FinancialProjection).where(*filters)) or 0);result=paging(total)
        all_rows=db().execute(base.order_by(FinancialProjection.updated_at_utc.desc(),FinancialProjection.id.desc()).limit(result["per_page"]).offset((result["page"]-1)*result["per_page"])).all()
        allocation_rows=allocation_map(db(),[row[0] for row in all_rows])
        def payment_breakdown(sale):
            return " / ".join(f"{row['method']}: {row['amount']:.2f}" for row in allocation_rows[sale.id])

        rows=[];branch_names={branch.id:branch.name for branch in branches()};returned_by_sale=return_totals_by_sale(p)
        for sale,cost,missing in all_rows:
            proj=sale.projection or {};net=Decimal(str(sale.amount));c=Decimal(str(cost or 0));returned_net,returned_cost=returned_by_sale.get(sale.global_id,(Decimal(0),Decimal(0)));effective_net=net-returned_net;effective_cost=c-returned_cost;rows.append([local_timestamp(sale.updated_at_utc),sale.document_number,proj.get("customer_name","Walk-in"),branch_names.get(sale.branch_id,"—"),proj.get("payment_method","—"),payment_breakdown(sale),proj.get("subtotal",sale.amount),proj.get("discount_amount",0),net,c,net-c,returned_net,effective_net,returned_cost,effective_cost,effective_net-effective_cost,proj.get("created_by_cloud_user","—"),sale.id,missing or 0])
        if request.args.get("format")=="csv":
            headers=["Date","Invoice","Customer","Branch","Payment","Payment Breakdown","Gross","Discount","Net","Historical COGS","Gross Profit","Returned Net","Effective Net","Returned Historical COGS","Effective COGS","Effective Gross Profit","User"]
            keep=[index for index,label in enumerate(headers) if can_view_cost() or not any(token in label.upper() for token in ("COST","PROFIT","MARGIN"))]
            def data():
                with app.extensions["kaanix_sessions"]() as export_db:
                    export_returns=return_totals_by_sale(p,export_db)
                    for sale,cost,missing in export_db.execute(base.order_by(FinancialProjection.updated_at_utc.desc()).execution_options(yield_per=1000)):
                        x=sale.projection or {};canonical=allocation_map(export_db,[sale]);c=Decimal(str(cost or 0));net=Decimal(str(sale.amount));rn,rcost=export_returns.get(sale.global_id,(Decimal(0),Decimal(0)));en=net-rn;ec=c-rcost;row=[local_timestamp(sale.updated_at_utc),sale.document_number,x.get("customer_name"),branch_names.get(sale.branch_id,"—"),x.get("payment_method")," / ".join(f"{row['method']}: {row['amount']:.2f}" for row in canonical[sale.id]),x.get("subtotal",sale.amount),x.get("discount_amount",0),net,c if not missing else "COST UNAVAILABLE",net-c if not missing else "COST UNAVAILABLE",rn,en,rcost,ec if not missing else "COST UNAVAILABLE",en-ec if not missing else "COST UNAVAILABLE",x.get("created_by_cloud_user","—")];yield [row[index] for index in keep]
            return _stream_csv("sales-report",[headers[index] for index in keep],data())
        summary=db().execute(select(func.coalesce(func.sum(FinancialProjection.amount),0),func.count(),func.coalesce(func.sum(costs.c.cost),0)).select_from(FinancialProjection).outerjoin(costs,costs.c.gid==FinancialProjection.global_id).where(*filters)).one();rr,rc,_=return_values(p)
        return render("Sales Report","sales",result,p,{"Original net sales":Decimal(str(summary[0])),"Returned net":rr,"Effective net sales":Decimal(str(summary[0]))-rr,"Effective COGS":Decimal(str(summary[2]))-rc,"Transactions":summary[1]},["Date","Invoice","Customer","Branch","Payment","Payment Breakdown","Gross","Discount","Net","Historical COGS","Gross Profit","Returned Net","Effective Net","Returned COGS","Effective COGS","Effective Gross Profit","User"],rows,"Original transactions remain immutable; returned and effective economics are derived from posted return documents.")

    @app.get("/reports/profit")
    @login_required
    def profit_report():
        p=_period();filters,_=scope(FinancialProjection,p);costs=sale_costs();sales=filters+[FinancialProjection.entity_type=="SALE",FinancialProjection.status!="VOID"]
        gross=cast(FinancialProjection.projection["subtotal"].as_string(),Numeric(18,2));discount=cast(FinancialProjection.projection["discount_amount"].as_string(),Numeric(18,2))
        values=db().execute(select(func.coalesce(func.sum(gross),func.sum(FinancialProjection.amount),0),func.coalesce(func.sum(discount),0),func.coalesce(func.sum(FinancialProjection.amount),0),func.coalesce(func.sum(costs.c.cost),0),func.coalesce(func.sum(costs.c.missing),0)).select_from(FinancialProjection).outerjoin(costs,costs.c.gid==FinancialProjection.global_id).where(*sales)).one()
        expenses=db().scalar(select(func.coalesce(func.sum(FinancialProjection.amount),0)).where(*expense_scope(p),FinancialProjection.entity_type=="EXPENSE",FinancialProjection.status!="VOIDED")) or 0
        rr,rc,return_filters=return_values(p);net=Decimal(str(values[2]))-rr;cogs=Decimal(str(values[3]))-rc;profit=net-cogs;margin=(profit/net*100 if net else 0)
        summary={"Gross sales":values[0],"Discounts":values[1],"Net sales":net,"COGS":cogs,"Gross profit":profit,"Expenses":expenses,"Net operating result":profit-Decimal(str(expenses)),"Gross margin %":f"{margin:.2f}%"}
        # Build all added analysis from sale-time line snapshots.  No current product
        # cost is ever substituted for a missing historical cost.
        lines=db().execute(select(FinancialLine,FinancialProjection).join(FinancialProjection,and_(FinancialProjection.global_id==FinancialLine.parent_global_id,FinancialProjection.company_id==FinancialLine.company_id)).where(FinancialLine.parent_type=="SALE",*sales)).all()
        product_ids=[line.product_global_id for line,_ in lines]
        products={row.global_id:row for row in db().scalars(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.global_id.in_(product_ids))).all()} if product_ids else {}
        category={};items={};trend={};branch_profit={}
        for line,sale in lines:
            data=line.data or {};amount=Decimal(str(line.amount or 0));cost_value=data.get("cost_amount")
            if cost_value is None and data.get("historical_unit_cost") is not None:cost_value=Decimal(str(data["historical_unit_cost"]))*Decimal(str(line.quantity or 0))
            if cost_value is None and data.get("purchase_rate") is not None:cost_value=Decimal(str(data["purchase_rate"]))*Decimal(str(line.quantity or 0))
            cost_value=Decimal(str(cost_value)) if cost_value is not None else None
            product=products.get(line.product_global_id);cat=(product.attributes or {}).get("category","Uncategorised") if product else "Uncategorised";name=data.get("product_name") or (product.name if product else line.product_global_id)
            for bucket,key in ((category,cat),(items,name)):
                entry=bucket.setdefault(key,{"sales":Decimal(0),"cost":Decimal(0),"missing":0});entry["sales"]+=amount
                if cost_value is None:entry["missing"]+=1
                else:entry["cost"]+=cost_value
            day=str(sale.updated_at_utc.date());entry=trend.setdefault(day,{"sales":Decimal(0),"cost":Decimal(0)});entry["sales"]+=amount;entry["cost"]+=cost_value or 0
            entry=branch_profit.setdefault(sale.branch_id,{"sales":Decimal(0),"cost":Decimal(0)});entry["sales"]+=amount;entry["cost"]+=cost_value or 0
        returned_lines=db().execute(select(ReturnLine,ReturnDocument).join(ReturnDocument,ReturnDocument.id==ReturnLine.return_id).where(*return_filters)).all()
        for line,doc in returned_lines:
            name=line.product_name;amount=Decimal(str(line.line_amount));cost_value=Decimal(str(line.returned_cost_amount));entry=items.setdefault(name,{"sales":Decimal(0),"cost":Decimal(0),"missing":0});entry["sales"]-=amount;entry["cost"]-=cost_value
            product=products.get(line.product_global_id);cat=(product.attributes or {}).get("category","Uncategorised") if product else "Uncategorised";entry=category.setdefault(cat,{"sales":Decimal(0),"cost":Decimal(0),"missing":0});entry["sales"]-=amount;entry["cost"]-=cost_value
            day=str(doc.created_at_utc.date());entry=trend.setdefault(day,{"sales":Decimal(0),"cost":Decimal(0)});entry["sales"]-=amount;entry["cost"]-=cost_value;entry=branch_profit.setdefault(doc.branch_id,{"sales":Decimal(0),"cost":Decimal(0)});entry["sales"]-=amount;entry["cost"]-=cost_value
        expense_rows=db().scalars(select(FinancialProjection).where(*expense_scope(p),FinancialProjection.entity_type=="EXPENSE",FinancialProjection.status!="VOIDED")).all()
        for row in expense_rows:
            day=(row.projection or {}).get("expense_date") or str(row.updated_at_utc.date());trend.setdefault(day,{"sales":Decimal(0),"cost":Decimal(0)})["expenses"]=trend.setdefault(day,{"sales":Decimal(0),"cost":Decimal(0)}).get("expenses",Decimal(0))+Decimal(str(row.amount or 0))
            branch_profit.setdefault(row.branch_id,{"sales":Decimal(0),"cost":Decimal(0)})["expenses"]=branch_profit.setdefault(row.branch_id,{"sales":Decimal(0),"cost":Decimal(0)}).get("expenses",Decimal(0))+Decimal(str(row.amount or 0))
        def profit_rows(source):
            return [[name,data["sales"],data["cost"] if not data["missing"] else "Incomplete cost",data["sales"]-data["cost"] if not data["missing"] else "Incomplete cost",f"{(data['sales']-data['cost'])/data['sales']*100:.2f}%" if data["sales"] and not data["missing"] else "—"] for name,data in sorted(source.items(),key=lambda pair:pair[1]["sales"],reverse=True)]
        branch_names={branch.id:branch.name for branch in branches()}
        trend_rows=[[day,data["sales"],data["sales"]-data["cost"],data.get("expenses",Decimal(0)),data["sales"]-data["cost"]-data.get("expenses",Decimal(0))] for day,data in sorted(trend.items())]
        branch_rows=[]
        for branch_id,data in sorted(branch_profit.items(),key=lambda pair:branch_names.get(pair[0],"")):
            gross_profit=data["sales"]-data["cost"];expenses_value=data.get("expenses",Decimal(0));branch_rows.append([branch_names.get(branch_id,"—"),data["sales"],data["cost"],gross_profit,expenses_value,gross_profit-expenses_value,f"{gross_profit/data['sales']*100:.2f}%" if data["sales"] else "—"])
        allow_cost=can_view_cost()
        category_all=profit_rows(category) if allow_cost else []
        low_margin_all=[row for row in profit_rows(items) if row[-1]!="—" and Decimal(row[-1][:-1])<Decimal(str(request.args.get('low_margin',30)))] if allow_cost else []
        trend_all=trend_rows if allow_cost else [[day,sales,expenses] for day,sales,_profit,expenses,_net in trend_rows]
        branch_all=branch_rows if allow_cost else []
        section_specs=[]
        if allow_cost:
            section_specs.extend([
                ("category","Category Profitability",["Category","Sales","COGS","Gross Profit","Margin %"],category_all),
                ("low_margin","Low Margin Products",["Product","Sales","COGS","Gross Profit","Margin %"],low_margin_all),
                ("trend","Profit Trend",["Period","Net Sales","Gross Profit","Expenses","Net Operating Profit"],trend_all),
                ("branch","Branch Profit Comparison",["Branch","Net Sales","COGS","Gross Profit","Expenses","Net Operating Profit","Margin %"],branch_all),
            ])
        else:
            section_specs.append(("trend","Sales Trend",["Period","Net Sales","Expenses"],trend_all))
        def page_section(key,title,columns,all_rows):
            total=len(all_rows);result=paging(total)
            # Independent page keys preserve every other report filter and section.
            raw_page=request.args.get(key+"_page",1,type=int)
            result["page"]=min(max(1,raw_page),result["pages"])
            result["first"]=(result["page"]-1)*result["per_page"]+1 if total else 0
            result["last"]=min(result["page"]*result["per_page"],total)
            result["rows"]=all_rows[(result["page"]-1)*result["per_page"]:result["page"]*result["per_page"]]
            return {"key":key,"title":title,"columns":columns,"all_rows":all_rows,"result":result}
        sections=[page_section(*spec) for spec in section_specs]
        selected=request.args.get("branch_id",type=int);available_branches=branches()
        common={"title":"Profit Analysis","period":p,"summary":redact_summary(summary),"branches":available_branches,"selected_branch":selected,"report_branch_name":next((b.name for b in available_branches if b.id==selected),""),"note":f"{values[4]} line(s) lack historical cost and are excluded from COGS." if values[4] and allow_cost else "","allow_cost":allow_cost}
        export_format=request.args.get("format","")
        if export_format=="csv":
            rows=[["Summary",label,value] for label,value in common["summary"].items()]
            for section in sections:
                rows.append([section["title"],*section["columns"]])
                rows.extend([[section["title"],*row] for row in section["all_rows"]])
            return _csv_response("profit-analysis",["Section","Column 1","Column 2","Column 3","Column 4","Column 5","Column 6","Column 7"],rows)
        if export_format=="xlsx":
            wb=Workbook();wb.remove(wb.active)
            summary_sheet=wb.create_sheet("Summary")
            summary_sheet.append(["Metric","Value"])
            for label,value in common["summary"].items():summary_sheet.append([label,value])
            for section in sections:
                ws=wb.create_sheet(section["title"][:31]);ws.append(section["columns"])
                for row in section["all_rows"]:ws.append(row)
                ws.freeze_panes="A2";ws.auto_filter.ref=ws.dimensions
            out=io.BytesIO();wb.save(out);out.seek(0)
            return Response(out.getvalue(),mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={"Content-Disposition":"attachment; filename=profit-analysis.xlsx"})
        if export_format=="print":
            return render_template("profit_analysis.html",sections=[{**section,"result":{**section["result"],"rows":section["all_rows"]}} for section in sections],print_mode=True,**common)
        return render_template("profit_analysis.html",sections=sections,print_mode=False,**common)

    @app.get("/reports/top-items")
    @login_required
    def top_items_report():
        p=_period();filters,_=scope(FinancialProjection,p);filters.extend([FinancialProjection.entity_type=="SALE",FinancialProjection.status!="VOID"]);cost=line_cost_expr()
        _,_,top_return_filters=return_values(p)
        q=request.args.get("q","").strip()[:120];line_filters=[]
        if q:
            match="%"+q+"%";line_filters.append(or_(FinancialLine.data["product_name"].as_string().ilike(match),FinancialLine.data["barcode"].as_string().ilike(match)))
        product_name=literal_column("financial_lines.data ->> 'product_name'")
        stmt=select(FinancialLine.product_global_id,product_name.label("name"),func.sum(FinancialLine.quantity).label("qty"),func.sum(FinancialLine.amount).label("sales"),func.sum(cost).label("cost")).join(FinancialProjection,and_(FinancialProjection.global_id==FinancialLine.parent_global_id,FinancialProjection.company_id==FinancialLine.company_id)).where(FinancialLine.parent_type=="SALE",*filters).group_by(FinancialLine.product_global_id,product_name)
        if line_filters:stmt=stmt.where(*line_filters)
        ranking=request.args.get("rank","quantity")
        if ranking=="profit" and not can_view_cost():ranking="quantity"
        order={"revenue":func.sum(FinancialLine.amount),"profit":func.sum(FinancialLine.amount)-func.coalesce(func.sum(cost),0)}.get(ranking,func.sum(FinancialLine.quantity))
        total=int(db().scalar(select(func.count()).select_from(stmt.subquery())) or 0);result=paging(total);exporting=request.args.get("format")=="csv";raw=db().execute(stmt.order_by(order.desc()).limit(total if exporting else result["per_page"]).offset(0 if exporting else (result["page"]-1)*result["per_page"])).all()
        products={x.global_id:x for x in db().scalars(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.global_id.in_([x[0] for x in raw]))).all()}
        rows=[]
        for gid,name,qty,sales,cogs in raw:
            rqty,rsales,rcost=db().execute(select(func.coalesce(func.sum(ReturnLine.quantity),0),func.coalesce(func.sum(ReturnLine.line_amount),0),func.coalesce(func.sum(ReturnLine.returned_cost_amount),0)).join(ReturnDocument,ReturnDocument.id==ReturnLine.return_id).where(*top_return_filters,ReturnLine.product_global_id==gid)).one();qty=Decimal(str(qty or 0))-Decimal(str(rqty or 0));sales=Decimal(str(sales or 0))-Decimal(str(rsales or 0));cogs=Decimal(str(cogs or 0))-Decimal(str(rcost or 0));item=products.get(gid);a=item.attributes if item else {};profit=sales-cogs;rows.append([name or (item.name if item else gid),a.get("barcode",""),a.get("category",""),_display_quantity(qty),sales,cogs,profit,f"{profit/sales*100:.2f}%" if sales else "—"])
        headers,rows=redact_cost(["Product","Barcode","Category","Quantity","Net Sales","COGS","Gross Profit","Margin"],rows)
        if exporting:return _csv_response("top-selling-items",headers,rows)
        return render("Top Selling Items","items",result,p,{},headers,rows)

    @app.get("/reports/sales-by-supplier")
    @login_required
    def sales_by_supplier_report():
        p=_period()
        filters,chosen=scope(FinancialProjection,p)
        filters.extend([
            FinancialProjection.entity_type=="SALE",
            FinancialProjection.status!="VOID",
        ])

        # Supplier attribution is based on complete valid posted purchase history.
        history=select(
            CloudPurchaseDraftLine.product_global_id.label("product_id"),
            CloudPurchaseDraft.vendor_global_id.label("vendor_id"),
        ).join(
            CloudPurchaseDraft,
            CloudPurchaseDraft.id==CloudPurchaseDraftLine.purchase_id,
        ).where(
            CloudPurchaseDraft.company_id==g.web_user.company_id,
            CloudPurchaseDraft.status.in_(("POSTED","PARTIALLY_PAID","PAID")),
        ).distinct().subquery()

        attribution=select(
            history.c.product_id,
            func.count().label("vendor_count"),
            func.min(history.c.vendor_id).label("vendor_id"),
        ).group_by(history.c.product_id).subquery()

        product_name=FinancialLine.data["product_name"].as_string()
        line_type=func.coalesce(
            FinancialLine.data["line_type"].as_string(),
            FinancialLine.data["item_type"].as_string(),
            literal_column("'PRODUCT'"),
        )
        line_discount=cast(
            func.coalesce(
                FinancialLine.data["line_discount"].as_string(),
                "0"
            ),
            Numeric(18,2),
        )
        historical_cost=line_cost_expr()

        stmt=select(
            FinancialLine.product_global_id,
            product_name.label("product_name"),
            func.sum(FinancialLine.quantity).label("qty"),
            func.sum(FinancialLine.amount + line_discount).label("gross"),
            func.sum(line_discount).label("discount"),
            func.sum(FinancialLine.amount).label("net_before_returns"),
            func.coalesce(func.sum(historical_cost),0).label("cost"),
            attribution.c.vendor_count,
            attribution.c.vendor_id,
        ).join(
            FinancialProjection,
            and_(
                FinancialProjection.global_id==FinancialLine.parent_global_id,
                FinancialProjection.company_id==FinancialLine.company_id,
            ),
        ).outerjoin(
            attribution,
            attribution.c.product_id==FinancialLine.product_global_id,
        ).where(
            FinancialLine.parent_type=="SALE",
            FinancialLine.company_id==g.web_user.company_id,
            line_type=="PRODUCT",
            *filters,
        ).group_by(
            FinancialLine.product_global_id,
            product_name,
            attribution.c.vendor_count,
            attribution.c.vendor_id,
        )

        q=request.args.get("q","").strip()[:120]
        if q:
            stmt=stmt.where(product_name.ilike("%"+q+"%"))

        raw=db().execute(stmt).all()

        product_ids={x.product_global_id for x in raw if x.product_global_id}
        masters=db().scalars(select(MasterProjection).where(
            MasterProjection.company_id==g.web_user.company_id,
            MasterProjection.entity_type=="PRODUCT",
            MasterProjection.global_id.in_(product_ids),
        )).all() if product_ids else []

        product_categories={
            x.global_id:((x.attributes or {}).get("category") or "").strip()
            for x in masters
        }

        vendor_ids={
            x.vendor_id for x in raw
            if x.vendor_count==1 and x.vendor_id
        }
        vendor_rows=db().scalars(select(MasterProjection).where(
            MasterProjection.company_id==g.web_user.company_id,
            MasterProjection.entity_type=="VENDOR",
            MasterProjection.global_id.in_(vendor_ids),
        )).all() if vendor_ids else []
        vendor_names={x.global_id:x.name for x in vendor_rows}

        _,_,rf=return_values(p)
        return_rows=db().execute(
            select(
                ReturnLine.product_global_id,
                func.coalesce(func.sum(ReturnLine.quantity),0),
                func.coalesce(func.sum(ReturnLine.line_amount),0),
                func.coalesce(func.sum(ReturnLine.discount_amount),0),
                func.coalesce(func.sum(ReturnLine.returned_cost_amount),0),
            ).join(
                ReturnDocument,
                ReturnDocument.id==ReturnLine.return_id,
            ).where(
                *rf,
                ReturnLine.line_type=="PRODUCT",
            ).group_by(ReturnLine.product_global_id)
        ).all()

        returns={
            gid:(
                Decimal(str(qty or 0)),
                Decimal(str(net or 0)),
                Decimal(str(disc or 0)),
                Decimal(str(cost or 0)),
            )
            for gid,qty,net,disc,cost in return_rows
        }

        products=[]
        supplier_options={}
        for x in raw:
            if not x.vendor_count:
                supplier_key="__UNASSIGNED__"
                supplier_name="Unassigned / No Supplier History"
            elif x.vendor_count==1:
                supplier_key=x.vendor_id
                supplier_name=vendor_names.get(
                    x.vendor_id,
                    "Unassigned / No Supplier History"
                )
                if supplier_name=="Unassigned / No Supplier History":
                    supplier_key="__UNASSIGNED__"
            else:
                supplier_key="__MULTIPLE__"
                supplier_name="Multiple Suppliers / Attribution Required"

            supplier_options[supplier_key]=supplier_name

            rqty,rnet,rdisc,rcost=returns.get(
                x.product_global_id,
                (Decimal(0),Decimal(0),Decimal(0),Decimal(0))
            )

            gross=Decimal(str(x.gross or 0))
            discount=Decimal(str(x.discount or 0))
            net=Decimal(str(x.net_before_returns or 0))
            cost=Decimal(str(x.cost or 0))

            # Returned gross and discount are reversed together.
            return_gross=rnet+rdisc

            products.append({
                "product":x.product_name or x.product_global_id,
                "category":product_categories.get(x.product_global_id) or "Uncategorized",
                "supplier_key":supplier_key,
                "supplier":supplier_name,
                "qty":Decimal(str(x.qty or 0))-rqty,
                "gross":gross,
                "discount":discount,
                "returns":rnet,
                "net":net-rnet,
                "cost":cost-rcost,
            })

        selected_supplier=request.args.get("supplier","").strip()
        selected_categories=[
            x.strip() for x in request.args.getlist("category") if x.strip()
        ]

        supplier_products=products
        if selected_supplier:
            supplier_products=[
                x for x in products if x["supplier_key"]==selected_supplier
            ]

        # Category choices must come from the selected supplier's full
        # posted purchase history, not only products sold in this report period.
        if selected_supplier:
            purchased_product_ids=set(db().scalars(
                select(CloudPurchaseDraftLine.product_global_id)
                .join(
                    CloudPurchaseDraft,
                    CloudPurchaseDraft.id==CloudPurchaseDraftLine.purchase_id,
                )
                .where(
                    CloudPurchaseDraft.company_id==g.web_user.company_id,
                    CloudPurchaseDraft.vendor_global_id==selected_supplier,
                    CloudPurchaseDraft.status.in_(("POSTED","PARTIALLY_PAID","PAID")),
                )
            ).all())

            category_options=sorted({
                product_categories.get(product_id) or "Uncategorized"
                for product_id in purchased_product_ids
            })
        else:
            category_options=sorted({
                x["category"] for x in supplier_products if x.get("category")
            })

        products=supplier_products
        if selected_categories:
            wanted=set(selected_categories)
            products=[x for x in products if x["category"] in wanted]

        if selected_supplier:
            full_rows=[]
            for x in products:
                profit=x["net"]-x["cost"]
                margin=(profit/x["net"]*Decimal(100)) if x["net"] else None
                full_rows.append([
                    x["product"],
                    x["category"],
                    _display_quantity(x["qty"]),
                    x["gross"],
                    x["discount"],
                    x["returns"],
                    x["net"],
                    x["cost"],
                    profit,
                    f"{margin:.2f}%" if margin is not None else "—",
                ])

            full_rows.sort(
                key=lambda row:Decimal(str(row[6] or 0)),
                reverse=True
            )

            headers=[
                "Product","Category","Quantity Sold","Gross Sales","Discount",
                "Returns","Net Sales","COGS","Gross Profit","Margin",
            ]
        else:
            grouped={}
            for x in products:
                a=grouped.setdefault(x["supplier"],{
                    "qty":Decimal(0),"gross":Decimal(0),
                    "discount":Decimal(0),"returns":Decimal(0),
                    "net":Decimal(0),"cost":Decimal(0),
                })
                for key in ("qty","gross","discount","returns","net","cost"):
                    a[key]+=x[key]

            full_rows=[]
            for supplier,a in grouped.items():
                profit=a["net"]-a["cost"]
                margin=(profit/a["net"]*Decimal(100)) if a["net"] else None
                full_rows.append([
                    supplier,_display_quantity(a["qty"]),
                    a["gross"],a["discount"],a["returns"],a["net"],
                    a["cost"],profit,
                    f"{margin:.2f}%" if margin is not None else "—",
                ])

            full_rows.sort(
                key=lambda row:Decimal(str(row[5] or 0)),
                reverse=True
            )

            headers=[
                "Supplier","Quantity Sold","Gross Sales","Discount",
                "Returns","Net Sales","COGS","Gross Profit","Margin",
            ]

        summary_qty=sum((x["qty"] for x in products),Decimal(0))
        summary_gross=sum((x["gross"] for x in products),Decimal(0))
        summary_discount=sum((x["discount"] for x in products),Decimal(0))
        summary_returns=sum((x["returns"] for x in products),Decimal(0))
        summary_net=sum((x["net"] for x in products),Decimal(0))
        summary_cost=sum((x["cost"] for x in products),Decimal(0))
        summary_profit=summary_net-summary_cost
        summary_margin=(
            summary_profit/summary_net*Decimal(100)
            if summary_net else None
        )

        headers,full_rows=redact_cost(headers,full_rows)

        exporting=request.args.get("format")=="csv"
        if exporting:
            return _csv_response("sales-by-supplier",headers,full_rows)

        total=len(full_rows)
        result=paging(total)
        begin=(result["page"]-1)*result["per_page"]
        rows=full_rows[begin:begin+result["per_page"]]

        summary={
            "Quantity Sold":_display_quantity(summary_qty),
            "Gross Sales":summary_gross,
            "Discount":summary_discount,
            "Returns":summary_returns,
            "Net Sales":summary_net,
        }
        if can_view_cost():
            summary.update({
                "COGS":summary_cost,
                "Gross Profit":summary_profit,
                "Margin %":(
                    f"{summary_margin:.2f}%"
                    if summary_margin is not None else "—"
                ),
            })

        note=(
            "Supplier attribution is based on each product's posted purchase "
            "history. Products with no supplier history or multiple suppliers "
            "are shown separately rather than arbitrarily assigned. "
            "Service and Delivery items are excluded."
        )

        return render(
            "Sales by Supplier","supplier-sales",result,p,summary,
            headers,rows,note=note,
            supplier_options=sorted(
                supplier_options.items(),
                key=lambda x:x[1].lower()
            ),
            selected_supplier=selected_supplier,
            category_options=category_options,
            selected_categories=selected_categories,
        )

    @app.get("/reports/payments")
    @login_required
    def payment_report():
        p=_period()
        filters,_=scope(FinancialProjection,p)
        filters.append(FinancialProjection.entity_type=="SALE")

        # Aggregate actual payment allocations.
        # New split-payment sales contain payment_allocations.
        # Legacy sales fall back to their original payment_method.
        totals={}
        void_reversals={}
        uses={}

        sales=db().scalars(
            select(FinancialProjection)
            .where(*filters)
            .order_by(FinancialProjection.updated_at_utc.desc())
        ).all()

        canonical=allocation_map(db(),sales)
        for sale in sales:
            for allocation in canonical[sale.id]:
                method=allocation["method"]
                amount=allocation["amount"]
                totals[method]=totals.get(method,Decimal("0"))+amount
                uses[method]=uses.get(method,0)+1
                if sale.status=="VOID":void_reversals[method]=void_reversals.get(method,Decimal("0"))+amount

        total=sum((amount-void_reversals.get(method,Decimal("0")) for method,amount in totals.items()),Decimal("0"))
        _,_,return_filters=return_values(p);refunds=dict(db().execute(select(ReturnDocument.payout_method,func.sum(ReturnDocument.payout_amount)).where(*return_filters,ReturnDocument.payout_amount>0).group_by(ReturnDocument.payout_method)).all())

        methods=set(totals)|{method for method in refunds if method}
        rows=[
            [
                method,
                uses.get(method,0),
                amount,
                void_reversals.get(method,Decimal("0")),
                amount-void_reversals.get(method,Decimal("0")),
                refunds.get(method,0),
                f"{(amount-void_reversals.get(method,Decimal('0')))/total*100:.2f}%" if total else "0.00%"
            ]
            for method in sorted(
                methods,
                key=lambda item:totals.get(item,Decimal("0")),
                reverse=True
            )
            for amount in [totals.get(method,Decimal("0"))]
        ]

        result=paging(len(rows))
        result.update(
            first=1 if rows else 0,
            last=len(rows),
            rows=rows
        )

        headers=["Payment Method","Receipt Uses","Original Sale Receipts","Void Reversals","Net Operational Receipts","Refund Payouts","% of Net Receipts"]
        if request.args.get("format")=="csv":return _csv_response("payment-method-analysis",headers,rows)

        return render(
            "Payment Method Analysis",
            "payments",
            result,
            p,
            {"Net operational receipts":total,"Return value":return_values(p)[0],"Effective net sales":total-return_values(p)[0]},
            headers,
            rows
        )

    @app.get("/reports/top-customers")
    @login_required
    def top_customers_report():
        p=_period();ids=branch_ids(g.web_user);chosen=request.args.get("branch_id",type=int)
        if chosen and chosen not in ids:abort(403)
        allowed=[chosen] if chosen else ids
        sales,returns=metric_subqueries(g.web_user.company_id,allowed,p["begin"],p["finish"])
        effective=sales.c.original_purchases-func.coalesce(returns.c.returned_value,0)
        stmt=select(MasterProjection,sales.c.orders,effective.label("effective"),sales.c.last_order).join(sales,sales.c.customer_gid==MasterProjection.global_id).outerjoin(returns,returns.c.customer_gid==sales.c.customer_gid).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="CUSTOMER")
        rank=request.args.get("rank","sales");order=sales.c.orders if rank=="purchases" else effective
        total=int(db().scalar(select(func.count()).select_from(stmt.subquery())) or 0);result=paging(total);exporting=request.args.get("format")=="csv";raw=db().execute(stmt.order_by(order.desc(),sales.c.last_order.desc()).limit(total if exporting else result["per_page"]).offset(0 if exporting else (result["page"]-1)*result["per_page"])).all()
        rows=[]
        for customer,count,total_purchases,last_order in raw:
            value=Decimal(str(total_purchases or 0));orders=int(count or 0);rows.append([customer.name,(customer.attributes or {}).get("mobile",(customer.attributes or {}).get("contact","")),orders,value,value/orders if orders else Decimal(0),local_timestamp(last_order)])
        headers=["Customer","Mobile","Orders","Total Purchases","Average Order Value","Last Order"]
        if exporting:return _csv_response("top-customers",headers,rows)
        return render("Top Customers","customers",result,p,{},headers,rows)

    @app.get("/reports/customer-udhar")
    @login_required
    def customer_udhar_report():
        from flask import redirect, url_for
        return redirect(url_for("outstanding_customers",**request.args))

    @app.get("/reports/vendor-payables")
    @login_required
    def vendor_payables_report():
        from flask import redirect, url_for
        return redirect(url_for("outstanding_vendors",**request.args))

    @app.get("/reports/expenses")
    @login_required
    def expense_report():
        p=_period();filters=expense_scope(p);filters.extend([FinancialProjection.entity_type=="EXPENSE",FinancialProjection.status!="VOIDED"]);q=request.args.get("q","").strip()[:120]
        if q:
            m="%"+q+"%";filters.append(or_(FinancialProjection.document_number.ilike(m),FinancialProjection.projection["category"].as_string().ilike(m),FinancialProjection.projection["description"].as_string().ilike(m),FinancialProjection.projection["payment_method"].as_string().ilike(m)))
        stmt=select(FinancialProjection).where(*filters).order_by(FinancialProjection.updated_at_utc.desc());total=int(db().scalar(select(func.count()).select_from(FinancialProjection).where(*filters)) or 0);result=paging(total)
        selected=db().scalars(stmt.limit(result["per_page"]).offset((result["page"]-1)*result["per_page"])).all();rows=[[(x.projection or {}).get("expense_date",x.updated_at_utc.date()),(x.projection or {}).get("category","—"),(x.projection or {}).get("description",x.document_number),(x.projection or {}).get("payment_method","—"),x.amount,(x.projection or {}).get("created_by_cloud_user","—")] for x in selected]
        if request.args.get("format")=="csv":
            def data():
                with app.extensions["kaanix_sessions"]() as export_db:
                    for x in export_db.scalars(stmt.execution_options(yield_per=1000)):yield [(x.projection or {}).get("expense_date",x.updated_at_utc.date()),(x.projection or {}).get("category"),(x.projection or {}).get("description",x.document_number),(x.projection or {}).get("payment_method"),x.amount,(x.projection or {}).get("created_by_cloud_user")]
            return _stream_csv("expense-report",["Date","Category","Description","Payment","Amount","User"],data())
        amount=db().scalar(select(func.coalesce(func.sum(FinancialProjection.amount),0)).where(*filters));return render("Expense Report","expenses",result,p,{"Total expenses":amount},["Date","Category","Description / Reference","Payment","Amount","User"],rows)

    @app.get("/reports/purchases")
    @login_required
    def purchase_report():
        p=_period();filters,_=scope(FinancialProjection,p);filters.append(FinancialProjection.entity_type=="PURCHASE");q=request.args.get("q","").strip()[:120];status=request.args.get("status","")[:30];payment=request.args.get("payment","")[:30]
        if status:filters.append(FinancialProjection.status==status)
        if payment:filters.append(FinancialProjection.projection["payment_method"].as_string()==payment)
        if q:
            m="%"+q+"%";matching=select(FinancialLine.parent_global_id).where(FinancialLine.company_id==g.web_user.company_id,FinancialLine.parent_type=="PURCHASE",or_(FinancialLine.data["product_name"].as_string().ilike(m),FinancialLine.data["barcode"].as_string().ilike(m)))
            filters.append(or_(FinancialProjection.document_number.ilike(m),FinancialProjection.global_id.ilike(m),FinancialProjection.projection["vendor_name"].as_string().ilike(m),FinancialProjection.projection["supplier_reference"].as_string().ilike(m),FinancialProjection.global_id.in_(matching)))
        stmt=select(FinancialProjection).where(*filters).order_by(FinancialProjection.updated_at_utc.desc());total=int(db().scalar(select(func.count()).select_from(FinancialProjection).where(*filters)) or 0);result=paging(total);selected=db().scalars(stmt.limit(result["per_page"]).offset((result["page"]-1)*result["per_page"])).all();rows=[]
        for x in selected:
            a=x.projection or {};rows.append([x.updated_at_utc,x.document_number,a.get("vendor_name","—"),x.status,a.get("subtotal",x.amount),a.get("discount",0),x.amount,a.get("amount_paid",0),a.get("amount_payable",Decimal(str(x.amount))-Decimal(str(a.get("amount_paid",0) or 0))),a.get("payment_method","—")])
        if request.args.get("format")=="csv":
            export_rows=[]
            for x in db().scalars(stmt).all():
                a=x.projection or {}
                amount_paid=a.get("amount_paid",0)
                amount_payable=a.get(
                    "amount_payable",
                    Decimal(str(x.amount))-Decimal(str(amount_paid or 0))
                )
                export_rows.append([
                    x.updated_at_utc.astimezone(_zone()).strftime("%d/%m/%Y - %I:%M %p"),
                    x.document_number,
                    a.get("vendor_name","—"),
                    x.status,
                    a.get("subtotal",x.amount),
                    a.get("discount",0),
                    x.amount,
                    amount_paid,
                    amount_payable,
                    a.get("payment_method","—")
                ])
            return _csv_response(
                "purchase-report",
                ["Date","Purchase","Vendor","Status","Gross","Discount","Grand Total","Paid","Outstanding","Payment"],
                export_rows
            )
        grand=db().scalar(select(func.coalesce(func.sum(FinancialProjection.amount),0)).where(*filters));return render("Purchase Report","purchases",result,p,{"Grand total":grand,"Purchases":total},["Date","Purchase","Vendor","Status","Gross","Discount","Grand Total","Paid","Outstanding","Payment"],rows)


    @app.get("/reports/products")
    @login_required
    def products_report():
        ids=branch_ids(g.web_user)
        chosen=request.args.get("branch_id",type=int)
        if chosen and chosen not in ids:abort(403)
        allowed=[chosen] if chosen else ids
        period=_period()
        q=request.args.get("q","").strip()[:120]
        category=request.args.get("category","").strip()[:120]
        stock_status=request.args.get("stock_status","").strip()[:20]
        active=request.args.get("active","active").strip()[:20]
        sort=request.args.get("sort","product").strip()
        direction=request.args.get("direction","asc").lower()
        if direction not in {"asc","desc"}:direction="asc"
        allow_cost=bool(app.extensions["kaanix_has_permission"](g.web_user,"products.cost_price"))
        if not allow_cost and sort in {"gross_profit","margin"}:sort="product"

        filters=[
            MasterProjection.company_id==g.web_user.company_id,
            MasterProjection.entity_type=="PRODUCT",
            MasterProjection.product_type=="PRODUCT"
        ]

        if active=="active":
            filters.append(MasterProjection.is_active.is_(True))
        elif active=="archived":
            filters.append(MasterProjection.is_active.is_(False))

        if q:
            m="%"+q+"%"
            filters.append(or_(
                MasterProjection.name.ilike(m),
                MasterProjection.attributes["barcode"].as_string().ilike(m)
            ))

        if category:
            filters.append(
                MasterProjection.attributes["category"].as_string()==category
            )

        totals=select(
            StockMovement.product_global_id,
            StockMovement.branch_id,
            func.sum(StockMovement.quantity_delta).label("qty")
        ).where(
            StockMovement.company_id==g.web_user.company_id,
            StockMovement.branch_id.in_(allowed)
        ).group_by(
            StockMovement.product_global_id,
            StockMovement.branch_id
        ).subquery()

        # Sales and returns are independently aggregated before joining the
        # product/branch universe.  This keeps zero-sale products visible and
        # avoids a per-product return query.
        cost=line_cost_expr()
        sales=select(
            FinancialLine.product_global_id.label("product_gid"),FinancialProjection.branch_id.label("branch_id"),
            func.coalesce(func.sum(FinancialLine.quantity),0).label("qty"),
            func.coalesce(func.sum(FinancialLine.amount),0).label("sales"),
            func.coalesce(func.sum(cost),0).label("cost"),
            func.sum(case((cost.is_(None),1),else_=0)).label("missing_cost")
        ).join(FinancialProjection,and_(FinancialProjection.global_id==FinancialLine.parent_global_id,FinancialProjection.company_id==FinancialLine.company_id)).where(
            FinancialLine.company_id==g.web_user.company_id,FinancialLine.parent_type=="SALE",
            FinancialProjection.company_id==g.web_user.company_id,FinancialProjection.branch_id.in_(allowed),
            FinancialProjection.entity_type=="SALE",FinancialProjection.status!="VOID",
            FinancialProjection.updated_at_utc>=period["begin"],FinancialProjection.updated_at_utc<period["finish"]
        ).group_by(FinancialLine.product_global_id,FinancialProjection.branch_id).subquery()
        returns=select(
            ReturnLine.product_global_id.label("product_gid"),ReturnDocument.branch_id.label("branch_id"),
            func.coalesce(func.sum(ReturnLine.quantity),0).label("qty"),
            func.coalesce(func.sum(ReturnLine.line_amount),0).label("sales"),
            func.coalesce(func.sum(ReturnLine.returned_cost_amount),0).label("cost")
        ).join(ReturnDocument,ReturnDocument.id==ReturnLine.return_id).where(
            *return_filters(period)
        ).group_by(ReturnLine.product_global_id,ReturnDocument.branch_id).subquery()

        current_stock=func.coalesce(totals.c.qty,0)
        net_qty=func.coalesce(sales.c.qty,0)-func.coalesce(returns.c.qty,0)
        net_sales=func.coalesce(sales.c.sales,0)-func.coalesce(returns.c.sales,0)
        effective_cost=func.coalesce(sales.c.cost,0)-func.coalesce(returns.c.cost,0)
        gross_profit=net_sales-effective_cost
        margin=case((net_sales!=0,gross_profit*100/net_sales),else_=None)

        stmt=select(
            MasterProjection,
            Branch,
            current_stock.label("qty"),net_qty.label("net_qty"),net_sales.label("net_sales"),
            effective_cost.label("effective_cost"),gross_profit.label("gross_profit"),margin.label("margin"),
            func.coalesce(sales.c.missing_cost,0).label("missing_cost")
        ).select_from(
            MasterProjection
        ).join(
            Branch,
            Branch.id.in_(allowed)
        ).outerjoin(
            totals,
            and_(
                totals.c.product_global_id==MasterProjection.global_id,
                totals.c.branch_id==Branch.id
            )
        ).outerjoin(sales,and_(sales.c.product_gid==MasterProjection.global_id,sales.c.branch_id==Branch.id)).outerjoin(returns,and_(returns.c.product_gid==MasterProjection.global_id,returns.c.branch_id==Branch.id)).where(*filters)
        low=func.coalesce(cast(MasterProjection.attributes["low_stock_level"].as_string(),Numeric(18,4)),0)
        if stock_status=="out":stmt=stmt.where(current_stock<=0)
        elif stock_status=="low":stmt=stmt.where(current_stock>0,current_stock<=low)
        sort_columns={"product":MasterProjection.name,"stock":current_stock,"net_qty":net_qty,"net_sales":net_sales,"gross_profit":gross_profit,"margin":margin}
        order=sort_columns.get(sort,MasterProjection.name)
        stmt=stmt.order_by(order.desc() if direction=="desc" else order.asc(),MasterProjection.name.asc(),Branch.name.asc())
        headers=["Product","Category","Barcode"]+(["Purchase Price"] if allow_cost else [])+["Wholesale Price","Selling Price","Branch","Current Stock","Net Qty Sold","Net Sales"]+(["Gross Profit","Margin %"] if allow_cost else [])
        def report_rows(raw):
            rows=[]
            for product,branch,qty,sold_qty,sold_value,cogs,profit,margin_value,missing in raw:
                a=product.attributes or {};row=[product.name,a.get("category","General"),str(a.get("barcode","") or "")]
                if allow_cost:row.append(a.get("purchase_price",0))
                row += [a.get("wholesale_price",a.get("selling_price",0)),a.get("selling_price",0),branch.name,_display_quantity(qty),_display_quantity(sold_qty),sold_value]
                if allow_cost:row += ["COST UNAVAILABLE" if missing else profit,"—" if missing or margin_value is None else f"{Decimal(str(margin_value)):.2f}%"]
                rows.append(row)
            return rows
        category_expr=MasterProjection.attributes["category"].as_string()
        categories=[x for x in db().scalars(
            select(category_expr)
            .where(
                MasterProjection.company_id==g.web_user.company_id,
                MasterProjection.entity_type=="PRODUCT"
            )
            .distinct()
            .order_by(category_expr)
        ).all() if x]
        exporting=request.args.get("format") in {"csv","xlsx","print"}
        total=int(db().scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        result=paging(total)
        raw=db().execute(stmt if exporting else stmt.limit(result["per_page"]).offset((result["page"]-1)*result["per_page"])).all()
        export_rows=report_rows(raw)
        if request.args.get("format")=="csv":return _csv_response("products-report",headers,export_rows)
        if request.args.get("format")=="xlsx":
            wb=Workbook()
            ws=wb.active
            ws.title="Products"

            ws.append(headers)

            for row in export_rows:
                ws.append(row)

            # Barcode is always text, whether or not cost columns are visible.
            for cell in ws["C"][1:]:
                cell.value=str(cell.value or "")
                cell.number_format="@"

            ws.freeze_panes="A2"
            ws.auto_filter.ref=ws.dimensions

            widths={
                "A":38,
                "B":24,
                "C":22,
                "D":16,
                "E":16,
                "F":16,
                "G":24,
                "H":16,
                "I":18,
                "J":12
            }
            for col,width in widths.items():
                ws.column_dimensions[col].width=width

            out=io.BytesIO()
            wb.save(out)
            out.seek(0)

            return Response(
                out.getvalue(),
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={
                    "Content-Disposition":
                    "attachment; filename=kaanix-products-report.xlsx"
                }
            )

        if request.args.get("format")=="print":
            return render_template("products_report.html",title="Products Report",result={"total":total,"per_page":total},rows=export_rows,columns=headers,branches=branches(),categories=categories,selected_branch=chosen,total_products=total,total_rows=total,period=period,allow_cost=allow_cost,print_mode=True)
        result["rows"]=export_rows

        return render_template(
            "products_report.html",
            title="Products Report",
            result=result,
            rows=export_rows,
            columns=headers,
            branches=[
                b for b in db().scalars(
                    select(Branch).where(
                        Branch.company_id==g.web_user.company_id,
                        Branch.id.in_(ids)
                    ).order_by(Branch.name)
                ).all()
            ],
            categories=categories,
            selected_branch=chosen,
            total_products=int(db().scalar(select(func.count()).select_from(MasterProjection).where(*filters)) or 0),
            total_rows=total,period=period,allow_cost=allow_cost,print_mode=False
        )

    @app.get("/reports/stock")
    @login_required
    def stock_report():
        ids=branch_ids(g.web_user);chosen=request.args.get("branch_id",type=int)
        if chosen and chosen not in ids:abort(403)
        allowed=[chosen] if chosen else ids;q=request.args.get("q","").strip()[:120];status=request.args.get("status","current")
        totals=select(StockMovement.product_global_id,func.sum(StockMovement.quantity_delta).label("qty")).where(StockMovement.company_id==g.web_user.company_id,StockMovement.branch_id.in_(allowed)).group_by(StockMovement.product_global_id).subquery()
        filters=[MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.product_type=="PRODUCT",MasterProjection.is_active.is_(True)]
        if q:
            m="%"+q+"%";filters.append(or_(MasterProjection.name.ilike(m),MasterProjection.attributes["barcode"].as_string().ilike(m)))
        qty=func.coalesce(totals.c.qty,0);low=cast(MasterProjection.attributes["low_stock_level"].as_string(),Numeric(18,4))
        if status=="out":filters.append(qty<=0)
        elif status=="low":filters.extend([qty>0,qty<=func.coalesce(low,0)])
        stmt=select(MasterProjection,qty).outerjoin(totals,totals.c.product_global_id==MasterProjection.global_id).where(*filters).order_by(MasterProjection.name)
        total=int(db().scalar(select(func.count()).select_from(stmt.subquery())) or 0);result=paging(total);raw=db().execute(stmt.limit(result["per_page"]).offset((result["page"]-1)*result["per_page"])).all();rows=[]
        for product,quantity in raw:
            a=product.attributes or {};cost=Decimal(str(a.get("purchase_price",0) or 0));sell=Decimal(str(a.get("selling_price",0) or 0));value=Decimal(str(quantity or 0));rows.append([product.name,a.get("barcode",""),a.get("category",""),_display_quantity(quantity),cost,value*cost,sell,value*sell])
        return render("Stock Valuation","stock",result,_period(),{},["Product","Barcode","Category","Quantity","Current Cost","Cost Value","Selling Price","Retail Value"],rows,"Valuation uses current purchase cost; it is not FIFO or weighted-average accounting.")

    return dashboard_context
