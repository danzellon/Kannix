"""Transactional Cloud-originated POS sales, separate from device event sequencing."""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from .models import (CashSession, CloudSaleRequest, CustomerLedgerEntry, ExpenseCategory, FinancialLine, FinancialProjection,
                     MasterProjection, SaleDeliveryExpense, SaleReceivableAllocation, SecurityAudit, StockMovement, Warehouse)
from .customer_credit import ledger_balance
from .cash_session_service import record as record_cash
from .payment_methods import validate as validate_payment
from .document_numbers import next_document_number
from .sale_payments import persist_allocations

MONEY = Decimal("0.01")
PAYMENTS = {"CASH", "CREDIT", "ONLINE", "CHEQUE"}
WRITE_ROLES = {"OWNER", "ADMIN", "MANAGER"}


class SaleValidationError(ValueError):
    pass


def _decimal(value, label):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise SaleValidationError(f"Invalid {label}")
    if not result.is_finite():
        raise SaleValidationError(f"Invalid {label}")
    return result


def _existing_result(session, company_id, key):
    request_row = session.scalar(select(CloudSaleRequest).where(
        CloudSaleRequest.company_id == company_id, CloudSaleRequest.idempotency_key == key))
    if not request_row:
        return None
    sale = session.scalar(select(FinancialProjection).where(
        FinancialProjection.company_id == company_id,
        FinancialProjection.entity_type == "SALE",
        FinancialProjection.global_id == request_row.sale_global_id))
    if not sale:
        raise RuntimeError("Idempotency record references a missing sale")
    return {"success": True, "already_completed": True, "sale_id": sale.id,
            "sale_global_id": sale.global_id, "invoice_number": sale.document_number,
            "grand_total": float(sale.amount)}


def create_cloud_sale(session, user, allowed_branch_ids, payload, can_use_other=False, can_cost_price=False):
    """Validate and atomically project a Cloud sale without fabricating a device event."""
    if user.role not in WRITE_ROLES:
        raise PermissionError("This role cannot create sales")
    if not isinstance(payload, dict):
        raise SaleValidationError("JSON object required")
    key = str(payload.get("idempotency_key") or "").strip()
    if not key or len(key) > 100:
        raise SaleValidationError("Valid idempotency_key required")
    existing = _existing_result(session, user.company_id, key)
    if existing:
        return existing

    try:
        branch_id = int(payload.get("branch_id"))
    except (TypeError, ValueError):
        raise SaleValidationError("Valid branch required")
    if branch_id not in set(allowed_branch_ids):
        raise PermissionError("Branch is not permitted")
    pos_session_id=payload.get("pos_session_id");price_mode=str(payload.get("price_mode") or "RETAIL").upper()
    pos_session=None
    if pos_session_id not in (None,""):
        try:pos_session_id=int(pos_session_id)
        except (TypeError,ValueError):raise SaleValidationError("Valid POS session required")
        pos_session=session.scalar(select(CashSession).where(CashSession.id==pos_session_id,CashSession.company_id==user.company_id,
            CashSession.branch_id==branch_id,CashSession.status=="OPEN").with_for_update())
        if not pos_session:raise SaleValidationError("The active POS session is closed or unavailable")
        if pos_session.opened_by_user_id!=user.id and not can_use_other:raise PermissionError("Using another user's POS session is not permitted")
        price_mode=pos_session.price_mode
    if price_mode not in {"RETAIL","WHOLESALE","COST"}:raise SaleValidationError("Invalid price mode")
    if price_mode=="COST" and not can_cost_price:raise PermissionError("Cost price mode is not permitted")
    warehouse_id = payload.get("warehouse_id")
    warehouse = None
    if warehouse_id in (None, ""):
        raise SaleValidationError("An active terminal warehouse is required")
    if warehouse_id not in (None, ""):
        try: warehouse_id = int(warehouse_id)
        except (TypeError, ValueError): raise SaleValidationError("Valid terminal warehouse required")
        warehouse = session.scalar(select(Warehouse).where(Warehouse.id == warehouse_id,
            Warehouse.company_id == user.company_id, Warehouse.branch_id == branch_id,
            Warehouse.is_active.is_(True)).with_for_update())
        if not warehouse: raise PermissionError("Terminal warehouse is unavailable")
    raw_lines = payload.get("lines")
    if not isinstance(raw_lines, list) or not raw_lines or len(raw_lines) > 200:
        raise SaleValidationError("Sale must contain 1 to 200 lines")

    requested = []
    seen = set()
    for raw in raw_lines:
        if not isinstance(raw, dict):
            raise SaleValidationError("Invalid sale line")
        product_gid = str(raw.get("product_global_id") or "").strip()
        try:
            quantity = int(raw.get("quantity"))
        except (TypeError, ValueError):
            raise SaleValidationError("Quantity must be a whole number")
        if not product_gid or quantity < 1 or quantity > 10000:
            raise SaleValidationError("Quantity must be between 1 and 10000")
        if product_gid in seen:raise SaleValidationError("Each item may appear only once in a sale")
        seen.add(product_gid);requested.append((product_gid,quantity,raw))

    product_ids = sorted(seen)
    products = session.scalars(select(MasterProjection).where(
        MasterProjection.company_id == user.company_id,
        MasterProjection.entity_type == "PRODUCT",
        MasterProjection.global_id.in_(product_ids),
        MasterProjection.is_active.is_(True)).order_by(MasterProjection.global_id).with_for_update()).all()
    product_map = {row.global_id: row for row in products}
    if set(product_map) != set(product_ids):
        raise SaleValidationError("One or more products are unavailable")

    stock_rows = session.execute(select(StockMovement.product_global_id,
        func.coalesce(func.sum(StockMovement.quantity_delta), 0)).where(
        StockMovement.company_id == user.company_id,
        StockMovement.branch_id == branch_id,
        *(([StockMovement.warehouse_id == warehouse_id]) if warehouse else []),
        StockMovement.product_global_id.in_(product_ids)).group_by(StockMovement.product_global_id)).all()
    stock = {gid: Decimal(str(quantity)) for gid, quantity in stock_rows}
    lines = [];delivery_count=0
    subtotal = Decimal("0")
    discount_amount=Decimal("0")
    for gid,quantity,raw in requested:
        product = product_map[gid]
        item_type=str(product.product_type or "PRODUCT").upper();attrs=product.attributes or {}
        if item_type not in {"PRODUCT","SERVICE","DELIVERY"}:raise SaleValidationError("Invalid item type")
        if item_type=="DELIVERY":
            delivery_count+=1
            if delivery_count>1 or quantity!=1:raise SaleValidationError("A sale may contain one Delivery line with quantity 1")
        if item_type=="PRODUCT":
            available=stock.get(gid,Decimal("0"))
            if available<quantity:
                rendered=format(available,"f").rstrip("0").rstrip(".") or "0"
                raise SaleValidationError(f"Only {rendered} unit{'s' if available != 1 else ''} available for {product.name}.")
            price_key="purchase_price" if price_mode=="COST" else "wholesale_price" if price_mode=="WHOLESALE" else "selling_price"
            unit_price=_decimal(attrs.get(price_key,attrs.get("selling_price",0)),"product price")
        else:
            unit_price=_decimal(raw.get("unit_price"),"variable selling price").quantize(MONEY,rounding=ROUND_HALF_UP)
            if unit_price<=0:raise SaleValidationError("Service and Delivery price must be greater than zero")
        if unit_price<0:raise SaleValidationError("Invalid product price")
        gross=(unit_price*quantity).quantize(MONEY,rounding=ROUND_HALF_UP)
        line_discount=_decimal(raw.get("discount_amount",0),"line discount").quantize(MONEY,rounding=ROUND_HALF_UP)
        if line_discount<0 or line_discount>gross:raise SaleValidationError("Line discount must be between zero and the line gross amount")
        if item_type!="PRODUCT" and line_discount!=0:raise SaleValidationError("Discounts are allowed only on Product lines")
        net=gross-line_discount
        subtotal+=gross;discount_amount+=line_discount
        lines.append((product,item_type,quantity,unit_price,gross,line_discount,net))

    if str(payload.get("discount_type") or "NONE").upper()!="NONE" or _decimal(payload.get("discount_value",0),"discount")!=0:
        raise SaleValidationError("Invoice discounts are no longer supported; use Product line discounts")
    discount_type="ITEM_AMOUNT" if discount_amount else "NONE";discount_value=Decimal("0")
    grand_total = subtotal - discount_amount
    if grand_total<=0:raise SaleValidationError("Sale total must be greater than zero")

    # Payment allocations.
    # Backward compatible: older clients may continue sending only payment_method.
    raw_allocations=payload.get("payment_allocations")
    payment_allocations=[]

    if raw_allocations is None:
        try:
            payment=validate_payment(
                session,user.company_id,
                payload.get("payment_method") or "CASH",
                True
            )
        except ValueError as exc:
            raise SaleValidationError(str(exc))
        payment_allocations=[{"method":payment,"amount":grand_total}]
    else:
        if not isinstance(raw_allocations,list) or not raw_allocations or len(raw_allocations)>20:
            raise SaleValidationError("One to 20 payment allocations are required")

        combined={}
        for raw_payment in raw_allocations:
            if not isinstance(raw_payment,dict):
                raise SaleValidationError("Invalid payment allocation")
            try:
                method=validate_payment(
                    session,user.company_id,
                    raw_payment.get("method") or "",
                    True
                )
            except ValueError as exc:
                raise SaleValidationError(str(exc))

            amount=_decimal(raw_payment.get("amount"),"payment amount").quantize(
                MONEY,rounding=ROUND_HALF_UP
            )
            if amount<=0:
                raise SaleValidationError("Payment allocation must be greater than zero")

            combined[method]=combined.get(method,Decimal("0"))+amount

        payment_allocations=[
            {"method":method,"amount":amount}
            for method,amount in combined.items()
        ]

        allocated_total=sum(
            (row["amount"] for row in payment_allocations),
            Decimal("0")
        ).quantize(MONEY,rounding=ROUND_HALF_UP)

        if allocated_total!=grand_total.quantize(MONEY,rounding=ROUND_HALF_UP):
            raise SaleValidationError("Payment allocations must equal the sale total")

        payment=(
            payment_allocations[0]["method"]
            if len(payment_allocations)==1
            else "SPLIT"
        )

    credit_amount=sum(
        (row["amount"] for row in payment_allocations if row["method"]=="CREDIT"),
        Decimal("0")
    ).quantize(MONEY,rounding=ROUND_HALF_UP)

    cash_amount=sum(
        (row["amount"] for row in payment_allocations if row["method"]=="CASH"),
        Decimal("0")
    ).quantize(MONEY,rounding=ROUND_HALF_UP)
    if cash_amount>0 and pos_session is None:
        raise SaleValidationError("A current open POS Session is required for Cash sale payment")

    customer = None
    customer_gid = str(payload.get("customer_global_id") or "").strip()
    if customer_gid:
        customer = session.scalar(select(MasterProjection).where(
            MasterProjection.company_id == user.company_id,
            MasterProjection.entity_type == "CUSTOMER",
            MasterProjection.global_id == customer_gid,
            MasterProjection.is_active.is_(True)).with_for_update())
        if not customer: raise SaleValidationError("Customer is not available")
    if credit_amount>0 and customer is None:
        raise SaleValidationError("A customer is required when Credit / Udhar is used")
    if credit_amount>0:
        attributes = dict(customer.attributes or {})
        outstanding = ledger_balance(session,user.company_id,customer.global_id)
        credit_limit = _decimal(attributes.get("credit_limit", 0), "credit limit")
        if credit_limit > 0 and outstanding + credit_amount > credit_limit:
            raise SaleValidationError("Customer credit limit would be exceeded")

    client_sale_id = str(payload.get("client_sale_id") or "").strip()
    if client_sale_id:
        try: sale_gid = str(uuid.UUID(client_sale_id))
        except (ValueError, AttributeError): raise SaleValidationError("Invalid client_sale_id")
    else:
        sale_gid = str(uuid.uuid4())
    terminal_id = str(payload.get("terminal_id") or "").strip()
    if terminal_id:
        try: terminal_id = str(uuid.UUID(terminal_id))
        except (ValueError, AttributeError): raise SaleValidationError("Invalid terminal_id")
    client_created_at = str(payload.get("client_created_at") or "")[:40]
    now = datetime.now(timezone.utc)
    invoice = next_document_number(session, user.company_id, "SALE")
    request_row = CloudSaleRequest(company_id=user.company_id, user_id=user.id,
        idempotency_key=key, sale_global_id=sale_gid, created_at_utc=now)
    session.add(request_row)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        duplicate = _existing_result(session, user.company_id, key)
        if duplicate: return duplicate
        raise

    projected_lines = [];delivery_lines=[]
    for product,item_type,quantity,unit_price,gross,line_discount,net in lines:
        # Freeze cost at sale time. Reports must never re-cost historical sales
        # from the product's mutable current purchase price.
        unit_cost = (_decimal((product.attributes or {}).get("purchase_price", 0), "purchase price").quantize(MONEY, rounding=ROUND_HALF_UP) if item_type=="PRODUCT" else Decimal("0"))
        cost_amount = (unit_cost * quantity).quantize(MONEY, rounding=ROUND_HALF_UP)
        line_gid = str(uuid.uuid4())
        line_data = {"line_global_id": line_gid, "product_global_id": product.global_id,
            "product_name": product.name,"line_type":item_type,"quantity": quantity,"unit_price":str(unit_price),
            "gross_unit_price":str(unit_price),"discount_mode":"FIXED_AMOUNT","discount_percent":"0","gross_amount":str(gross),
            "line_discount": str(line_discount),"net_unit_price":str((net/quantity).quantize(MONEY,rounding=ROUND_HALF_UP)),"net_amount":str(net),
            "historical_unit_cost": str(unit_cost), "cost_amount": str(cost_amount)}
        projected_lines.append(line_data)
        line_row=FinancialLine(company_id=user.company_id,parent_type="SALE",parent_global_id=sale_gid,line_global_id=line_gid,product_global_id=product.global_id,quantity=quantity,amount=net,data=line_data)
        session.add(line_row);session.flush()
        if item_type=="PRODUCT":session.add(StockMovement(company_id=user.company_id,branch_id=branch_id,warehouse_id=warehouse_id,event_id=sale_gid,product_global_id=product.global_id,movement_type="CLOUD_SALE",quantity_delta=-quantity,occurred_at_utc=now,metadata_json={"source":"CLOUD_POS","sale_global_id":sale_gid,"cloud_user_id":user.id,"warehouse_id":warehouse_id}))
        elif item_type=="DELIVERY":delivery_lines.append((line_row,net))

    projection = {"invoice_global_id": sale_gid, "invoice_number": invoice,
        "business_date": now.date().isoformat(), "payment_method": payment,
          "payment_allocations":[
              {"method":row["method"],"amount":str(row["amount"])}
              for row in payment_allocations
          ],
        "customer_global_id": customer.global_id if customer else None,
        "customer_name": customer.name if customer else "Walk-in Customer",
        "customer_phone": ((customer.attributes or {}).get("mobile") or (customer.attributes or {}).get("contact") or (customer.attributes or {}).get("phone") or "") if customer else "",
        "notes": str(payload.get("notes") or "")[:500], "subtotal": str(subtotal),
        "discount_type": discount_type, "discount_value": str(discount_value),
        "discount_amount": str(discount_amount), "net_total": str(grand_total),
        "source": "CLOUD_POS", "created_by_cloud_user_id": user.id,"pos_session_id":pos_session.id if pos_session else None,"price_mode":price_mode,
        "created_by_cloud_user": user.display_name, "lines": projected_lines}
    projection.update({"terminal_id": terminal_id or None, "warehouse_id":warehouse_id, "client_created_at": client_created_at or None})
    sale = FinancialProjection(company_id=user.company_id, branch_id=branch_id, entity_type="SALE",
        global_id=sale_gid, status="ACTIVE", document_number=invoice, amount=grand_total,
        projection=projection, updated_at_utc=now)
    session.add(sale)
    session.flush()
    persist_allocations(session, sale, payment_allocations)
    for delivery_line,delivery_amount in delivery_lines:
        category=session.scalar(select(ExpenseCategory).where(ExpenseCategory.company_id==user.company_id,func.lower(ExpenseCategory.name)=="delivery expense"))
        if not category:
            category=ExpenseCategory(company_id=user.company_id,name="Delivery Expense",is_active=True,created_by_user_id=user.id,created_at_utc=now);session.add(category);session.flush()
        expense_gid=str(uuid.uuid4());expense_number="DLV-"+invoice
        expense=FinancialProjection(company_id=user.company_id,branch_id=branch_id,entity_type="EXPENSE",global_id=expense_gid,status="POSTED",document_number=expense_number,amount=delivery_amount,projection={"source":"AUTOMATIC_DELIVERY_EXPENSE","category_id":category.id,"category":category.name,"expense_date":now.date().isoformat(),"payment_method":"UNPAID","payment_status":"UNPAID","description":"Delivery rider obligation for "+invoice,"reference":invoice,"sale_global_id":sale_gid,"sale_line_global_id":delivery_line.line_global_id,"created_by_cloud_user":user.display_name,"created_at_utc":now.isoformat()},updated_at_utc=now)
        session.add(expense);session.flush()
        session.add(SaleDeliveryExpense(global_id=str(uuid.uuid4()),company_id=user.company_id,sale_id=sale.id,sale_line_id=delivery_line.id,expense_id=expense.id,amount=delivery_amount,paid_amount=0,outstanding_amount=delivery_amount,overpaid_amount=0,payment_status="UNPAID",created_at_utc=now))
    if cash_amount>0:
        if not record_cash(
            session,user,branch_id,"CASH_SALE",cash_amount,
            "SALE",invoice,invoice,
            session_id=pos_session.id if pos_session else None
        ):raise SaleValidationError("The active POS Session became unavailable before Cash sale completion")
    session.add(SecurityAudit(company_id=user.company_id,branch_id=branch_id,user_id=user.id,
        username=user.username,action="SALE_COMPLETED",module="SALES",entity_type="SALE",
        entity_reference=invoice,details={"invoice":invoice,"customer":customer.name if customer else "Walk-in Customer",
        "payment_method":payment,"total":str(grand_total),"items":len(projected_lines)},created_at_utc=now))
    if credit_amount>0:
        credit_entry=CustomerLedgerEntry(company_id=user.company_id,branch_id=branch_id,
            customer_global_id=customer.global_id,entry_type="CREDIT_SALE",reference=invoice,
            description="Credit / Udhar sale",debit=credit_amount,credit=0,payment_method="CREDIT",
            notes=str(payload.get("notes") or "")[:1000],occurred_at_utc=now,created_at_utc=now,
            created_by_user_id=user.id);session.add(credit_entry);session.flush()
        session.add(SaleReceivableAllocation(company_id=user.company_id,sale_id=sale.id,customer_global_id=customer.global_id,
            allocation_type="CHARGE",amount=credit_amount,ledger_entry_id=credit_entry.id,reference=invoice,created_at_utc=now))
    session.commit()
    return {"success": True, "already_completed": False, "sale_id": sale.id,
            "sale_global_id": sale_gid, "invoice_number": invoice, "grand_total": float(grand_total)}
