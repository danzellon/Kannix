"""Tenant-scoped payment-method configuration with historical compatibility."""
from sqlalchemy import select
from .models import CompanySettings

DEFAULT_PAYMENT_METHODS=(
    {"code":"CASH","name":"Cash","active":True,"kind":"CASH"},
    {"code":"CREDIT","name":"Credit / Udhar","active":True,"kind":"CREDIT"},
    {"code":"BANK","name":"Bank","active":True,"kind":"NON_CASH"},
    {"code":"EASYPAISA","name":"EasyPaisa","active":True,"kind":"NON_CASH"},
    {"code":"JAZZCASH","name":"JazzCash","active":True,"kind":"NON_CASH"},
)
HISTORICAL={"ONLINE":"Online","CHEQUE":"Cheque"}

def configured(session,company_id,active_only=True,include_historical=False):
    settings=session.scalar(select(CompanySettings).where(CompanySettings.company_id==company_id))
    raw=((settings.pos or {}).get("payment_methods") if settings else None) or DEFAULT_PAYMENT_METHODS
    rows=[dict(x) for x in raw if isinstance(x,dict) and x.get("code")]
    if active_only:rows=[x for x in rows if x.get("active",True)]
    if include_historical:
        used={x["code"] for x in rows};rows.extend({"code":c,"name":n,"active":False,"kind":"NON_CASH","historical":True} for c,n in HISTORICAL.items() if c not in used)
    return rows

def validate(session,company_id,code,allow_historical=True):
    code=str(code or "").strip().upper()
    active={x["code"] for x in configured(session,company_id)}
    if code not in active and not (allow_historical and code in HISTORICAL):raise ValueError("Unsupported payment method")
    return code

def is_cash(code):return str(code or "").upper()=="CASH"
def is_credit(code):return str(code or "").upper()=="CREDIT"
