from datetime import date, datetime, timezone

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base

PK = BigInteger().with_variant(Integer, "sqlite")
JSON_DOCUMENT = JSON().with_variant(JSONB(), "postgresql")


def now_utc():
    return datetime.now(timezone.utc)


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    global_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    subscription_status: Mapped[str] = mapped_column(String(16), default="TRIAL", nullable=False, index=True)
    subscription_started_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    subscription_expires_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    subscription_plan: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    platform_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)


class PlatformAdmin(Base):
    __tablename__="platform_admins"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    email: Mapped[str]=mapped_column(String(254),unique=True,nullable=False)
    username: Mapped[str]=mapped_column(String(80),unique=True,nullable=False)
    display_name: Mapped[str]=mapped_column(String(160),nullable=False)
    password_hash: Mapped[str]=mapped_column(Text,nullable=False)
    is_active: Mapped[bool]=mapped_column(Boolean,default=True,nullable=False,index=True)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now_utc,nullable=False)
    password_changed_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now_utc,nullable=False)
    last_login_at_utc: Mapped[datetime|None]=mapped_column(DateTime(timezone=True))


class PlatformAudit(Base):
    __tablename__="platform_audit"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    platform_admin_id: Mapped[int|None]=mapped_column(ForeignKey("platform_admins.id"),index=True)
    actor: Mapped[str]=mapped_column(String(160),default="",nullable=False)
    action: Mapped[str]=mapped_column(String(60),nullable=False,index=True)
    company_id: Mapped[int|None]=mapped_column(ForeignKey("companies.id"),index=True)
    details: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False,default=dict)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now_utc,nullable=False,index=True)
    __table_args__=(Index("ix_platform_audit_company_date","company_id","created_at_utc","id"),)


class Branch(Base):
    __tablename__ = "branches"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    global_id: Mapped[str] = mapped_column(String(36), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    phone: Mapped[str] = mapped_column(String(50), default="", nullable=False)
    address: Mapped[str] = mapped_column(Text, default="", nullable=False)
    city: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (UniqueConstraint("company_id", "global_id"),)


class Warehouse(Base):
    """Tenant-owned physical stock location.  Stock remains ledger-derived."""
    __tablename__ = "warehouses"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    warehouse_type: Mapped[str] = mapped_column(String(30), nullable=False, default="MAIN")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    address: Mapped[str] = mapped_column(Text, nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("cloud_users.id"), index=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    __table_args__ = (UniqueConstraint("company_id", "branch_id", "code"),
        Index("ix_warehouse_scope", "company_id", "branch_id", "is_active", "name"),
        Index("uq_warehouse_default_per_branch", "company_id", "branch_id", unique=True,
              sqlite_where=is_default.is_(True), postgresql_where=is_default.is_(True)))


class Device(Base):
    __tablename__ = "devices"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id"), nullable=False, index=True)
    global_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    secret_hash: Mapped[str] = mapped_column(Text, nullable=False)
    generation: Mapped[str] = mapped_column(String(36), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_sequence: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)


class ReceivedEvent(Base):
    __tablename__ = "received_events"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    event_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    event_version: Mapped[int] = mapped_column(Integer, nullable=False)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id"), nullable=False)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), nullable=False)
    device_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_global_id: Mapped[str] = mapped_column(String(36), nullable=False)
    occurred_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    payload: Mapped[dict] = mapped_column(JSON_DOCUMENT, nullable=False)
    processing_status: Mapped[str] = mapped_column(String(30), nullable=False)
    processing_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    sequence_gap: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (UniqueConstraint("device_id", "device_sequence"),)


class MasterProjection(Base):
    __tablename__ = "master_entities"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(30), nullable=False)
    product_type: Mapped[str | None] = mapped_column(String(20), index=True)
    global_id: Mapped[str] = mapped_column(String(36), nullable=False)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(250), default="", nullable=False)
    attributes: Mapped[dict] = mapped_column(JSON_DOCUMENT, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    __table_args__ = (CheckConstraint("product_type IS NULL OR product_type IN ('PRODUCT','SERVICE','DELIVERY')", name="ck_master_entities_product_type"),UniqueConstraint("company_id", "entity_type", "global_id"),
        Index("ix_master_report_scope","company_id","entity_type","branch_id","is_active","global_id"))


class FinancialProjection(Base):
    __tablename__ = "financial_entities"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id"), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False)
    global_id: Mapped[str] = mapped_column(String(36), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    document_number: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(18, 2), default=0, nullable=False)
    projection: Mapped[dict] = mapped_column(JSON_DOCUMENT, nullable=False)
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    __table_args__ = (UniqueConstraint("company_id", "entity_type", "global_id"),
        Index("ix_financial_report_scope","company_id","branch_id","entity_type","updated_at_utc","id"))


class SalePaymentAllocation(Base):
    """Normalized, immutable payment component for a posted Cloud sale."""
    __tablename__ = "sale_payment_allocations"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    global_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("financial_entities.id", ondelete="CASCADE"), nullable=False, index=True)
    payment_method: Mapped[str] = mapped_column(String(30), nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(18, 2), nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_sale_payment_allocations_positive_amount"),
        UniqueConstraint("sale_id", "payment_method", name="uq_sale_payment_allocations_sale_method"),
        Index("ix_sale_payment_allocations_company_sale", "company_id", "sale_id"),
    )


class SaleDeliveryExpense(Base):
    """One delivery expense obligation and its optional cash settlement."""
    __tablename__ = "sale_delivery_expenses"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    global_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("financial_entities.id", ondelete="CASCADE"), nullable=False, index=True)
    sale_line_id: Mapped[int] = mapped_column(ForeignKey("financial_lines.id", ondelete="CASCADE"), nullable=False, unique=True)
    expense_id: Mapped[int] = mapped_column(ForeignKey("financial_entities.id"), nullable=False, unique=True)
    amount: Mapped[float] = mapped_column(Numeric(18, 2), nullable=False)
    paid_amount: Mapped[float] = mapped_column(Numeric(18, 2), nullable=False,default=0)
    outstanding_amount: Mapped[float] = mapped_column(Numeric(18, 2), nullable=False,default=0)
    overpaid_amount: Mapped[float] = mapped_column(Numeric(18, 2), nullable=False,default=0)
    payment_status: Mapped[str] = mapped_column(String(20), nullable=False, default="UNPAID")
    paid_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("cloud_users.id"), nullable=True)
    pos_session_id: Mapped[int | None] = mapped_column(ForeignKey("cash_sessions.id"), nullable=True)
    cash_movement_id: Mapped[int | None] = mapped_column(ForeignKey("cash_session_movements.id"), nullable=True, unique=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    __table_args__ = (CheckConstraint("payment_status IN ('UNPAID','PAID','PARTIAL','OVERPAID','CANCELLED')",name="ck_sale_delivery_expenses_payment_status"),UniqueConstraint("sale_id", name="uq_sale_delivery_expenses_sale"),)


class SaleCorrection(Base):
    """Immutable version journal for a controlled correction of one invoice."""
    __tablename__="sale_corrections"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    global_id: Mapped[str]=mapped_column(String(36),nullable=False,unique=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    sale_id: Mapped[int]=mapped_column(ForeignKey("financial_entities.id",ondelete="CASCADE"),nullable=False,index=True)
    version: Mapped[int]=mapped_column(Integer,nullable=False)
    reason: Mapped[str]=mapped_column(Text,nullable=False)
    before_snapshot: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False)
    after_snapshot: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False)
    effects: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False,default=dict)
    idempotency_key: Mapped[str]=mapped_column(String(100),nullable=False)
    created_by_user_id: Mapped[int]=mapped_column(ForeignKey("cloud_users.id"),nullable=False)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc)
    __table_args__=(UniqueConstraint("sale_id","version",name="uq_sale_correction_version"),UniqueConstraint("company_id","idempotency_key",name="uq_sale_correction_idempotency"),)


class SaleDeliverySettlement(Base):
    """Immutable physical rider cash settlement; supports post-correction balances."""
    __tablename__="sale_delivery_settlements"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    global_id: Mapped[str]=mapped_column(String(36),nullable=False,unique=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    delivery_expense_id: Mapped[int]=mapped_column(ForeignKey("sale_delivery_expenses.id",ondelete="CASCADE"),nullable=False,index=True)
    amount: Mapped[float]=mapped_column(Numeric(18,2),nullable=False)
    pos_session_id: Mapped[int]=mapped_column(ForeignKey("cash_sessions.id"),nullable=False)
    cash_movement_id: Mapped[int]=mapped_column(ForeignKey("cash_session_movements.id"),nullable=False,unique=True)
    paid_by_user_id: Mapped[int]=mapped_column(ForeignKey("cloud_users.id"),nullable=False)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc)


class SaleVoid(Base):
    """Immutable journal for the one permitted full reversal of a sale."""
    __tablename__="sale_voids"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    global_id: Mapped[str]=mapped_column(String(36),nullable=False,unique=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    sale_id: Mapped[int]=mapped_column(ForeignKey("financial_entities.id",ondelete="CASCADE"),nullable=False,unique=True,index=True)
    invoice_number: Mapped[str]=mapped_column(String(100),nullable=False)
    reason: Mapped[str]=mapped_column(Text,nullable=False)
    effective_snapshot: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False)
    payment_snapshot: Mapped[list]=mapped_column(JSON_DOCUMENT,nullable=False)
    effects: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False,default=dict)
    cash_session_id: Mapped[int|None]=mapped_column(ForeignKey("cash_sessions.id"))
    cash_movement_id: Mapped[int|None]=mapped_column(ForeignKey("cash_session_movements.id"),unique=True)
    idempotency_key: Mapped[str]=mapped_column(String(100),nullable=False)
    created_by_user_id: Mapped[int]=mapped_column(ForeignKey("cloud_users.id"),nullable=False)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc)
    __table_args__=(UniqueConstraint("company_id","idempotency_key",name="uq_sale_void_idempotency"),)


class SaleVoidPayment(Base):
    """Normalized immutable payment components reversed by a sale void."""
    __tablename__="sale_void_payment_reversals"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    sale_void_id: Mapped[int]=mapped_column(ForeignKey("sale_voids.id",ondelete="CASCADE"),nullable=False,index=True)
    payment_method: Mapped[str]=mapped_column(String(30),nullable=False)
    amount: Mapped[float]=mapped_column(Numeric(18,2),nullable=False)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc)
    __table_args__=(CheckConstraint("amount > 0",name="ck_sale_void_payment_positive"),UniqueConstraint("sale_void_id","payment_method",name="uq_sale_void_payment_method"))


class DocumentSequence(Base):
    """Tenant-scoped allocator for customer-facing business document numbers."""
    __tablename__ = "document_sequences"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    document_type: Mapped[str] = mapped_column(String(40), nullable=False)
    next_value: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    __table_args__ = (UniqueConstraint("company_id", "document_type"),)


class ExpenseCategory(Base):
    """Tenant-owned operational expense categories; never shared between companies."""
    __tablename__ = "expense_categories"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("cloud_users.id"), index=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    __table_args__ = (UniqueConstraint("company_id", "name"),
        Index("ix_expense_categories_scope", "company_id", "is_active", "name"))


class FinancialLine(Base):
    __tablename__ = "financial_lines"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    parent_type: Mapped[str] = mapped_column(String(40), nullable=False)
    parent_global_id: Mapped[str] = mapped_column(String(36), nullable=False)
    line_global_id: Mapped[str] = mapped_column(String(36), nullable=False)
    product_global_id: Mapped[str | None] = mapped_column(String(36))
    quantity: Mapped[float] = mapped_column(Numeric(18, 4), default=0, nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(18, 2), default=0, nullable=False)
    data: Mapped[dict] = mapped_column(JSON_DOCUMENT, nullable=False)
    __table_args__ = (UniqueConstraint("company_id", "parent_type", "line_global_id"),
        Index("ix_financial_lines_parent_report","company_id","parent_type","parent_global_id","product_global_id"))


class StockMovement(Base):
    __tablename__ = "stock_movements"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id"), nullable=False)
    warehouse_id: Mapped[int | None] = mapped_column(ForeignKey("warehouses.id"), index=True)
    event_id: Mapped[str] = mapped_column(String(36), nullable=False)
    product_global_id: Mapped[str] = mapped_column(String(36), nullable=False)
    movement_type: Mapped[str] = mapped_column(String(40), nullable=False)
    quantity_delta: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False)
    occurred_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSON_DOCUMENT, nullable=False)
    __table_args__ = (UniqueConstraint("event_id", "product_global_id", "movement_type"),
        Index("ix_stock_report_scope","company_id","branch_id","warehouse_id","product_global_id","movement_type","occurred_at_utc"))


class CloudUser(Base):
    __tablename__ = "cloud_users"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, nullable=False)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    all_branches: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    password_changed_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    theme_mode: Mapped[str] = mapped_column(String(10), default="light", nullable=False)
    theme_accent: Mapped[str] = mapped_column(String(12), default="purple", nullable=False)
    language: Mapped[str] = mapped_column(String(5), default="en", nullable=False)
    permission_preset: Mapped[str] = mapped_column(String(20), default="ROLE_DEFAULT", nullable=False)
    last_login_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_logout_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CloudUserPermission(Base):
    __tablename__="cloud_user_permissions"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("cloud_users.id",ondelete="CASCADE"),nullable=False,index=True)
    permission: Mapped[str]=mapped_column(String(80),nullable=False)
    allowed: Mapped[bool]=mapped_column(Boolean,nullable=False)
    __table_args__=(UniqueConstraint("user_id","permission"),)


class CloudBackup(Base):
    __tablename__="cloud_backups"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    backup_id: Mapped[str]=mapped_column(String(64),unique=True,nullable=False)
    status: Mapped[str]=mapped_column(String(16),nullable=False,index=True)
    database_path: Mapped[str]=mapped_column(Text,default="",nullable=False)
    uploads_path: Mapped[str]=mapped_column(Text,default="",nullable=False)
    metadata_path: Mapped[str]=mapped_column(Text,default="",nullable=False)
    # Separate database/upload SHA-256 digests are stored as ``db:uploads``.
    sha256: Mapped[str]=mapped_column(String(129),default="",nullable=False)
    size_bytes: Mapped[int]=mapped_column(BigInteger,default=0,nullable=False)
    migration_revision: Mapped[str]=mapped_column(String(64),default="",nullable=False)
    release_identifier: Mapped[str]=mapped_column(String(120),default="",nullable=False)
    error_summary: Mapped[str]=mapped_column(String(500),default="",nullable=False)
    started_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now_utc,nullable=False,index=True)
    completed_at_utc: Mapped[datetime|None]=mapped_column(DateTime(timezone=True))
    retention_expires_at_utc: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),index=True)


class VoucherType(Base):
    __tablename__="voucher_types"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    name: Mapped[str]=mapped_column(String(120),nullable=False)
    description: Mapped[str]=mapped_column(Text,default="",nullable=False)
    validity_days: Mapped[int]=mapped_column(Integer,default=30,nullable=False)
    default_value: Mapped[float]=mapped_column(Numeric(18,2),default=0,nullable=False)
    one_time_use: Mapped[bool]=mapped_column(Boolean,default=True,nullable=False)
    is_active: Mapped[bool]=mapped_column(Boolean,default=True,nullable=False)
    __table_args__=(UniqueConstraint("company_id","name"),)


class Voucher(Base):
    __tablename__="vouchers"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    voucher_type_id: Mapped[int]=mapped_column(ForeignKey("voucher_types.id"),nullable=False,index=True)
    customer_global_id: Mapped[str]=mapped_column(String(36),nullable=False,index=True)
    branch_id: Mapped[int]=mapped_column(ForeignKey("branches.id"),nullable=False,index=True)
    voucher_number: Mapped[str]=mapped_column(String(80),nullable=False)
    barcode: Mapped[str]=mapped_column(String(120),nullable=False)
    batch_reference: Mapped[str|None]=mapped_column(String(80),index=True)
    issuance_mode: Mapped[str]=mapped_column(String(16),default="INDIVIDUAL",nullable=False)
    recipient_details: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False,default=dict)
    status: Mapped[str]=mapped_column(String(16),default="ISSUED",nullable=False,index=True)
    valid_from_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    expires_at_utc: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),index=True)
    notes: Mapped[str]=mapped_column(Text,default="",nullable=False)
    value: Mapped[float]=mapped_column(Numeric(18,2),default=0,nullable=False)
    issued_by_user_id: Mapped[int]=mapped_column(ForeignKey("cloud_users.id"),nullable=False)
    redeemed_by_user_id: Mapped[int|None]=mapped_column(ForeignKey("cloud_users.id"))
    redeemed_branch_id: Mapped[int|None]=mapped_column(ForeignKey("branches.id"))
    redeemed_at_utc: Mapped[datetime|None]=mapped_column(DateTime(timezone=True))
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now_utc,nullable=False)
    __table_args__=(UniqueConstraint("company_id","voucher_number"),UniqueConstraint("company_id","barcode"),Index("ix_voucher_scope_status_date","company_id","status","created_at_utc","id"))


class CompanySettings(Base):
    __tablename__="company_settings"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,unique=True,index=True)
    business: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False,default=dict)
    pos: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False,default=dict)
    receipt: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False,default=dict)
    inventory: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False,default=dict)
    credit: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False,default=dict)
    purchase: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False,default=dict)
    updated_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now_utc,nullable=False)
    updated_by_user_id: Mapped[int|None]=mapped_column(ForeignKey("cloud_users.id"))


class CloudTerminal(Base):
    __tablename__="cloud_terminals"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    terminal_uuid: Mapped[str]=mapped_column(String(36),nullable=False)
    name: Mapped[str]=mapped_column(String(160),default="Browser POS",nullable=False)
    assigned_user_id: Mapped[int|None]=mapped_column(ForeignKey("cloud_users.id"),index=True)
    branch_id: Mapped[int]=mapped_column(ForeignKey("branches.id"),nullable=False,index=True)
    default_warehouse_id: Mapped[int|None]=mapped_column(ForeignKey("warehouses.id"),index=True)
    is_active: Mapped[bool]=mapped_column(Boolean,default=True,nullable=False,index=True)
    last_seen_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc)
    last_sync_at_utc: Mapped[datetime|None]=mapped_column(DateTime(timezone=True))
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc)
    __table_args__=(UniqueConstraint("company_id","terminal_uuid"),)


class SecurityAudit(Base):
    __tablename__="security_audit"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    branch_id: Mapped[int|None]=mapped_column(ForeignKey("branches.id"),index=True)
    user_id: Mapped[int|None]=mapped_column(ForeignKey("cloud_users.id"),index=True)
    username: Mapped[str]=mapped_column(String(160),default="",nullable=False)
    action: Mapped[str]=mapped_column(String(60),nullable=False,index=True)
    module: Mapped[str]=mapped_column(String(40),nullable=False,index=True)
    entity_type: Mapped[str]=mapped_column(String(40),default="",nullable=False)
    entity_reference: Mapped[str]=mapped_column(String(120),default="",nullable=False,index=True)
    details: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False,default=dict)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc,index=True)
    __table_args__=(Index("ix_security_audit_scope_date","company_id","created_at_utc","id"),)

class WhatsAppDelivery(Base):
    """Durable receipt delivery state; provider secrets never live here."""
    __tablename__="whatsapp_deliveries"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    branch_id: Mapped[int]=mapped_column(ForeignKey("branches.id"),nullable=False,index=True)
    sale_id: Mapped[int]=mapped_column(ForeignKey("financial_entities.id"),nullable=False,index=True)
    invoice_number: Mapped[str]=mapped_column(String(100),nullable=False)
    destination_mobile: Mapped[str]=mapped_column(String(40),nullable=False)
    status: Mapped[str]=mapped_column(String(40),nullable=False,index=True)
    attempt_count: Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    provider: Mapped[str]=mapped_column(String(80),nullable=False,default="")
    provider_message_id: Mapped[str|None]=mapped_column(String(160))
    safe_error: Mapped[str|None]=mapped_column(String(500))
    idempotency_key: Mapped[str]=mapped_column(String(160),nullable=False)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc)
    updated_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc)
    sent_at_utc: Mapped[datetime|None]=mapped_column(DateTime(timezone=True))
    __table_args__=(UniqueConstraint("company_id","idempotency_key"),Index("ix_whatsapp_delivery_sale","company_id","sale_id"))


class ReturnDocument(Base):
    """Immutable compensating document for a posted sale or purchase."""
    __tablename__="return_documents"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    branch_id: Mapped[int]=mapped_column(ForeignKey("branches.id"),nullable=False,index=True)
    return_type: Mapped[str]=mapped_column(String(20),nullable=False,index=True)
    global_id: Mapped[str]=mapped_column(String(36),nullable=False,unique=True)
    return_number: Mapped[str]=mapped_column(String(100),nullable=False)
    original_global_id: Mapped[str]=mapped_column(String(36),nullable=False,index=True)
    party_global_id: Mapped[str|None]=mapped_column(String(36),index=True)
    reason: Mapped[str]=mapped_column(Text,nullable=False)
    total_amount: Mapped[float]=mapped_column(Numeric(18,2),nullable=False)
    credit_applied: Mapped[float]=mapped_column(Numeric(18,2),nullable=False,default=0)
    payout_amount: Mapped[float]=mapped_column(Numeric(18,2),nullable=False,default=0)
    payout_method: Mapped[str|None]=mapped_column(String(30))
    pos_session_id: Mapped[int|None]=mapped_column(ForeignKey("cash_sessions.id"))
    cash_movement_id: Mapped[int|None]=mapped_column(ForeignKey("cash_session_movements.id"),unique=True)
    status: Mapped[str]=mapped_column(String(20),nullable=False,default="POSTED")
    policy_version: Mapped[str]=mapped_column(String(20),nullable=False,default="LEGACY")
    idempotency_key: Mapped[str]=mapped_column(String(100),nullable=False)
    created_by_user_id: Mapped[int]=mapped_column(ForeignKey("cloud_users.id"),nullable=False,index=True)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc)
    __table_args__=(UniqueConstraint("company_id","return_number"),UniqueConstraint("company_id","idempotency_key"),Index("ix_returns_original","company_id","return_type","original_global_id"))


class ReturnLine(Base):
    __tablename__="return_lines"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    return_id: Mapped[int]=mapped_column(ForeignKey("return_documents.id",ondelete="CASCADE"),nullable=False,index=True)
    original_line_id: Mapped[int]=mapped_column(BigInteger,nullable=False,index=True)
    product_global_id: Mapped[str]=mapped_column(String(36),nullable=False,index=True)
    product_name: Mapped[str]=mapped_column(String(250),nullable=False)
    quantity: Mapped[float]=mapped_column(Numeric(18,4),nullable=False)
    unit_amount: Mapped[float]=mapped_column(Numeric(18,2),nullable=False)
    line_amount: Mapped[float]=mapped_column(Numeric(18,2),nullable=False)
    line_type: Mapped[str]=mapped_column(String(20),nullable=False,default="PRODUCT")
    gross_unit_amount: Mapped[float]=mapped_column(Numeric(18,2),nullable=False,default=0)
    discount_percent: Mapped[float]=mapped_column(Numeric(7,4),nullable=False,default=0)
    discount_amount: Mapped[float]=mapped_column(Numeric(18,2),nullable=False,default=0)
    historical_unit_cost: Mapped[float]=mapped_column(Numeric(18,2),nullable=False,default=0)
    returned_cost_amount: Mapped[float]=mapped_column(Numeric(18,2),nullable=False,default=0)
    disposition: Mapped[str]=mapped_column(String(20),nullable=False,default="NONE")
    warehouse_id: Mapped[int|None]=mapped_column(ForeignKey("warehouses.id"))
    stock_movement_id: Mapped[int|None]=mapped_column(ForeignKey("stock_movements.id"),unique=True)
    __table_args__=(UniqueConstraint("return_id","original_line_id"),)


class SaleReceivableAllocation(Base):
    """Immutable, invoice-specific Credit/Udhar charge and settlement facts."""
    __tablename__="sale_receivable_allocations"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    sale_id: Mapped[int]=mapped_column(ForeignKey("financial_entities.id",ondelete="CASCADE"),nullable=False,index=True)
    customer_global_id: Mapped[str]=mapped_column(String(36),nullable=False,index=True)
    allocation_type: Mapped[str]=mapped_column(String(20),nullable=False)
    amount: Mapped[float]=mapped_column(Numeric(18,2),nullable=False)
    ledger_entry_id: Mapped[int|None]=mapped_column(ForeignKey("customer_ledger_entries.id"),index=True)
    return_id: Mapped[int|None]=mapped_column(ForeignKey("return_documents.id"),index=True)
    reference: Mapped[str]=mapped_column(String(100),nullable=False)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc)
    __table_args__=(CheckConstraint("allocation_type IN ('CHARGE','PAYMENT','PAYMENT_REVERSAL','RETURN','CORRECTION_CHARGE','CORRECTION_CREDIT','VOID_CREDIT')",name="ck_sale_receivable_allocation_type"),CheckConstraint("amount > 0",name="ck_sale_receivable_positive"),UniqueConstraint("company_id","sale_id","allocation_type","reference",name="uq_sale_receivable_reference"))


class MigrationImport(Base):
    """Tenant-scoped, replay-safe data migration job and its preview summary."""
    __tablename__="migration_imports"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    public_id: Mapped[str]=mapped_column(String(36),nullable=False,unique=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    branch_id: Mapped[int|None]=mapped_column(ForeignKey("branches.id"),index=True)
    scope_key: Mapped[str]=mapped_column(String(40),nullable=False,default="company")
    import_type: Mapped[str]=mapped_column(String(40),nullable=False,index=True)
    source_name: Mapped[str]=mapped_column(String(255),nullable=False)
    content_hash: Mapped[str]=mapped_column(String(64),nullable=False)
    mapping: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False,default=dict)
    source_rows: Mapped[list]=mapped_column(JSON_DOCUMENT,nullable=False,default=list)
    status: Mapped[str]=mapped_column(String(20),nullable=False,default="PREVIEW",index=True)
    total_count: Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    valid_count: Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    warning_count: Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    error_count: Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    applied_count: Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    created_by_user_id: Mapped[int]=mapped_column(ForeignKey("cloud_users.id"),nullable=False)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc)
    applied_at_utc: Mapped[datetime|None]=mapped_column(DateTime(timezone=True))
    __table_args__=(UniqueConstraint("company_id","scope_key","import_type","content_hash",name="uq_migration_replay"),Index("ix_migration_history","company_id","created_at_utc","id"))


class MigrationImportError(Base):
    __tablename__="migration_import_errors"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    import_id: Mapped[int]=mapped_column(ForeignKey("migration_imports.id",ondelete="CASCADE"),nullable=False,index=True)
    row_number: Mapped[int]=mapped_column(Integer,nullable=False)
    severity: Mapped[str]=mapped_column(String(10),nullable=False)
    message: Mapped[str]=mapped_column(Text,nullable=False)
    source_row: Mapped[dict]=mapped_column(JSON_DOCUMENT,nullable=False,default=dict)


class CloudSaleRequest(Base):
    """Persistent idempotency record for a Cloud-user-originated sale."""
    __tablename__ = "cloud_sale_requests"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("cloud_users.id"), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(100), nullable=False)
    sale_global_id: Mapped[str] = mapped_column(String(36), nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    __table_args__ = (UniqueConstraint("company_id", "idempotency_key"),)


class CloudUserBranch(Base):
    __tablename__ = "cloud_user_branches"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("cloud_users.id", ondelete="CASCADE"), nullable=False, index=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id", ondelete="CASCADE"), nullable=False, index=True)
    __table_args__ = (UniqueConstraint("user_id", "branch_id"),)


class CloudLoginAttempt(Base):
    __tablename__ = "cloud_login_attempts"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    identity: Mapped[str] = mapped_column(String(254), nullable=False, index=True)
    remote_address: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    succeeded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    attempted_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False, index=True)


class InventoryCategory(Base):
    __tablename__ = "inventory_categories"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    __table_args__ = (UniqueConstraint("company_id", "name"),)


class InventoryBrand(Base):
    __tablename__ = "inventory_brands"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    __table_args__ = (UniqueConstraint("company_id", "name"),)


class InventoryCategoryBrand(Base):
    __tablename__ = "inventory_category_brands"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("inventory_categories.id"), nullable=False, index=True)
    brand_id: Mapped[int] = mapped_column(ForeignKey("inventory_brands.id"), nullable=False, index=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    __table_args__ = (
        UniqueConstraint("company_id", "category_id", "brand_id"),
    )


class InventoryManufacturer(Base):
    __tablename__ = "inventory_manufacturers"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    __table_args__ = (UniqueConstraint("company_id", "name"),)


class ProductBarcode(Base):
    """Indexed company-scoped barcode registry for operational Cloud products."""
    __tablename__ = "product_barcodes"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    product_global_id: Mapped[str] = mapped_column(String(36), nullable=False)
    barcode: Mapped[str] = mapped_column(String(120), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    __table_args__ = (UniqueConstraint("company_id", "barcode"),
                      UniqueConstraint("company_id", "product_global_id"))


class InventoryAudit(Base):
    __tablename__ = "inventory_audit"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    branch_id: Mapped[int | None] = mapped_column(ForeignKey("branches.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("cloud_users.id"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(30), nullable=False)
    entity_global_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    details: Mapped[dict] = mapped_column(JSON_DOCUMENT, nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False, index=True)


class CustomerLedgerEntry(Base):
    """Immutable customer-receivable journal: debit increases Udhar, credit reduces it."""
    __tablename__ = "customer_ledger_entries"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id"), nullable=False, index=True)
    customer_global_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    entry_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    reference: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    debit: Mapped[float] = mapped_column(Numeric(18, 2), default=0, nullable=False)
    credit: Mapped[float] = mapped_column(Numeric(18, 2), default=0, nullable=False)
    payment_method: Mapped[str] = mapped_column(String(30), default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    occurred_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("cloud_users.id"), index=True)
    reversal_of_id: Mapped[int | None] = mapped_column(ForeignKey("customer_ledger_entries.id"), index=True)
    __table_args__ = (UniqueConstraint("company_id", "entry_type", "reference"),)


class CustomerPaymentRequest(Base):
    """Idempotency gate for browser retries/double-clicks on received payments."""
    __tablename__ = "customer_payment_requests"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("cloud_users.id"), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(100), nullable=False)
    ledger_entry_id: Mapped[int] = mapped_column(ForeignKey("customer_ledger_entries.id"), nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, nullable=False)
    __table_args__ = (UniqueConstraint("company_id", "idempotency_key"),)


class VendorLedgerEntry(Base):
    """Immutable payable journal: credit increases amount owed; debit reduces it."""
    __tablename__="vendor_ledger_entries"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    branch_id: Mapped[int]=mapped_column(ForeignKey("branches.id"),nullable=False,index=True)
    vendor_global_id: Mapped[str]=mapped_column(String(36),nullable=False,index=True)
    entry_type: Mapped[str]=mapped_column(String(40),nullable=False,index=True)
    reference: Mapped[str]=mapped_column(String(100),nullable=False)
    description: Mapped[str]=mapped_column(String(300),default="",nullable=False)
    debit: Mapped[float]=mapped_column(Numeric(18,2),default=0,nullable=False)
    credit: Mapped[float]=mapped_column(Numeric(18,2),default=0,nullable=False)
    payment_method: Mapped[str]=mapped_column(String(30),default="",nullable=False)
    notes: Mapped[str]=mapped_column(Text,default="",nullable=False)
    occurred_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,index=True)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now_utc,nullable=False)
    created_by_user_id: Mapped[int|None]=mapped_column(ForeignKey("cloud_users.id"),index=True)
    reversal_of_id: Mapped[int|None]=mapped_column(ForeignKey("vendor_ledger_entries.id"),index=True)
    __table_args__=(UniqueConstraint("company_id","entry_type","reference"),)


class VendorPaymentRequest(Base):
    __tablename__="vendor_payment_requests"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("cloud_users.id"),nullable=False,index=True)
    idempotency_key: Mapped[str]=mapped_column(String(100),nullable=False)
    ledger_entry_id: Mapped[int]=mapped_column(ForeignKey("vendor_ledger_entries.id"),nullable=False)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now_utc,nullable=False)
    __table_args__=(UniqueConstraint("company_id","idempotency_key"),)


class CloudPurchaseDraft(Base):
    __tablename__="cloud_purchase_drafts"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    branch_id: Mapped[int]=mapped_column(ForeignKey("branches.id"),nullable=False,index=True)
    warehouse_id: Mapped[int|None]=mapped_column(ForeignKey("warehouses.id"),index=True)
    vendor_global_id: Mapped[str]=mapped_column(String(36),nullable=False,index=True)
    global_id: Mapped[str]=mapped_column(String(36),nullable=False,unique=True)
    purchase_number: Mapped[str]=mapped_column(String(100),nullable=False)
    supplier_reference: Mapped[str]=mapped_column(String(100),default="",nullable=False)
    purchase_date: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    due_date: Mapped[datetime|None]=mapped_column(DateTime(timezone=True))
    notes: Mapped[str]=mapped_column(Text,default="",nullable=False)
    status: Mapped[str]=mapped_column(String(30),default="DRAFT",nullable=False,index=True)
    discount: Mapped[float]=mapped_column(Numeric(18,2),default=0,nullable=False)
    amount_paid: Mapped[float]=mapped_column(Numeric(18,2),default=0,nullable=False)
    payment_method: Mapped[str]=mapped_column(String(30),default="CASH",nullable=False)
    subtotal: Mapped[float]=mapped_column(Numeric(18,2),default=0,nullable=False)
    grand_total: Mapped[float]=mapped_column(Numeric(18,2),default=0,nullable=False)
    created_by_user_id: Mapped[int]=mapped_column(ForeignKey("cloud_users.id"),nullable=False,index=True)
    posted_by_user_id: Mapped[int|None]=mapped_column(ForeignKey("cloud_users.id"))
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now_utc,nullable=False)
    updated_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now_utc,nullable=False)
    posted_at_utc: Mapped[datetime|None]=mapped_column(DateTime(timezone=True))
    __table_args__=(UniqueConstraint("company_id","purchase_number"),)


class CloudPurchaseDraftLine(Base):
    __tablename__="cloud_purchase_draft_lines"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    purchase_id: Mapped[int]=mapped_column(ForeignKey("cloud_purchase_drafts.id",ondelete="CASCADE"),nullable=False,index=True)
    product_global_id: Mapped[str]=mapped_column(String(36),nullable=False,index=True)
    product_name: Mapped[str]=mapped_column(String(250),nullable=False)
    quantity: Mapped[float]=mapped_column(Numeric(18,4),nullable=False)
    # These are bill-line facts, deliberately separate from product-master data.
    # Defaults keep every historical purchase readable without rewriting it.
    foc_quantity: Mapped[float]=mapped_column(Numeric(18,4),default=0,nullable=False)
    purchase_rate: Mapped[float]=mapped_column(Numeric(18,2),nullable=False)
    sale_price: Mapped[float]=mapped_column(Numeric(18,2),default=0,nullable=False)
    discount_amount: Mapped[float]=mapped_column(Numeric(18,2),default=0,nullable=False)
    line_amount: Mapped[float]=mapped_column(Numeric(18,2),nullable=False)
    __table_args__=(UniqueConstraint("purchase_id","product_global_id"),)


class PurchasePostRequest(Base):
    __tablename__="purchase_post_requests"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    purchase_id: Mapped[int]=mapped_column(ForeignKey("cloud_purchase_drafts.id"),nullable=False,index=True)
    idempotency_key: Mapped[str]=mapped_column(String(100),nullable=False)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now_utc,nullable=False)
    __table_args__=(UniqueConstraint("company_id","idempotency_key"),UniqueConstraint("purchase_id"),)


class VendorPaymentAllocation(Base):
    __tablename__="vendor_payment_allocations"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    purchase_id: Mapped[int]=mapped_column(ForeignKey("cloud_purchase_drafts.id"),nullable=False,index=True)
    payment_entry_id: Mapped[int]=mapped_column(ForeignKey("vendor_ledger_entries.id"),nullable=False,index=True)
    amount: Mapped[float]=mapped_column(Numeric(18,2),nullable=False)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now_utc,nullable=False)
    reversed_at_utc: Mapped[datetime|None]=mapped_column(DateTime(timezone=True))
    __table_args__=(UniqueConstraint("payment_entry_id","purchase_id"),)


class CashSession(Base):
    __tablename__="cash_sessions"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    global_id: Mapped[str]=mapped_column(String(36),nullable=False,unique=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    branch_id: Mapped[int]=mapped_column(ForeignKey("branches.id"),nullable=False,index=True)
    opened_by_user_id: Mapped[int]=mapped_column(ForeignKey("cloud_users.id"),nullable=False,index=True)
    closed_by_user_id: Mapped[int|None]=mapped_column(ForeignKey("cloud_users.id"))
    opened_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,index=True)
    closed_at_utc: Mapped[datetime|None]=mapped_column(DateTime(timezone=True))
    business_date: Mapped[date]=mapped_column(Date,nullable=False,index=True)
    opening_cash: Mapped[float]=mapped_column(Numeric(18,2),nullable=False)
    price_mode: Mapped[str]=mapped_column(String(20),nullable=False,default="RETAIL")
    expected_cash: Mapped[float]=mapped_column(Numeric(18,2),nullable=False,default=0)
    actual_cash: Mapped[float|None]=mapped_column(Numeric(18,2))
    difference: Mapped[float|None]=mapped_column(Numeric(18,2))
    status: Mapped[str]=mapped_column(String(20),nullable=False,default="OPEN",index=True)
    opening_note: Mapped[str]=mapped_column(Text,default="",nullable=False)
    closing_note: Mapped[str]=mapped_column(Text,default="",nullable=False)
    created_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc)
    updated_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=now_utc)
    __table_args__=(
        Index("ix_cash_session_open_user_branch","company_id","branch_id","opened_by_user_id","status"),
        Index("uq_cash_session_one_open_user_branch","company_id","branch_id","opened_by_user_id",unique=True,
              sqlite_where=text("status = 'OPEN'"),postgresql_where=text("status = 'OPEN'")),
    )


class CashSessionMovement(Base):
    __tablename__="cash_session_movements"
    id: Mapped[int]=mapped_column(PK,primary_key=True)
    global_id: Mapped[str]=mapped_column(String(36),nullable=False,unique=True)
    company_id: Mapped[int]=mapped_column(ForeignKey("companies.id"),nullable=False,index=True)
    branch_id: Mapped[int]=mapped_column(ForeignKey("branches.id"),nullable=False,index=True)
    session_id: Mapped[int]=mapped_column(ForeignKey("cash_sessions.id"),nullable=False,index=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("cloud_users.id"),nullable=False,index=True)
    movement_type: Mapped[str]=mapped_column(String(30),nullable=False)
    amount: Mapped[float]=mapped_column(Numeric(18,2),nullable=False)
    reference_type: Mapped[str]=mapped_column(String(40),nullable=False)
    reference_id: Mapped[str]=mapped_column(String(100),nullable=False)
    description: Mapped[str]=mapped_column(Text,default="",nullable=False)
    occurred_at_utc: Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,index=True)
    __table_args__=(UniqueConstraint("company_id","movement_type","reference_type","reference_id"),)
