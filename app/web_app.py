"""Customer-facing, read-mostly KAANIX cloud dashboard WSGI application."""

import math
import os
import secrets
import uuid
from urllib.parse import urlencode
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import wraps
from zoneinfo import ZoneInfo

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
import click
from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, session as browser_session, url_for
from sqlalchemy import and_, case, func, or_, select, text
from sqlalchemy.exc import IntegrityError

from .database import create_database_engine, session_factory
from .models import (Branch, CashSession, CashSessionMovement, CloudLoginAttempt, CloudTerminal, CloudUser, CloudUserBranch, CloudUserPermission, Company, CompanySettings, CustomerLedgerEntry, Device, PlatformAdmin, SaleCorrection, SaleDeliveryExpense, SaleDeliverySettlement, SaleVoid, Warehouse,
                     FinancialLine, FinancialProjection, InventoryCategory, MasterProjection, ReturnDocument,
                     ProductBarcode, ReceivedEvent, SecurityAudit, StockMovement, VendorLedgerEntry, WhatsAppDelivery, now_utc)
from .cloud_pos import SaleValidationError, WRITE_ROLES, create_cloud_sale
from .whatsapp_service import dispatch_sale_receipt,normalize_whatsapp_mobile,sale_receipt_message
from .customer_web import register_customer_routes
from .vendor_web import register_vendor_routes
from .inventory_web import register_inventory_routes
from .analytics_web import register_analytics_routes
from .admin_web import DEFAULTS, register_admin_routes
from .returns_web import register_return_routes
from .sale_corrections import register_sale_correction_routes
from .sale_voids import register_sale_void_routes
from .reconciliation import reconcile_company
from .localization import localize_html, translate
from .migration_web import register_migration_routes
from .platform_web import register_platform_routes
from .voucher_web import register_voucher_routes
from .expense_web import register_expense_routes
from .warehouse_web import register_warehouse_routes
from .cash_session_web import register_cash_session_routes
from .presentation import display_quantity
from .backup_service import run_backup, verify_backup, cleanup_expired_backups
from .payment_methods import configured as configured_payment_methods
from .sale_payments import allocation_values, presentation_method
from .cash_session_service import record as record_cash


passwords = PasswordHasher()
ROLES = {"OWNER", "ADMIN", "MANAGER", "VIEWER"}
ADMIN_ROLES = {"OWNER", "ADMIN"}
PAGE_SIZE = 25
PAGE_SIZES = {25, 50, 100}
PRESETS={"ROLE_DEFAULT","CASHIER","STORE_MANAGER","ACCOUNTANT","READ_ONLY"}
PRIMARY_OWNER_REQUIRED={"users.manage","settings.manage","branches.manage"}
PRESET_RIGHTS={"ROLE_DEFAULT":{"*"},"STORE_MANAGER":{"dashboard.view","sales.view","sales.create","sales.print","products.view","products.create","products.edit","products.archive","categories.view","customers.view","customers.create","customers.edit","credit.manage","vendors.view","vendors.create","vendors.edit","purchases.view","purchases.create","purchases.edit","purchases.post","purchases.pay","expenses.view","expenses.create","expenses.void","stock.view","stock.adjust","stock.transfer","warehouse.view","warehouse.manage","reports.view","exports","vouchers.view","vouchers.issue","vouchers.print","vouchers.verify","vouchers.redeem","vouchers.cancel"},"CASHIER":{"dashboard.view","sales.view","sales.create","sales.print","products.view","customers.view","customers.create","customers.edit","vouchers.view","vouchers.verify","vouchers.redeem"},"ACCOUNTANT":{"dashboard.view","sales.view","sales.print","customers.view","customers.create","customers.edit","credit.manage","vendors.view","vendors.create","vendors.edit","purchases.view","purchases.create","purchases.edit","purchases.post","purchases.pay","expenses.view","expenses.create","expenses.void","stock.view","warehouse.view","reports.view","exports","vouchers.view","vouchers.issue","vouchers.print","vouchers.verify"},"READ_ONLY":{"dashboard.view","sales.view","products.view","categories.view","customers.view","vendors.view","purchases.view","stock.view","warehouse.view","reports.view"}}
BUSINESS_PROFILES={
    "OWNER_ADMIN":{"label":"Owner / Admin","role":"ADMIN","preset":"ROLE_DEFAULT"},
    "MANAGER":{"label":"Manager","role":"MANAGER","preset":"STORE_MANAGER"},
    "CASHIER":{"label":"Cashier","role":"MANAGER","preset":"CASHIER"},
    "ACCOUNTANT":{"label":"Accountant","role":"VIEWER","preset":"ACCOUNTANT"},
}
PERMISSION_MODULES={
    "Dashboard":[("View","dashboard.view")],
    "Sell / POS":[("Use POS","sales.create")],
    "Sales":[("View","sales.view"),("Print Receipt","sales.print"),("Edit Sale","sales.edit"),("Sales Return","sales.return"),("Export","sales.export")],
    "Products & Barcodes":[("View / scan","products.view"),("View Cost / Purchase Price","products.cost_price"),("Add","products.create"),("Edit","products.edit"),("Archive","products.archive")],
    "Categories":[("View","categories.view"),("Add","categories.create"),("Edit","categories.edit"),("Archive","categories.archive")],
    "Warehouses":[("View","warehouse.view"),("Add","warehouse.create"),("Edit","warehouse.edit"),("Archive","warehouse.archive")],
    "Stock":[("View history / audit","stock.view"),("Adjust","stock.adjust"),("Transfer","stock.transfer")],
    "Customers":[("View","customers.view"),("Add","customers.create"),("Edit","customers.edit"),("Archive / Reactivate","customers.archive"),("Credit / Payments","credit.manage")],
    "Vendors":[("View","vendors.view"),("Add","vendors.create"),("Edit","vendors.edit"),("Archive / Reactivate","vendors.archive")],
    "Purchases":[("View","purchases.view"),("Add","purchases.create"),("Edit Draft","purchases.edit"),("Cancel Draft","purchases.cancel"),("Post","purchases.post"),("Purchase Return","purchases.return"),("Pay Vendor","purchases.pay")],
    "Expenses":[("View","expenses.view"),("Add","expenses.create"),("Void","expenses.void")],
    "Vouchers":[("View","vouchers.view"),("Issue","vouchers.issue"),("Print","vouchers.print"),("Verify","vouchers.verify"),("Redeem","vouchers.redeem"),("Cancel","vouchers.cancel"),("Manage types","vouchers.manage_types")],
    "Reports":[("View","reports.view"),("Export","exports")],
    "POS Sessions":[("View own","pos_sessions.view"),("Open own","pos_sessions.open"),("Cash In / Out","pos_sessions.cash_movement"),("Close own","pos_sessions.close"),("Use Cost Price","pos_sessions.cost_price"),("View all","pos_sessions.view_all"),("Use Other User Session","pos_sessions.use_other"),("Cash In / Out Other User Session","pos_sessions.cash_movement_other"),("Close Other User Session","pos_sessions.close_other")],
}
OWNER_PERMISSION_MODULES={**PERMISSION_MODULES,"Sales":PERMISSION_MODULES["Sales"]+[("Void Sale — Owner / Admin only","sales.void")],"Administration":[("Users & Permissions — Required for Primary Owner","users.manage"),("Company Settings — Required for Primary Owner","settings.manage"),("Branch Management — Required for Primary Owner","branches.manage"),("Sync Devices / Terminals","devices.manage"),("Sync Events","sync.view"),("Activity Logs","activity.view"),("System Information","system.view"),("Data Import / Migration","import.manage")]}
PRESET_RIGHTS["STORE_MANAGER"].update({"categories.create","categories.edit","categories.archive","vendors.archive","warehouse.create","warehouse.edit","warehouse.archive","purchases.cancel","purchases.return"})
PRESET_RIGHTS["ACCOUNTANT"].update({"purchases.cancel","purchases.return"})
PRESET_RIGHTS["STORE_MANAGER"].update({"pos_sessions.view","pos_sessions.open","pos_sessions.cash_movement","pos_sessions.close","pos_sessions.view_all","pos_sessions.use_other","pos_sessions.cash_movement_other","pos_sessions.close_other"})
PRESET_RIGHTS["CASHIER"].update({"pos_sessions.view","pos_sessions.open","pos_sessions.cash_movement","pos_sessions.close"})
PRESET_RIGHTS["ACCOUNTANT"].update({"pos_sessions.view","pos_sessions.view_all"})

def business_profile(user):
    if user.role in ADMIN_ROLES:return "OWNER_ADMIN"
    if user.permission_preset=="CASHIER":return "CASHIER"
    if user.permission_preset=="ACCOUNTANT":return "ACCOUNTANT"
    return "MANAGER"

def business_role_label(user, customized=False):
    label=BUSINESS_PROFILES[business_profile(user)]["label"]
    return label+(" — Customized" if customized else "")
ENDPOINT_RIGHTS={"dashboard":"dashboard.view","pos_page":"sales.create","pos_create_sale":"sales.create","pos_products":"sales.create","pos_barcode":"sales.create","pos_customers":"sales.create","pos_offline_bootstrap":"sales.create","pos_sync_token":"sales.create","products_page":"products.view","product_create":"products.create","product_edit":"products.edit","product_toggle":"products.archive","product_detail":"products.view","product_image":"products.view","product_import":"import.manage","product_export":"exports","barcode_manager":"products.view","barcode_product_search":"products.view","barcode_labels":"products.view","product_barcode_svg":"products.view","categories_page":"categories.view","category_edit":"categories.view","category_toggle":"categories.view","customers_page":"customers.view","customer_detail":"customers.view","customer_create":"customers.create","customer_edit":"customers.edit","customer_payment":"credit.manage","customer_payment_reverse":"credit.manage","customer_statement":"customers.view","customer_statement_csv":"exports","outstanding_customers":"credit.manage","vendor_create":"vendors.create","vendor_edit":"vendors.edit","vendor_toggle":"vendors.edit","vendors_page":"vendors.view","vendor_detail":"vendors.view","vendor_payment":"purchases.pay","vendor_payment_reverse":"purchases.pay","vendor_statement":"vendors.view","vendor_statement_csv":"exports","outstanding_vendors":"purchases.view","purchase_vendor_search":"purchases.create","purchase_product_search":"purchases.create","purchases_page":"purchases.view","purchase_detail_v4":"purchases.view","purchase_create":"purchases.create","purchase_edit_v4":"purchases.edit","purchase_cancel":"purchases.edit","purchase_post":"purchases.post","reports_index":"reports.view","products_report":"reports.view","sales_report":"reports.view","profit_report":"reports.view","migration_center":"import.manage","migration_preview":"import.manage","migration_apply":"import.manage","migration_template":"import.manage","activity_admin":"activity.view","users_page":"users.manage","create_user":"users.manage","toggle_user":"users.manage","reset_password":"users.manage","edit_user":"users.manage","user_permissions":"users.manage","branches_admin":"branches.manage","branch_edit":"branches.manage","branch_toggle":"branches.manage","terminals_admin":"devices.manage","terminal_change":"devices.manage","events_page":"sync.view","voucher_types":"vouchers.manage_types","voucher_type_edit":"vouchers.manage_types","voucher_type_toggle":"vouchers.manage_types","voucher_issue":"vouchers.issue","vouchers_page":"vouchers.view","voucher_batch_detail":"vouchers.view","voucher_batch_print":"vouchers.print","voucher_verify":"vouchers.verify","voucher_barcode":"vouchers.view","voucher_redeem":"vouchers.redeem","voucher_cancel":"vouchers.cancel","voucher_print":"vouchers.print","voucher_print_batch":"vouchers.print","system_info":"system.view","settings_index":"settings.manage","settings_section":"settings.manage","business_logo":"settings.manage","company_logo":"__authenticated__","stock_page":"stock.view","stock_history":"stock.view","stock_adjust":"stock.adjust","inventory_audit_page":"stock.view","sales_page":"sales.view","sale_detail":"sales.view","sale_receipt":"sales.print","expenses_page":"expenses.view","devices_page":"devices.manage","appearance_page":"__authenticated__","save_appearance":"__authenticated__"}
ENDPOINT_RIGHTS.update({"expense_create":"expenses.create","expense_detail":"expenses.view","expense_void":"expenses.void","expense_categories":"expenses.create","expense_category_toggle":"expenses.create","voucher_customer_search":"vouchers.issue"})
ENDPOINT_RIGHTS.update({"warehouses_page":"warehouse.view","warehouse_create":"warehouse.manage","warehouse_update":"warehouse.manage","warehouse_archive":"warehouse.manage","stock_transfer":"stock.transfer","stock_transfer_products":"stock.transfer"})
ENDPOINT_RIGHTS.update({"voucher_batch_expiry":"vouchers.issue","voucher_batch_cancel":"vouchers.cancel"})
ENDPOINT_RIGHTS["reset_user_permissions"]="users.manage"
ENDPOINT_RIGHTS.update({"category_edit":"categories.edit","category_toggle":"categories.archive","customer_toggle":"customers.archive","vendor_toggle":"vendors.archive","warehouse_create":"warehouse.create","warehouse_update":"warehouse.edit","warehouse_archive":"warehouse.archive","purchase_cancel":"purchases.cancel","purchase_return":"purchases.return","sale_return":"sales.return"})
ENDPOINT_RIGHTS["purchase_product_quick_add"]="products.create"
ENDPOINT_RIGHTS["purchase_product_history"]="purchases.view"
ENDPOINT_RIGHTS["purchase_vendor_quick_add"]="vendors.create"
ENDPOINT_RIGHTS["payment_methods_admin"]="settings.manage"
ENDPOINT_RIGHTS.update({"pos_sessions":"pos_sessions.view","pos_session_open":"pos_sessions.open","pos_session_detail":"pos_sessions.view","pos_session_activate":"pos_sessions.view","pos_session_movement":"pos_sessions.view","pos_session_close":"pos_sessions.view","manual_backup":"system.backup"})
ENDPOINT_RIGHTS["sale_delivery_pay_rider"]="pos_sessions.cash_movement"
ENDPOINT_RIGHTS["sale_return_detail"]="sales.view"
ENDPOINT_RIGHTS["sale_edit"]="sales.edit"
ENDPOINT_RIGHTS["sale_void"]="sales.void"
ENDPOINT_RIGHTS.update({"customer_payment_receipt":"customers.view","vendor_payment_receipt":"vendors.view","purchase_print":"purchases.view","pos_session_print":"pos_sessions.view"})
ENDPOINT_RIGHTS.update({"sales_by_supplier_report":"reports.view","expense_report":"reports.view","purchase_report":"reports.view","payment_report":"reports.view","top_items_report":"reports.view","top_customers_report":"reports.view","stock_report":"reports.view","customer_udhar_report":"reports.view","vendor_payables_report":"reports.view","set_active_branch":"sales.create","offline_pos_shell":"sales.create","pos_service_worker":"sales.create","product_import_template":"import.manage","product_quick_add_brand":"products.create","product_quick_add_category":"products.create","voucher_expiry_change":"vouchers.issue"})
ENDPOINT_RIGHTS.update({"terminals_admin":"__platform_only__","terminal_change":"__platform_only__","events_page":"__platform_only__","devices_page":"__platform_only__"})
PUBLIC_ENDPOINTS={"static","login","login_post","readiness","platform_login","platform_login_post","platform_logout","platform_static"}

def _valid_password(value):
    return len(value)>=12 and any(x.islower() for x in value) and any(x.isupper() for x in value) and any(x.isdigit() for x in value) and value.lower() not in {"password12345","kaanix123456"}


def _int_arg(name, default=1, minimum=1, maximum=1000000):
    try: value = int(request.args.get(name, default))
    except (TypeError, ValueError): value = default
    return max(minimum, min(value, maximum))


def _page_result(db, statement, count_statement, per_page=PAGE_SIZE):
    page = _int_arg("page")
    if per_page in PAGE_SIZES:
        default_per_page=per_page;requested = _int_arg("per_page", default_per_page, PAGE_SIZE, 100)
        per_page = requested if requested in PAGE_SIZES else default_per_page
    total = int(db.scalar(count_statement) or 0)
    pages = max(1, math.ceil(total / per_page))
    page = min(page, pages)
    rows = db.scalars(statement.limit(per_page).offset((page - 1) * per_page)).all()
    first = (page - 1) * per_page + 1 if total else 0
    return {"rows": rows, "page": page, "pages": pages, "total": total, "per_page": per_page,
            "first": first, "last": min(page * per_page, total)}


def _payload(row, *keys, default="—"):
    data = row.projection if hasattr(row, "projection") else row.attributes
    for key in keys:
        value = (data or {}).get(key)
        if value not in (None, ""): return value
    return default


def create_web_app(engine=None, environment=None, session_secret=None):
    engine = engine or create_database_engine()
    sessions = session_factory(engine)
    environment = (environment or os.environ.get("KAANIX_ENV", "development")).strip().lower()
    if environment not in {"test", "staging", "production", "development"}:
        raise RuntimeError("KAANIX_ENV must be test, staging, production, or development")
    secret = session_secret or os.environ.get("KAANIX_WEB_SESSION_SECRET", "")
    if environment in {"staging", "production"} and len(secret) < 32:
        raise RuntimeError("KAANIX_WEB_SESSION_SECRET must contain at least 32 characters")
    if not secret: secret = secrets.token_urlsafe(32)

    app = Flask(__name__, template_folder="web/templates", static_folder="web/static")
    app.config.update(
        SECRET_KEY=secret, DEBUG=False, TESTING=environment == "test", ENVIRONMENT=environment,
        SESSION_COOKIE_NAME="kaanix_web_session", SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=environment in {"staging", "production"}, SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=max(5, min(int(os.environ.get("KAANIX_WEB_SESSION_MINUTES", "30")), 1440))),
        MAX_CONTENT_LENGTH=max(1024, min(int(os.environ.get("KAANIX_MAX_REQUEST_BYTES", "2097152")), 10 * 1024 * 1024)),
    )
    if environment in {"staging", "production"}: app.debug = False
    app.extensions["kaanix_engine"] = engine
    app.extensions["kaanix_sessions"] = sessions

    def db():
        if "web_db" not in g: g.web_db = sessions()
        return g.web_db

    def subscription_unavailable(company):
        if not company or company.subscription_status in {"SUSPENDED", "EXPIRED"}:
            return True
        expiry = company.subscription_expires_at_utc
        if expiry and expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        return bool(expiry and expiry <= now_utc())

    @app.teardown_request
    def close_db(_error=None):
        value = g.pop("web_db", None)
        if value is not None: value.close()

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; worker-src 'self'; frame-ancestors 'self'; base-uri 'self'; form-action 'self'")
        if environment in {"staging", "production"}:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if response.mimetype == "text/html" and g.get("web_user") and g.web_user.language == "ar":
            response.set_data(localize_html(response.get_data(as_text=True), "ar"))
        return response

    def branch_ids(user):
        if user.role in ADMIN_ROLES or user.all_branches:
            return list(db().scalars(select(Branch.id).where(Branch.company_id == user.company_id)).all())
        return list(db().scalars(select(CloudUserBranch.branch_id).where(CloudUserBranch.user_id == user.id)).all())

    def active_branch(user):
        """Return and repair the session's authorized operational branch."""
        allowed=set(branch_ids(user))
        branches=db().scalars(select(Branch).where(
            Branch.company_id==user.company_id,Branch.id.in_(allowed),Branch.is_active.is_(True)
        ).order_by(Branch.name,Branch.id)).all() if allowed else []
        by_id={row.id:row for row in branches}
        try:selected=int(browser_session.get("active_branch_id",0))
        except (TypeError,ValueError):selected=0
        if selected not in by_id:
            settings=g.get("company_settings") or db().scalar(select(CompanySettings).where(CompanySettings.company_id==user.company_id))
            configured=((settings.pos or {}) if settings else {}).get("default_branch_id")
            try:configured=int(configured or 0)
            except (TypeError,ValueError):configured=0
            selected=configured if configured in by_id else (branches[0].id if branches else 0)
            if selected:browser_session["active_branch_id"]=selected
            else:browser_session.pop("active_branch_id",None)
        return by_id.get(selected)

    def has_permission(user, permission):
        if permission == "__authenticated__": return True
        if permission == "__platform_only__": return False
        if permission == "sales.void": return user.role in ADMIN_ROLES
        if user.role=="OWNER" and permission in PRIMARY_OWNER_REQUIRED:return True
        overrides={p.permission:p.allowed for p in db().scalars(select(CloudUserPermission).where(CloudUserPermission.user_id==user.id))}
        if permission in overrides:return overrides[permission]
        return "*" in PRESET_RIGHTS.get(user.permission_preset,set()) or permission in PRESET_RIGHTS.get(user.permission_preset,set())

    app.extensions["kaanix_has_permission"]=has_permission

    @app.before_request
    def load_user_and_csrf():
        g.web_user = None
        user_id = browser_session.get("user_id")
        if user_id:
            user = db().get(CloudUser, int(user_id))
            stamp = browser_session.get("password_changed")
            current_stamp = user.password_changed_at_utc.isoformat() if user else ""
            if not user or not user.is_active or user.company_id != browser_session.get("company_id") or stamp != current_stamp:
                browser_session.clear()
            else:
                company = db().get(Company, user.company_id)
                if subscription_unavailable(company):
                    browser_session.clear()
                else:
                    g.web_user = user
                    g.company_settings=db().scalar(select(CompanySettings).where(CompanySettings.company_id==user.company_id))
                    browser_session.permanent = True
        if "csrf_token" not in browser_session:
            browser_session["csrf_token"] = secrets.token_urlsafe(32)
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            supplied = request.form.get("csrf_token", "") or request.headers.get("X-CSRF-Token", "")
            if not supplied or not secrets.compare_digest(supplied, browser_session.get("csrf_token", "")):
                abort(400, "CSRF validation failed")
        # Every authenticated Cloud route is checked.  New routes default-deny for
        # non-owners until explicitly assigned a named capability above.
        if g.web_user and request.endpoint not in PUBLIC_ENDPOINTS:
            required=ENDPOINT_RIGHTS.get(request.endpoint,"__authenticated__")
            if request.endpoint=="categories_page" and request.method=="POST":required="categories.create"
            if not has_permission(g.web_user,required):abort(403)
            if required=="reports.view" and request.args.get("format") in {"csv","xlsx"} and not has_permission(g.web_user,"exports"):abort(403)

    @app.context_processor
    def common_context():
        def pagination_url(page, per_page=None, page_param="page"):
            values = request.args.to_dict(flat=True)
            values[page_param] = max(1, int(page))
            if per_page is not None: values["per_page"] = int(per_page)
            return request.path + ("?" + urlencode(values) if values else "")
        settings_row=g.get("company_settings");business=dict(DEFAULTS["business"]);business.update((settings_row.business if settings_row else {}) or {})
        receipt=dict(DEFAULTS["receipt"]);receipt.update((settings_row.receipt if settings_row else {}) or {});pos_settings=dict(DEFAULTS["pos"]);pos_settings.update((settings_row.pos if settings_row else {}) or {})
        language=g.web_user.language if g.get("web_user") and g.web_user.language in {"en","ar"} else "en"
        from .presentation import display_date as _display_date, display_datetime as _display_datetime
        company_timezone=business.get("timezone") or "UTC"
        def display_date(value):return _display_date(value,company_timezone)
        def display_datetime(value):return _display_datetime(value,company_timezone)
        movement_labels={"CLOUD_SALE":"Sale","SALE":"Sale","SALE_VOID":"Sale Void","OPENING_STOCK":"Opening Stock","PURCHASE":"Purchase","TRANSFER_IN":"Transfer In","TRANSFER_OUT":"Transfer Out","ADJUSTMENT":"Stock Adjustment","SALE_RETURN":"Sale Return — Restocked","SALE_RETURN_DAMAGED":"Sale Return — Damaged / Non-sellable","PURCHASE_RETURN":"Purchase Return"}
        whatsapp_provider={"configured":bool(os.environ.get("KAANIX_WHATSAPP_API_URL") and os.environ.get("KAANIX_WHATSAPP_API_TOKEN")),"name":os.environ.get("KAANIX_WHATSAPP_PROVIDER","")[:80],"sender":os.environ.get("KAANIX_WHATSAPP_SENDER","")[:40]}
        return {"current_user": g.get("web_user"), "csrf_token": browser_session.get("csrf_token", ""),"currency_symbol":business["currency_symbol"],"business_settings":business,"receipt_settings":receipt,"pos_settings":pos_settings,"whatsapp_provider":whatsapp_provider,"language":language,"_":lambda value:translate(value,language),
                "money": lambda value: (lambda rendered: rendered.rstrip("0").rstrip(".") if "." in rendered else rendered)(f"{Decimal(str(value or 0)):,.2f}"), "payload": _payload,"generated_at":now_utc(),
                "quantity":display_quantity,"display_date":display_date,"display_datetime":display_datetime,"movement_label":lambda value:movement_labels.get(value,str(value or "—").replace("_"," ").title()),"pagination_url": pagination_url,"can":lambda permission: bool(g.get("web_user") and has_permission(g.web_user,permission)),"business_role_label":lambda user:business_role_label(user,bool(db().scalar(select(func.count()).select_from(CloudUserPermission).where(CloudUserPermission.user_id==user.id))))}

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not g.web_user: return redirect(url_for("login", next=request.path))
            return view(*args, **kwargs)
        return wrapped

    def admin_required(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.web_user.role not in ADMIN_ROLES: abort(403)
            return view(*args, **kwargs)
        return wrapped

    def pos_required(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if (g.web_user.role=="VIEWER" and g.web_user.permission_preset!="ACCOUNTANT") or not has_permission(g.web_user,"sales.create"):abort(403)
            return view(*args, **kwargs)
        return wrapped

    def scoped(model):
        ids = branch_ids(g.web_user)
        return [model.company_id == g.web_user.company_id, model.branch_id.in_(ids)]

    @app.get("/login")
    def login():
        if g.web_user: return redirect(url_for("dashboard"))
        return render_template("login.html")

    @app.get("/health/ready")
    def readiness():
        try:
            database=db();database.execute(select(1))
            revision=database.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
            ready=revision=="0021_document_sequences"
            return jsonify(status="ready" if ready else "migration_required",database="reachable",migration=revision),200 if ready else 503
        except Exception:
            return jsonify(status="unavailable",database="unreachable"),503

    @app.post("/login")
    def login_post():
        identity = request.form.get("identity", "").strip().lower()[:254]
        password = request.form.get("password", "")
        remote = (request.remote_addr or "unknown")[:64]
        cutoff = now_utc() - timedelta(minutes=15)
        failures = db().scalar(select(func.count()).select_from(CloudLoginAttempt).where(
            CloudLoginAttempt.succeeded.is_(False), CloudLoginAttempt.attempted_at_utc >= cutoff,
            or_(CloudLoginAttempt.identity == identity, CloudLoginAttempt.remote_address == remote))) or 0
        if failures >= 5:
            abort(429, "Too many login attempts. Try again later.")
        user = db().scalar(select(CloudUser).where(or_(func.lower(CloudUser.email) == identity,
                                                       func.lower(CloudUser.username) == identity)))
        valid = False
        company = db().get(Company, user.company_id) if user else None
        if user and user.is_active and not subscription_unavailable(company):
            try: valid = passwords.verify(user.password_hash, password)
            except VerifyMismatchError: valid = False
        db().add(CloudLoginAttempt(identity=identity, remote_address=remote, succeeded=valid))
        db().commit()
        if not valid:
            flash("Invalid credentials or inactive account.", "error")
            return render_template("login.html"), 401
        user.last_login_at_utc=now_utc();db().add(SecurityAudit(company_id=user.company_id,user_id=user.id,username=user.username,action="LOGIN_SUCCESS",module="SECURITY",entity_type="USER",entity_reference=str(user.id),details={},created_at_utc=now_utc()));db().commit()
        browser_session.clear()
        browser_session.update(user_id=user.id, company_id=user.company_id,
                               password_changed=user.password_changed_at_utc.isoformat(),
                               csrf_token=secrets.token_urlsafe(32), permanent=True)
        return redirect(url_for("dashboard"))

    @app.post("/logout")
    @login_required
    def logout():
        g.web_user.last_logout_at_utc=now_utc();db().add(SecurityAudit(company_id=g.web_user.company_id,user_id=g.web_user.id,username=g.web_user.username,action="LOGOUT",module="SECURITY",entity_type="USER",entity_reference=str(g.web_user.id),details={},created_at_utc=now_utc()));db().commit()
        browser_session.clear()
        return redirect(url_for("login"))

    def active_pos_session(required=True):
        row_id=browser_session.get("active_pos_session_id")
        row=db().scalar(select(CashSession).where(CashSession.id==row_id,CashSession.company_id==g.web_user.company_id,
            CashSession.status=="OPEN")) if row_id else None
        if row and row.branch_id not in branch_ids(g.web_user):row=None
        if row and row.opened_by_user_id!=g.web_user.id and not has_permission(g.web_user,"pos_sessions.use_other"):row=None
        if row and row.price_mode=="COST" and not has_permission(g.web_user,"pos_sessions.cost_price"):row=None
        if not row and required:abort(409,"Open or select a POS session before making a sale")
        return row

    @app.get("/")
    @login_required
    def dashboard():
        if g.web_user.permission_preset=="CASHIER":return redirect(url_for("pos_page"))
        context=app.extensions["kaanix_dashboard_context"]()
        return render_template("dashboard.html",**context)

    @app.get("/pos")
    @pos_required
    def pos_page():
        active=active_pos_session(False)
        if not active:
            browser_session.pop("active_pos_session_id",None);flash("Open or select a POS session before making a sale.","error");return redirect(url_for("pos_sessions"))
        branch=db().scalar(select(Branch).where(Branch.id==active.branch_id,Branch.company_id==g.web_user.company_id,Branch.id.in_(branch_ids(g.web_user)),Branch.is_active.is_(True)))
        if not branch:browser_session.pop("active_pos_session_id",None);abort(403)
        return render_template("pos.html", branches=[branch], active_branch=branch, active_pos_session=active,session_opener=db().get(CloudUser,active.opened_by_user_id),payment_methods=configured_payment_methods(db(),g.web_user.company_id))

    @app.post("/api/session/active-branch")
    @login_required
    def set_active_branch():
        payload=request.get_json(silent=True) or {}
        try:branch_id=int(payload.get("branch_id",0))
        except (TypeError,ValueError):abort(403,"Branch is not permitted")
        permitted=set(branch_ids(g.web_user))
        branch=db().scalar(select(Branch).where(Branch.id==branch_id,Branch.company_id==g.web_user.company_id,
            Branch.is_active.is_(True)))
        if not branch or branch.id not in permitted:abort(403,"Branch is not permitted")
        terminal_uuid=str(payload.get("terminal_id") or "").strip()
        if terminal_uuid:
            try:terminal_uuid=str(__import__('uuid').UUID(terminal_uuid))
            except ValueError:abort(422,"Valid terminal ID required")
            terminal=db().scalar(select(CloudTerminal).where(CloudTerminal.terminal_uuid==terminal_uuid))
            default=db().scalar(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,
                Warehouse.branch_id==branch.id,Warehouse.is_active.is_(True),Warehouse.is_default.is_(True)))
            if not default:abort(422,"No default warehouse is configured for this branch")
            if terminal:
                if terminal.company_id!=g.web_user.company_id or not terminal.is_active or terminal.assigned_user_id!=g.web_user.id:abort(403,"Terminal is revoked or assigned elsewhere")
                terminal.branch_id=branch.id;terminal.default_warehouse_id=default.id;terminal.last_seen_at_utc=now_utc();db().commit()
            else:
                db().add(CloudTerminal(company_id=g.web_user.company_id,terminal_uuid=terminal_uuid,name="Browser POS",
                    assigned_user_id=g.web_user.id,branch_id=branch.id,default_warehouse_id=default.id,is_active=True,
                    last_seen_at_utc=now_utc(),created_at_utc=now_utc()));db().commit()
        browser_session["active_branch_id"]=branch.id
        return jsonify(branch_id=branch.id,branch_name=branch.name)

    @app.get("/offline-pos-shell")
    def offline_pos_shell():
        """Cacheable shell with no session token or tenant data; IndexedDB supplies scoped data."""
        response = app.make_response(render_template("offline_pos.html"))
        response.headers["Cache-Control"] = "public, max-age=3600"
        return response

    @app.get("/pos-sw.js")
    def pos_service_worker():
        response = app.send_static_file("pos-sw.js")
        response.headers["Service-Worker-Allowed"] = "/"
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/api/pos/offline-bootstrap")
    @pos_required
    def pos_offline_bootstrap():
        terminal = None
        ids = branch_ids(g.web_user)
        branch_id = _int_arg("branch_id", default=ids[0] if ids else 0, minimum=0)
        if branch_id not in ids: abort(403)
        terminal_uuid=request.args.get("terminal_id","").strip()[:36]
        if terminal_uuid:
            try:terminal_uuid=str(__import__('uuid').UUID(terminal_uuid))
            except ValueError:abort(422,"Valid terminal ID required")
            terminal=db().scalar(select(CloudTerminal).where(CloudTerminal.terminal_uuid==terminal_uuid))
            if terminal and (terminal.company_id!=g.web_user.company_id or not terminal.is_active or terminal.assigned_user_id!=g.web_user.id):abort(403,"Terminal is revoked or assigned elsewhere")
            if terminal and terminal.branch_id!=branch_id:
                selected=active_branch(g.web_user)
                if not selected or selected.id!=branch_id:abort(403,"Terminal is revoked or assigned elsewhere")
                default=db().scalar(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==branch_id,Warehouse.is_active.is_(True),Warehouse.is_default.is_(True)))
                if not default:abort(422,"No default warehouse is configured for this branch")
                terminal.branch_id=branch_id;terminal.default_warehouse_id=default.id
            if not terminal:
                default=db().scalar(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==branch_id,Warehouse.is_active.is_(True),Warehouse.is_default.is_(True)))
                if not default:abort(422,"No default warehouse is configured for this branch")
                terminal=CloudTerminal(company_id=g.web_user.company_id,terminal_uuid=terminal_uuid,name="Browser POS",assigned_user_id=g.web_user.id,branch_id=branch_id,default_warehouse_id=default.id,is_active=True,last_seen_at_utc=now_utc(),created_at_utc=now_utc());db().add(terminal)
            else:terminal.last_seen_at_utc=now_utc()
            db().commit()
        page = _int_arg("page", 1)
        per_page = 200
        filters = [MasterProjection.company_id == g.web_user.company_id,
            MasterProjection.entity_type == "PRODUCT", MasterProjection.is_active.is_(True)]
        total = int(db().scalar(select(func.count()).select_from(MasterProjection).where(*filters)) or 0)
        pages = max(1, math.ceil(total / per_page)); page = min(page, pages)
        products = db().scalars(select(MasterProjection).where(*filters).order_by(
            MasterProjection.name, MasterProjection.id).limit(per_page).offset((page - 1) * per_page)).all()
        gids = [row.global_id for row in products]
        quantities = dict(db().execute(select(StockMovement.product_global_id,
            func.coalesce(func.sum(StockMovement.quantity_delta), 0)).where(
            StockMovement.company_id == g.web_user.company_id, StockMovement.branch_id == branch_id,
            *(([StockMovement.warehouse_id == terminal.default_warehouse_id]) if terminal and terminal.default_warehouse_id else []),
            StockMovement.product_global_id.in_(gids)).group_by(StockMovement.product_global_id)).all()) if gids else {}
        customers = []
        if page == 1:
            rows = db().scalars(select(MasterProjection).where(
                MasterProjection.company_id == g.web_user.company_id,
                MasterProjection.branch_id == branch_id, MasterProjection.entity_type == "CUSTOMER",
                MasterProjection.is_active.is_(True)).order_by(MasterProjection.name).limit(1000)).all()
            customers = [{"global_id":row.global_id,"name":row.name,
                "contact":(row.attributes or {}).get("contact", ""),
                "outstanding":(row.attributes or {}).get("outstanding", 0),
                "credit_limit":(row.attributes or {}).get("credit_limit", 0)} for row in rows]
        expiry = now_utc() + timedelta(hours=12)
        return jsonify(scope={"company_id":g.web_user.company_id,"user_id":g.web_user.id,
            "branch_id":branch_id,"branch_name":db().get(Branch, branch_id).name,
            "display_name":g.web_user.display_name,
            "theme_mode":g.web_user.theme_mode if g.web_user.theme_mode in {"light","dark"} else "light",
            "theme_accent":g.web_user.theme_accent if g.web_user.theme_accent in {"purple","blue","red","green"} else "purple",
            "expires_at":expiry.isoformat(),"terminal_uuid":terminal_uuid,"warehouse_id":terminal.default_warehouse_id if terminal else None,"policies":dict(DEFAULTS["pos"],**(((g.get("company_settings").pos if g.get("company_settings") else {}) or {})))},
            products=[{"global_id":row.global_id,"name":row.name,
                "product_type":row.product_type or "PRODUCT",
                "barcode":(row.attributes or {}).get("barcode", ""),
                "sku":(row.attributes or {}).get("sku", (row.attributes or {}).get("code", "")),
                "category":(row.attributes or {}).get("category", "General"),
                "selling_price":float(Decimal(str((row.attributes or {}).get("selling_price", 0)))),
                "image_url":url_for("product_image",row_id=row.id,v=(row.attributes or {}).get("image_version","")) if (row.attributes or {}).get("image_ext") else "",
                "stock":float(quantities.get(row.global_id,0)) if (row.product_type or "PRODUCT")=="PRODUCT" else None,"active":True} for row in products],
            customers=customers,page=page,pages=pages,total=total)

    @app.get("/api/pos/sync-token")
    @pos_required
    def pos_sync_token():
        return jsonify(csrf_token=browser_session.get("csrf_token", ""))

    @app.get("/api/pos/products")
    @pos_required
    def pos_products():
        active=active_pos_session(False);ids = branch_ids(g.web_user);branch_id=active.branch_id if active else _int_arg("branch_id",default=ids[0] if ids else 0,minimum=0)
        if branch_id not in ids:abort(403)
        terminal_uuid=request.args.get("terminal_id","")[:36];terminal=db().scalar(select(CloudTerminal).where(CloudTerminal.company_id==g.web_user.company_id,CloudTerminal.terminal_uuid==terminal_uuid,CloudTerminal.branch_id==branch_id,CloudTerminal.is_active.is_(True))) if terminal_uuid else db().scalar(select(CloudTerminal).where(CloudTerminal.company_id==g.web_user.company_id,CloudTerminal.assigned_user_id==g.web_user.id,CloudTerminal.branch_id==branch_id,CloudTerminal.is_active.is_(True)).order_by(CloudTerminal.last_seen_at_utc.desc()))
        query = request.args.get("q", "").strip()[:120]
        category = request.args.get("category", "").strip()[:120]
        filters = [MasterProjection.company_id == g.web_user.company_id,
            MasterProjection.entity_type == "PRODUCT", MasterProjection.is_active.is_(True)]
        if query:
            match = "%" + query + "%"
            filters.append(or_(MasterProjection.name.ilike(match),
                MasterProjection.attributes["barcode"].as_string().ilike(match),
                MasterProjection.attributes["sku"].as_string().ilike(match),
                MasterProjection.attributes["code"].as_string().ilike(match),
                MasterProjection.attributes["category"].as_string().ilike(match)))
        if category:
            filters.append(MasterProjection.attributes["category"].as_string() == category)
        # Prioritize sellable product cards before pagination.
        # Use the same branch/warehouse stock scope as the displayed stock.
        stock_filters = [
            StockMovement.company_id == g.web_user.company_id,
            StockMovement.branch_id == branch_id,
            StockMovement.product_global_id == MasterProjection.global_id,
        ]
        if terminal and terminal.default_warehouse_id:
            stock_filters.append(StockMovement.warehouse_id == terminal.default_warehouse_id)

        available_stock = (
            select(func.coalesce(func.sum(StockMovement.quantity_delta), 0))
            .where(*stock_filters)
            .correlate(MasterProjection)
            .scalar_subquery()
        )

        stock_priority = case(
            (
                or_(
                    func.coalesce(MasterProjection.product_type, "PRODUCT") != "PRODUCT",
                    available_stock > 0,
                ),
                0,
            ),
            else_=1,
        )

        result = _page_result(db(), select(MasterProjection).where(*filters).order_by(
            stock_priority, MasterProjection.name, MasterProjection.id),
            select(func.count()).select_from(MasterProjection).where(*filters), per_page=24)
        gids = [row.global_id for row in result["rows"]]
        quantities = dict(db().execute(select(StockMovement.product_global_id,
            func.coalesce(func.sum(StockMovement.quantity_delta), 0)).where(
            StockMovement.company_id == g.web_user.company_id,
            StockMovement.branch_id == branch_id,
            *(([StockMovement.warehouse_id == terminal.default_warehouse_id]) if terminal and terminal.default_warehouse_id else []),
            StockMovement.product_global_id.in_(gids)).group_by(StockMovement.product_global_id)).all()) if gids else {}
        category_values = db().scalars(select(InventoryCategory.name).where(
            InventoryCategory.company_id == g.web_user.company_id,
            InventoryCategory.is_active.is_(True)).order_by(InventoryCategory.name)).all()
        if not category_values:
            category_values = db().scalars(select(func.distinct(MasterProjection.attributes["category"].as_string())).where(
                MasterProjection.company_id == g.web_user.company_id,
                MasterProjection.entity_type == "PRODUCT", MasterProjection.is_active.is_(True))).all()
        categories = sorted({str(value or "General") for value in category_values})
        return jsonify(items=[{"global_id":row.global_id,"name":row.name,
            "product_type":row.product_type or "PRODUCT",
            "barcode":(row.attributes or {}).get("barcode", ""),
            "sku":(row.attributes or {}).get("sku", (row.attributes or {}).get("code", "")),
            "category":(row.attributes or {}).get("category", "General"),
            "selling_price":float(Decimal(str((row.attributes or {}).get("purchase_price" if active and active.price_mode=="COST" else "wholesale_price" if active and active.price_mode=="WHOLESALE" else "selling_price",(row.attributes or {}).get("selling_price",0))))),
            "image_url":url_for("product_image",row_id=row.id,v=(row.attributes or {}).get("image_version","")) if (row.attributes or {}).get("image_ext") else "",
            "stock":float(quantities.get(row.global_id,0)) if (row.product_type or "PRODUCT")=="PRODUCT" else None} for row in result["rows"]],
            page=result["page"], pages=result["pages"], total=result["total"], categories=categories)

    @app.get("/api/pos/barcode/<path:barcode>")
    @pos_required
    def pos_barcode(barcode):
        active=active_pos_session(False);ids = branch_ids(g.web_user);branch_id=active.branch_id if active else _int_arg("branch_id",default=ids[0] if ids else 0,minimum=0)
        if branch_id not in ids:abort(403)
        terminal_uuid=request.args.get("terminal_id","")[:36];terminal=db().scalar(select(CloudTerminal).where(CloudTerminal.company_id==g.web_user.company_id,CloudTerminal.terminal_uuid==terminal_uuid,CloudTerminal.branch_id==branch_id,CloudTerminal.is_active.is_(True))) if terminal_uuid else db().scalar(select(CloudTerminal).where(CloudTerminal.company_id==g.web_user.company_id,CloudTerminal.assigned_user_id==g.web_user.id,CloudTerminal.branch_id==branch_id,CloudTerminal.is_active.is_(True)).order_by(CloudTerminal.last_seen_at_utc.desc()))
        code = barcode.strip()[:120]
        registered = db().scalar(select(ProductBarcode).where(ProductBarcode.company_id == g.web_user.company_id,
            ProductBarcode.barcode == code, ProductBarcode.is_active.is_(True)))
        product = db().scalar(select(MasterProjection).where(
            MasterProjection.company_id == g.web_user.company_id,
            MasterProjection.entity_type == "PRODUCT", MasterProjection.is_active.is_(True),
            MasterProjection.global_id == registered.product_global_id)) if registered else db().scalar(select(MasterProjection).where(
            MasterProjection.company_id == g.web_user.company_id,
            MasterProjection.entity_type == "PRODUCT", MasterProjection.is_active.is_(True),
            MasterProjection.attributes["barcode"].as_string() == code))
        if not product: return jsonify(error="Product not found"), 404
        stock = db().scalar(select(func.coalesce(func.sum(StockMovement.quantity_delta), 0)).where(
            StockMovement.company_id == g.web_user.company_id, StockMovement.branch_id == branch_id,
            *(([StockMovement.warehouse_id == terminal.default_warehouse_id]) if terminal and terminal.default_warehouse_id else []),
            StockMovement.product_global_id == product.global_id)) or 0
        return jsonify(global_id=product.global_id, name=product.name,
            product_type=product.product_type or "PRODUCT",
            barcode=(product.attributes or {}).get("barcode", ""),
            sku=(product.attributes or {}).get("sku", (product.attributes or {}).get("code", "")),
            category=(product.attributes or {}).get("category", "General"),
            image_url=url_for("product_image",row_id=product.id,v=(product.attributes or {}).get("image_version","")) if (product.attributes or {}).get("image_ext") else "",
            selling_price=float(Decimal(str((product.attributes or {}).get("purchase_price" if active and active.price_mode=="COST" else "wholesale_price" if active and active.price_mode=="WHOLESALE" else "selling_price",(product.attributes or {}).get("selling_price",0))))),stock=float(stock) if (product.product_type or "PRODUCT")=="PRODUCT" else None)

    @app.get("/api/pos/customers")
    @pos_required
    def pos_customers():
        active=active_pos_session(False);ids = branch_ids(g.web_user);branch_id=active.branch_id if active else _int_arg("branch_id",default=ids[0] if ids else 0,minimum=0)
        if branch_id not in ids:abort(403)
        query=request.args.get("q","").strip()[:120]
        filters=[MasterProjection.company_id == g.web_user.company_id,MasterProjection.entity_type == "CUSTOMER",
            MasterProjection.is_active.is_(True)]
        if query:
            match="%"+query+"%";filters.append(or_(MasterProjection.name.ilike(match),
                 MasterProjection.attributes["mobile"].as_string().ilike(match),
                 MasterProjection.attributes["phone"].as_string().ilike(match),
                 MasterProjection.attributes["customer_code"].as_string().ilike(match),
                 MasterProjection.attributes["email"].as_string().ilike(match)))
        balances=select(CustomerLedgerEntry.customer_global_id,
            func.sum(CustomerLedgerEntry.debit-CustomerLedgerEntry.credit).label("outstanding")).where(
            CustomerLedgerEntry.company_id==g.web_user.company_id).group_by(CustomerLedgerEntry.customer_global_id).subquery()
        rows=db().execute(select(MasterProjection,func.coalesce(balances.c.outstanding,0)).outerjoin(
            balances,balances.c.customer_global_id==MasterProjection.global_id).where(*filters).order_by(
            MasterProjection.name,MasterProjection.id).limit(50 if query else 25)).all()
        return jsonify([{"global_id":row.global_id,"name":row.name,
            "contact":(row.attributes or {}).get("mobile",(row.attributes or {}).get("contact", "")),
            "customer_code":(row.attributes or {}).get("customer_code",""),
            "email":(row.attributes or {}).get("email",""),
            "outstanding":float(outstanding),"credit_limit":float(Decimal(str((row.attributes or {}).get("credit_limit",0) or 0)))}
            for row,outstanding in rows])

    @app.post("/api/pos/sales")
    @pos_required
    def pos_create_sale():
        if not request.is_json: return jsonify(error="application/json required"), 415
        try:
            payload=dict(request.get_json(silent=False) or {});active=active_pos_session(False)
            if active:payload["branch_id"]=active.branch_id;payload["pos_session_id"]=active.id;payload["price_mode"]=active.price_mode
            terminal_uuid=str(payload.get("terminal_id") or "")
            if terminal_uuid:
                terminal=db().scalar(select(CloudTerminal).where(CloudTerminal.terminal_uuid==terminal_uuid))
                # Older Phase 1/1.5 clients submit their stable terminal UUID
                # directly, before the bootstrap endpoint existed. Register that
                # first successful use while still enforcing all later revocation
                # and assignment checks.
                if not terminal:
                    branch_id=int(payload.get("branch_id",0));default=db().scalar(select(Warehouse).where(Warehouse.company_id==g.web_user.company_id,Warehouse.branch_id==branch_id,Warehouse.is_active.is_(True),Warehouse.is_default.is_(True)))
                    terminal=CloudTerminal(company_id=g.web_user.company_id,terminal_uuid=terminal_uuid,name="Browser POS",assigned_user_id=g.web_user.id,branch_id=branch_id,default_warehouse_id=default.id if default else None,is_active=True,last_seen_at_utc=now_utc(),created_at_utc=now_utc());db().add(terminal)
                elif terminal.company_id!=g.web_user.company_id or not terminal.is_active or terminal.assigned_user_id!=g.web_user.id or terminal.branch_id!=int(payload.get("branch_id",0)):return jsonify(error="Terminal is revoked or assigned elsewhere"),403
                warehouse=db().get(Warehouse,terminal.default_warehouse_id) if terminal.default_warehouse_id else None
                if not warehouse or warehouse.company_id!=g.web_user.company_id or warehouse.branch_id!=terminal.branch_id or not warehouse.is_active:return jsonify(error="Terminal is revoked or assigned elsewhere"),403
                payload=dict(payload or {});payload["warehouse_id"]=warehouse.id
                terminal.last_seen_at_utc=now_utc();terminal.last_sync_at_utc=now_utc()
            result = create_cloud_sale(db(), g.web_user, branch_ids(g.web_user), payload,
                can_use_other=has_permission(g.web_user,"pos_sessions.use_other"),
                can_cost_price=has_permission(g.web_user,"pos_sessions.cost_price"))
            if not result.get("already_completed"):
                sale=db().get(FinancialProjection,result["sale_id"])
                pos=dict(DEFAULTS["pos"]);pos.update((g.get("company_settings").pos if g.get("company_settings") else {}) or {})
                result["whatsapp_delivery"]=dispatch_sale_receipt(db(),g.web_user,sale,pos).status if pos.get("automatically_send_sale_receipt_on_whatsapp") else "OFF"
            return jsonify(result), 200 if result.get("already_completed") else 201
        except PermissionError as exc:
            db().rollback(); return jsonify(error=str(exc)), 403
        except SaleValidationError as exc:
            db().rollback(); return jsonify(error=str(exc)), 422

    @app.get("/api/whatsapp/status")
    @login_required
    def whatsapp_status():
        configured=bool(os.environ.get("KAANIX_WHATSAPP_API_URL") and os.environ.get("KAANIX_WHATSAPP_API_TOKEN"))
        return jsonify(configured=configured,provider_name=os.environ.get("KAANIX_WHATSAPP_PROVIDER","")[:80],sender_number=os.environ.get("KAANIX_WHATSAPP_SENDER","")[:40])

    @app.post("/appearance")
    @login_required
    def save_appearance():
        data = request.get_json(silent=True) if request.is_json else request.form
        mode = str((data or {}).get("theme_mode", ""))
        accent = str((data or {}).get("theme_accent", ""))
        language = str((data or {}).get("language", g.web_user.language or "en"))
        if mode not in {"light", "dark"} or accent not in {"purple", "blue", "red", "green"} or language not in {"en","ar"}:
            if request.is_json: return jsonify(error="Invalid appearance preference"), 422
            abort(400)
        g.web_user.theme_mode = mode; g.web_user.theme_accent = accent; g.web_user.language=language; db().commit()
        if request.is_json: return jsonify(success=True, theme_mode=mode, theme_accent=accent,language=language)
        return redirect(url_for("appearance_page"))

    @app.get("/settings/appearance")
    @login_required
    def appearance_page():
        return render_template("appearance.html")

    def financial_page(entity_type, title):
        filters = scoped(FinancialProjection) + [FinancialProjection.entity_type == entity_type]
        query = request.args.get("q", "").strip()[:120]
        branch_id = request.args.get("branch_id", type=int)
        status = request.args.get("status", "").strip()[:40]
        user_id = request.args.get("user_id", type=int) if entity_type == "SALE" else None
        date_from = request.args.get("date_from", "").strip()[:10] if entity_type == "SALE" else ""
        date_to = request.args.get("date_to", "").strip()[:10] if entity_type == "SALE" else ""
        if branch_id:
            if branch_id not in branch_ids(g.web_user): abort(403)
            filters.append(FinancialProjection.branch_id == branch_id)
        if status: filters.append(FinancialProjection.status == status)
        if entity_type == "SALE":
            if user_id:
                filters.append(FinancialProjection.projection["created_by_cloud_user_id"].as_string() == str(user_id))
            if date_from:
                filters.append(FinancialProjection.updated_at_utc >= datetime.fromisoformat(date_from + "T00:00:00+05:00").astimezone(timezone.utc))
            if date_to:
                filters.append(FinancialProjection.updated_at_utc < datetime.fromisoformat(date_to + "T00:00:00+05:00").astimezone(timezone.utc) + timedelta(days=1))
        if query:
            match = "%" + query + "%"
            party_key = "customer_name" if entity_type == "SALE" else "vendor_name" if entity_type == "PURCHASE" else "category"
            filters.append(or_(FinancialProjection.document_number.ilike(match),
                FinancialProjection.global_id.ilike(match),
                FinancialProjection.projection[party_key].as_string().ilike(match),
                FinancialProjection.projection["customer_phone"].as_string().ilike(match),
                FinancialProjection.projection["payment_method"].as_string().ilike(match),
                FinancialProjection.projection["reference"].as_string().ilike(match)))
        result = _page_result(db(), select(FinancialProjection).where(*filters).order_by(
            FinancialProjection.updated_at_utc.desc(), FinancialProjection.id.desc()),
            select(func.count()).select_from(FinancialProjection).where(*filters))
        branches = {row.id: row.name for row in db().scalars(select(Branch).where(
            Branch.company_id == g.web_user.company_id)).all()}
        event_rows = db().execute(select(ReceivedEvent.entity_global_id, Device.name).join(
            Device, Device.id == ReceivedEvent.device_id).where(ReceivedEvent.company_id == g.web_user.company_id,
            ReceivedEvent.entity_global_id.in_([row.global_id for row in result["rows"]]))).all()
        devices = {entity_id: name for entity_id, name in event_rows}
        customer_mobiles={}
        sale_users={}
        sale_filter_users=[]
        if entity_type=="SALE":
            sale_filter_users=db().scalars(
                select(CloudUser).where(
                    CloudUser.company_id==g.web_user.company_id,
                    CloudUser.is_active.is_(True)
                ).order_by(CloudUser.display_name)
            ).all()
            user_ids=set()
            for row in result["rows"]:
                try:
                    uid=int((row.projection or {}).get("created_by_cloud_user_id") or 0)
                    if uid:
                        user_ids.add(uid)
                except (TypeError, ValueError):
                    pass
            if user_ids:
                sale_users={u.id:u.display_name for u in db().scalars(
                    select(CloudUser).where(
                        CloudUser.company_id==g.web_user.company_id,
                        CloudUser.id.in_(user_ids)
                    )
                ).all()}
            customer_ids={str((row.projection or {}).get("customer_global_id") or "") for row in result["rows"]}
            customer_ids.discard("")
            if customer_ids:
                customer_mobiles={row.global_id:((row.attributes or {}).get("mobile") or (row.attributes or {}).get("contact") or "") for row in db().scalars(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=="CUSTOMER",MasterProjection.global_id.in_(customer_ids))).all()}
        return render_template("financial_list.html", result=result, title=title, kind=entity_type,
                               branches=branches, devices=devices, customer_mobiles=customer_mobiles, sale_users=sale_users,
                               sale_filter_users=sale_filter_users,
                               allowed_branches=[(bid, branches.get(bid,"—")) for bid in branch_ids(g.web_user)])

    @app.get("/sales")
    @login_required
    def sales_page(): return financial_page("SALE", "Sales")

    @app.get("/sales/<int:row_id>")
    @login_required
    def sale_detail(row_id):
        row = db().scalar(select(FinancialProjection).where(FinancialProjection.id == row_id,
            *scoped(FinancialProjection), FinancialProjection.entity_type == "SALE"))
        if not row: abort(404)
        lines = db().scalars(select(FinancialLine).where(FinancialLine.company_id == g.web_user.company_id,
            FinancialLine.parent_type == "SALE", FinancialLine.parent_global_id == row.global_id,FinancialLine.quantity>0).order_by(FinancialLine.id)).all()
        allocations=allocation_values(db(),row)
        delivery_expense=db().scalar(select(SaleDeliveryExpense).where(SaleDeliveryExpense.company_id==g.web_user.company_id,SaleDeliveryExpense.sale_id==row.id))
        delivery_paid_by=db().get(CloudUser,delivery_expense.paid_by_user_id) if delivery_expense and delivery_expense.paid_by_user_id else None
        delivery_session=db().get(CashSession,delivery_expense.pos_session_id) if delivery_expense and delivery_expense.pos_session_id else None
        sale_returns=db().scalars(select(ReturnDocument).where(ReturnDocument.company_id==g.web_user.company_id,ReturnDocument.return_type=="SALE_RETURN",ReturnDocument.original_global_id==row.global_id).order_by(ReturnDocument.created_at_utc.desc())).all()
        corrections=db().scalars(select(SaleCorrection).where(SaleCorrection.company_id==g.web_user.company_id,SaleCorrection.sale_id==row.id).order_by(SaleCorrection.version.desc())).all()
        sale_void=db().scalar(select(SaleVoid).where(SaleVoid.company_id==g.web_user.company_id,SaleVoid.sale_id==row.id))
        voided_by=db().get(CloudUser,sale_void.created_by_user_id) if sale_void else None
        return render_template("financial_detail.html", row=row, lines=lines, title="Sale",
            payment_allocations=allocations,payment_method=presentation_method(allocations),delivery_expense=delivery_expense,
            delivery_paid_by=delivery_paid_by,delivery_session=delivery_session,sale_returns=sale_returns,corrections=corrections,sale_void=sale_void,voided_by=voided_by)

    @app.post("/sales/<int:row_id>/delivery/pay-rider")
    @login_required
    def sale_delivery_pay_rider(row_id):
        return_to=request.form.get("return_to","")
        destination=lambda: redirect(url_for("expenses_page" if return_to=="expenses" else "sale_detail",**({} if return_to=="expenses" else {"row_id":row_id})))
        try:
            sale=db().scalar(select(FinancialProjection).where(FinancialProjection.id==row_id,*scoped(FinancialProjection),FinancialProjection.entity_type=="SALE").with_for_update())
            if not sale:abort(404)
            if sale.status=="VOID":abort(409,"Rider payment is blocked because this sale is VOID")
            obligation=db().scalar(select(SaleDeliveryExpense).where(SaleDeliveryExpense.company_id==g.web_user.company_id,SaleDeliveryExpense.sale_id==row_id).with_for_update())
            if not obligation:abort(404)
            if obligation.payment_status in {"PAID","OVERPAID","CANCELLED"} or Decimal(str(obligation.outstanding_amount or 0))<=0:
                flash("Rider payment was already recorded.","success");return destination()
            current=active_pos_session(required=False)
            if not current or current.branch_id!=sale.branch_id:
                if return_to=="expenses":flash("Open a POS Session for this branch before paying the rider.","error");return destination()
                abort(409,"An active POS session for the sale branch is required to pay the rider")
            expense=db().get(FinancialProjection,obligation.expense_id)
            if not expense:abort(409,"Delivery expense obligation is missing")
            now=now_utc()
            settlement_amount=Decimal(str(obligation.outstanding_amount or obligation.amount));settlement_ref=obligation.global_id+"-"+str(int(db().scalar(select(func.count()).select_from(SaleDeliverySettlement).where(SaleDeliverySettlement.delivery_expense_id==obligation.id)) or 0)+1)
            cash_session=record_cash(db(),g.web_user,sale.branch_id,"CASH_EXPENSE",settlement_amount,"DELIVERY_SETTLEMENT",settlement_ref,"Rider payment for "+sale.document_number,session_id=current.id)
            if not cash_session:abort(409,"An active POS session is required to pay the rider")
            db().flush()
            movement=db().scalar(select(CashSessionMovement).where(CashSessionMovement.company_id==g.web_user.company_id,CashSessionMovement.movement_type=="CASH_EXPENSE",CashSessionMovement.reference_type=="DELIVERY_SETTLEMENT",CashSessionMovement.reference_id==settlement_ref))
            if not movement:abort(409,"Rider cash movement could not be recorded")
            obligation.paid_amount=Decimal(str(obligation.paid_amount or 0))+settlement_amount;obligation.outstanding_amount=max(Decimal(0),Decimal(str(obligation.amount))-Decimal(str(obligation.paid_amount)));obligation.overpaid_amount=max(Decimal(0),Decimal(str(obligation.paid_amount))-Decimal(str(obligation.amount)));obligation.payment_status="PAID" if not obligation.outstanding_amount and not obligation.overpaid_amount else "PARTIAL" if obligation.outstanding_amount else "OVERPAID";obligation.paid_at_utc=now;obligation.paid_by_user_id=g.web_user.id;obligation.pos_session_id=current.id
            if not obligation.cash_movement_id:obligation.cash_movement_id=movement.id
            db().add(SaleDeliverySettlement(global_id=str(uuid.uuid4()),company_id=g.web_user.company_id,delivery_expense_id=obligation.id,amount=settlement_amount,pos_session_id=current.id,cash_movement_id=movement.id,paid_by_user_id=g.web_user.id,created_at_utc=now))
            business_timezone=((g.get("company_settings").business or {}).get("timezone") if g.get("company_settings") else None) or "Asia/Karachi"
            try:settlement_date=now.astimezone(ZoneInfo(business_timezone)).date().isoformat()
            except Exception:settlement_date=now.date().isoformat()
            expense.projection={**(expense.projection or {}),"expense_date":settlement_date,"payment_method":"CASH","payment_status":"PAID","paid_at_utc":now.isoformat(),"paid_by_user_id":g.web_user.id,"pos_session_id":current.id,"cash_movement_id":movement.id}
            expense.updated_at_utc=now
            db().add(SecurityAudit(company_id=g.web_user.company_id,branch_id=sale.branch_id,user_id=g.web_user.id,username=g.web_user.username,action="DELIVERY_RIDER_PAID",module="SALES",entity_type="SALE",entity_reference=sale.document_number,details={"amount":str(obligation.amount),"pos_session_id":current.id},created_at_utc=now))
            db().commit();flash("Rider payment recorded.","success")
        except IntegrityError:
            db().rollback();flash("Rider payment was already recorded.","success")
        return destination()

    @app.get("/sales/<int:row_id>/receipt")
    @login_required
    def sale_receipt(row_id):
        row=db().scalar(select(FinancialProjection).where(FinancialProjection.id==row_id,*scoped(FinancialProjection),FinancialProjection.entity_type=="SALE"))
        if not row:abort(404)
        lines=db().scalars(select(FinancialLine).where(FinancialLine.company_id==g.web_user.company_id,FinancialLine.parent_type=="SALE",FinancialLine.parent_global_id==row.global_id,FinancialLine.quantity>0).order_by(FinancialLine.id)).all();branch=db().get(Branch,row.branch_id)
        balance=None;customer_gid=(row.projection or {}).get("customer_global_id")
        if customer_gid:balance=db().scalar(select(func.coalesce(func.sum(CustomerLedgerEntry.debit-CustomerLedgerEntry.credit),0)).where(CustomerLedgerEntry.company_id==g.web_user.company_id,CustomerLedgerEntry.customer_global_id==customer_gid))
        delivery=db().scalar(select(WhatsAppDelivery).where(WhatsAppDelivery.company_id==g.web_user.company_id,WhatsAppDelivery.sale_id==row.id).order_by(WhatsAppDelivery.id.desc()))
        allocations=allocation_values(db(),row)
        row.projection={**(row.projection or {}),"payment_allocations":[{"method":x["method"],"amount":str(x["amount"])} for x in allocations],"payment_method":presentation_method(allocations)}
        return render_template("sale_receipt.html",row=row,lines=lines,branch=branch,customer_balance=balance,delivery=delivery,
            payment_allocations=allocations,payment_method=presentation_method(allocations),
            whatsapp_mobile=normalize_whatsapp_mobile((row.projection or {}).get("customer_phone")),whatsapp_message=sale_receipt_message(db(),row),auto_print=request.args.get("print")=="1")

    @app.get("/legacy-purchases/<int:row_id>",endpoint="purchase_detail")
    @login_required
    def legacy_purchase_detail(row_id):
        row=db().scalar(select(FinancialProjection).where(FinancialProjection.id==row_id,*scoped(FinancialProjection),FinancialProjection.entity_type=="PURCHASE"))
        if not row:abort(404)
        lines=db().scalars(select(FinancialLine).where(FinancialLine.company_id==g.web_user.company_id,FinancialLine.parent_type=="PURCHASE",FinancialLine.parent_global_id==row.global_id).order_by(FinancialLine.id)).all()
        return render_template("financial_detail.html",row=row,lines=lines,title="Purchase")

    def master_page(entity_type, title):
        filters = scoped(MasterProjection) + [MasterProjection.entity_type == entity_type]
        query = request.args.get("q", "").strip()[:120]
        branch_id = request.args.get("branch_id", type=int)
        active = request.args.get("active", "")
        if branch_id:
            if branch_id not in branch_ids(g.web_user): abort(403)
            filters.append(MasterProjection.branch_id == branch_id)
        if active == "active": filters.append(MasterProjection.is_active.is_(True))
        elif active == "archived": filters.append(MasterProjection.is_active.is_(False))
        if query:
            match = "%" + query + "%"
            filters.append(or_(MasterProjection.name.ilike(match), MasterProjection.global_id.ilike(match),
                MasterProjection.attributes["contact"].as_string().ilike(match),
                MasterProjection.attributes["phone"].as_string().ilike(match),
                MasterProjection.attributes["customer_code"].as_string().ilike(match),
                MasterProjection.attributes["vendor_code"].as_string().ilike(match)))
        result = _page_result(db(), select(MasterProjection).where(*filters).order_by(MasterProjection.name, MasterProjection.id),
            select(func.count()).select_from(MasterProjection).where(*filters))
        stock_totals = {}
        if entity_type == "PRODUCT":
            stock_totals = dict(db().execute(select(StockMovement.product_global_id, func.sum(StockMovement.quantity_delta))
                .where(StockMovement.company_id == g.web_user.company_id,
                       StockMovement.branch_id.in_(branch_ids(g.web_user)))
                .group_by(StockMovement.product_global_id)).all())
        branches = db().scalars(select(Branch).where(Branch.company_id == g.web_user.company_id,
            Branch.id.in_(branch_ids(g.web_user))).order_by(Branch.name)).all()
        return render_template("master_list.html", result=result, title=title, kind=entity_type,
            stock_totals=stock_totals, branches=branches)

    @app.get("/devices")
    @admin_required
    def devices_page():
        ids = branch_ids(g.web_user)
        filters = [Device.company_id == g.web_user.company_id, Device.branch_id.in_(ids)]
        query=request.args.get("q","").strip()[:120];status=request.args.get("status","")
        if query:
            match="%"+query+"%";filters.append(or_(Device.name.ilike(match),Device.global_id.ilike(match),Device.generation.ilike(match)))
        if status=="active":filters.append(Device.is_active.is_(True))
        elif status=="revoked":filters.append(Device.is_active.is_(False))
        result=_page_result(db(),select(Device).where(*filters).order_by(Device.name,Device.id),
            select(func.count()).select_from(Device).where(*filters))
        latest = dict(db().execute(select(ReceivedEvent.device_id, func.max(ReceivedEvent.received_at_utc)).where(
            ReceivedEvent.company_id == g.web_user.company_id,ReceivedEvent.device_id.in_([row.id for row in result["rows"]])).group_by(ReceivedEvent.device_id)).all())
        return render_template("devices.html", result=result, latest=latest)

    @app.get("/sync-events")
    @admin_required
    def events_page():
        filters = [ReceivedEvent.company_id == g.web_user.company_id, ReceivedEvent.branch_id.in_(branch_ids(g.web_user))]
        query=request.args.get("q","").strip()[:120];status=request.args.get("status","");kind=request.args.get("event_type","").strip()[:80]
        if query:
            match="%"+query+"%";filters.append(or_(ReceivedEvent.event_id.ilike(match),ReceivedEvent.event_type.ilike(match),
                ReceivedEvent.entity_global_id.ilike(match),ReceivedEvent.entity_type.ilike(match)))
        if status:filters.append(ReceivedEvent.processing_status==status)
        if kind:filters.append(ReceivedEvent.event_type==kind)
        result = _page_result(db(), select(ReceivedEvent).where(*filters).order_by(
            ReceivedEvent.received_at_utc.desc(), ReceivedEvent.id.desc()),
            select(func.count()).select_from(ReceivedEvent).where(*filters))
        return render_template("events.html", result=result)

    @app.get("/users")
    @admin_required
    def users_page():
        filters=[CloudUser.company_id == g.web_user.company_id];query=request.args.get("q","").strip()[:120];status=request.args.get("status","");profile=request.args.get("role","")
        if query:
            match="%"+query+"%";filters.append(or_(CloudUser.display_name.ilike(match),CloudUser.email.ilike(match),CloudUser.username.ilike(match)))
        if status=="active":filters.append(CloudUser.is_active.is_(True))
        elif status=="inactive":filters.append(CloudUser.is_active.is_(False))
        if profile=="OWNER_ADMIN":filters.append(CloudUser.role.in_(ADMIN_ROLES))
        elif profile=="MANAGER":filters.append(and_(CloudUser.role=="MANAGER",CloudUser.permission_preset=="STORE_MANAGER"))
        elif profile=="CASHIER":filters.append(CloudUser.permission_preset=="CASHIER")
        elif profile=="ACCOUNTANT":filters.append(CloudUser.permission_preset=="ACCOUNTANT")
        result=_page_result(db(),select(CloudUser).where(*filters).order_by(CloudUser.username,CloudUser.id),
            select(func.count()).select_from(CloudUser).where(*filters))
        branches = db().scalars(select(Branch).where(Branch.company_id == g.web_user.company_id).order_by(Branch.name)).all()
        grants={row.id:set() for row in result["rows"]}
        if grants:
            for uid,bid in db().execute(select(CloudUserBranch.user_id,CloudUserBranch.branch_id).where(CloudUserBranch.user_id.in_(grants))):grants[uid].add(bid)
        customized=set(db().scalars(select(CloudUserPermission.user_id).where(CloudUserPermission.user_id.in_(grants))).all()) if grants else set()
        return render_template("users.html",result=result,branches=branches,profiles=BUSINESS_PROFILES,grants=grants,customized=customized)

    @app.post("/users")
    @admin_required
    def create_user():
        profile=request.form.get("business_role","").upper()
        if not profile and request.form.get("role"):
            legacy_role=request.form.get("role","").upper();legacy_preset=request.form.get("permission_preset","ROLE_DEFAULT")
            if legacy_role=="OWNER":
                if g.web_user.role!="OWNER":abort(403)
                profile="OWNER_ADMIN"
            elif legacy_preset=="CASHIER":profile="CASHIER"
            elif legacy_preset=="ACCOUNTANT":profile="ACCOUNTANT"
            elif legacy_role in ROLES:profile="MANAGER" if legacy_role=="MANAGER" else "ACCOUNTANT"
        if profile not in BUSINESS_PROFILES:abort(422)
        if profile=="OWNER_ADMIN" and g.web_user.role!="OWNER":abort(403)
        mapping=BUSINESS_PROFILES[profile];role=mapping["role"];preset=mapping["preset"]
        password = request.form.get("password", "")
        if not _valid_password(password): abort(400, "Password must be 12+ characters with upper, lower and number")
        all_branches = profile=="OWNER_ADMIN" or request.form.get("all_branches") == "1"
        allowed=set(db().scalars(select(Branch.id).where(Branch.company_id==g.web_user.company_id,Branch.is_active.is_(True))).all())
        raw=request.form.getlist("branch_id")
        if any(not x.isdigit() for x in raw):abort(422)
        requested={int(x) for x in raw}
        if not requested.issubset(allowed):abort(403)
        if not all_branches and not requested:abort(422,"Select at least one branch")
        user = CloudUser(company_id=g.web_user.company_id, email=request.form.get("email", "").strip().lower(),
            username=request.form.get("username", "").strip().lower(), display_name=request.form.get("display_name", "").strip(),
            password_hash=passwords.hash(password),role=role,all_branches=all_branches,permission_preset=preset)
        db().add(user); db().flush()
        if not all_branches:
            for branch_id in requested:db().add(CloudUserBranch(user_id=user.id,branch_id=branch_id))
        app.extensions["kaanix_admin_audit"]("USER_CREATED","USERS","USER",user.id,{"business_role":profile,"all_branches":all_branches});db().commit();flash("Cloud user created.","success")
        return redirect(url_for("users_page"))

    @app.post("/users/<int:user_id>/toggle")
    @admin_required
    def toggle_user(user_id):
        user = db().scalar(select(CloudUser).where(CloudUser.id == user_id, CloudUser.company_id == g.web_user.company_id))
        if not user or user.id == g.web_user.id: abort(400)
        if user.role in ADMIN_ROLES and g.web_user.role!="OWNER":abort(403)
        if user.role=="OWNER" and user.is_active and (db().scalar(select(func.count()).select_from(CloudUser).where(CloudUser.company_id==g.web_user.company_id,CloudUser.role=="OWNER",CloudUser.is_active.is_(True))) or 0)<=1:abort(409,"The last active OWNER cannot be deactivated")
        user.is_active = not user.is_active;app.extensions["kaanix_admin_audit"]("USER_REACTIVATED" if user.is_active else "USER_DEACTIVATED","USERS","USER",user.id,{"role":user.role});db().commit()
        return redirect(url_for("users_page"))

    @app.post("/users/<int:user_id>/reset-password")
    @admin_required
    def reset_password(user_id):
        user = db().scalar(select(CloudUser).where(CloudUser.id == user_id, CloudUser.company_id == g.web_user.company_id))
        password = request.form.get("password", "")
        if not user: abort(404)
        if user.id==g.web_user.id or (user.role in ADMIN_ROLES and g.web_user.role!="OWNER"):abort(403)
        if not _valid_password(password): abort(400, "Password must be 12+ characters with upper, lower and number")
        user.password_hash = passwords.hash(password); user.password_changed_at_utc = now_utc();app.extensions["kaanix_admin_audit"]("PASSWORD_RESET","SECURITY","USER",user.id,{});db().commit()
        return redirect(url_for("users_page"))

    @app.post("/users/<int:user_id>/edit")
    @admin_required
    def edit_user(user_id):
        user=db().scalar(select(CloudUser).where(CloudUser.id==user_id,CloudUser.company_id==g.web_user.company_id).with_for_update())
        if not user:abort(404)
        profile=request.form.get("business_role",business_profile(user)).upper()
        if "business_role" not in request.form and request.form.get("role"):
            legacy_role=request.form.get("role","").upper();legacy_preset=request.form.get("permission_preset","ROLE_DEFAULT")
            profile="OWNER_ADMIN" if legacy_role in ADMIN_ROLES else "CASHIER" if legacy_preset=="CASHIER" else "ACCOUNTANT" if legacy_preset in {"ACCOUNTANT","READ_ONLY"} or legacy_role=="VIEWER" else "MANAGER"
        if profile not in BUSINESS_PROFILES:abort(422)
        if (profile=="OWNER_ADMIN" or user.role in ADMIN_ROLES) and g.web_user.role!="OWNER":abort(403)
        if user.role=="OWNER" and profile!="OWNER_ADMIN":abort(409,"The primary Owner cannot be demoted")
        mapping=BUSINESS_PROFILES[profile];role="OWNER" if user.role=="OWNER" and profile=="OWNER_ADMIN" else mapping["role"];preset=mapping["preset"]
        all_branches=profile=="OWNER_ADMIN" or request.form.get("all_branches")=="1"
        if user.id==g.web_user.id and (profile!=business_profile(user) or not all_branches):abort(403,"Self access changes are not permitted")
        allowed=set(db().scalars(select(Branch.id).where(Branch.company_id==g.web_user.company_id,Branch.is_active.is_(True))).all());raw=request.form.getlist("branch_id")
        if any(not x.isdigit() for x in raw):abort(422)
        requested={int(x) for x in raw}
        if not requested.issubset(allowed):abort(403)
        if not all_branches and not requested:abort(422,"Select at least one branch")
        old={"business_role":business_profile(user),"all_branches":user.all_branches};role_changed=business_profile(user)!=profile
        user.display_name=request.form.get("display_name",user.display_name).strip()[:160];user.role=role;user.permission_preset=preset;user.all_branches=all_branches
        db().query(CloudUserBranch).filter(CloudUserBranch.user_id==user.id).delete(synchronize_session=False)
        if not user.all_branches:
            for branch_id in requested:db().add(CloudUserBranch(user_id=user.id,branch_id=branch_id))
        if role_changed:db().query(CloudUserPermission).filter(CloudUserPermission.user_id==user.id).delete(synchronize_session=False)
        app.extensions["kaanix_admin_audit"]("USER_CHANGED","USERS","USER",user.id,{"old":old,"new":{"business_role":profile,"all_branches":all_branches},"custom_permissions_cleared":role_changed});db().commit();return redirect(url_for("users_page"))

    @app.route("/users/<int:user_id>/permissions", methods=["GET", "POST"])
    @admin_required
    def user_permissions(user_id):
        user=db().scalar(select(CloudUser).where(CloudUser.id==user_id,CloudUser.company_id==g.web_user.company_id))
        if not user:abort(404)
        if user.role in ADMIN_ROLES and g.web_user.role!="OWNER":abort(403)
        if user.id==g.web_user.id and user.role!="OWNER":abort(403)
        modules=OWNER_PERMISSION_MODULES if user.role in ADMIN_ROLES else PERMISSION_MODULES
        protected=(PRIMARY_OWNER_REQUIRED if user.role=="OWNER" else set()) | ({"sales.void"} if user.role in ADMIN_ROLES else set())
        known={right for actions in modules.values() for _label,right in actions}
        if request.method=="POST":
            submitted=set(request.form)-{"csrf_token"}
            if not submitted.issubset(known):abort(422,"Unknown permission")
            if any(request.form.get(right) not in {None,"","allow","deny"} for right in submitted):abort(422,"Invalid permission value")
            if any(request.form.get(right)=="deny" for right in protected):abort(422,"Primary Owner permissions are required")
            db().query(CloudUserPermission).filter(CloudUserPermission.user_id==user.id).delete(synchronize_session=False)
            for actions in modules.values():
                for _label,right in actions:
                    value=request.form.get(right)
                    if value in {"allow","deny"}:db().add(CloudUserPermission(user_id=user.id,permission=right,allowed=value=="allow"))
            app.extensions["kaanix_admin_audit"]("USER_PERMISSION_CHANGED","USERS","USER",user.id,{"customized":True});db().commit();flash("Custom permissions saved.","success");return redirect(url_for("users_page"))
        overrides={x.permission:x.allowed for x in db().scalars(select(CloudUserPermission).where(CloudUserPermission.user_id==user.id))}
        return render_template("user_permissions.html",user=user,modules=modules,overrides=overrides,defaults=PRESET_RIGHTS.get(user.permission_preset,set()),protected=protected)

    @app.post("/users/<int:user_id>/permissions/reset")
    @admin_required
    def reset_user_permissions(user_id):
        user=db().scalar(select(CloudUser).where(CloudUser.id==user_id,CloudUser.company_id==g.web_user.company_id))
        if not user:abort(404)
        if user.role in ADMIN_ROLES and g.web_user.role!="OWNER":abort(403)
        if user.id==g.web_user.id and user.role!="OWNER":abort(403)
        db().query(CloudUserPermission).filter(CloudUserPermission.user_id==user.id).delete(synchronize_session=False)
        app.extensions["kaanix_admin_audit"]("USER_PERMISSIONS_RESET","USERS","USER",user.id,{"business_role":business_profile(user)});db().commit();flash("Role defaults restored.","success")
        return redirect(url_for("users_page"))

    @app.cli.command("create-cloud-user")
    @click.option("--company-global-id", required=True)
    @click.option("--email", required=True)
    @click.option("--username", required=True)
    @click.option("--display-name", required=True)
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    def create_cloud_user_command(company_global_id, email, username, display_name, password):
        """Provision the first company owner without exposing a public bootstrap route."""
        if not _valid_password(password): raise click.ClickException("Password must be 12+ characters with upper, lower and number")
        database = sessions()
        try:
            company = database.scalar(select(Company).where(Company.global_id == company_global_id))
            if not company: raise click.ClickException("Company was not found")
            identity = email.strip().lower(); login_name = username.strip().lower()
            if database.scalar(select(CloudUser).where(or_(CloudUser.email == identity, CloudUser.username == login_name))):
                raise click.ClickException("Email or username is already registered")
            database.add(CloudUser(company_id=company.id, email=identity, username=login_name,
                display_name=display_name.strip(), password_hash=passwords.hash(password),
                role="OWNER", all_branches=True))
            database.commit(); click.echo("Cloud owner created.")
        finally: database.close()

    @app.cli.command("housekeep-activity-logs")
    def housekeep_activity_logs():
        """Retain the current and preceding two calendar months of security audit."""
        now=now_utc();month=now.month-2;year=now.year
        while month<=0:month+=12;year-=1
        cutoff=datetime(year,month,1,tzinfo=timezone.utc);database=sessions()
        try:
            removed=database.query(SecurityAudit).filter(SecurityAudit.created_at_utc<cutoff).delete(synchronize_session=False);database.commit();click.echo(f"Removed {removed} expired activity log record(s); cutoff {cutoff.date().isoformat()}.")
        finally:database.close()

    @app.cli.command("run-cloud-backup")
    def run_cloud_backup():
        """Create a matched database/upload checkpoint for cron execution."""
        database=sessions()
        try:
            backup=run_backup(database);click.echo(f"Backup {backup.backup_id} completed.")
        finally:database.close()

    @app.cli.command("verify-cloud-backup")
    @click.option("--backup-id",required=True)
    def verify_cloud_backup(backup_id):
        database=sessions()
        try:
            from .models import CloudBackup
            backup=database.scalar(select(CloudBackup).where(CloudBackup.backup_id==backup_id))
            if not backup or not verify_backup(backup):raise click.ClickException("Backup verification failed")
            from .models import PlatformAudit
            database.add(PlatformAudit(actor="system",action="BACKUP_VERIFIED",details={"backup_id":backup.backup_id},created_at_utc=now_utc()));database.commit()
            click.echo("Backup verification passed.")
        finally:database.close()

    @app.cli.command("cleanup-cloud-backups")
    def cleanup_cloud_backups():
        """Remove only expired managed-backup files and retain audit history."""
        database=sessions()
        try: click.echo(f"cleaned={cleanup_expired_backups(database)}")
        finally: database.close()

    @app.cli.command("create-platform-admin")
    @click.option("--email", required=True)
    @click.option("--username", required=True)
    @click.option("--display-name", required=True)
    @click.password_option(confirmation_prompt=True)
    def create_platform_admin(email, username, display_name, password):
        """Create the first separately-authorized KAANIX platform administrator."""
        if not _valid_password(password):
            raise click.ClickException("Password must be 12+ characters with upper, lower, and digit characters")
        database = sessions()
        try:
            email = email.strip().lower()[:254]
            username = username.strip().lower()[:80]
            if database.scalar(select(PlatformAdmin.id).where(or_(func.lower(PlatformAdmin.email) == email, func.lower(PlatformAdmin.username) == username))):
                raise click.ClickException("Platform administrator email or username already exists")
            database.add(PlatformAdmin(email=email, username=username, display_name=display_name.strip()[:160], password_hash=passwords.hash(password)))
            database.commit()
            click.echo("Platform administrator created.")
        finally:
            database.close()

    @app.cli.command("reconcile-cloud-data")
    @click.option("--company-global-id",required=True)
    def reconcile_cloud_data(company_global_id):
        """Report reconciliation discrepancies without modifying records."""
        database=sessions()
        try:
            company=database.scalar(select(Company).where(Company.global_id==company_global_id))
            if not company:raise click.ClickException("Company was not found")
            result=reconcile_company(database,company.id);click.echo(f"Customer receivables: {result['customer_receivables']}");click.echo(f"Vendor payables: {result['vendor_payables']}")
            for issue in result["issues"]:click.echo("DISCREPANCY "+str(issue))
            if result["issues"]:raise click.ClickException(f"{len(result['issues'])} discrepancy record(s) found; no data was changed")
            click.echo("Reconciliation passed; no data was changed.")
        finally:database.close()

    register_inventory_routes(app, db, branch_ids, login_required, has_permission)
    register_customer_routes(app, db, login_required, branch_ids, _page_result)
    register_vendor_routes(app, db, login_required, branch_ids, _page_result, has_permission)
    register_expense_routes(app, db, login_required, branch_ids, _page_result, has_permission)
    app.extensions["kaanix_has_permission"] = has_permission
    register_warehouse_routes(app, db, branch_ids, login_required)
    register_analytics_routes(app, db, branch_ids, login_required)
    register_admin_routes(app,db,branch_ids,login_required,_page_result)
    register_return_routes(app,db,login_required,branch_ids)
    register_sale_correction_routes(app,db,login_required,branch_ids,has_permission)
    register_sale_void_routes(app,db,login_required,branch_ids,has_permission)
    register_migration_routes(app,db,login_required,branch_ids,_page_result)
    register_voucher_routes(app,db,login_required,branch_ids,_page_result,has_permission)
    register_cash_session_routes(app,db,login_required,branch_ids,_page_result,has_permission)
    register_platform_routes(app, db, _page_result, passwords)
    return app
