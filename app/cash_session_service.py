import uuid
from decimal import Decimal
from sqlalchemy import select
from .models import Branch,CashSession,CashSessionMovement,now_utc

SIGNS={"CASH_SALE":1,"CASH_REFUND":-1,"CASH_EXPENSE":-1,"CASH_IN":1,"CASH_OUT":-1,"SALE_CORRECTION_IN":1,"SALE_CORRECTION_OUT":-1,"SALE_VOID_CASH_OUT":-1,"CUSTOMER_PAYMENT_REVERSAL":-1,"VENDOR_PAYMENT_REVERSAL":1}
class CashSessionResolutionError(ValueError):pass

def resolve_open_session(session,user,branch_id,preferred_session_ids=()):
 """Lock and return the applicable branch drawer without changing actor identity."""
 session.scalar(select(Branch.id).where(Branch.id==branch_id,Branch.company_id==user.company_id).with_for_update())
 seen=set()
 for raw_id in preferred_session_ids:
  try:session_id=int(raw_id)
  except (TypeError,ValueError):continue
  if session_id in seen:continue
  seen.add(session_id)
  row=session.scalar(select(CashSession).where(CashSession.id==session_id,CashSession.company_id==user.company_id,CashSession.branch_id==branch_id,CashSession.status=="OPEN").with_for_update())
  if row:return row
 rows=session.scalars(select(CashSession).where(CashSession.company_id==user.company_id,CashSession.branch_id==branch_id,CashSession.status=="OPEN").order_by(CashSession.id).limit(2).with_for_update()).all()
 if len(rows)>1:raise CashSessionResolutionError("Multiple open POS Sessions exist for this branch; select the drawer explicitly")
 return rows[0] if rows else None
def money(value):
 value=Decimal(str(value or 0)).quantize(Decimal(".01"))
 if value<0:raise ValueError("Amount cannot be negative")
 return value
def open_session(session,user,branch_id,opening,note="",price_mode="RETAIL"):
 price_mode=str(price_mode or "RETAIL").upper()
 if price_mode not in {"RETAIL","WHOLESALE","COST"}:raise ValueError("Invalid price mode")
 session.scalar(select(Branch.id).where(Branch.id==branch_id,Branch.company_id==user.company_id).with_for_update())
 existing=session.scalar(select(CashSession).where(CashSession.company_id==user.company_id,CashSession.branch_id==branch_id,CashSession.opened_by_user_id==user.id,CashSession.status=="OPEN").with_for_update())
 if existing:raise ValueError("You already have an open session for this branch")
 now=now_utc();row=CashSession(global_id=str(uuid.uuid4()),company_id=user.company_id,branch_id=branch_id,opened_by_user_id=user.id,opened_at_utc=now,business_date=now.date(),opening_cash=money(opening),expected_cash=money(opening),price_mode=price_mode,status="OPEN",opening_note=note[:1000],closing_note="",created_at_utc=now,updated_at_utc=now);session.add(row);session.flush();return row
def record(session,user,branch_id,kind,amount,reference_type,reference_id,description="",session_id=None):
 if kind not in SIGNS:raise ValueError("Invalid cash movement")
 filters=[CashSession.company_id==user.company_id,CashSession.branch_id==branch_id,CashSession.status=="OPEN"]
 if session_id:filters.append(CashSession.id==session_id)
 else:filters.append(CashSession.opened_by_user_id==user.id)
 row=session.scalar(select(CashSession).where(*filters).with_for_update())
 if not row:return None
 old=session.scalar(select(CashSessionMovement.id).where(CashSessionMovement.company_id==user.company_id,CashSessionMovement.movement_type==kind,CashSessionMovement.reference_type==reference_type,CashSessionMovement.reference_id==str(reference_id)))
 if old:return row
 value=money(amount);movement=CashSessionMovement(global_id=str(uuid.uuid4()),company_id=user.company_id,branch_id=branch_id,session_id=row.id,user_id=user.id,movement_type=kind,amount=value,reference_type=reference_type,reference_id=str(reference_id)[:100],description=description[:1000],occurred_at_utc=now_utc());session.add(movement);row.expected_cash=Decimal(str(row.expected_cash))+SIGNS[kind]*value;row.updated_at_utc=now_utc();return row
