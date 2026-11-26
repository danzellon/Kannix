"""Tenant and branch scoped warehouse administration and stock transfers."""
import uuid
from decimal import Decimal, InvalidOperation
from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from .models import Branch, InventoryAudit, MasterProjection, SecurityAudit, StockMovement, Warehouse, now_utc
from .presentation import display_quantity

TYPES = {"MAIN", "SHOP_FLOOR", "DAMAGED", "RETURNS", "OTHER"}
TRANSFER_REASONS = {"REPLENISHMENT":"Replenishment", "SHOP_REFILL":"Shop Floor Refill", "INTERNAL":"Branch/Internal Transfer", "DAMAGED":"Damage", "RETURN":"Return", "REBALANCE":"Stock Reorganization", "OTHER":"Other"}


def register_warehouse_routes(app, db, branch_ids, login_required):
    def permitted(raw):
        try: value = int(raw)
        except (TypeError, ValueError): abort(422, "Valid branch required")
        if value not in branch_ids(g.web_user): abort(403)
        return value

    def warehouse(raw, branch_id=None, active=None, lock=False):
        try: row_id = int(raw)
        except (TypeError, ValueError): abort(422, "Valid warehouse required")
        filters = [Warehouse.id == row_id, Warehouse.company_id == g.web_user.company_id,
                   Warehouse.branch_id.in_(branch_ids(g.web_user))]
        if branch_id is not None: filters.append(Warehouse.branch_id == branch_id)
        if active is not None: filters.append(Warehouse.is_active.is_(active))
        statement = select(Warehouse).where(*filters)
        row = db().scalar(statement.with_for_update() if lock else statement)
        if not row: abort(403, "Warehouse is unavailable")
        return row

    def audit(action, row, details=None):
        db().add(InventoryAudit(company_id=g.web_user.company_id, branch_id=row.branch_id,
            user_id=g.web_user.id, action=action, entity_type="WAREHOUSE", entity_global_id=str(row.id),
            details=details or {}, created_at_utc=now_utc()))
        db().add(SecurityAudit(company_id=g.web_user.company_id,branch_id=row.branch_id,user_id=g.web_user.id,username=g.web_user.username,action=action,module="WAREHOUSE",entity_type="WAREHOUSE",entity_reference=row.name,details=details or {},created_at_utc=now_utc()))

    def require_manage():
        if not app.extensions["kaanix_has_permission"](g.web_user, "warehouse.manage"): abort(403)

    @app.get("/warehouses")
    @login_required
    def warehouses_page():
        if not app.extensions["kaanix_has_permission"](g.web_user, "warehouse.view"): abort(403)
        rows = db().scalars(select(Warehouse).where(Warehouse.company_id == g.web_user.company_id,
            Warehouse.branch_id.in_(branch_ids(g.web_user))).order_by(Warehouse.branch_id, Warehouse.name, Warehouse.id)).all()
        return render_template("warehouses.html", warehouses=rows, branches=db().scalars(select(Branch).where(Branch.company_id==g.web_user.company_id, Branch.id.in_(branch_ids(g.web_user))).order_by(Branch.name)).all(), types=sorted(TYPES), can_manage=app.extensions["kaanix_has_permission"](g.web_user, "warehouse.manage"))

    @app.post("/warehouses")
    @login_required
    def warehouse_create():
        require_manage()
        try: branch_id=permitted(request.form.get("branch_id"))
        except Exception as exc:
            if getattr(exc,"code",500)==422:flash("Please select a valid branch.","error");return redirect(url_for("warehouses_page"))
            raise
        name=request.form.get("name", "").strip()[:160]; code=request.form.get("code", "").strip().upper()[:50]; kind=request.form.get("warehouse_type", "MAIN").upper()
        if not name or not code or kind not in TYPES: flash("Name, code and a valid warehouse type are required.","error");return redirect(url_for("warehouses_page"))
        row=Warehouse(company_id=g.web_user.company_id, branch_id=branch_id, name=name, code=code, warehouse_type=kind,
            is_active=True, is_default=False, address=request.form.get("address","")[:1000], notes=request.form.get("notes","")[:2000], created_by_user_id=g.web_user.id, created_at_utc=now_utc(), updated_at_utc=now_utc())
        if request.form.get("is_default")=="1":
            for old in db().scalars(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==branch_id).with_for_update()): old.is_default=False
            row.is_default=True
        db().add(row)
        try: db().flush();audit("WAREHOUSE_CREATED",row);db().commit()
        except IntegrityError: db().rollback();flash("Warehouse code must be unique for this company.","error");return redirect(url_for("warehouses_page"))
        flash("Warehouse created.","success");return redirect(url_for("warehouses_page"))

    @app.post("/warehouses/<int:row_id>")
    @login_required
    def warehouse_update(row_id):
        require_manage(); row=warehouse(row_id, lock=True); name=request.form.get("name", "").strip()[:160]; code=request.form.get("code", "").strip().upper()[:50]; kind=request.form.get("warehouse_type", "MAIN").upper()
        if not name or not code or kind not in TYPES: flash("Name, code and a valid warehouse type are required.","error");return redirect(url_for("warehouses_page"))
        if request.form.get("is_default")=="1":
            for old in db().scalars(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==row.branch_id).with_for_update()): old.is_default=False
            row.is_default=True
        row.name=name; row.code=code; row.warehouse_type=kind; row.address=request.form.get("address","")[:1000]; row.notes=request.form.get("notes","")[:2000]; row.updated_at_utc=now_utc(); audit("WAREHOUSE_UPDATED",row); db().commit(); return redirect(url_for("warehouses_page"))

    @app.post("/warehouses/<int:row_id>/archive")
    @login_required
    def warehouse_archive(row_id):
        require_manage(); row=warehouse(row_id, lock=True)
        if row.is_default: flash("Assign another default warehouse before archiving this one.","error");return redirect(url_for("warehouses_page"))
        row.is_active=False; row.updated_at_utc=now_utc(); audit("WAREHOUSE_ARCHIVED",row); db().commit(); return redirect(url_for("warehouses_page"))

    @app.route("/stock/transfers", methods=["GET", "POST"])
    @login_required
    def stock_transfer():
        if not app.extensions["kaanix_has_permission"](g.web_user, "stock.transfer"): abort(403)
        warehouses=db().scalars(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id.in_(branch_ids(g.web_user)),Warehouse.is_active.is_(True)).order_by(Warehouse.name)).all()
        if request.method=="GET": return render_template("stock_transfer.html",warehouses=warehouses,error=None,reasons=TRANSFER_REASONS)
        try:
            source=warehouse(request.form.get("from_warehouse_id"), active=True, lock=True); target=warehouse(request.form.get("to_warehouse_id"), active=True, lock=True)
        except Exception as exc:
            if getattr(exc,"code",500) in {403,422}:
                return render_template("stock_transfer.html",warehouses=warehouses,error="Please select valid source and destination warehouses.",reasons=TRANSFER_REASONS),422
            raise
        if source.id==target.id or source.branch_id!=target.branch_id:
            return render_template("stock_transfer.html",warehouses=warehouses,error="Please select a different destination warehouse.",reasons=TRANSFER_REASONS),422
        try: qty=Decimal(str(request.form.get("quantity", "0"))); product_id=int(request.form.get("product_id", "0"))
        except (InvalidOperation, ValueError): return render_template("stock_transfer.html",warehouses=warehouses,error="Please select a product and enter a valid quantity.",reasons=TRANSFER_REASONS),422
        reason=request.form.get("reason","OTHER").strip().upper() or "OTHER";notes=request.form.get("notes","").strip()[:1000]
        if reason not in TRANSFER_REASONS:return render_template("stock_transfer.html",warehouses=warehouses,error="Please select a transfer reason.",reasons=TRANSFER_REASONS),422
        if qty<=0: return render_template("stock_transfer.html",warehouses=warehouses,error="Quantity must be positive.",reasons=TRANSFER_REASONS),422
        product=db().scalar(select(MasterProjection).where(MasterProjection.id==product_id,MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.product_type=="PRODUCT",MasterProjection.is_active.is_(True)))
        if not product: return render_template("stock_transfer.html",warehouses=warehouses,error="Please select a valid product.",reasons=TRANSFER_REASONS),422
        available=Decimal(str(db().scalar(select(func.coalesce(func.sum(StockMovement.quantity_delta),0)).where(StockMovement.company_id==g.web_user.company_id,StockMovement.branch_id==source.branch_id,StockMovement.warehouse_id==source.id,StockMovement.product_global_id==product.global_id)) or 0))
        if available<qty: return render_template("stock_transfer.html",warehouses=warehouses,error=f"Only {available} units are available in {source.name}.",reasons=TRANSFER_REASONS),422
        event_id=str(uuid.uuid4()); now=now_utc(); details={"from_warehouse_id":source.id,"to_warehouse_id":target.id,"reference":"WTR-"+event_id[:8].upper(),"reason":TRANSFER_REASONS[reason],"reason_code":reason,"notes":notes}
        db().add(StockMovement(company_id=g.web_user.company_id,branch_id=source.branch_id,warehouse_id=source.id,event_id=event_id,product_global_id=product.global_id,movement_type="TRANSFER_OUT",quantity_delta=-qty,occurred_at_utc=now,metadata_json=details))
        db().add(StockMovement(company_id=g.web_user.company_id,branch_id=target.branch_id,warehouse_id=target.id,event_id=event_id,product_global_id=product.global_id,movement_type="TRANSFER_IN",quantity_delta=qty,occurred_at_utc=now,metadata_json=details))
        audit("STOCK_TRANSFER_POSTED",source,{**details,"product_global_id":product.global_id,"quantity":str(qty)}); db().commit(); flash("Stock transfer posted.","success"); return redirect(url_for("stock_history"))

    @app.get("/stock/transfers/products")
    @login_required
    def stock_transfer_products():
        if not app.extensions["kaanix_has_permission"](g.web_user, "stock.transfer"): abort(403)
        q=request.args.get("q","").strip()[:100];source_id=request.args.get("warehouse_id",type=int)
        if len(q)<2:return jsonify(items=[])
        match="%"+q+"%"
        rows=db().scalars(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.product_type=="PRODUCT",MasterProjection.is_active.is_(True),or_(MasterProjection.name.ilike(match),MasterProjection.attributes["barcode"].as_string().ilike(match),MasterProjection.attributes["sku"].as_string().ilike(match),MasterProjection.attributes["code"].as_string().ilike(match))).order_by(MasterProjection.name,MasterProjection.id).limit(20)).all()
        available={}
        if source_id:
            source=db().scalar(select(Warehouse).where(Warehouse.id==source_id,Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id.in_(branch_ids(g.web_user)),Warehouse.is_active.is_(True)))
            if source:
                gids=[r.global_id for r in rows]
                available=dict(db().execute(select(StockMovement.product_global_id,func.coalesce(func.sum(StockMovement.quantity_delta),0)).where(StockMovement.company_id==g.web_user.company_id,StockMovement.warehouse_id==source.id,StockMovement.product_global_id.in_(gids)).group_by(StockMovement.product_global_id)).all())
        items=[]
        for r in rows:
            attrs=r.attributes or {};barcode=attrs.get("barcode","");sku=attrs.get("sku","");code=attrs.get("code","")
            parts=[]
            if barcode:parts.append("Barcode: "+barcode)
            if sku:parts.append("SKU: "+sku)
            if code and code!=sku:parts.append("Code: "+code)
            shown_available=display_quantity(available.get(r.global_id,0));parts.append("Available: "+shown_available)
            items.append({"id":r.id,"name":r.name,"barcode":barcode,"sku":sku or code,"code":code,"available":shown_available,"detail":" | ".join(parts)})
        return jsonify(items=items)
