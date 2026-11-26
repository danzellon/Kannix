"""Tenant-safe CSV/XLSX onboarding import center."""
import csv,hashlib,io,uuid
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from flask import Response,abort,g,redirect,render_template,request,url_for
from openpyxl import Workbook,load_workbook
from sqlalchemy import func,select
from sqlalchemy.exc import IntegrityError
from .models import Branch,CloudPurchaseDraft,CustomerLedgerEntry,FinancialProjection,InventoryCategory,InventoryBrand,InventoryCategoryBrand,InventoryManufacturer,MasterProjection,MigrationImport,MigrationImportError,ProductBarcode,StockMovement,VendorLedgerEntry,Warehouse,now_utc

SCHEMAS={
    "categories":["category","brand","manufacturer"],
    "products":[
        "name","barcode","product_type","category","manufacturer","brand",
        "purchase_price","wholesale_price","selling_price","low_stock_level",
        "opening_stock","warehouse_code"
    ],
    "barcodes":["product_name","barcode"],
    "opening_stock":[
        "product_name","barcode","quantity","branch_code","warehouse_code"
    ],
    "customers":[
        "name","mobile","customer_code","city","birthday",
        "credit_limit","opening_udhar"
    ],
    "customer_balances":[
        "customer_name","mobile","amount","branch_code"
    ],
    "customer_invoices":[
        "invoice_number","invoice_date","due_date","customer_name","mobile",
        "original_total","amount_due","branch_code"
    ],
    "vendors":[
        "name","phone","vendor_code","city","birthday","opening_payable"
    ],
    "vendor_balances":[
        "vendor_name","phone","amount","branch_code"
    ],
    "vendor_bills":[
        "bill_number","bill_date","vendor_name","phone",
        "vendor_reference","due_date","original_total","amount_to_pay",
        "branch_code"
    ],
    "purchase_orders":[
        "po_number","order_date","vendor_name","phone",
        "supplier_reference","scheduled_date","status","total",
        "branch_code"
    ],
    "expenses":[
        "reference","date","category","description","amount",
        "payment_method","branch_code"
    ],
    "branches":["name","code","phone","address","city"]
}
REQUIRED={
    "categories":set(),
    "products":{"name"},
    "barcodes":{"product_name","barcode"},
    "opening_stock":{"quantity"},
    "customers":{"name"},
    "customer_balances":{"amount"},
    "customer_invoices":{"invoice_number","customer_name","amount_due"},
    "vendors":{"name"},
    "vendor_balances":{"amount"},
    "vendor_bills":{"bill_number","vendor_name","amount_to_pay"},
    "purchase_orders":{"po_number","vendor_name"},
    "expenses":{"reference","amount"},
    "branches":{"name","code"}
}
def _norm(v):return "_".join(str(v or "").strip().lower().replace("/"," ").split())
def _read(upload):
 data=upload.read();name=(upload.filename or "").lower()
 if name.endswith(".csv"):rows=list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
 elif name.endswith(".xlsx"):
  ws=load_workbook(io.BytesIO(data),read_only=True,data_only=True).active;values=ws.iter_rows(values_only=True);headers=[str(x or "").strip() for x in next(values,[])];rows=[{headers[i]:str(v) if v is not None else "" for i,v in enumerate(row) if i<len(headers)} for row in values]
 else:raise ValueError("Only CSV and XLSX files are supported")
 if not rows:raise ValueError("The import file contains no data rows")
 if len(rows)>25000:raise ValueError("One import may contain at most 25,000 rows")
 return data,rows
def _money(v):
 try:v=Decimal(str(v or 0))
 except (InvalidOperation,ValueError,TypeError):raise ValueError("Invalid numeric value")
 if not v.is_finite() or v<0:raise ValueError("Value must be zero or greater")
 return v
def _barcode(v):
 value=str(v or "").strip()
 if not value:return ""
 import re
 if re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)[eE][+-]?\d+",value):
  try:number=Decimal(value)
  except (InvalidOperation,ValueError,TypeError):raise ValueError("Invalid barcode: "+value)
  if not number.is_finite() or number<0 or number!=number.to_integral_value():
   raise ValueError("Invalid barcode: "+value)
  value=format(number,"f")
 return value

def _values(job,row):
 values={target:str(row.get(source,"") if row.get(source,"") is not None else "").strip() for target,source in (job.mapping or {}).items() if source}
 if "barcode" in values:values["barcode"]=_barcode(values["barcode"])
 return values
def _import_date(value):
 value=str(value or "").strip()
 if not value:return now_utc()
 for fmt in ("%Y-%m-%d","%d/%m/%Y","%d-%m-%Y","%m/%d/%Y","%Y/%m/%d","%d %b %Y","%d %B %Y"):
  try:return datetime.strptime(value,fmt).replace(tzinfo=timezone.utc)
  except ValueError:pass
 try:
  dt=datetime.fromisoformat(value.replace("Z","+00:00"))
  if dt.tzinfo is None:dt=dt.replace(tzinfo=timezone.utc)
  return dt.astimezone(timezone.utc)
 except ValueError:
  raise ValueError("Invalid date: "+value)

def _find(session,company,kind,name="",contact=""):
 for row in session.scalars(select(MasterProjection).where(MasterProjection.company_id==company,MasterProjection.entity_type==kind)):
  a=row.attributes or {};number=a.get("mobile") or a.get("phone") or a.get("barcode") or ""
  if (name and row.name.casefold()==name.casefold()) or (contact and str(number).casefold()==contact.casefold()):return row
def _branch(session,company,allowed,code,fallback):
 row=session.scalar(select(Branch).where(Branch.company_id==company,func.lower(Branch.code)==code.lower())) if code else session.get(Branch,fallback)
 if not row or row.id not in allowed:raise ValueError("Valid permitted branch is required")
 return row.id
def _opening(session,job,n,entity,gid,bid,amount,user,warehouse_code=""):
 ref=f"MIG-{job.public_id}-{n}"
 if entity=="PRODUCT":
  product=session.scalar(select(MasterProjection).where(MasterProjection.company_id==job.company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.global_id==gid))
  if not product or (product.product_type or "PRODUCT")!="PRODUCT":raise ValueError("Opening stock is allowed only for Product items")
  code=str(warehouse_code or "").strip();warehouse=session.scalar(select(Warehouse).where(Warehouse.company_id==job.company_id,Warehouse.branch_id==bid,Warehouse.is_active.is_(True),func.lower(Warehouse.code)==code.lower())) if code else None
  if not warehouse:raise ValueError("An active warehouse_code in the selected branch is required for opening stock")
  session.add(StockMovement(company_id=job.company_id,branch_id=bid,warehouse_id=warehouse.id,event_id=str(uuid.uuid5(uuid.UUID(job.public_id),str(n))),product_global_id=gid,movement_type="OPENING_STOCK",quantity_delta=amount,occurred_at_utc=now_utc(),metadata_json={"source":"MIGRATION","import_id":job.public_id,"warehouse_id":warehouse.id,"warehouse_name":warehouse.name}))
 elif entity=="CUSTOMER":
  customer_row=session.scalar(select(MasterProjection).where(
   MasterProjection.company_id==job.company_id,
   MasterProjection.entity_type=="CUSTOMER",
   MasterProjection.global_id==gid).with_for_update())
  if not customer_row or not customer_row.is_active:
   raise ValueError("Reactivate customer before importing Udhar")
  session.add(CustomerLedgerEntry(company_id=job.company_id,branch_id=bid,customer_global_id=gid,entry_type="OPENING_BALANCE",reference=ref,description="Imported opening Udhar",debit=amount,credit=0,payment_method="",notes="",occurred_at_utc=now_utc(),created_at_utc=now_utc(),created_by_user_id=user))
 else:session.add(VendorLedgerEntry(company_id=job.company_id,branch_id=bid,vendor_global_id=gid,entry_type="OPENING_BALANCE",reference=ref,description="Imported opening payable",debit=0,credit=amount,payment_method="",notes="",occurred_at_utc=now_utc(),created_at_utc=now_utc(),created_by_user_id=user))

def register_migration_routes(app,db,login_required,branch_ids,page_result):
 def admin():
  if g.web_user.role not in {"OWNER","ADMIN"}:abort(403)
 def owned(pid,lock=False):
  q=select(MigrationImport).where(MigrationImport.public_id==pid,MigrationImport.company_id==g.web_user.company_id);job=db().scalar(q.with_for_update() if lock else q)
  if not job:abort(404)
  if job.branch_id and job.branch_id not in branch_ids(g.web_user):abort(403)
  return job
 @app.route("/settings/import",methods=["GET","POST"],endpoint="migration_center")
 @login_required
 def center():
  admin()
  if request.method=="POST":
   kind=request.form.get("import_type","");upload=request.files.get("file");branch=request.form.get("branch_id",type=int)
   if kind not in SCHEMAS or not upload:abort(422,"Import type and file are required")
   if branch and branch not in branch_ids(g.web_user):abort(403)
   try:data,rows=_read(upload)
   except ValueError as e:abort(422,str(e))
   digest=hashlib.sha256(data).hexdigest();scope="branch:"+str(branch) if branch else "company";existing=db().scalar(select(MigrationImport).where(MigrationImport.company_id==g.web_user.company_id,MigrationImport.scope_key==scope,MigrationImport.import_type==kind,MigrationImport.content_hash==digest))
   if existing:return redirect(url_for("migration_preview",public_id=existing.public_id))
   headers=list(rows[0]);mapping={f:next((h for h in headers if _norm(h)==_norm(f)),"") for f in SCHEMAS[kind]};job=MigrationImport(public_id=str(uuid.uuid4()),company_id=g.web_user.company_id,branch_id=branch,scope_key=scope,import_type=kind,source_name=(upload.filename or "import")[:255],content_hash=digest,mapping=mapping,source_rows=rows,status="PREVIEW",total_count=len(rows),valid_count=0,warning_count=0,error_count=0,applied_count=0,created_by_user_id=g.web_user.id,created_at_utc=now_utc());db().add(job)
   try:db().commit()
   except IntegrityError:db().rollback();job=db().scalar(select(MigrationImport).where(MigrationImport.company_id==g.web_user.company_id,MigrationImport.scope_key==scope,MigrationImport.import_type==kind,MigrationImport.content_hash==digest))
   return redirect(url_for("migration_preview",public_id=job.public_id))
  jobs=db().scalars(select(MigrationImport).where(MigrationImport.company_id==g.web_user.company_id).order_by(MigrationImport.created_at_utc.desc()).limit(100)).all();branches=db().scalars(select(Branch).where(Branch.company_id==g.web_user.company_id,Branch.id.in_(branch_ids(g.web_user))).order_by(Branch.name)).all();return render_template("migration_center.html",schemas=SCHEMAS,jobs=jobs,branches=branches)
 @app.route("/settings/import/<public_id>",methods=["GET","POST"],endpoint="migration_preview")
 @login_required
 def preview(public_id):
  admin();job=owned(public_id,request.method=="POST");headers=list((job.source_rows or [{}])[0])
  if request.method=="POST":
   job.mapping={f:request.form.get("map_"+f,"") for f in SCHEMAS[job.import_type]};db().query(MigrationImportError).filter_by(import_id=job.id).delete();valid=errors=warnings=0
   seen_product_barcodes={}
   seen_product_names={}
   for n,row in enumerate(job.source_rows,2):
    try:
     v=_values(job,row)
     if job.import_type=="products":
      product_type=(v.get("product_type") or "PRODUCT").strip().upper()
      if product_type not in {"PRODUCT","SERVICE","DELIVERY"}:raise ValueError("Invalid product_type; use PRODUCT, SERVICE, or DELIVERY")
      v["product_type"]=product_type
      if product_type!="PRODUCT" and _money(v.get("opening_stock"))>0:raise ValueError("Service and Delivery cannot have opening stock")
      product_name=(v.get("name") or "").strip()
      name_key=product_name.casefold()
      if name_key:
       if name_key in seen_product_names:
        first_row,first_name=seen_product_names[name_key]
        warnings+=1
        db().add(MigrationImportError(
         import_id=job.id,
         row_number=n,
         severity="WARNING",
         message="Duplicate product name; first used at row "+str(first_row)+" ("+first_name+"); repeated at row "+str(n)+" ("+product_name+"). Duplicate row will be skipped during Apply.",
         source_row=row
        ))
       else:
        seen_product_names[name_key]=(n,product_name)
      if v.get("barcode"):
       barcode=v["barcode"]
       if barcode in seen_product_barcodes:
        first_row,first_name=seen_product_barcodes[barcode]
        raise ValueError("Duplicate barcode "+barcode+"; first used at row "+str(first_row)+" ("+first_name+"); repeated at row "+str(n)+" ("+v.get("name","")+")")
       seen_product_barcodes[barcode]=(n,v.get("name",""))
     if job.import_type=="categories" and not any(v.get(x) for x in ("category","brand","manufacturer")):
      raise ValueError("At least one of category, brand, or manufacturer is required")
     missing=[x for x in REQUIRED[job.import_type] if not v.get(x)]
     if missing:raise ValueError("Missing required field(s): "+", ".join(sorted(missing)))
     for key in ("amount","quantity","opening_stock","opening_udhar","opening_payable","purchase_price","selling_price","credit_limit","low_stock_level","original_total","amount_due","amount_to_pay","total"):
      if v.get(key):_money(v[key])
     for key in ("invoice_date","bill_date","due_date","order_date","scheduled_date"):
      if v.get(key):_import_date(v[key])

     if job.import_type=="customer_invoices" and _money(v.get("amount_due"))<=0:
      raise ValueError("amount_due must be greater than zero")

     if job.import_type=="vendor_bills" and not v.get("amount_to_pay"):
      raise ValueError("amount_to_pay is required")

     if job.import_type in {"products","opening_stock"} and _money(v.get("opening_stock") or v.get("quantity"))>0 and not v.get("warehouse_code"):
      raise ValueError("warehouse_code is required when opening stock is greater than zero")
     valid+=1
    except ValueError as e:errors+=1;db().add(MigrationImportError(import_id=job.id,row_number=n,severity="ERROR",message=str(e),source_row=row))
   job.valid_count=valid;job.warning_count=warnings;job.error_count=errors;job.status="VALIDATED" if not errors else "INVALID";db().commit()
  issues=db().scalars(select(MigrationImportError).where(MigrationImportError.import_id==job.id).order_by(MigrationImportError.row_number).limit(250)).all();return render_template("migration_preview.html",job=job,headers=headers,fields=SCHEMAS[job.import_type],issues=issues,rows=(job.source_rows or [])[:20])
 @app.post("/settings/import/<public_id>/apply",endpoint="migration_apply")
 @login_required
 def apply(public_id):
  admin();job=owned(public_id,True)
  if job.status=="APPLIED":return redirect(url_for("migration_preview",public_id=public_id))
  if job.status!="VALIDATED" or job.error_count:abort(422,"Validate successfully before applying")
  allowed=branch_ids(g.web_user);applied=warnings=0;lookup={}
  for entity in ("PRODUCT","CUSTOMER","VENDOR"):
   by_name={};by_contact={}
   for master in db().scalars(select(MasterProjection).where(MasterProjection.company_id==job.company_id,MasterProjection.entity_type==entity)):
    attrs=master.attributes or {};contact=str(attrs.get("mobile") or attrs.get("phone") or attrs.get("barcode") or "").casefold();by_name[master.name.casefold()]=master
    if contact:by_contact[contact]=master
   lookup[entity]=(by_name,by_contact)
  try:
   for n,source in enumerate(job.source_rows,2):
    v=_values(job,source);kind=job.import_type;bid=_branch(db(),job.company_id,allowed,v.get("branch_code",""),job.branch_id or (allowed[0] if len(allowed)==1 else None)) if kind not in {"categories","branches"} else None
    if kind=="categories":
     masters=(
      (InventoryCategory,"category"),
      (InventoryBrand,"brand"),
      (InventoryManufacturer,"manufacturer"),
     )
     for model,field in masters:
      name=(v.get(field) or "").strip()[:120]
      if not name:
       continue
      existing=db().scalar(select(model.id).where(
       model.company_id==job.company_id,
       func.lower(model.name)==name.lower()
      ))
      if existing:
       warnings+=1
       continue
      db().add(model(
       company_id=job.company_id,
       name=name,
       is_active=True,
       created_at_utc=now_utc(),
       updated_at_utc=now_utc()
      ))
      db().flush()
     category_name=(v.get("category") or "").strip();brand_name=(v.get("brand") or "").strip()
     if category_name and brand_name:
      category=db().scalar(select(InventoryCategory).where(InventoryCategory.company_id==job.company_id,func.lower(InventoryCategory.name)==category_name.lower()))
      brand=db().scalar(select(InventoryBrand).where(InventoryBrand.company_id==job.company_id,func.lower(InventoryBrand.name)==brand_name.lower()))
      if category and brand and not db().scalar(select(InventoryCategoryBrand.id).where(InventoryCategoryBrand.company_id==job.company_id,InventoryCategoryBrand.category_id==category.id,InventoryCategoryBrand.brand_id==brand.id)):
       db().add(InventoryCategoryBrand(company_id=job.company_id,category_id=category.id,brand_id=brand.id,created_at_utc=now_utc()))
    elif kind=="branches":
     if db().scalar(select(Branch.id).where(Branch.company_id==job.company_id,func.lower(Branch.code)==v["code"].lower())):warnings+=1;continue
     db().add(Branch(company_id=job.company_id,global_id=str(uuid.uuid4()),name=v["name"][:200],code=v["code"][:40].upper(),phone=v.get("phone","")[:50],address=v.get("address","")[:1000],city=v.get("city","")[:100],is_active=True))
    elif kind in {"products","customers","vendors"}:
     entity={"products":"PRODUCT","customers":"CUSTOMER","vendors":"VENDOR"}[kind];contact=v.get("barcode") or v.get("mobile") or v.get("phone")
     by_name,by_contact=lookup[entity]
     if v["name"].casefold() in by_name:
      warnings+=1;continue
     if contact and contact.casefold() in by_contact:
      warnings+=1;continue
     product_type=(v.get("product_type") or "PRODUCT").upper() if entity=="PRODUCT" else None
     if entity=="PRODUCT" and product_type!="PRODUCT":
      v={**v,"opening_stock":"0","purchase_price":"0","low_stock_level":"0","wholesale_price":v.get("selling_price","")}
     gid=str(uuid.uuid4());attrs={**v,"source":"MIGRATION:"+job.public_id};row=MasterProjection(company_id=job.company_id,branch_id=bid,entity_type=entity,product_type=product_type,global_id=gid,name=v["name"][:250],attributes=attrs,is_active=True,updated_at_utc=now_utc());db().add(row);by_name[row.name.casefold()]=row
     if contact:by_contact[contact.casefold()]=row
     if entity=="PRODUCT" and v.get("barcode"):db().add(ProductBarcode(company_id=job.company_id,product_global_id=gid,barcode=v["barcode"][:120],is_active=True,updated_at_utc=now_utc()))
     amount=_money(v.get({"PRODUCT":"opening_stock","CUSTOMER":"opening_udhar","VENDOR":"opening_payable"}[entity],0))
     if amount:_opening(db(),job,n,entity,gid,bid,amount,g.web_user.id,v.get("warehouse_code",""))
    elif kind=="barcodes":
     row=lookup["PRODUCT"][0].get(v["product_name"].casefold())
     if not row:raise ValueError("Product not found")
     if db().scalar(select(ProductBarcode.id).where(ProductBarcode.company_id==job.company_id,ProductBarcode.barcode==v["barcode"])):warnings+=1;continue
     db().add(ProductBarcode(company_id=job.company_id,product_global_id=row.global_id,barcode=v["barcode"][:120],is_active=True,updated_at_utc=now_utc()))
    elif kind in {"opening_stock","customer_balances","vendor_balances"}:
     entity={"opening_stock":"PRODUCT","customer_balances":"CUSTOMER","vendor_balances":"VENDOR"}[kind];name=(v.get("product_name") or v.get("customer_name") or v.get("vendor_name") or "").casefold();contact=(v.get("barcode") or v.get("mobile") or v.get("phone") or "").casefold();row=lookup[entity][0].get(name) or lookup[entity][1].get(contact)
     if not row:raise ValueError(entity.title()+" not found")
     _opening(db(),job,n,entity,row.global_id,bid,_money(v.get("quantity") or v.get("amount")),g.web_user.id,v.get("warehouse_code",""))
    elif kind=="customer_invoices":
     name=(v.get("customer_name") or "").casefold()
     contact=(v.get("mobile") or "").casefold()
     row=lookup["CUSTOMER"][0].get(name) or lookup["CUSTOMER"][1].get(contact)
     if not row:raise ValueError("Customer not found")

     customer_row=db().scalar(select(MasterProjection).where(
      MasterProjection.company_id==job.company_id,
      MasterProjection.entity_type=="CUSTOMER",
      MasterProjection.global_id==row.global_id).with_for_update())
     if not customer_row or not customer_row.is_active:
      raise ValueError("Reactivate customer before importing outstanding invoices")

     reference=str(v["invoice_number"]).strip()[:100]

     duplicate=db().scalar(
      select(CustomerLedgerEntry.id).where(
       CustomerLedgerEntry.company_id==job.company_id,
       CustomerLedgerEntry.entry_type=="OPENING_INVOICE",
       CustomerLedgerEntry.reference==reference
      )
     )
     if duplicate:
      warnings+=1
      continue

     amount_due=_money(v["amount_due"])
     original_total=_money(v.get("original_total") or amount_due)

     notes=[
      "Oscar opening receivable",
      "Original Total: "+str(original_total)
     ]
     if v.get("due_date"):
      notes.append("Due Date: "+str(v["due_date"]))

     db().add(CustomerLedgerEntry(
      company_id=job.company_id,
      branch_id=bid,
      customer_global_id=row.global_id,
      entry_type="OPENING_INVOICE",
      reference=reference,
      description="Imported outstanding invoice "+reference,
      debit=amount_due,
      credit=0,
      payment_method="",
      notes=" | ".join(notes),
      occurred_at_utc=_import_date(v.get("invoice_date")),
      created_at_utc=now_utc(),
      created_by_user_id=g.web_user.id
     ))

    elif kind=="vendor_bills":
     name=(v.get("vendor_name") or "").casefold()
     contact=(v.get("phone") or "").casefold()
     row=lookup["VENDOR"][0].get(name) or (lookup["VENDOR"][1].get(contact) if contact else None)

     oscar_bill_number=str(v["bill_number"]).strip()
     if not oscar_bill_number:raise ValueError("Bill number is required")

     purchase_number=("OSCAR-"+oscar_bill_number)[:100]

     duplicate_purchase=db().scalar(
      select(CloudPurchaseDraft.id).where(
       CloudPurchaseDraft.company_id==job.company_id,
       CloudPurchaseDraft.purchase_number==purchase_number
      )
     )
     if duplicate_purchase:
      warnings+=1
      continue

     amount_to_pay=_money(v["amount_to_pay"])
     original_total=_money(v.get("original_total") or amount_to_pay)

     if original_total<=0:
      raise ValueError("original_total must be greater than zero")

     if amount_to_pay<0:
      raise ValueError("amount_to_pay cannot be negative")

     if amount_to_pay>original_total:
      raise ValueError("amount_to_pay cannot exceed original_total")

     amount_paid=original_total-amount_to_pay
     status="PAID" if amount_to_pay==0 else ("POSTED" if amount_paid==0 else "PARTIALLY_PAID")

     purchase_date=_import_date(v.get("bill_date"))
     due_date=_import_date(v.get("due_date")) if v.get("due_date") else None

     if not row:
      vendor_name=(v.get("vendor_name") or "").strip()
      if not vendor_name:raise ValueError("Vendor name is required")
      vendor_phone=(v.get("phone") or "").strip()
      vendor_code="VEN-"+uuid.uuid4().hex[:8].upper()
      row=MasterProjection(
       company_id=job.company_id,
       branch_id=bid,
       entity_type="VENDOR",
       global_id=str(uuid.uuid4()),
       name=vendor_name[:250],
       attributes={
        "vendor_code":vendor_code,
        "phone":vendor_phone,
        "mobile":vendor_phone,
        "contact":"",
        "alternate_phone":"",
        "email":"",
        "address":"",
        "city":"",
        "ntn":"",
        "notes":"Created automatically during Oscar vendor bill import",
        "source":"MIGRATION:"+job.public_id
       },
       is_active=True,
       updated_at_utc=now_utc()
      )
      db().add(row)
      db().flush()
      lookup["VENDOR"][0][row.name.casefold()]=row
      if vendor_phone:
       lookup["VENDOR"][1][vendor_phone.casefold()]=row

     purchase=CloudPurchaseDraft(
      company_id=job.company_id,
      branch_id=bid,
      warehouse_id=None,
      vendor_global_id=row.global_id,
      global_id=str(uuid.uuid4()),
      purchase_number=purchase_number,
      supplier_reference=(v.get("vendor_reference") or "")[:100],
      purchase_date=purchase_date,
      due_date=due_date,
      subtotal=original_total,
      discount=Decimal("0"),
      grand_total=original_total,
      amount_paid=amount_paid,
      payment_method="",
      notes=("Imported from Oscar. Original Bill No: "+oscar_bill_number)[:1000],
      status=status,
      created_by_user_id=g.web_user.id,
      created_at_utc=now_utc(),
      updated_at_utc=now_utc(),
      posted_at_utc=now_utc()
     )

     db().add(purchase)
     db().flush()

     ledger_reference=("OSCAR-"+oscar_bill_number)[:100]

     duplicate_ledger=db().scalar(
      select(VendorLedgerEntry.id).where(
       VendorLedgerEntry.company_id==job.company_id,
       VendorLedgerEntry.entry_type=="OPENING_BILL",
       VendorLedgerEntry.reference==ledger_reference
      )
     )

     if duplicate_ledger:
      raise ValueError("Duplicate Oscar vendor bill reference: "+oscar_bill_number)

     notes=[
      "Oscar opening payable",
      "Original Bill: "+oscar_bill_number,
      "Original Total: "+str(original_total),
      "Previously Paid: "+str(amount_paid),
      "Amount To Pay: "+str(amount_to_pay)
     ]

     if v.get("vendor_reference"):
      notes.append("Vendor Reference: "+str(v["vendor_reference"]))

     if v.get("due_date"):
      notes.append("Due Date: "+str(v["due_date"]))

     db().add(VendorLedgerEntry(
      company_id=job.company_id,
      branch_id=bid,
      vendor_global_id=row.global_id,
      entry_type="OPENING_BILL",
      reference=ledger_reference,
      description="Imported outstanding Oscar bill "+oscar_bill_number,
      debit=0,
      credit=amount_to_pay,
      payment_method="",
      notes=" | ".join(notes)[:1000],
      occurred_at_utc=purchase_date,
      created_at_utc=now_utc(),
      created_by_user_id=g.web_user.id
     ))

    elif kind=="purchase_orders":
     raise ValueError("Historical Purchase Order import is not enabled yet")

    else:
     if db().scalar(select(FinancialProjection.id).where(FinancialProjection.company_id==job.company_id,FinancialProjection.entity_type=="EXPENSE",FinancialProjection.document_number==v["reference"])):warnings+=1;continue
     db().add(FinancialProjection(company_id=job.company_id,branch_id=bid,entity_type="EXPENSE",global_id=str(uuid.uuid4()),status="POSTED",document_number=v["reference"][:100],amount=_money(v["amount"]),projection={**v,"source":"MIGRATION:"+job.public_id},updated_at_utc=now_utc()))
    applied+=1
   job.applied_count=applied;job.warning_count=warnings;job.status="APPLIED";job.applied_at_utc=now_utc();db().commit()
  except Exception as e:db().rollback();abort(422,"Import was not applied: "+str(e))
  return redirect(url_for("migration_preview",public_id=public_id))
 @app.get("/settings/import/templates/<kind>.<fmt>",endpoint="migration_template")
 @login_required
 def template(kind,fmt):
  admin()
  if kind not in SCHEMAS or fmt not in {"csv","xlsx"}:abort(404)
  if fmt=="csv":out=io.StringIO();csv.writer(out).writerow(SCHEMAS[kind]);data=out.getvalue();mime="text/csv"
  else:out=io.BytesIO();book=Workbook();book.active.append(SCHEMAS[kind]);book.save(out);data=out.getvalue();mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
  return Response(data,mimetype=mime,headers={"Content-Disposition":f'attachment; filename="kaanix-{kind}.{fmt}"'})
 @app.get("/settings/import/<public_id>/errors.csv",endpoint="migration_errors")
 @login_required
 def errors(public_id):
  admin();job=owned(public_id);out=io.StringIO();w=csv.writer(out);w.writerow(["row","severity","message","source"])
  for e in db().scalars(select(MigrationImportError).where(MigrationImportError.import_id==job.id).order_by(MigrationImportError.row_number)):w.writerow([e.row_number,e.severity,e.message,str(e.source_row)])
  return Response(out.getvalue(),mimetype="text/csv",headers={"Content-Disposition":f'attachment; filename="{job.public_id}-errors.csv"'})
