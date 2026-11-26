"""Company-scoped compact barcode allocation shared by products and vouchers."""
import secrets
from sqlalchemy import select
from .models import MasterProjection, ProductBarcode, Voucher

def allocate_barcode(session, company_id, namespace):
    """Return an unused 10-digit code; database uniqueness is the concurrency guard."""
    prefix={"product":"2","voucher":"7"}[namespace]
    for _ in range(100):
        code=prefix+f"{secrets.randbelow(1_000_000_000):09d}"
        product=session.scalar(select(ProductBarcode.id).where(ProductBarcode.company_id==company_id,ProductBarcode.barcode==code))
        legacy=session.scalar(select(MasterProjection.id).where(MasterProjection.company_id==company_id,MasterProjection.entity_type=="PRODUCT",MasterProjection.attributes["barcode"].as_string()==code))
        voucher=session.scalar(select(Voucher.id).where(Voucher.company_id==company_id,Voucher.barcode==code))
        if not product and not legacy and not voucher:return code
    raise RuntimeError("Unable to allocate a unique barcode; please retry")
