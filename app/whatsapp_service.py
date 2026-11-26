"""Provider-neutral, post-commit WhatsApp receipt delivery."""
import json, os
from decimal import Decimal
from urllib.request import Request, urlopen
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from .models import Company, CompanySettings, FinancialLine, SecurityAudit, WhatsAppDelivery, now_utc
from .customer_credit import ledger_balance
from .sale_payments import allocation_values, presentation_method


def normalize_whatsapp_mobile(value):
    digits="".join(character for character in str(value or "") if character.isdigit())
    if digits.startswith("0092"):digits=digits[2:]
    if digits.startswith("03") and len(digits)==11:digits="92"+digits[1:]
    return digits


def _money(value):
    rendered=f"{float(value):,.2f}"
    return rendered.rstrip("0").rstrip(".")


def sale_receipt_message(session, sale):
    settings=session.scalar(select(CompanySettings).where(CompanySettings.company_id==sale.company_id))
    company=session.get(Company,sale.company_id)
    business=(settings.business if settings else {}) or {}
    company_name=str(business.get("legal_name") or (company.name if company else "KAANIX"))
    projection=sale.projection or {}
    raw_date=str(projection.get("business_date") or "")
    try:date="/".join(reversed(raw_date[:10].split("-"))) if raw_date else sale.updated_at_utc.strftime("%d/%m/%Y")
    except (AttributeError,ValueError):date=str(raw_date)
    sale_lines=session.scalars(
        select(FinancialLine).where(
            FinancialLine.company_id==sale.company_id,
            FinancialLine.parent_type=="SALE",
            FinancialLine.parent_global_id==sale.global_id
        ).order_by(FinancialLine.id)
    ).all()

    allocations=allocation_values(session,sale)
    payment_method=presentation_method(allocations)

    lines=[
        company_name,
        "",
        "VOID INVOICE" if sale.status=="VOID" else "CORRECTED INVOICE" if projection.get("corrected") else "",
        ("Reason: "+str(projection.get("void_reason") or "")) if sale.status=="VOID" else "",
        f"Invoice: {sale.document_number}",
        f"Date: {date}",
        "",
        "Items:"
    ]

    for line in sale_lines:
        if Decimal(str(line.quantity or 0))<=0:continue
        data=line.data or {}
        product_name=str(data.get("product_name") or "Item")
        unit_price=data.get("gross_unit_price",data.get("unit_price",line.amount));line_type=str(data.get("line_type") or "PRODUCT")
        lines.append(f"{product_name} ({line_type.title()}) — {_money(line.quantity)} x Rs {_money(unit_price)}")
        if line_type=="PRODUCT" and data.get("discount_mode")=="FIXED_AMOUNT" and Decimal(str(data.get("line_discount") or 0))>0:
            lines.append(f"Disc: -Rs {_money(data.get('line_discount',0))}")
        elif line_type=="PRODUCT" and Decimal(str(data.get("discount_percent") or 0))>0:
            lines.append(f"Discount {data.get('discount_percent')}%: -Rs {_money(data.get('line_discount',0))}")
        lines.append(f"Net: Rs {_money(line.amount)}")

    lines.extend(["",f"Total: Rs {_money(sale.amount)}"])
    if len(allocations)==1:
        lines.append(f"Payment: {payment_method}")
    else:
        lines.append("Payment:")
        lines.extend(f"{row['method'].title()}: Rs {_money(row['amount'])}" for row in allocations)

    if any(row["method"]=="CREDIT" for row in allocations) and projection.get("customer_global_id"):
        outstanding=ledger_balance(session,sale.company_id,projection["customer_global_id"])
        lines.extend([
            "",
            "This sale has been added to your credit account.",
            f"Your outstanding balance is now Rs {_money(outstanding)}."
        ])

    lines.extend([
        "",
        "Thank you for shopping with us.",
        "Powered by KAANIX"
    ])

    return "\n".join(lines)

class HttpWhatsAppProvider:
    name="HTTP"
    def send_receipt(self, mobile, message, idempotency_key):
        url=os.environ["KAANIX_WHATSAPP_API_URL"]
        token=os.environ["KAANIX_WHATSAPP_API_TOKEN"]
        body=json.dumps({"to":mobile,"message":message,"idempotency_key":idempotency_key}).encode()
        request=Request(url,data=body,headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"},method="POST")
        with urlopen(request,timeout=15) as response:
            data=json.loads(response.read(65536) or b"{}")
        return str(data.get("message_id") or data.get("id") or "")[:160]

def configured_provider():
    if os.environ.get("KAANIX_WHATSAPP_API_URL") and os.environ.get("KAANIX_WHATSAPP_API_TOKEN"):
        provider=HttpWhatsAppProvider();provider.name=os.environ.get("KAANIX_WHATSAPP_PROVIDER","HTTP")[:80];return provider
    return None

def _audit(session,user,sale,action,details):
    session.add(SecurityAudit(company_id=user.company_id,branch_id=sale.branch_id,user_id=user.id,username=user.username,
        action=action,module="WHATSAPP",entity_type="SALE",entity_reference=sale.document_number,details=details,created_at_utc=now_utc()))

def dispatch_sale_receipt(session,user,sale,pos_settings,provider=None):
    """Dispatch once after sale commit. All failures are isolated from the sale transaction."""
    key="automatic-sale-receipt:"+sale.global_id
    existing=session.scalar(select(WhatsAppDelivery).where(WhatsAppDelivery.company_id==user.company_id,WhatsAppDelivery.idempotency_key==key))
    if existing:return existing
    mobile=normalize_whatsapp_mobile((sale.projection or {}).get("customer_phone"))
    provider=provider or configured_provider();now=now_utc()
    row=WhatsAppDelivery(company_id=user.company_id,branch_id=sale.branch_id,sale_id=sale.id,invoice_number=sale.document_number,
        destination_mobile=mobile,status="PENDING",attempt_count=0,provider=getattr(provider,"name","") if provider else "",
        idempotency_key=key,created_at_utc=now,updated_at_utc=now)
    session.add(row)
    try:session.commit()
    except IntegrityError:
        session.rollback();return session.scalar(select(WhatsAppDelivery).where(WhatsAppDelivery.company_id==user.company_id,WhatsAppDelivery.idempotency_key==key))
    if not mobile:
        row.status="SKIPPED_NO_MOBILE";row.safe_error="Customer mobile is not available.";row.updated_at_utc=now_utc();session.commit();return row
    if provider is None:
        row.status="SKIPPED_NOT_CONFIGURED";row.safe_error="WhatsApp provider is not configured.";row.updated_at_utc=now_utc();session.commit();return row
    row.attempt_count+=1
    try:
        message=sale_receipt_message(session,sale)
        row.provider_message_id=provider.send_receipt(mobile,message,key);row.status="SENT";row.sent_at_utc=now_utc();row.safe_error=None
        _audit(session,user,sale,"WHATSAPP_RECEIPT_SENT",{"invoice":sale.document_number,"provider":row.provider,"attempt":row.attempt_count})
    except Exception as exc:
        row.status="FAILED";row.safe_error=(exc.__class__.__name__+": delivery failed")[:500]
        _audit(session,user,sale,"WHATSAPP_RECEIPT_FAILED",{"invoice":sale.document_number,"provider":row.provider,"attempt":row.attempt_count,"error":row.safe_error})
    row.updated_at_utc=now_utc();session.commit();return row

def retry_sale_receipt(session,user,sale,pos_settings,provider=None):
    row=session.scalar(select(WhatsAppDelivery).where(WhatsAppDelivery.company_id==user.company_id,WhatsAppDelivery.idempotency_key=="automatic-sale-receipt:"+sale.global_id))
    if row and row.status=="SENT":return row
    if row:
        provider=provider or configured_provider()
        if not provider or not row.destination_mobile:return row
        row.attempt_count+=1;row.provider=getattr(provider,"name","")[:80]
        try:
            row.provider_message_id=provider.send_receipt(row.destination_mobile,sale_receipt_message(session,sale),row.idempotency_key)
            row.status="SENT";row.sent_at_utc=now_utc();row.safe_error=None;_audit(session,user,sale,"WHATSAPP_RECEIPT_SENT",{"invoice":sale.document_number,"provider":row.provider,"attempt":row.attempt_count})
        except Exception as exc:
            row.status="FAILED";row.safe_error=(exc.__class__.__name__+": delivery failed")[:500];_audit(session,user,sale,"WHATSAPP_RECEIPT_FAILED",{"invoice":sale.document_number,"provider":row.provider,"attempt":row.attempt_count,"error":row.safe_error})
        row.updated_at_utc=now_utc();session.commit();return row
    return dispatch_sale_receipt(session,user,sale,pos_settings,provider)
