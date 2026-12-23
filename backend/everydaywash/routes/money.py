"""Money beyond a single order: tax rates, promo codes, prepaid packages, store credit, loyalty points,
invoices for business customers, and the end-of-day cash-up."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from everydaywash import audit
from everydaywash.auth import Shop, need
from everydaywash.balances import credit_balance, lock_customer, points_balance
from everydaywash.common import clean_text, iso, num
from everydaywash.locale_data import money, zone
from everydaywash.models import (
    PAY_METHODS,
    Branch,
    CashUp,
    CreditEntry,
    Customer,
    CustomerPackage,
    Invoice,
    InvoiceLine,
    LoyaltyEntry,
    Order,
    Package,
    Payment,
    PromoCode,
    Service,
    TaxRate,
)
from everydaywash.online_payments import close_stale_links, create_invoice_link
from everydaywash.routes.customers import next_number

router = APIRouter(prefix="/api/s/{slug}", tags=["money"])


def _today(ctx: Shop) -> date:
    return datetime.now(zone(ctx.tenant.timezone)).date()


def _branch(ctx: Shop, branch_id: int) -> Branch:
    b = ctx.db.get(Branch, branch_id)
    if not b:
        raise HTTPException(422, "Pick a branch.")
    if ctx.branch_ids() and b.id not in ctx.branch_ids():
        raise HTTPException(403, "You work at other branches.")
    return b


def _day_bounds(ctx: Shop, day: date) -> tuple[datetime, datetime]:
    z = zone(ctx.tenant.timezone)
    start = datetime(day.year, day.month, day.day, tzinfo=z)
    return start, start + timedelta(days=1)


# ---------------------------------------------------------------- tax rates


class TaxRateIn(BaseModel):
    name: str
    rate: Decimal = Field(ge=0, le=100)


@router.get("/tax-rates")
def tax_rates(ctx: Shop = Depends(need("orders.view"))):
    rows = ctx.db.scalars(select(TaxRate).where(TaxRate.tenant_id == ctx.tid).order_by(TaxRate.rate)).all()
    return [{"id": r.id, "name": r.name, "rate": num(r.rate)} for r in rows]


@router.post("/tax-rates")
def add_tax_rate(body: TaxRateIn, request: Request, ctx: Shop = Depends(need("settings.edit"))):
    name = clean_text(body.name, 40, "Name", True)
    if ctx.db.scalar(select(TaxRate.id).where(TaxRate.tenant_id == ctx.tid, TaxRate.name == name)):
        raise HTTPException(409, "There's already a tax rate with that name.")
    r = TaxRate(tenant_id=ctx.tid, name=name, rate=body.rate)
    ctx.db.add(r)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "tax_rate", r.id, f"Tax rate {name} {num(body.rate)}% added", request=request)
    ctx.db.commit()
    return {"id": r.id, "name": r.name, "rate": num(r.rate)}


@router.put("/tax-rates/{rate_id}")
def edit_tax_rate(rate_id: int, body: TaxRateIn, request: Request, ctx: Shop = Depends(need("settings.edit"))):
    r = ctx.db.get(TaxRate, rate_id)
    if not r:
        raise HTTPException(404, "No such tax rate.")
    changes = audit.diff(r, {"name": clean_text(body.name, 40, "Name", True), "rate": body.rate})
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "tax_rate", r.id, f"Tax rate {r.name} changed", changes, request)
    ctx.db.commit()
    return {"id": r.id, "name": r.name, "rate": num(r.rate)}


@router.delete("/tax-rates/{rate_id}")
def delete_tax_rate(rate_id: int, request: Request, ctx: Shop = Depends(need("settings.edit"))):
    r = ctx.db.get(TaxRate, rate_id)
    if not r:
        raise HTTPException(404, "No such tax rate.")
    n = ctx.db.scalar(select(func.count(Service.id)).where(Service.tax_rate_id == r.id))
    ctx.db.delete(r)
    audit.record(ctx.db, ctx.tid, ctx.user, "delete", "tax_rate", rate_id,
                 f"Tax rate {r.name} removed" + (f"; {n} services now use the shop's main rate" if n else ""), request=request)
    ctx.db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- promo codes


class PromoIn(BaseModel):
    code: str
    description: str | None = None
    kind: str
    value: Decimal = Field(gt=0)
    min_total: Decimal | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    max_uses: int | None = Field(None, ge=1)
    once_per_customer: bool = False
    is_active: bool = True


def promo_out(p: PromoCode) -> dict:
    return {"id": p.id, "code": p.code, "description": p.description, "kind": p.kind, "value": num(p.value),
            "min_total": num(p.min_total), "starts_on": iso(p.starts_on), "ends_on": iso(p.ends_on), "max_uses": p.max_uses,
            "once_per_customer": p.once_per_customer, "uses": p.uses, "is_active": p.is_active}


def _promo_data(ctx: Shop, body: PromoIn, current: PromoCode | None) -> dict:
    code = (body.code or "").strip().upper()
    if not code or len(code) > 30 or not all(c.isalnum() or c in "-_" for c in code):
        raise HTTPException(422, "Code: up to 30 letters, numbers, - or _.")
    if ctx.db.scalar(select(PromoCode.id).where(PromoCode.tenant_id == ctx.tid, PromoCode.code == code,
                                                PromoCode.id != (current.id if current else 0))):
        raise HTTPException(409, "There's already a promo with that code.")
    if body.kind not in ("percent", "amount"):
        raise HTTPException(422, "Choose a percentage or a fixed amount off.")
    if body.kind == "percent" and body.value > 100:
        raise HTTPException(422, "A percentage can be at most 100.")
    if body.starts_on and body.ends_on and body.ends_on < body.starts_on:
        raise HTTPException(422, "The end date is before the start date.")
    return {"code": code, "description": clean_text(body.description, 200, "Description"), "kind": body.kind,
            "value": body.value if body.kind == "percent" else money(body.value, ctx.tenant.currency),
            "min_total": money(body.min_total, ctx.tenant.currency) if body.min_total else None, "starts_on": body.starts_on,
            "ends_on": body.ends_on, "max_uses": body.max_uses, "once_per_customer": body.once_per_customer,
            "is_active": body.is_active}


@router.get("/promos")
def promos(ctx: Shop = Depends(need("orders.view"))):
    return [promo_out(p) for p in ctx.db.scalars(select(PromoCode).where(PromoCode.tenant_id == ctx.tid).order_by(PromoCode.code))]


@router.post("/promos")
def add_promo(body: PromoIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    p = PromoCode(tenant_id=ctx.tid, **_promo_data(ctx, body, None))
    ctx.db.add(p)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "promo", p.id, f"Promo code {p.code} added", request=request)
    ctx.db.commit()
    return promo_out(p)


@router.put("/promos/{promo_id}")
def edit_promo(promo_id: int, body: PromoIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    p = ctx.db.get(PromoCode, promo_id)
    if not p:
        raise HTTPException(404, "No such promo code.")
    changes = audit.diff(p, _promo_data(ctx, body, p))
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "promo", p.id, f"Promo code {p.code} changed", changes, request)
    ctx.db.commit()
    return promo_out(p)


# ---------------------------------------------------------------- packages, credit and points


class PackageIn(BaseModel):
    name: str
    price: Decimal = Field(ge=0)
    credit_amount: Decimal | None = None
    quota_qty: Decimal | None = None
    quota_unit: str | None = None
    valid_days: int | None = Field(None, ge=1, le=3650)
    is_active: bool = True


def package_out(p: Package) -> dict:
    return {"id": p.id, "name": p.name, "price": num(p.price), "credit_amount": num(p.credit_amount),
            "quota_qty": num(p.quota_qty), "quota_unit": p.quota_unit, "valid_days": p.valid_days, "is_active": p.is_active}


def _package_data(ctx: Shop, body: PackageIn) -> dict:
    credit = body.credit_amount and body.credit_amount > 0
    quota = body.quota_qty and body.quota_qty > 0
    if credit == quota:
        raise HTTPException(422, "A package gives either store credit or a quantity (like 30 kg), not both.")
    if quota and body.quota_unit not in ("kg", "lb", "item", "load", "pair", "set"):
        raise HTTPException(422, "Pick the unit the quantity is in.")
    cur = ctx.tenant.currency
    return {"name": clean_text(body.name, 80, "Name", True), "price": money(body.price, cur),
            "credit_amount": money(body.credit_amount, cur) if credit else None, "quota_qty": body.quota_qty if quota else None,
            "quota_unit": body.quota_unit if quota else None, "valid_days": body.valid_days, "is_active": body.is_active}


@router.get("/packages")
def packages(ctx: Shop = Depends(need("orders.view"))):
    return [package_out(p) for p in ctx.db.scalars(select(Package).where(Package.tenant_id == ctx.tid).order_by(Package.price))]


@router.post("/packages")
def add_package(body: PackageIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    p = Package(tenant_id=ctx.tid, **_package_data(ctx, body))
    ctx.db.add(p)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "package", p.id, f"Package {p.name} added", request=request)
    ctx.db.commit()
    return package_out(p)


@router.put("/packages/{package_id}")
def edit_package(package_id: int, body: PackageIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    p = ctx.db.get(Package, package_id)
    if not p:
        raise HTTPException(404, "No such package.")
    changes = audit.diff(p, _package_data(ctx, body))
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "package", p.id, f"Package {p.name} changed", changes, request)
    ctx.db.commit()
    return package_out(p)


class SellIn(BaseModel):
    package_id: int
    method: str
    branch_id: int
    reference: str | None = None


def _customer(ctx: Shop, customer_id: int) -> Customer:
    c = ctx.db.get(Customer, customer_id)
    if not c:
        raise HTTPException(404, "No such customer.")
    return c


def wallet(ctx: Shop, c: Customer) -> dict:
    db = ctx.db
    pkgs = db.execute(select(CustomerPackage, Package).join(Package, CustomerPackage.package_id == Package.id)
                      .where(CustomerPackage.customer_id == c.id).order_by(CustomerPackage.created_at.desc())).all()
    credit = db.scalars(select(CreditEntry).where(CreditEntry.customer_id == c.id).order_by(CreditEntry.at.desc()).limit(30)).all()
    points = db.scalars(select(LoyaltyEntry).where(LoyaltyEntry.customer_id == c.id).order_by(LoyaltyEntry.at.desc()).limit(30)).all()
    t = ctx.tenant
    pts = points_balance(db, c.id)
    return {
        "credit": num(credit_balance(db, c.id)), "points": pts,
        "points_value": num(money(pts * t.loyalty_point_value, t.currency)) if t.loyalty_enabled else None,
        "packages": [{"id": cp.id, "name": p.name, "remaining": num(cp.remaining_qty), "unit": p.quota_unit,
                      "expires_on": iso(cp.expires_on), "bought_at": iso(cp.created_at)} for cp, p in pkgs if p.quota_unit],
        "credit_history": [{"at": iso(e.at), "change": num(e.change), "reason": e.reason} for e in credit],
        "points_history": [{"at": iso(e.at), "points": e.points, "reason": e.reason} for e in points],
    }


@router.get("/customers/{customer_id}/wallet")
def customer_wallet(customer_id: int, ctx: Shop = Depends(need("customers.view"))):
    return wallet(ctx, _customer(ctx, customer_id))


@router.post("/customers/{customer_id}/packages")
def sell_package(customer_id: int, body: SellIn, request: Request, ctx: Shop = Depends(need("payments.counter"))):
    c = _customer(ctx, customer_id)
    p = ctx.db.get(Package, body.package_id)
    if not p or not p.is_active:
        raise HTTPException(422, "Pick a package from the list.")
    if body.method not in PAY_METHODS or body.method in ("credit", "package", "online"):
        raise HTTPException(422, "Pick how the customer paid.")
    b = _branch(ctx, body.branch_id)
    pay = None
    if p.price > 0:
        pay = Payment(tenant_id=ctx.tid, branch_id=b.id, customer_id=c.id, kind="payment", method=body.method, amount=p.price,
                      reference=clean_text(body.reference, 80, "Reference"), note=f"Package: {p.name}",
                      user_id=ctx.user.id, user_name=ctx.user.name)
        ctx.db.add(pay)
        ctx.db.flush()
    if p.credit_amount:
        ctx.db.add(CreditEntry(tenant_id=ctx.tid, customer_id=c.id, change=p.credit_amount, reason="package"))
    else:
        ctx.db.add(CustomerPackage(tenant_id=ctx.tid, customer_id=c.id, package_id=p.id, remaining_qty=p.quota_qty,
                                   payment_id=pay.id if pay else None,
                                   expires_on=_today(ctx) + timedelta(days=p.valid_days) if p.valid_days else None))
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "customer", c.id, f"{c.name} bought {p.name} ({num(p.price)})", request=request)
    ctx.db.commit()
    return wallet(ctx, c)


class CreditIn(BaseModel):
    change: Decimal
    reason: str = "adjustment"


@router.post("/customers/{customer_id}/credit")
def adjust_credit(customer_id: int, body: CreditIn, request: Request, ctx: Shop = Depends(need("payments.refund"))):
    c = _customer(ctx, customer_id)
    change = money(body.change, ctx.tenant.currency)
    if not change:
        raise HTTPException(422, "Enter an amount to add or take off.")
    lock_customer(ctx.db, c.id)
    if credit_balance(ctx.db, c.id) + change < 0:
        raise HTTPException(422, "Store credit can't go below zero.")
    ctx.db.add(CreditEntry(tenant_id=ctx.tid, customer_id=c.id, change=change, reason="adjustment"))
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "customer", c.id, f"Store credit for {c.name} changed by {num(change)}",
                 request=request)
    ctx.db.commit()
    return wallet(ctx, c)


class RedeemIn(BaseModel):
    points: int = Field(gt=0)


@router.post("/customers/{customer_id}/redeem")
def redeem_points(customer_id: int, body: RedeemIn, request: Request, ctx: Shop = Depends(need("payments.counter"))):
    """Turn loyalty points into store credit, which pays for orders."""
    t = ctx.tenant
    if not t.loyalty_enabled or not t.loyalty_point_value:
        raise HTTPException(409, "Loyalty points aren't switched on for this shop.")
    c = _customer(ctx, customer_id)
    lock_customer(ctx.db, c.id)
    if body.points > points_balance(ctx.db, c.id):
        raise HTTPException(422, "The customer doesn't have that many points.")
    value = money(body.points * t.loyalty_point_value, t.currency)
    ctx.db.add(LoyaltyEntry(tenant_id=ctx.tid, customer_id=c.id, points=-body.points, reason="redeemed"))
    ctx.db.add(CreditEntry(tenant_id=ctx.tid, customer_id=c.id, change=value, reason="points"))
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "customer", c.id, f"{c.name} turned {body.points} points into {num(value)} credit",
                 request=request)
    ctx.db.commit()
    return wallet(ctx, c)


# ---------------------------------------------------------------- invoices


def invoice_out(ctx: Shop, inv: Invoice, full: bool = False) -> dict:
    c = ctx.db.get(Customer, inv.customer_id)
    out = {"id": inv.id, "number": inv.number, "customer": {"id": c.id, "name": c.name, "code": c.code, "email": c.email,
                                                             "tax_number": c.tax_number,
                                                             "address": ", ".join(x for x in [c.address_line1, c.address_line2, c.city, c.postal_code] if x)},
           "issued_on": iso(inv.issued_on), "due_on": iso(inv.due_on), "total": num(inv.total), "paid": num(inv.paid),
           "balance": num(inv.total - inv.paid), "status": inv.status, "period_start": iso(inv.period_start),
           "period_end": iso(inv.period_end), "notes": inv.notes,
           "overdue": inv.status == "open" and inv.due_on is not None and inv.due_on < _today(ctx)}
    if full:
        lines = ctx.db.execute(select(InvoiceLine, Order).join(Order, InvoiceLine.order_id == Order.id, isouter=True)
                               .where(InvoiceLine.invoice_id == inv.id).order_by(InvoiceLine.id)).all()
        out["lines"] = [{"id": ln.id, "description": ln.description, "amount": num(ln.amount), "order_id": o.id if o else None,
                         "received_at": iso(o.received_at) if o else None} for ln, o in lines]
        pays = ctx.db.scalars(select(Payment).where(Payment.invoice_id == inv.id).order_by(Payment.at)).all()
        out["payments"] = [{"at": iso(p.at), "kind": p.kind, "method": p.method, "amount": num(p.amount if p.kind == "payment" else -p.amount),
                            "reference": p.reference} for p in pays]
    return out


@router.get("/invoices")
def invoices(status: str = "", customer_id: int | None = None, ctx: Shop = Depends(need("reports.view"))):
    stmt = select(Invoice).where(Invoice.tenant_id == ctx.tid)
    if status:
        stmt = stmt.where(Invoice.status == status)
    if customer_id:
        stmt = stmt.where(Invoice.customer_id == customer_id)
    return [invoice_out(ctx, i) for i in ctx.db.scalars(stmt.order_by(Invoice.issued_on.desc(), Invoice.id.desc()).limit(300))]


class GenerateIn(BaseModel):
    customer_id: int | None = None
    up_to: date | None = None


def uninvoiced(db: Session, customer_id: int, up_to: datetime):
    on_invoice = select(InvoiceLine.order_id).join(Invoice, InvoiceLine.invoice_id == Invoice.id).where(
        Invoice.status != "void", InvoiceLine.order_id.is_not(None))
    return db.scalars(select(Order).where(Order.customer_id == customer_id, Order.status == "completed", Order.total > Order.paid,
                                          Order.completed_at < up_to, Order.id.not_in(on_invoice)).order_by(Order.received_at).with_for_update()
                      .execution_options(populate_existing=True)).all()


@router.post("/invoices/generate")
def generate_invoices(body: GenerateIn, request: Request, ctx: Shop = Depends(need("reports.view"))):
    """Bill business customers for completed orders they haven't paid, one invoice per customer."""
    # one person bills at a time in each shop, so an order can never land on two invoices
    ctx.db.execute(text("SELECT pg_advisory_xact_lock(7101, :t)"), {"t": ctx.tid})
    up_to_day = body.up_to or _today(ctx)
    up_to = _day_bounds(ctx, up_to_day)[1]
    stmt = select(Customer).where(Customer.tenant_id == ctx.tid, Customer.is_business)
    if body.customer_id:
        stmt = select(Customer).where(Customer.id == body.customer_id)
    made = []
    for c in ctx.db.scalars(stmt):
        orders = uninvoiced(ctx.db, c.id, up_to)
        if not orders:
            continue
        n = next_number(ctx.db, ctx.tid, f"invoice-{up_to_day.year}", 1)
        inv = Invoice(tenant_id=ctx.tid, number=f"INV-{up_to_day.year}-{n:05d}", customer_id=c.id, issued_on=_today(ctx),
                      due_on=_today(ctx) + timedelta(days=ctx.tenant.invoice_terms_days), total=Decimal(0),
                      period_start=min(o.received_at for o in orders).astimezone(zone(ctx.tenant.timezone)).date(), period_end=up_to_day)
        ctx.db.add(inv)
        ctx.db.flush()
        for o in orders:
            bal = o.total - o.paid
            ctx.db.add(InvoiceLine(tenant_id=ctx.tid, invoice_id=inv.id, order_id=o.id, amount=bal,
                                   description=f"Order {ctx.tenant.ticket_prefix}{o.number} · {o.received_at.astimezone(zone(ctx.tenant.timezone)).date().isoformat()}"))
            inv.total += bal
        audit.record(ctx.db, ctx.tid, ctx.user, "create", "invoice", inv.id, f"Invoice {inv.number} for {c.name}: {num(inv.total)}",
                     request=request)
        made.append(inv)
    if body.customer_id and not made:
        raise HTTPException(409, "This customer has no completed, unpaid orders to bill.")
    ctx.db.commit()
    return {"invoices": [invoice_out(ctx, i) for i in made]}


def _invoice(ctx: Shop, invoice_id: int, lock: bool = False) -> Invoice:
    stmt = select(Invoice).where(Invoice.id == invoice_id)
    inv = ctx.db.scalar(stmt.with_for_update().execution_options(populate_existing=True) if lock else stmt)
    if not inv:
        raise HTTPException(404, "No such invoice.")
    return inv


@router.get("/invoices/{invoice_id}")
def invoice(invoice_id: int, ctx: Shop = Depends(need("reports.view"))):
    return invoice_out(ctx, _invoice(ctx, invoice_id), full=True)


class InvoicePaymentIn(BaseModel):
    amount: Decimal = Field(gt=0)
    method: str
    reference: str | None = None


def apply_invoice_payment(db: Session, inv: Invoice, amount: Decimal, method: str, reference: str | None, user) -> Decimal:
    """Spread a payment over the invoice's orders, oldest first. Returns what was applied."""
    left = amount
    rows = db.execute(select(InvoiceLine, Order).join(Order, InvoiceLine.order_id == Order.id)
                      .where(InvoiceLine.invoice_id == inv.id).order_by(Order.received_at).with_for_update(of=Order)
                      .execution_options(populate_existing=True)).all()
    for _ln, o in rows:
        bal = o.total - o.paid
        if bal <= 0 or left <= 0:
            continue
        pay = min(bal, left)
        db.add(Payment(tenant_id=inv.tenant_id, branch_id=o.branch_id, order_id=o.id, customer_id=inv.customer_id,
                       invoice_id=inv.id, kind="payment", method=method, amount=pay, reference=reference,
                       user_id=getattr(user, "id", None), user_name=getattr(user, "name", None) or "Online payment"))
        o.paid += pay
        left -= pay
    applied = amount - left
    inv.paid += applied
    if inv.paid >= inv.total:
        inv.status = "paid"
    return applied


@router.post("/invoices/{invoice_id}/payments")
def pay_invoice(invoice_id: int, body: InvoicePaymentIn, request: Request, ctx: Shop = Depends(need("payments.counter"))):
    inv = _invoice(ctx, invoice_id, lock=True)
    if inv.status != "open":
        raise HTTPException(409, "This invoice isn't open.")
    if body.method not in PAY_METHODS or body.method in ("credit", "package", "online"):
        raise HTTPException(422, "Pick how the customer paid.")
    amount = money(body.amount, ctx.tenant.currency)
    if amount > inv.total - inv.paid:
        raise HTTPException(422, f"That's more than the {num(inv.total - inv.paid)} still owed on this invoice.")
    applied = apply_invoice_payment(ctx.db, inv, amount, body.method, clean_text(body.reference, 80, "Reference"), ctx.user)
    audit.record(ctx.db, ctx.tid, ctx.user, "payment", "invoice", inv.id, f"Payment of {num(applied)} on invoice {inv.number}",
                 request=request)
    ctx.db.commit()
    close_stale_links(ctx.db, ctx.tenant, invoice=inv)
    return invoice_out(ctx, inv, full=True)


@router.post("/invoices/{invoice_id}/void")
def void_invoice(invoice_id: int, request: Request, ctx: Shop = Depends(need("payments.refund"))):
    inv = _invoice(ctx, invoice_id, lock=True)
    if inv.paid > 0:
        raise HTTPException(409, "Payments were made on this invoice, so it can't be voided.")
    inv.status = "void"
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "invoice", inv.id, f"Invoice {inv.number} voided", request=request)
    ctx.db.commit()
    close_stale_links(ctx.db, ctx.tenant, invoice=inv)
    return invoice_out(ctx, inv, full=True)


@router.post("/invoices/{invoice_id}/payment-link")
def invoice_payment_link(invoice_id: int, request: Request, ctx: Shop = Depends(need("payments.counter"))):
    inv = _invoice(ctx, invoice_id, lock=True)
    if inv.status != "open":
        raise HTTPException(409, "This invoice isn't open.")
    link = create_invoice_link(ctx.db, ctx.tenant, inv)
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "payment_link", link.id, f"Online payment link for {inv.number}", request=request)
    ctx.db.commit()
    close_stale_links(ctx.db, ctx.tenant, invoice=inv)
    return {"url": link.url, "amount": num(link.amount)}


# ---------------------------------------------------------------- cash-up


def expected_cash(ctx: Shop, branch_id: int, day: date) -> Decimal:
    a, b = _day_bounds(ctx, day)
    rows = ctx.db.execute(select(Payment.kind, func.coalesce(func.sum(Payment.amount), 0)).where(
        Payment.branch_id == branch_id, Payment.method == "cash", Payment.at >= a, Payment.at < b).group_by(Payment.kind)).all()
    got = dict(rows)
    return Decimal(got.get("payment", 0)) - Decimal(got.get("refund", 0))


def cashup_out(c: CashUp) -> dict:
    return {"id": c.id, "branch_id": c.branch_id, "day": iso(c.day), "opening_float": num(c.opening_float),
            "expected_cash": num(c.expected_cash), "counted_cash": num(c.counted_cash), "difference": num(c.difference),
            "note": c.note, "user_name": c.user_name, "created_at": iso(c.created_at)}


@router.get("/cash-up")
def cash_up(branch_id: int, day: date | None = None, ctx: Shop = Depends(need("payments.counter"))):
    _branch(ctx, branch_id)
    day = day or _today(ctx)
    done = ctx.db.scalar(select(CashUp).where(CashUp.branch_id == branch_id, CashUp.day == day))
    a, b = _day_bounds(ctx, day)
    by_method = dict(ctx.db.execute(select(Payment.method, func.sum(Payment.amount)).where(
        Payment.branch_id == branch_id, Payment.kind == "payment", Payment.at >= a, Payment.at < b).group_by(Payment.method)).all())
    history = ctx.db.scalars(select(CashUp).where(CashUp.branch_id == branch_id).order_by(CashUp.day.desc()).limit(30)).all()
    return {"day": iso(day), "expected_cash": num(expected_cash(ctx, branch_id, day)), "done": cashup_out(done) if done else None,
            "by_method": {k: num(v) for k, v in by_method.items()}, "history": [cashup_out(c) for c in history]}


class CashUpIn(BaseModel):
    branch_id: int
    day: date
    opening_float: Decimal = Field(Decimal(0), ge=0)
    counted_cash: Decimal = Field(ge=0)
    note: str | None = None


@router.post("/cash-up")
def save_cash_up(body: CashUpIn, request: Request, ctx: Shop = Depends(need("payments.counter"))):
    _branch(ctx, body.branch_id)
    if body.day > _today(ctx):
        raise HTTPException(422, "You can't cash up a day that hasn't happened yet.")
    cur = ctx.tenant.currency
    exp = expected_cash(ctx, body.branch_id, body.day)
    c = ctx.db.scalar(select(CashUp).where(CashUp.branch_id == body.branch_id, CashUp.day == body.day))
    if c and not ctx.can("payments.refund"):
        raise HTTPException(403, "This day is already cashed up. Ask a manager to redo it.")
    if not c:
        c = CashUp(tenant_id=ctx.tid, branch_id=body.branch_id, day=body.day, expected_cash=exp, counted_cash=0, difference=0)
        ctx.db.add(c)
    c.opening_float = money(body.opening_float, cur)
    c.expected_cash = exp
    c.counted_cash = money(body.counted_cash, cur)
    c.difference = c.counted_cash - c.opening_float - exp
    c.note = clean_text(body.note, 300, "Note")
    c.user_id, c.user_name, c.created_at = ctx.user.id, ctx.user.name, datetime.now(UTC)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "cash_up", c.id,
                 f"Cash-up {body.day}: counted {num(c.counted_cash)}, expected {num(c.opening_float + exp)}, difference {num(c.difference)}",
                 request=request)
    ctx.db.commit()
    return cashup_out(c)

