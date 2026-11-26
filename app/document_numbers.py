"""Concurrency-safe, tenant-scoped business document numbering."""
from sqlalchemy import select

from .models import DocumentSequence, FinancialProjection, now_utc


def next_document_number(session, company_id, document_type):
    """Reserve the next six-digit number inside the caller's transaction.

    PostgreSQL locks the sequence row. SQLite serializes the preceding write in
    the sale transaction, while the unique company/type key protects creation.
    Historical non-numeric references remain readable and do not affect the
    sequence; existing numeric documents determine the safe starting point.
    """
    kind = str(document_type or "").strip().upper()
    if not kind:
        raise ValueError("Document type is required")
    row = session.scalar(select(DocumentSequence).where(
        DocumentSequence.company_id == company_id,
        DocumentSequence.document_type == kind).with_for_update())
    if row is None:
        existing = session.scalars(select(FinancialProjection.document_number).where(
            FinancialProjection.company_id == company_id,
            FinancialProjection.entity_type == kind)).all()
        highest = max((int(value) for value in existing if str(value or "").isdigit()), default=0)
        row = DocumentSequence(company_id=company_id, document_type=kind,
                               next_value=highest + 1, updated_at_utc=now_utc())
        session.add(row)
        session.flush()
    value = int(row.next_value)
    row.next_value = value + 1
    row.updated_at_utc = now_utc()
    session.flush()
    return f"{value:06d}"
