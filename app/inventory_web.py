"""Operational, tenant-scoped Cloud inventory routes and movement-ledger writes."""

import csv
import io
import json
import math
import os
import uuid
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from flask import Response, abort, flash, g, jsonify, redirect, render_template, request, send_file, url_for
from PIL import Image, UnidentifiedImageError
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from .models import (Branch, CompanySettings, FinancialLine, FinancialProjection, InventoryAudit, InventoryCategory, InventoryBrand, InventoryCategoryBrand, InventoryManufacturer, MasterProjection, ReturnDocument, ReturnLine, SecurityAudit,
                     ProductBarcode, StockMovement, Warehouse, now_utc)
from .barcode_allocator import allocate_barcode

WRITE_ROLES = {"OWNER", "ADMIN", "MANAGER"}
ADJUSTMENT_REASONS = {"PHYSICAL_COUNT", "DAMAGED", "EXPIRED", "LOST", "FOUND", "DATA_CORRECTION", "OTHER"}


def _decimal(value, label, minimum=Decimal("0")):
    try: result = Decimal(str(value or "0"))
    except (InvalidOperation, TypeError, ValueError): raise ValueError(f"Invalid {label}")
    if not result.is_finite() or result < minimum: raise ValueError(f"Invalid {label}")
    return result


def _quantity(value, label="quantity", allow_zero=True):
    result = _decimal(value, label)
    if not allow_zero and result <= 0: raise ValueError(f"{label.title()} must be greater than zero")
    if result > 100000000: raise ValueError(f"Invalid {label}")
    return result


def register_inventory_routes(app, db, branch_ids, login_required, has_permission):
    def can_view_cost():
        return has_permission(g.web_user, "products.cost_price")

    def barcode_required():
        if not has_permission(g.web_user, "products.view"):
            abort(403)
    def image_root():
        return Path(os.environ.get("KAANIX_UPLOAD_DIR",str(Path(app.instance_path)/"kaanix-uploads")))
    def image_path(product,ext):
        return image_root()/str(product.company_id)/"products"/(product.global_id+"."+ext)
    def image_upload(upload):
        if not upload or not upload.filename:return None
        raw=upload.read(2*1024*1024+1)
        if not raw or len(raw)>2*1024*1024:raise ValueError("Product image must not exceed 2 MiB")
        try:
            source=Image.open(io.BytesIO(raw));source.verify();source=Image.open(io.BytesIO(raw));source.load()
            if source.width<1 or source.height<1 or source.width*source.height>20_000_000:raise ValueError("Product image dimensions are invalid")
            fmt=(source.format or "").upper();ext={"PNG":"png","JPEG":"jpg","WEBP":"webp"}.get(fmt)
            if not ext:raise ValueError("Product image must be a valid PNG, JPG, or WebP image")
            # Preserve the complete user image.  Thumbnailing is non-destructive;
            # presentation surfaces use object-fit:contain for clean letterboxing.
            source.thumbnail((1200,1200));output=io.BytesIO()
            if ext=="jpg":source.convert("RGB").save(output,"JPEG",quality=86,optimize=True)
            elif ext=="png":source.save(output,"PNG",optimize=True)
            else:source.save(output,"WEBP",quality=86,method=4)
            data=output.getvalue()
            if len(data)>2*1024*1024:raise ValueError("Optimized product image exceeds 2 MiB")
            return ext,data
        except (UnidentifiedImageError,OSError,ValueError) as exc:
            if isinstance(exc,ValueError):raise
            raise ValueError("Product image must be a valid PNG, JPG, or WebP image") from exc
    def store_image(product,payload):
        ext,data=payload;attrs=dict(product.attributes or {});old=attrs.get("image_ext","")
        folder=image_path(product,ext).parent;folder.mkdir(parents=True,exist_ok=True)
        temporary=folder/(product.global_id+"."+uuid.uuid4().hex+".tmp");temporary.write_bytes(data)
        os.replace(temporary,image_path(product,ext))
        if old and old!=ext:
            stale=image_path(product,old)
            if stale.is_file():stale.unlink()
        attrs["image_ext"]=ext;attrs["image_version"]=uuid.uuid4().hex[:12];product.attributes=attrs
        audit("PRODUCT_IMAGE_REPLACED" if old else "PRODUCT_IMAGE_ADDED",product,details={"format":ext,"bytes":len(data)})
    def remove_image(product):
        attrs=dict(product.attributes or {});old=attrs.pop("image_ext","");attrs.pop("image_version",None)
        if old:
            path=image_path(product,old)
            if path.is_file():path.unlink()
            product.attributes=attrs;audit("PRODUCT_IMAGE_REMOVED",product,details={"format":old})
    def page_window(total):
        requested=request.args.get("per_page",25,type=int);per_page=requested if requested in {25,50,100} else 25
        pages=max(1,math.ceil(total/per_page));page=min(max(1,request.args.get("page",1,type=int)),pages)
        return {"page":page,"pages":pages,"total":total,"per_page":per_page,
            "first":(page-1)*per_page+1 if total else 0,"last":min(page*per_page,total)}
    def write_required(view):
        from functools import wraps
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.web_user.role not in WRITE_ROLES: abort(403)
            return view(*args, **kwargs)
        return wrapped

    def allowed_branches():
        ids = branch_ids(g.web_user)
        return db().scalars(select(Branch).where(Branch.company_id == g.web_user.company_id,
            Branch.id.in_(ids)).order_by(Branch.name)).all()

    def permitted_branch(raw):
        try: branch_id = int(raw)
        except (TypeError, ValueError): abort(422, "Valid branch required")
        if branch_id not in branch_ids(g.web_user): abort(403)
        return branch_id

    def product_by_id(row_id, active=None, lock=False):
        filters = [MasterProjection.id == row_id, MasterProjection.company_id == g.web_user.company_id,
                   MasterProjection.entity_type == "PRODUCT"]
        if active is not None: filters.append(MasterProjection.is_active.is_(active))
        statement=select(MasterProjection).where(*filters)
        row = db().scalar(statement.with_for_update() if lock else statement)
        if not row: abort(404)
        return row

    def audit(action, entity, branch_id=None, details=None):
        db().add(InventoryAudit(company_id=g.web_user.company_id, branch_id=branch_id,
            user_id=g.web_user.id, action=action, entity_type="PRODUCT" if isinstance(entity, MasterProjection) else "CATEGORY",
            entity_global_id=entity.global_id if isinstance(entity, MasterProjection) else str(entity.id),
            details=details or {}, created_at_utc=now_utc()))
        db().add(SecurityAudit(company_id=g.web_user.company_id,branch_id=branch_id,user_id=g.web_user.id,username=g.web_user.username,action=action,module="INVENTORY",entity_type="PRODUCT" if isinstance(entity,MasterProjection) else "CATEGORY",entity_reference=entity.name if hasattr(entity,"name") else str(entity.id),details=details or {},created_at_utc=now_utc()))

    def activity(action, module, entity_type, reference, details=None, branch_id=None):
        db().add(SecurityAudit(company_id=g.web_user.company_id,branch_id=branch_id,user_id=g.web_user.id,
            username=g.web_user.username,action=action,module=module,entity_type=entity_type,
            entity_reference=str(reference)[:120],details=details or {},created_at_utc=now_utc()))

    def category_name(raw, required=True):
        name=str(raw or "").strip()[:120]
        if not name and not required: return "General"
        category=db().scalar(select(InventoryCategory).where(InventoryCategory.company_id==g.web_user.company_id,
            func.lower(InventoryCategory.name)==name.lower(),InventoryCategory.is_active.is_(True)))
        if not category: raise ValueError("Select an active category")
        return category.name

    def brand_name(raw, category, auto_link=False):
        name=str(raw or "").strip()[:120]
        if not name:
            return ""

        brand=db().scalar(select(InventoryBrand).where(
            InventoryBrand.company_id==g.web_user.company_id,
            func.lower(InventoryBrand.name)==name.lower(),
            InventoryBrand.is_active.is_(True),
        ))
        if not brand:
            raise ValueError("Select an active brand")

        category_row=db().scalar(select(InventoryCategory).where(
            InventoryCategory.company_id==g.web_user.company_id,
            func.lower(InventoryCategory.name)==str(category or "").lower(),
            InventoryCategory.is_active.is_(True),
        ))
        if not category_row:
            raise ValueError("Select an active category")

        linked=db().scalar(select(InventoryCategoryBrand.id).where(
            InventoryCategoryBrand.company_id==g.web_user.company_id,
            InventoryCategoryBrand.category_id==category_row.id,
            InventoryCategoryBrand.brand_id==brand.id,
        ))
        if not linked and auto_link:
            db().add(InventoryCategoryBrand(
                company_id=g.web_user.company_id,
                category_id=category_row.id,
                brand_id=brand.id,
                created_at_utc=now_utc(),
            ))
            audit("CATEGORY_BRAND_LINKED",brand,details={
                "category_id":category_row.id,
                "category":category_row.name,
                "brand_id":brand.id,
                "brand":brand.name,
                "source":"PRODUCT_SAVE",
            })

        return brand.name

    def barcode_available(code, excluding=None):
        code=str(code or "").strip()[:120]
        if not code:return ""
        if any(ord(character)<32 or ord(character)>126 for character in code):
            raise ValueError("Barcode must contain printable ASCII characters")
        registry=db().scalar(select(ProductBarcode).where(ProductBarcode.company_id==g.web_user.company_id,
            ProductBarcode.barcode==code,ProductBarcode.is_active.is_(True),
            ProductBarcode.product_global_id != (excluding or "")))
        legacy=db().scalar(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,
            MasterProjection.entity_type=="PRODUCT",MasterProjection.is_active.is_(True),
            MasterProjection.global_id != (excluding or ""),MasterProjection.attributes["barcode"].as_string()==code))
        if registry or legacy: raise ValueError("Barcode is already assigned to an active product")
        return code

    def set_barcode(product, code):
        row=db().scalar(select(ProductBarcode).where(ProductBarcode.company_id==g.web_user.company_id,
            ProductBarcode.product_global_id==product.global_id))
        if code:
            if row: row.barcode=code;row.is_active=product.is_active;row.updated_at_utc=now_utc()
            else: db().add(ProductBarcode(company_id=g.web_user.company_id,product_global_id=product.global_id,
                barcode=code,is_active=product.is_active,updated_at_utc=now_utc()))
        elif row: db().delete(row)

    def create_product_from_form(branch_raw, allow_opening_stock=True, source="CLOUD_INVENTORY"):
        """Create one canonical product master using the normal inventory validation pipeline."""
        image=image_upload(request.files.get("product_image"))
        name=request.form.get("name","").strip()[:250]
        if not name:raise ValueError("Product name is required")
        branch_id=permitted_branch(branch_raw);category=category_name(request.form.get("category"));product_type=request.form.get("product_type","PRODUCT").strip().upper()
        if product_type not in {"PRODUCT","SERVICE","DELIVERY"}:raise ValueError("Invalid Item Type")
        brand=brand_name(request.form.get("brand"),category,auto_link=True)
        requested_barcode=barcode_available(request.form.get("barcode"));barcode=requested_barcode or allocate_barcode(db(),g.web_user.company_id,"product")
        purchase=_decimal(request.form.get("purchase_price",0) if product_type=="PRODUCT" else 0,"purchase price");selling=_decimal(request.form.get("selling_price"),"selling price");wholesale=_decimal(request.form.get("wholesale_price",selling) if product_type=="PRODUCT" else selling,"wholesale price")
        low=_quantity(request.form.get("low_stock_level",0) if product_type=="PRODUCT" else 0,"low stock level")
        opening=_quantity(request.form.get("opening_stock"),"opening stock") if allow_opening_stock and product_type=="PRODUCT" else Decimal("0")
        warehouse=warehouse_for(request.form.get("warehouse_id"),branch_id) if opening else None
        gid=str(uuid.uuid4());attrs={"barcode":barcode,"category":category,"brand":brand,"purchase_price":str(purchase),
            "selling_price":str(selling),"wholesale_price":str(wholesale),"low_stock_level":str(low),"source":source}
        product=MasterProjection(company_id=g.web_user.company_id,branch_id=branch_id,entity_type="PRODUCT",product_type=product_type,
            global_id=gid,name=name,attributes=attrs,is_active=request.form.get("is_active")=="1",updated_at_utc=now_utc())
        db().add(product);db().flush();set_barcode(product,barcode)
        if opening:
            db().add(StockMovement(company_id=g.web_user.company_id,branch_id=branch_id,warehouse_id=warehouse.id,event_id=str(uuid.uuid4()),
                product_global_id=gid,movement_type="OPENING_STOCK",quantity_delta=opening,occurred_at_utc=now_utc(),
                metadata_json={"source":"CLOUD_INVENTORY","user_id":g.web_user.id,"reason":"Initial opening stock","unit_cost":str(purchase)}))
        audit("PRODUCT_CREATED",product,branch_id,{"opening_stock":str(opening),"attributes":attrs,"creation_source":source})
        activity("PRODUCT_BARCODE_ASSIGNED" if requested_barcode else "PRODUCT_BARCODE_AUTO_GENERATED","BARCODE","PRODUCT",product.name,{"barcode":barcode},branch_id)
        if image:store_image(product,image)
        return product

    app.extensions["kaanix_create_product_from_form"]=create_product_from_form

    def stock_for(gid, branch_id):
        return Decimal(str(db().scalar(select(func.coalesce(func.sum(StockMovement.quantity_delta),0)).where(
            StockMovement.company_id==g.web_user.company_id,StockMovement.branch_id==branch_id,
            StockMovement.product_global_id==gid)) or 0))

    def warehouse_for(raw, branch_id, active=True):
        try: warehouse_id=int(raw)
        except (TypeError,ValueError):raise ValueError("Select a valid warehouse")
        row=db().scalar(select(Warehouse).where(Warehouse.id==warehouse_id,Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==branch_id,Warehouse.is_active.is_(active)))
        if not row:raise PermissionError("Warehouse is unavailable")
        return row

    @app.get("/products")
    @login_required
    def products_page():
        branches=allowed_branches();ids=[x.id for x in branches]
        selected=request.args.get("branch_id",type=int) or (ids[0] if len(ids)==1 else 0)
        if selected and selected not in ids:abort(403)
        stock_scope=[StockMovement.company_id==g.web_user.company_id,StockMovement.branch_id.in_([selected] if selected else ids)]
        stock_sub=select(StockMovement.product_global_id,func.coalesce(func.sum(StockMovement.quantity_delta),0).label("stock")).where(*stock_scope).group_by(StockMovement.product_global_id).subquery()
        stock_value=func.coalesce(stock_sub.c.stock,0)
        filters=[MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT"]
        q=request.args.get("q","").strip()[:120];category=request.args.get("category","").strip()[:120]
        brand=request.args.get("brand","").strip()[:120]
        active=request.args.get("active","active");status=request.args.get("stock_status","")
        if q:filters.append(or_(MasterProjection.name.ilike("%"+q+"%"),MasterProjection.attributes["barcode"].as_string().ilike("%"+q+"%"),MasterProjection.attributes["category"].as_string().ilike("%"+q+"%")))
        if category:filters.append(func.lower(MasterProjection.attributes["category"].as_string())==category.lower())
        if brand:filters.append(MasterProjection.attributes["brand"].as_string().ilike("%"+brand+"%"))
        if active=="active":filters.append(MasterProjection.is_active.is_(True))
        elif active=="archived":filters.append(MasterProjection.is_active.is_(False))
        low=func.coalesce(MasterProjection.attributes["low_stock_level"].as_float(),0)
        if status=="out":filters.extend((MasterProjection.product_type=="PRODUCT",stock_value<=0))
        elif status=="low":filters.extend((MasterProjection.product_type=="PRODUCT",stock_value>0,stock_value<=low))
        stmt=select(MasterProjection,stock_value.label("stock")).outerjoin(stock_sub,stock_sub.c.product_global_id==MasterProjection.global_id).where(*filters)
        count_stmt=select(func.count()).select_from(stmt.subquery());total=int(db().scalar(count_stmt) or 0)
        result=page_window(total);rows=db().execute(stmt.order_by(MasterProjection.name,MasterProjection.id).limit(result["per_page"]).offset((result["page"]-1)*result["per_page"])).all()
        categories=db().scalars(select(InventoryCategory).where(InventoryCategory.company_id==g.web_user.company_id,InventoryCategory.is_active.is_(True)).order_by(InventoryCategory.name)).all()
        all_products=db().scalars(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,
            MasterProjection.entity_type=="PRODUCT",MasterProjection.is_active.is_(True))).all()
        stock_map=dict(db().execute(select(StockMovement.product_global_id,func.sum(StockMovement.quantity_delta)).where(*stock_scope).group_by(StockMovement.product_global_id)).all())
        inventory_products=[p for p in all_products if (p.product_type or "PRODUCT")=="PRODUCT"]
        summary={"active":len(all_products),"units":sum(Decimal(str(stock_map.get(p.global_id,0) or 0)) for p in inventory_products),
            "cost":sum(Decimal(str(stock_map.get(p.global_id,0) or 0))*Decimal(str((p.attributes or {}).get("purchase_price",0) or 0)) for p in inventory_products),
            "retail":sum(Decimal(str(stock_map.get(p.global_id,0) or 0))*Decimal(str((p.attributes or {}).get("selling_price",0) or 0)) for p in inventory_products)}
        summary["low"]=sum(1 for p in inventory_products if 0<Decimal(str(stock_map.get(p.global_id,0) or 0))<=Decimal(str((p.attributes or {}).get("low_stock_level",0) or 0)))
        summary["out"]=sum(1 for p in inventory_products if Decimal(str(stock_map.get(p.global_id,0) or 0))<=0)
        result.update(rows=rows)
        return render_template("inventory_products.html",result=result,branches=branches,selected_branch=selected,can_view_cost=can_view_cost(),
            categories=categories,summary=summary,can_write=g.web_user.role in WRITE_ROLES)

    def product_form_masters():
        categories=db().scalars(
            select(InventoryCategory).where(
                InventoryCategory.company_id==g.web_user.company_id,
                InventoryCategory.is_active.is_(True),
            ).order_by(InventoryCategory.name)
        ).all()

        brands=db().scalars(
            select(InventoryBrand).where(
                InventoryBrand.company_id==g.web_user.company_id,
                InventoryBrand.is_active.is_(True),
            ).order_by(InventoryBrand.name)
        ).all()

        active_brand_names=[brand.name for brand in brands]
        brands_by_category={
            category.id:list(active_brand_names)
            for category in categories
        }

        return categories,brands_by_category

    @app.route("/products/new",methods=["GET","POST"])
    @write_required
    def product_create():
        branches=allowed_branches();categories,brands_by_category=product_form_masters()
        warehouses=db().scalars(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id.in_([b.id for b in branches]),Warehouse.is_active.is_(True)).order_by(Warehouse.name)).all()
        if request.method=="GET":return render_template("inventory_product_form.html",product=None,branches=branches,warehouses=warehouses,categories=categories,brands_by_category=brands_by_category)
        try:
            product=create_product_from_form(request.form.get("branch_id"))
            db().commit()
            flash("Product created and opening stock recorded.","success");return redirect(url_for("product_detail",row_id=product.id))
        except PermissionError:db().rollback();abort(403)
        except (ValueError,IntegrityError) as exc:
            db().rollback();flash(str(getattr(exc,"orig",exc)),"error");return render_template("inventory_product_form.html",product=None,branches=branches,warehouses=warehouses,categories=categories,brands_by_category=brands_by_category),422

    @app.route("/products/<int:row_id>/edit",methods=["GET","POST"])
    @write_required
    def product_edit(row_id):
        product=product_by_id(row_id);branches=allowed_branches();categories,brands_by_category=product_form_masters()
        if request.method=="GET":return render_template("inventory_product_form.html",product=product,branches=branches,warehouses=[],categories=categories,brands_by_category=brands_by_category)
        try:
            image=image_upload(request.files.get("product_image"));remove=request.form.get("remove_image")=="1"
            name=request.form.get("name","").strip()[:250]
            if not name:raise ValueError("Product name is required")
            product_type=request.form.get("product_type",product.product_type or "PRODUCT").strip().upper()
            if product_type not in {"PRODUCT","SERVICE","DELIVERY"}:raise ValueError("Invalid Item Type")
            category=category_name(request.form.get("category"))
            brand=brand_name(request.form.get("brand"),category,auto_link=True)
            barcode=barcode_available(request.form.get("barcode"),product.global_id)
            before={"name":product.name,"attributes":dict(product.attributes or {})};attrs=dict(product.attributes or {})
            attrs.update(barcode=barcode,category=category,brand=brand,purchase_price=str(_decimal(request.form.get("purchase_price",0) if product_type=="PRODUCT" else 0,"purchase price")),
                selling_price=str(_decimal(request.form.get("selling_price"),"selling price")),wholesale_price=str(_decimal(request.form.get("wholesale_price",request.form.get("selling_price")) if product_type=="PRODUCT" else request.form.get("selling_price"),"wholesale price")),
                low_stock_level=str(_quantity(request.form.get("low_stock_level",0) if product_type=="PRODUCT" else 0,"low stock level")))
            product.name=name;product.product_type=product_type;product.attributes=attrs;product.updated_at_utc=now_utc();set_barcode(product,barcode)
            audit("PRODUCT_EDITED",product,None,{"before":before,"after":{"name":name,"attributes":attrs}})
            if before["attributes"].get("barcode","")!=barcode:activity("PRODUCT_BARCODE_CHANGED","BARCODE","PRODUCT",product.name,{"old_barcode":before["attributes"].get("barcode","") or "Unassigned","new_barcode":barcode or "Unassigned"},product.branch_id)
            if remove:remove_image(product)
            elif image:store_image(product,image)
            db().commit()
            flash("Product updated. Historical transaction prices were not changed.","success");return redirect(url_for("product_detail",row_id=row_id))
        except (ValueError,IntegrityError) as exc:
            db().rollback();flash(str(getattr(exc,"orig",exc)),"error");return render_template("inventory_product_form.html",product=product,branches=branches,warehouses=[],categories=categories,brands_by_category=brands_by_category),422

    @app.post("/products/<int:row_id>/toggle")
    @write_required
    def product_toggle(row_id):
        product=product_by_id(row_id)
        try:
            if not product.is_active:barcode_available((product.attributes or {}).get("barcode",""),product.global_id)
            product.is_active=not product.is_active;product.updated_at_utc=now_utc()
            registry=db().scalar(select(ProductBarcode).where(ProductBarcode.company_id==g.web_user.company_id,
                ProductBarcode.product_global_id==product.global_id))
            if registry:registry.is_active=product.is_active;registry.updated_at_utc=now_utc()
            audit("PRODUCT_REACTIVATED" if product.is_active else "PRODUCT_ARCHIVED",product);db().commit()
            return redirect(url_for("products_page"))
        except (ValueError,PermissionError) as exc:db().rollback();flash(str(exc),"error");return redirect(url_for("product_detail",row_id=row_id))

    @app.get("/products/<int:row_id>")
    @login_required
    def product_detail(row_id):
        product=product_by_id(row_id);ids=branch_ids(g.web_user)
        branches=allowed_branches();stocks=dict(db().execute(select(StockMovement.branch_id,func.sum(StockMovement.quantity_delta)).where(
            StockMovement.company_id==g.web_user.company_id,StockMovement.product_global_id==product.global_id,
            StockMovement.branch_id.in_(ids)).group_by(StockMovement.branch_id)).all())
        movements=db().scalars(select(StockMovement).where(StockMovement.company_id==g.web_user.company_id,
            StockMovement.product_global_id==product.global_id,StockMovement.branch_id.in_(ids)).order_by(
            StockMovement.occurred_at_utc.desc(),StockMovement.id.desc()).limit(12)).all()
        sales=db().execute(select(FinancialLine).where(FinancialLine.company_id==g.web_user.company_id,
            FinancialLine.parent_type=="SALE",FinancialLine.product_global_id==product.global_id).order_by(FinancialLine.id.desc()).limit(8)).scalars().all()
        purchases=db().execute(select(FinancialLine).where(FinancialLine.company_id==g.web_user.company_id,
            FinancialLine.parent_type=="PURCHASE",FinancialLine.product_global_id==product.global_id).order_by(FinancialLine.id.desc()).limit(8)).scalars().all()
        sale_returns=db().execute(select(ReturnLine,ReturnDocument).join(ReturnDocument,ReturnDocument.id==ReturnLine.return_id).where(ReturnDocument.company_id==g.web_user.company_id,ReturnDocument.return_type=="SALE_RETURN",ReturnDocument.status=="POSTED",ReturnLine.product_global_id==product.global_id).order_by(ReturnDocument.created_at_utc.desc()).limit(8)).all()
        gids=[x.parent_global_id for x in sales+purchases]
        documents=dict(db().execute(select(FinancialProjection.global_id,FinancialProjection.document_number).where(FinancialProjection.company_id==g.web_user.company_id,FinancialProjection.global_id.in_(gids))).all()) if gids else {}
        branch_names={row.id:row.name for row in branches}
        warehouse_ids={row.warehouse_id for row in movements if row.warehouse_id}
        warehouse_names=dict(db().execute(select(Warehouse.id,Warehouse.name).where(Warehouse.company_id==g.web_user.company_id,Warehouse.id.in_(warehouse_ids))).all()) if warehouse_ids else {}
        warehouses=db().scalars(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id.in_(ids),Warehouse.is_active.is_(True)).order_by(Warehouse.branch_id,Warehouse.name)).all()
        return render_template("inventory_product_detail.html",product=product,branches=branches,warehouses=warehouses,stocks=stocks,
            movements=movements,sales=sales,sale_returns=sale_returns,purchases=purchases,documents=documents,branch_names=branch_names,
            warehouse_names=warehouse_names,can_write=g.web_user.role in WRITE_ROLES,can_view_cost=can_view_cost())

    @app.get("/products/<int:row_id>/image",endpoint="product_image")
    @login_required
    def product_image(row_id):
        product=product_by_id(row_id);ext=(product.attributes or {}).get("image_ext","")
        if ext not in {"png","jpg","webp"}:abort(404)
        path=image_path(product,ext)
        if not path.is_file():abort(404)
        return send_file(path,mimetype={"png":"image/png","jpg":"image/jpeg","webp":"image/webp"}[ext],max_age=86400,conditional=True)

    @app.post("/products/<int:row_id>/adjust")
    @write_required
    def stock_adjust(row_id):
        product=product_by_id(row_id,True,lock=True)
        if (product.product_type or "PRODUCT")!="PRODUCT":abort(422,"Only Product items have inventory stock")
        try:
            branch_id=permitted_branch(request.form.get("branch_id"));warehouse=warehouse_for(request.form.get("warehouse_id"),branch_id);quantity=_quantity(request.form.get("quantity"),allow_zero=False)
            direction=request.form.get("direction");reason=request.form.get("reason","")
            if direction not in {"INCREASE","DECREASE"}:raise ValueError("Select increase or decrease")
            if reason not in ADJUSTMENT_REASONS:raise ValueError("Adjustment reason is required")
            delta=quantity if direction=="INCREASE" else -quantity
            available=Decimal(str(db().scalar(select(func.coalesce(func.sum(StockMovement.quantity_delta),0)).where(StockMovement.company_id==g.web_user.company_id,StockMovement.branch_id==branch_id,StockMovement.warehouse_id==warehouse.id,StockMovement.product_global_id==product.global_id)) or 0))
            if available+delta<0:raise ValueError("Adjustment cannot reduce stock below zero")
            movement=StockMovement(company_id=g.web_user.company_id,branch_id=branch_id,warehouse_id=warehouse.id,event_id=str(uuid.uuid4()),
                product_global_id=product.global_id,movement_type="ADJUSTMENT",quantity_delta=delta,occurred_at_utc=now_utc(),
                metadata_json={"source":"CLOUD_INVENTORY","user_id":g.web_user.id,"reason":reason,
                    "notes":request.form.get("notes","").strip()[:500],"warehouse_id":warehouse.id,"warehouse_name":warehouse.name})
            db().add(movement);audit("STOCK_ADJUSTED",product,branch_id,{"delta":str(delta),"reason":reason,"warehouse":warehouse.name});db().commit()
            flash("Stock adjustment recorded in movement history.","success");return redirect(url_for("product_detail",row_id=row_id))
        except PermissionError:db().rollback();abort(403)
        except ValueError as exc:db().rollback();flash(str(exc),"error");return redirect(url_for("product_detail",row_id=row_id))

    def master_model(kind):
        models={
            "category":InventoryCategory,
            "brand":InventoryBrand,
            "manufacturer":InventoryManufacturer,
        }
        model=models.get(kind)
        if not model:abort(404)
        return model

    def master_label(kind):
        return {
            "category":"Category",
            "brand":"Brand",
            "manufacturer":"Manufacturer",
        }.get(kind,"Master")

    @app.route("/categories",methods=["GET","POST"])
    @login_required
    def categories_page():
        if request.method=="POST":
            if g.web_user.role not in WRITE_ROLES:abort(403)
            kind=request.form.get("kind","category").strip().lower()
            model=master_model(kind);label=master_label(kind)
            name=request.form.get("name","").strip()[:120]
            if not name:abort(422,label+" name is required")
            if db().scalar(select(model.id).where(
                    model.company_id==g.web_user.company_id,
                    func.lower(model.name)==name.lower())):
                abort(422,label+" already exists")
            row=model(
                company_id=g.web_user.company_id,
                name=name,
                is_active=True,
                created_at_utc=now_utc(),
                updated_at_utc=now_utc(),
            )
            db().add(row)
            try:
                db().flush()
                audit(kind.upper()+"_CREATED",row,details={"name":name})
                db().commit()
            except IntegrityError:
                db().rollback()
                abort(422,label+" already exists")
            return redirect(url_for("categories_page") + ("#brand-management" if kind=="brand" else ""))

        def load_master(model,prefix):
            query=request.args.get(prefix+"_q","").strip()[:120]
            status=request.args.get(prefix+"_status","")
            filters=[model.company_id==g.web_user.company_id]
            if query:filters.append(model.name.ilike("%"+query+"%"))
            if status=="active":filters.append(model.is_active.is_(True))
            elif status=="archived":filters.append(model.is_active.is_(False))
            return db().scalars(
                select(model).where(*filters).order_by(model.name,model.id)
            ).all()

        categories=load_master(InventoryCategory,"category")
        brands=load_master(InventoryBrand,"brand")

        brand_links=db().execute(
            select(
                InventoryCategoryBrand.category_id,
                InventoryBrand,
            )
            .join(
                InventoryBrand,
                InventoryBrand.id==InventoryCategoryBrand.brand_id,
            )
            .where(
                InventoryCategoryBrand.company_id==g.web_user.company_id,
                InventoryBrand.company_id==g.web_user.company_id,
            )
            .order_by(
                InventoryCategoryBrand.category_id,
                InventoryBrand.name,
                InventoryBrand.id,
            )
        ).all()

        brands_by_category={}
        for category_id,brand in brand_links:
            brands_by_category.setdefault(category_id,[]).append(brand)

        return render_template(
            "inventory_categories.html",
            categories=categories,
            brands=brands,
            brands_by_category=brands_by_category,
            can_write=g.web_user.role in WRITE_ROLES,
        )

    @app.post("/products/quick-add-category")
    @write_required
    def product_quick_add_category():
        name=str(request.form.get("name","")).strip()[:120]
        if not name:
            return jsonify(ok=False,error="Category name is required"),422

        existing=db().scalar(select(InventoryCategory).where(
            InventoryCategory.company_id==g.web_user.company_id,
            func.lower(InventoryCategory.name)==name.lower(),
        ))

        if existing:
            if not existing.is_active:
                return jsonify(
                    ok=False,
                    error="This category exists but is archived. Reactivate it from Categories."
                ),422

            return jsonify(
                ok=True,
                created=False,
                id=existing.id,
                name=existing.name,
            )

        row=InventoryCategory(
            company_id=g.web_user.company_id,
            name=name,
            is_active=True,
            created_at_utc=now_utc(),
            updated_at_utc=now_utc(),
        )
        db().add(row)

        try:
            db().flush()
            audit("CATEGORY_CREATED",row,details={
                "name":name,
                "source":"PRODUCT_QUICK_ADD",
            })
            db().commit()

            return jsonify(
                ok=True,
                created=True,
                id=row.id,
                name=row.name,
            )

        except IntegrityError:
            db().rollback()
            return jsonify(ok=False,error="Category already exists"),422


    @app.post("/products/quick-add-brand")
    @write_required
    def product_quick_add_brand():
        category_name_value=str(request.form.get("category","")).strip()[:120]
        brand_name_value=str(request.form.get("name","")).strip()[:120]

        if not category_name_value:
            return jsonify(ok=False,error="Select a category first"),422

        if not brand_name_value:
            return jsonify(ok=False,error="Brand name is required"),422

        category=db().scalar(select(InventoryCategory).where(
            InventoryCategory.company_id==g.web_user.company_id,
            func.lower(InventoryCategory.name)==category_name_value.lower(),
            InventoryCategory.is_active.is_(True),
        ))

        if not category:
            return jsonify(ok=False,error="Select an active category first"),422

        brand=db().scalar(select(InventoryBrand).where(
            InventoryBrand.company_id==g.web_user.company_id,
            func.lower(InventoryBrand.name)==brand_name_value.lower(),
        ))

        brand_created=False

        if brand:
            if not brand.is_active:
                return jsonify(
                    ok=False,
                    error="This brand exists but is archived. Reactivate it from Categories."
                ),422
        else:
            brand=InventoryBrand(
                company_id=g.web_user.company_id,
                name=brand_name_value,
                is_active=True,
                created_at_utc=now_utc(),
                updated_at_utc=now_utc(),
            )
            db().add(brand)
            db().flush()
            brand_created=True

            audit("BRAND_CREATED",brand,details={
                "name":brand.name,
                "source":"PRODUCT_QUICK_ADD",
            })

        link=db().scalar(select(InventoryCategoryBrand).where(
            InventoryCategoryBrand.company_id==g.web_user.company_id,
            InventoryCategoryBrand.category_id==category.id,
            InventoryCategoryBrand.brand_id==brand.id,
        ))

        link_created=False

        if not link:
            link=InventoryCategoryBrand(
                company_id=g.web_user.company_id,
                category_id=category.id,
                brand_id=brand.id,
                created_at_utc=now_utc(),
            )
            db().add(link)
            link_created=True

            audit("CATEGORY_BRAND_LINKED",brand,details={
                "category_id":category.id,
                "category":category.name,
                "brand_id":brand.id,
                "brand":brand.name,
                "source":"PRODUCT_QUICK_ADD",
            })

        try:
            db().commit()

            return jsonify(
                ok=True,
                brand_created=brand_created,
                link_created=link_created,
                category_id=category.id,
                category=category.name,
                brand_id=brand.id,
                brand=brand.name,
            )

        except IntegrityError:
            db().rollback()
            return jsonify(
                ok=False,
                error="Brand or category relationship already exists"
            ),422


    @app.post("/categories/<kind>/<int:row_id>/edit")
    @write_required
    def category_edit(kind,row_id):
        model=master_model(kind);label=master_label(kind)
        row=db().scalar(select(model).where(
            model.id==row_id,
            model.company_id==g.web_user.company_id,
        ))
        if not row:abort(404)

        name=request.form.get("name","").strip()[:120]
        if not name:abort(422,label+" name is required")

        if db().scalar(select(model.id).where(
                model.company_id==g.web_user.company_id,
                func.lower(model.name)==name.lower(),
                model.id!=row.id)):
            abort(422,label+" already exists")

        old=row.name
        row.name=name
        row.updated_at_utc=now_utc()

        # Existing category behavior is intentionally preserved:
        # renaming a category updates matching product category attributes.
        if kind=="category":
            products=db().scalars(select(MasterProjection).where(
                MasterProjection.company_id==g.web_user.company_id,
                MasterProjection.entity_type=="PRODUCT",
                MasterProjection.attributes["category"].as_string()==old,
            )).all()
            for product in products:
                attrs=dict(product.attributes or {})
                attrs["category"]=name
                product.attributes=attrs
                product.updated_at_utc=now_utc()

        try:
            audit(kind.upper()+"_RENAMED",row,details={"from":old,"to":name})
            db().commit()
        except IntegrityError:
            db().rollback()
            abort(422,label+" already exists")

        return redirect(url_for("categories_page") + ("#brand-management" if kind=="brand" else ""))

    @app.post("/categories/<kind>/<int:row_id>/toggle")
    @write_required
    def category_toggle(kind,row_id):
        model=master_model(kind)
        row=db().scalar(select(model).where(
            model.id==row_id,
            model.company_id==g.web_user.company_id,
        ))
        if not row:abort(404)

        row.is_active=not row.is_active
        row.updated_at_utc=now_utc()
        audit(
            kind.upper()+("_REACTIVATED" if row.is_active else "_ARCHIVED"),
            row,
        )
        db().commit()
        return redirect(url_for("categories_page") + ("#brand-management" if kind=="brand" else ""))

    @app.get("/stock")
    @login_required
    def stock_page():
        ids=branch_ids(g.web_user);branch_id=request.args.get("branch_id",type=int)
        if branch_id and branch_id not in ids:abort(403)
        filters=[StockMovement.company_id==g.web_user.company_id,StockMovement.branch_id.in_([branch_id] if branch_id else ids)]
        q=request.args.get("q","").strip()[:120];category=request.args.get("category","").strip()[:120]
        product_filters=[MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.product_type=="PRODUCT"]
        if q:product_filters.append(or_(MasterProjection.name.ilike("%"+q+"%"),MasterProjection.attributes["barcode"].as_string().ilike("%"+q+"%"),MasterProjection.attributes["category"].as_string().ilike("%"+q+"%")))
        if category:product_filters.append(MasterProjection.attributes["category"].as_string()==category)
        stock_sub=select(StockMovement.product_global_id,StockMovement.branch_id,func.sum(StockMovement.quantity_delta).label("quantity"),func.max(StockMovement.occurred_at_utc).label("last_movement")).where(*filters).group_by(StockMovement.product_global_id,StockMovement.branch_id).subquery()
        stmt=select(MasterProjection,Branch,func.coalesce(stock_sub.c.quantity,0).label("quantity"),stock_sub.c.last_movement).join(Branch,Branch.company_id==MasterProjection.company_id).outerjoin(stock_sub,(stock_sub.c.product_global_id==MasterProjection.global_id)&(stock_sub.c.branch_id==Branch.id)).where(*product_filters,Branch.id.in_([branch_id] if branch_id else ids))
        status=request.args.get("status","");low=func.coalesce(MasterProjection.attributes["low_stock_level"].as_float(),0);qty=func.coalesce(stock_sub.c.quantity,0)
        if status=="low":stmt=stmt.where(qty>0,qty<=low)
        elif status=="out":stmt=stmt.where(qty<=0)
        total=int(db().scalar(select(func.count()).select_from(stmt.subquery())) or 0);result=page_window(total)
        rows=db().execute(stmt.order_by(MasterProjection.name,MasterProjection.id,Branch.name,Branch.id).limit(result["per_page"]).offset((result["page"]-1)*result["per_page"])).all()
        categories=db().scalars(select(InventoryCategory).where(InventoryCategory.company_id==g.web_user.company_id,InventoryCategory.is_active.is_(True)).order_by(InventoryCategory.name)).all()
        result["rows"]=rows
        return render_template("inventory_stock.html",rows=rows,result=result,branches=allowed_branches(),categories=categories,status=status,can_view_cost=can_view_cost())

    @app.get("/stock/history")
    @login_required
    def stock_history():
        ids=branch_ids(g.web_user);filters=[StockMovement.company_id==g.web_user.company_id,StockMovement.branch_id.in_(ids)]
        branch_id=request.args.get("branch_id",type=int);product_id=request.args.get("product_id",type=int);kind=request.args.get("movement_type","").strip()[:40]
        if branch_id:
            if branch_id not in ids:abort(403)
            filters.append(StockMovement.branch_id==branch_id)
        if kind:filters.append(StockMovement.movement_type==kind)
        if product_id:
            p=product_by_id(product_id);filters.append(StockMovement.product_global_id==p.global_id)
        for key,op in (("date_from",">="),("date_to","<=")):
            raw=request.args.get(key,"")
            if raw:
                try:
                    day=datetime.fromisoformat(raw).date();value=datetime.combine(day,time.min if op==">=" else time.max,tzinfo=timezone.utc)
                    filters.append(StockMovement.occurred_at_utc>=value if op==">=" else StockMovement.occurred_at_utc<=value)
                except ValueError:abort(422,"Invalid date")
        stmt=select(StockMovement,MasterProjection,Branch).join(MasterProjection,(MasterProjection.company_id==StockMovement.company_id)&(MasterProjection.global_id==StockMovement.product_global_id)&(MasterProjection.entity_type=="PRODUCT")&(MasterProjection.product_type=="PRODUCT")).join(Branch,Branch.id==StockMovement.branch_id).where(*filters)
        q=request.args.get("q","").strip()[:120]
        if q:stmt=stmt.where(or_(MasterProjection.name.ilike("%"+q+"%"),MasterProjection.attributes["barcode"].as_string().ilike("%"+q+"%"),
            StockMovement.event_id.ilike("%"+q+"%"),StockMovement.metadata_json["document_number"].as_string().ilike("%"+q+"%"),
            StockMovement.metadata_json["sale_global_id"].as_string().ilike("%"+q+"%")))
        total=int(db().scalar(select(func.count()).select_from(stmt.subquery())) or 0);result=page_window(total)
        rows=db().execute(stmt.order_by(StockMovement.occurred_at_utc.desc(),StockMovement.id.desc()).limit(result["per_page"]).offset((result["page"]-1)*result["per_page"])).all()
        current={}
        if rows:
            from sqlalchemy import tuple_
            movement_keys={(m.company_id,m.product_global_id,m.branch_id) for m,_,_ in rows}
            for company_id,gid,bid in movement_keys:
                history=db().scalars(
                    select(StockMovement).where(
                        StockMovement.company_id==company_id,
                        StockMovement.product_global_id==gid,
                        StockMovement.branch_id==bid
                    ).order_by(StockMovement.occurred_at_utc,StockMovement.id)
                ).all()
                balance=Decimal("0")
                for movement in history:
                    balance+=Decimal(str(movement.quantity_delta))
                    current[movement.id]=balance
        products=db().scalars(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.product_type=="PRODUCT").order_by(MasterProjection.name).limit(1000)).all()
        result["rows"]=rows
        return render_template("inventory_history.html",rows=rows,current=current,result=result,branches=allowed_branches(),products=products)

    @app.get("/inventory/audit")
    @login_required
    def inventory_audit_page():
        filters=[InventoryAudit.company_id==g.web_user.company_id]
        ids=branch_ids(g.web_user);filters.append(or_(InventoryAudit.branch_id.is_(None),InventoryAudit.branch_id.in_(ids)))
        query=request.args.get("q","").strip()[:120];action=request.args.get("action","").strip()[:50]
        if query:filters.append(or_(InventoryAudit.action.ilike("%"+query+"%"),InventoryAudit.entity_global_id.ilike("%"+query+"%")))
        if action:filters.append(InventoryAudit.action==action)
        total=int(db().scalar(select(func.count()).select_from(InventoryAudit).where(*filters)) or 0);result=page_window(total)
        result["rows"]=db().scalars(select(InventoryAudit).where(*filters).order_by(InventoryAudit.created_at_utc.desc(),InventoryAudit.id.desc()).limit(result["per_page"]).offset((result["page"]-1)*result["per_page"])).all()
        return render_template("inventory_audit.html",result=result)

    @app.get("/products/export.csv")
    @login_required
    def product_export():
        ids=branch_ids(g.web_user);branch_id=request.args.get("branch_id",type=int)
        if branch_id:
            if branch_id not in ids:abort(403)
            ids=[branch_id]
        filters=[MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT"]
        query=request.args.get("q","").strip()[:120];category=request.args.get("category","").strip()[:120];active=request.args.get("active","")
        if query:
            match="%"+query+"%";filters.append(or_(MasterProjection.name.ilike(match),MasterProjection.attributes["barcode"].as_string().ilike(match),MasterProjection.attributes["category"].as_string().ilike(match)))
        if category:filters.append(MasterProjection.attributes["category"].as_string()==category)
        if active=="active":filters.append(MasterProjection.is_active.is_(True))
        elif active=="archived":filters.append(MasterProjection.is_active.is_(False))
        products=db().scalars(select(MasterProjection).where(*filters).order_by(MasterProjection.name,MasterProjection.id)).all()
        branches=[branch for branch in allowed_branches() if branch.id in ids];stocks=dict(((gid,bid),qty) for gid,bid,qty in db().execute(select(StockMovement.product_global_id,StockMovement.branch_id,func.sum(StockMovement.quantity_delta)).where(StockMovement.company_id==g.web_user.company_id,StockMovement.branch_id.in_(ids),StockMovement.product_global_id.in_([p.global_id for p in products])).group_by(StockMovement.product_global_id,StockMovement.branch_id)).all())
        stock_status=request.args.get("stock_status","")
        if stock_status:
            def status_match(product):
                if (product.product_type or "PRODUCT")!="PRODUCT":return False
                quantity=sum(Decimal(str(stocks.get((product.global_id,b.id),0) or 0)) for b in branches)
                low=Decimal(str((product.attributes or {}).get("low_stock_level",0) or 0))
                return quantity<=0 if stock_status=="out" else 0<quantity<=low if stock_status=="low" else True
            products=[product for product in products if status_match(product)]
        out=io.StringIO();writer=csv.writer(out)
        if can_view_cost():
            writer.writerow(["Product","Item Type","Category","Brand","Barcode","Purchase Price","Wholesale Price","Selling Price","Branch","Current Stock","Low Stock Level","Status"])
        else:
            writer.writerow(["Product","Item Type","Category","Brand","Barcode","Wholesale Price","Selling Price","Branch","Current Stock","Low Stock Level","Status"])
        for p in products:
            a=p.attributes or {}
            for b in branches:
                if can_view_cost():
                    writer.writerow([p.name,p.product_type or "PRODUCT",a.get("category","General"),a.get("brand",""),a.get("barcode",""),a.get("purchase_price",0),a.get("wholesale_price",a.get("selling_price",0)),a.get("selling_price",0),b.name,stocks.get((p.global_id,b.id),0) if (p.product_type or "PRODUCT")=="PRODUCT" else "",a.get("low_stock_level",0) if (p.product_type or "PRODUCT")=="PRODUCT" else "","Active" if p.is_active else "Archived"])
                else:
                    writer.writerow([p.name,p.product_type or "PRODUCT",a.get("category","General"),a.get("brand",""),a.get("barcode",""),a.get("wholesale_price",a.get("selling_price",0)),a.get("selling_price",0),b.name,stocks.get((p.global_id,b.id),0) if (p.product_type or "PRODUCT")=="PRODUCT" else "",a.get("low_stock_level",0) if (p.product_type or "PRODUCT")=="PRODUCT" else "","Active" if p.is_active else "Archived"])
        activity("PRODUCT_EXPORT_GENERATED","IMPORT_EXPORT","PRODUCT_EXPORT","Product stock export",{"products":len(products),"branches":[b.name for b in branches],"rows":len(products)*len(branches)},branch_id);db().commit()
        return Response(out.getvalue(),mimetype="text/csv",headers={"Content-Disposition":"attachment; filename=kaanix-products.csv"})

    @app.get("/products/import-template.csv")
    @login_required
    def product_import_template():
        return Response("Product Name,Item Type,Category,Brand,Barcode,Purchase Price,Wholesale Price,Selling Price,Opening Stock,Opening Warehouse,Low Stock Level,Branch,Active\r\n",
            mimetype="text/csv",headers={"Content-Disposition":"attachment; filename=kaanix-product-import-template.csv"})

    @app.route("/products/import",methods=["GET","POST"])
    @write_required
    def product_import():
        if request.method=="GET":return render_template("inventory_import.html",preview=None)
        upload=request.files.get("file")
        if not upload:abort(422,"CSV file is required")
        try:text=upload.read().decode("utf-8-sig");rows=list(csv.DictReader(io.StringIO(text)))
        except (UnicodeDecodeError,csv.Error):abort(422,"Invalid CSV file")
        if not rows or len(rows)>5000:abort(422,"CSV must contain 1 to 5000 rows")
        errors=[];validated=[];branches={b.name.lower():b for b in allowed_branches()};warehouse_rows=db().scalars(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.is_active.is_(True))).all()
        for number,row in enumerate(rows,2):
            try:
                name=str(row.get("Product Name","")).strip()[:250]
                if not name:raise ValueError("Product Name is required")
                product_type=str(row.get("Item Type") or "PRODUCT").strip().upper()
                if product_type not in {"PRODUCT","SERVICE","DELIVERY"}:raise ValueError("Invalid Item Type")
                branch=branches.get(str(row.get("Branch","")).strip().lower())
                if not branch:raise ValueError("Unknown or unauthorized Branch")
                requested_opening=_quantity(row.get("Opening Stock"),"opening stock");
                if product_type!="PRODUCT" and requested_opening:raise ValueError("Service and Delivery cannot have opening stock")
                opening=requested_opening if product_type=="PRODUCT" else Decimal("0");warehouse_name=str(row.get("Opening Warehouse","")).strip().lower();warehouse=next((w for w in warehouse_rows if w.branch_id==branch.id and (w.name.lower()==warehouse_name or w.code.lower()==warehouse_name)),None)
                if opening and not warehouse:raise ValueError("Opening Warehouse is required and must be active in the selected Branch")
                category=category_name(row.get("Category"));brand=brand_name(row.get("Brand"),category)
                selling=_decimal(row.get("Selling Price"),"selling price")
                validated.append({"name":name,"product_type":product_type,"category":category,"brand":brand,"barcode":barcode_available(row.get("Barcode")),
                    "purchase":_decimal(row.get("Purchase Price"),"purchase price") if product_type=="PRODUCT" else Decimal(0),"wholesale":_decimal(row.get("Wholesale Price",row.get("Selling Price")),"wholesale price") if product_type=="PRODUCT" else selling,"selling":selling,
                    "opening":opening,"warehouse_id":warehouse.id if warehouse else None,"warehouse_name":warehouse.name if warehouse else "","low":_quantity(row.get("Low Stock Level"),"low stock level"),
                    "branch_id":branch.id,"active":str(row.get("Active","true")).strip().lower() not in {"0","false","no"}})
            except ValueError as exc:errors.append({"row":number,"error":str(exc)})
        duplicate_codes=[x["barcode"] for x in validated if x["barcode"]]
        if len(duplicate_codes)!=len(set(duplicate_codes)):errors.append({"row":"file","error":"Duplicate barcode appears within the import"})
        if errors:
            activity("PRODUCT_IMPORT_FAILED","IMPORT_EXPORT","PRODUCT_IMPORT","Product CSV import",{"rows":len(rows),"failed":len(errors)});db().commit()
            return render_template("inventory_import.html",preview={"errors":errors,"count":len(rows)}),422
        if request.form.get("confirm")!="1":return render_template("inventory_import.html",preview={"errors":[],"count":len(validated),"payload":json.dumps(rows)})
        # Confirmation re-uploads/revalidates the CSV so no browser-supplied calculated values are trusted.
        now=now_utc()
        try:
            for item in validated:
                gid=str(uuid.uuid4());attrs={"barcode":item["barcode"],"category":item["category"],"brand":item["brand"],"purchase_price":str(item["purchase"]),"wholesale_price":str(item["wholesale"]),"selling_price":str(item["selling"]),"low_stock_level":str(item["low"] if item["product_type"]=="PRODUCT" else 0),"source":"CLOUD_IMPORT"}
                p=MasterProjection(company_id=g.web_user.company_id,branch_id=item["branch_id"],entity_type="PRODUCT",product_type=item["product_type"],global_id=gid,name=item["name"],attributes=attrs,is_active=item["active"],updated_at_utc=now);db().add(p);db().flush();set_barcode(p,item["barcode"])
                if item["opening"]:db().add(StockMovement(company_id=g.web_user.company_id,branch_id=item["branch_id"],warehouse_id=item["warehouse_id"],event_id=str(uuid.uuid4()),product_global_id=gid,movement_type="OPENING_STOCK",quantity_delta=item["opening"],occurred_at_utc=now,metadata_json={"source":"CLOUD_IMPORT","user_id":g.web_user.id,"unit_cost":str(item["purchase"]),"warehouse_id":item["warehouse_id"],"warehouse_name":item["warehouse_name"]}))
                db().add(InventoryAudit(company_id=g.web_user.company_id,branch_id=item["branch_id"],user_id=g.web_user.id,action="PRODUCT_IMPORTED",entity_type="PRODUCT",entity_global_id=p.global_id,details={"opening_stock":str(item["opening"])},created_at_utc=now_utc()))
            activity("PRODUCT_IMPORT_COMPLETED","IMPORT_EXPORT","PRODUCT_IMPORT","Product CSV import",{"rows":len(rows),"created":len(validated),"failed":0});db().commit();flash(f"Imported {len(validated)} products.","success");return redirect(url_for("products_page"))
        except IntegrityError as exc:
            db().rollback();activity("PRODUCT_IMPORT_FAILED","IMPORT_EXPORT","PRODUCT_IMPORT","Product CSV import",{"rows":len(rows),"failed":len(rows),"reason":"conflict"});db().commit();abort(422,"Import conflicts with existing product data")

    @app.get("/barcodes")
    @login_required
    def barcode_manager():
        barcode_required()
        settings=db().scalar(select(CompanySettings).where(CompanySettings.company_id==g.web_user.company_id));inventory=dict((settings.inventory if settings else {}) or {});profile=inventory.get("barcode_profile",{})
        return render_template("barcode_manager.html",profile=profile)

    @app.get("/barcodes/products")
    @login_required
    def barcode_product_search():
        barcode_required()
        q=request.args.get("q","").strip()[:100]
        if len(q)<2:return jsonify(items=[])
        match="%"+q+"%"
        rows=db().scalars(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.is_active.is_(True),or_(MasterProjection.name.ilike(match),MasterProjection.attributes["barcode"].as_string().ilike(match),MasterProjection.attributes["sku"].as_string().ilike(match),MasterProjection.attributes["code"].as_string().ilike(match))).order_by(MasterProjection.name,MasterProjection.id).limit(20)).all()
        return jsonify(items=[{"id":p.id,"name":p.name,"barcode":str((p.attributes or {}).get("barcode","")).strip(),"price":str((p.attributes or {}).get("selling_price",0)),"sku":str((p.attributes or {}).get("sku",(p.attributes or {}).get("code",""))),"detail":" | ".join(x for x in ("Barcode: "+str((p.attributes or {}).get("barcode") or "Not assigned"),"Price: "+str((p.attributes or {}).get("selling_price",0)),"SKU: "+str((p.attributes or {}).get("sku",(p.attributes or {}).get("code",""))) if (p.attributes or {}).get("sku",(p.attributes or {}).get("code","")) else "") if x)} for p in rows])

    @app.post("/products/barcode-labels")
    @login_required
    def barcode_labels():
        barcode_required()
        ids=[]
        for raw in request.form.getlist("product_id"):
            try:ids.append(int(raw))
            except ValueError:pass
        quantities=request.form.getlist("label_quantity");quantity=max(1,min(request.form.get("quantity",1,type=int),100))
        products=db().scalars(select(MasterProjection).where(MasterProjection.id.in_(ids),MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.is_active.is_(True))).all()
        labels=[];products_by_id={p.id:p for p in products}
        for index,product_id in enumerate(ids):
            p=products_by_id.get(product_id)
            if not p:continue
            code=str((p.attributes or {}).get("barcode","")).strip()
            try:count=max(1,min(int(quantities[index]),100)) if quantities else quantity
            except (ValueError,IndexError):count=1
            if code:labels.extend([p]*count)
        presets={"38x25-2":(38,25.4,2,2,0,0),"38x28-2":(38,28,2,2,0,0),"50x25-1":(50,25,1,0,0,0),"50x30-1":(50,30,1,0,0,0)};preset=request.form.get("profile","38x25-2")
        defaults=presets.get(preset,presets["38x25-2"])
        def dimension(name,index,minimum=.5,maximum=500):return max(minimum,min(float(request.form.get(name,defaults[index]) or defaults[index]),maximum))
        width=dimension("label_width",0);height=dimension("label_height",1);across=max(1,min(request.form.get("labels_across",defaults[2],type=int),6));hgap=dimension("horizontal_gap",3,0,50);vgap=dimension("vertical_gap",4,0,50);margin=dimension("page_margin",5,0,50);profile_name=request.form.get("profile_name","").strip()[:80]
        save_profile=request.form.get("action")=="save_profile" or request.form.get("save_profile")=="1"
        if save_profile:
            settings=db().scalar(select(CompanySettings).where(CompanySettings.company_id==g.web_user.company_id));inventory=dict((settings.inventory if settings else {}) or {});old=inventory.get("barcode_profile",{});inventory["barcode_profile"]={"profile":preset,"profile_name":profile_name,"label_width":width,"label_height":height,"labels_across":across,"horizontal_gap":hgap,"vertical_gap":vgap,"page_margin":margin};settings.inventory=inventory;settings.updated_at_utc=now_utc();settings.updated_by_user_id=g.web_user.id;activity("BARCODE_PROFILE_CHANGED","BARCODE","BARCODE_PROFILE",profile_name or preset,{"old":old,"new":inventory["barcode_profile"]})
            db().commit()
            if request.form.get("action")=="save_profile":flash("Barcode profile saved as the company default.","success");return redirect(url_for("barcode_manager"))
        activity("BARCODE_LABELS_PRINTED","BARCODE","BARCODE_LABEL_BATCH",profile_name or preset,{"products":[p.name for p in products],"product_count":len(products),"total_labels":len(labels),"profile":profile_name or preset});db().commit()
        rows=[labels[index:index+across] for index in range(0,len(labels),across)]
        for row in rows:row.extend([None]*(across-len(row)))
        return render_template("inventory_labels.html",labels=labels,rows=rows,width=width,height=height,across=across,hgap=hgap,vgap=vgap,margin=margin,page_width=width*across+hgap*max(across-1,0),page_height=height,profile_name=profile_name)

    @app.get("/products/<int:row_id>/barcode.svg")
    @login_required
    def product_barcode_svg(row_id):
        product=product_by_id(row_id);code=str((product.attributes or {}).get("barcode","")).strip()
        if not code:abort(404)
        import barcode as pybarcode
        from barcode.writer import SVGWriter
        stream=io.BytesIO();pybarcode.get("code128",code,writer=SVGWriter()).write(stream,
            {"write_text":False,"module_height":9,"quiet_zone":1})
        return Response(stream.getvalue(),mimetype="image/svg+xml",headers={"Cache-Control":"private, max-age=3600"})
