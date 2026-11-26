"""KAANIX-only platform administration; deliberately separate from tenant users."""
import uuid
from datetime import datetime,timedelta,timezone
from functools import wraps
from flask import abort,flash,g,redirect,render_template,request,session,url_for
from sqlalchemy import func,or_,select
from argon2.exceptions import VerifyMismatchError
from .models import Branch,CloudTerminal,CloudUser,CloudBackup,Company,CompanySettings,PlatformAdmin,PlatformAudit,SecurityAudit,now_utc

STATUSES={"TRIAL","ACTIVE","SUSPENDED","EXPIRED"}
def register_platform_routes(app,db,page_result,passwords):
 def actor():
  identifier=session.get("platform_admin_id");row=db().get(PlatformAdmin,identifier) if identifier else None;return row if row and row.is_active else None
 def audit(action,company=None,details=None):
  a=actor();db().add(PlatformAudit(platform_admin_id=a.id if a else None,actor=(a.email if a else request.form.get("identity","")[:160]),action=action,company_id=company.id if company else None,details=details or {},created_at_utc=now_utc()))
 def required(view):
  @wraps(view)
  def wrapped(*args,**kwargs):
   g.platform_admin=actor()
   if not g.platform_admin:abort(403)
   return view(*args,**kwargs)
  return wrapped
 @app.route("/platform/login",methods=["GET","POST"])
 def platform_login():
  if request.method=="GET":return render_template("platform_login.html")
  identity=request.form.get("identity","").strip().lower()[:254];password=request.form.get("password","")
  cutoff=now_utc()-timedelta(minutes=15);failed=db().scalar(select(func.count()).select_from(PlatformAudit).where(PlatformAudit.action=="PLATFORM_ADMIN_FAILED_LOGIN",PlatformAudit.actor==identity,PlatformAudit.created_at_utc>=cutoff)) or 0
  if failed>=5:abort(429,"Too many login attempts. Try again later.")
  admin=db().scalar(select(PlatformAdmin).where(or_(func.lower(PlatformAdmin.email)==identity,func.lower(PlatformAdmin.username)==identity)));valid=False
  if admin and admin.is_active:
   try:valid=passwords.verify(admin.password_hash,password)
   except VerifyMismatchError:pass
  if not valid:audit("PLATFORM_ADMIN_FAILED_LOGIN",details={"identity":identity});db().commit();flash("Invalid platform credentials.","error");return render_template("platform_login.html"),401
  admin.last_login_at_utc=now_utc();session.clear();session["platform_admin_id"]=admin.id;session["platform_stamp"]=admin.password_changed_at_utc.isoformat();session["csrf_token"]=uuid.uuid4().hex;audit("PLATFORM_ADMIN_LOGIN");db().commit();return redirect(url_for("platform_dashboard"))
 @app.post("/platform/logout")
 @required
 def platform_logout():audit("PLATFORM_ADMIN_LOGOUT");db().commit();session.pop("platform_admin_id",None);session.pop("platform_stamp",None);return redirect(url_for("platform_login"))
 @app.get("/platform/backups")
 @required
 def platform_backups():
  result=page_result(db(),select(CloudBackup).order_by(CloudBackup.started_at_utc.desc(),CloudBackup.id.desc()),select(func.count()).select_from(CloudBackup),50);verified={(a.details or {}).get("backup_id") for a in db().scalars(select(PlatformAudit).where(PlatformAudit.action=="BACKUP_VERIFIED")).all()};return render_template("platform_backups.html",result=result,verified=verified)
 @app.get("/platform")
 @required
 def platform_dashboard():
  q=request.args.get("q","").strip()[:120];status=request.args.get("status","").upper();filters=[]
  if q:filters.append(or_(Company.name.ilike("%"+q+"%"),Company.global_id.ilike("%"+q+"%")))
  if status in STATUSES:filters.append(Company.subscription_status==status)
  stmt=select(Company).where(*filters).order_by(Company.created_at_utc.desc(),Company.id.desc());count=select(func.count()).select_from(Company).where(*filters);result=page_result(db(),stmt,count,50);ids=[row.id for row in result["rows"]]
  def counts(model, field="company_id", active=False):
   query=select(getattr(model,field),func.count()).where(getattr(model,field).in_(ids))
   if active:query=query.where(model.is_active.is_(True))
   return dict(db().execute(query.group_by(getattr(model,field))).all()) if ids else {}
  branch_counts=counts(Branch);user_counts=counts(CloudUser);terminal_counts=counts(CloudTerminal,active=True);activity=dict(db().execute(select(SecurityAudit.company_id,func.max(SecurityAudit.created_at_utc)).where(SecurityAudit.company_id.in_(ids)).group_by(SecurityAudit.company_id)).all()) if ids else {}
  for company in result["rows"]:company.platform_summary={"branches":branch_counts.get(company.id,0),"users":user_counts.get(company.id,0),"terminals":terminal_counts.get(company.id,0),"last_activity":activity.get(company.id)}
  now=now_utc();totals={key:db().scalar(select(func.count()).select_from(Company).where(Company.subscription_status==key)) or 0 for key in STATUSES};totals["clients"]=db().scalar(select(func.count()).select_from(Company)) or 0;totals["expiring"]=db().scalar(select(func.count()).select_from(Company).where(Company.subscription_expires_at_utc>=now,Company.subscription_expires_at_utc<=now+timedelta(days=30))) or 0
  return render_template("platform_dashboard.html",result=result,totals=totals,statuses=sorted(STATUSES))
 @app.route("/platform/clients/new",methods=["GET","POST"])
 @required
 def platform_client_new():
  if request.method=="GET":return render_template("platform_client_form.html",statuses=sorted(STATUSES))
  name=request.form.get("name","").strip()[:200];branch_name=request.form.get("branch_name","").strip()[:200];email=request.form.get("owner_email","").strip().lower()[:254];username=request.form.get("owner_username","").strip().lower()[:80];password=request.form.get("owner_password","")
  if not name or not branch_name or not email or not username or not password:abort(422,"Company, first branch, owner email, username and password are required")
  if len(password)<12 or not any(x.islower() for x in password) or not any(x.isupper() for x in password) or not any(x.isdigit() for x in password):abort(422,"Owner password must contain at least 12 characters with upper, lower, and digit characters")
  if db().scalar(select(CloudUser.id).where(or_(func.lower(CloudUser.email)==email,func.lower(CloudUser.username)==username))):abort(422,"OWNER email or username already exists")
  status=request.form.get("status","TRIAL").upper();
  if status not in STATUSES:abort(422,"Valid subscription status required")
  try:expires=datetime.fromisoformat(request.form.get("expires_at","").strip()).replace(tzinfo=timezone.utc) if request.form.get("expires_at") else None
  except ValueError:abort(422,"Valid expiry date required")
  company=Company(global_id=str(uuid.uuid4()),name=name,subscription_status=status,subscription_started_at_utc=now_utc(),subscription_expires_at_utc=expires,subscription_plan=request.form.get("plan","").strip()[:80],platform_notes=request.form.get("notes","").strip()[:2000]);db().add(company);db().flush();db().add(CompanySettings(company_id=company.id,business={"legal_name":name},pos={},receipt={},inventory={},credit={},purchase={},updated_at_utc=now_utc()));branch=Branch(company_id=company.id,global_id=str(uuid.uuid4()),name=branch_name,code=request.form.get("branch_code","").strip().upper()[:40],is_active=True);db().add(branch);db().flush();owner=CloudUser(company_id=company.id,email=email,username=username,display_name=request.form.get("owner_name","").strip()[:160] or name,password_hash=passwords.hash(password),role="OWNER",all_branches=True,is_active=True);db().add(owner);db().flush();audit("TENANT_CREATED",company,{"branch_id":branch.id,"owner_id":owner.id,"status":status});db().commit();flash("Tenant, first branch and OWNER created.","success");return redirect(url_for("platform_client_detail",company_id=company.id))
 @app.route("/platform/clients/<int:company_id>",methods=["GET","POST"])
 @required
 def platform_client_detail(company_id):
  company=db().get(Company,company_id)
  if not company:abort(404)
  if request.method=="POST":
   action=request.form.get("action","");status={"suspend":"SUSPENDED","reactivate":"ACTIVE","expire":"EXPIRED"}.get(action,request.form.get("status",company.subscription_status).upper())
   if status not in STATUSES:abort(422,"Valid subscription status required")
   try:expires=datetime.fromisoformat(request.form.get("expires_at","").strip()).replace(tzinfo=timezone.utc) if request.form.get("expires_at") else None
   except ValueError:abort(422,"Valid expiry date required")
   old=company.subscription_status;company.subscription_status=status;company.subscription_expires_at_utc=expires;company.subscription_plan=request.form.get("plan",company.subscription_plan).strip()[:80];company.platform_notes=request.form.get("notes",company.platform_notes).strip()[:2000];audit({"SUSPENDED":"TENANT_SUSPENDED","ACTIVE":"TENANT_REACTIVATED","EXPIRED":"TENANT_EXPIRY_CHANGED","TRIAL":"TENANT_EXPIRY_CHANGED"}[status],company,{"old":old,"new":status});db().commit();flash("Client status updated.","success");return redirect(url_for("platform_client_detail",company_id=company.id))
  branches=db().scalar(select(func.count()).select_from(Branch).where(Branch.company_id==company.id)) or 0;users=db().scalar(select(func.count()).select_from(CloudUser).where(CloudUser.company_id==company.id)) or 0;terminals=db().scalar(select(func.count()).select_from(CloudTerminal).where(CloudTerminal.company_id==company.id,CloudTerminal.is_active.is_(True))) or 0;last_activity=db().scalar(select(func.max(SecurityAudit.created_at_utc)).where(SecurityAudit.company_id==company.id));audits=db().scalars(select(PlatformAudit).where(PlatformAudit.company_id==company.id).order_by(PlatformAudit.created_at_utc.desc(),PlatformAudit.id.desc()).limit(20)).all();return render_template("platform_client_detail.html",company=company,branches=branches,users=users,terminals=terminals,last_activity=last_activity,audits=audits,statuses=sorted(STATUSES))
