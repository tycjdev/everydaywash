"""Orders: pricing, tickets and tags, the status workflow, payments, the board and the dashboard."""

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import selectinload

from everydaywash import audit, notify, pricing
from everydaywash.auth import DRIVER_STATUSES, Shop, need, signed_in
from everydaywash.balances import credit_balance, lock_customer
from everydaywash.barcode import code128_svg, qr_svg
from everydaywash.billing_sync import live_invoice, settle_invoice
from everydaywash.common import clean_text, iso, num
from everydaywash.config import get_settings
from everydaywash.hours import ready_by
from everydaywash.locale_data import format_phone, money, zone
from everydaywash.models import (
    FULFILMENT,
    PAY_METHODS,
    Branch,
    CreditEntry,
    Customer,
    LoyaltyEntry,
    Order,
    OrderEvent,
    OrderLine,
    OrderTag,
    Payment,
    Pickup,
    PriceList,
    PriceListItem,
    PromoCode,
    Route,
    Service,
    TaxRate,
    TurnaroundOption,
)
from everydaywash.online_payments import close_stale_links
from everydaywash.platform_billing import require_open
from everydaywash.routes.customers import next_number
from everydaywash.views import address_line

router = APIRouter(prefix="/api/s/{slug}", tags=["orders"])

FLOW = ["received", "washing", "drying", "folding", "ready", "out_for_delivery", "completed"]
ACTIVE = FLOW[:-1]
ORDER_START = 1001


# ---------------------------------------------------------------- helpers


def ticket(ctx: Shop, o: Order) -> str:
    return f"{ctx.tenant.ticket_prefix}{o.number}"


def track_url(token: str) -> str:
    return f"{get_settings().public_url.rstrip('/')}/t/{token}"


def _allowed_branch(ctx: Shop, branch_id: int) -> None:
    ids = ctx.branch_ids()
    if ids and branch_id not in ids:
        raise HTTPException(403, "You work at other branches. Ask a manager to add this branch for you.")


def _on_my_route(ctx: Shop, order_id: int) -> bool:
    return bool(ctx.db.scalar(select(Pickup.id).join(Route, Pickup.route_id == Route.id).where(
        Pickup.order_id == order_id, Pickup.status != "cancelled", Route.driver_id == ctx.user.id).limit(1)))


def _order(ctx: Shop, order_id: int, lock: bool = False) -> Order:
    stmt = select(Order).where(Order.id == order_id)
    if lock:  # always the invoice first, then the order, so two people can't end up waiting for each other
        live_invoice(ctx.db, order_id, lock=True)
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    o = ctx.db.scalar(stmt)
    if not o:
        raise HTTPException(404, "No such order.")
    if not ctx.can("orders.view"):  # drivers: only what is on their own routes
        if not _on_my_route(ctx, o.id):
            raise HTTPException(404, "This order isn't on your route.")
        return o
    _allowed_branch(ctx, o.branch_id)
    return o


def _not_invoiced(ctx: Shop, o: Order, what: str) -> None:
    inv = live_invoice(ctx.db, o.id)
    if inv:
        raise HTTPException(409, f"This order is on invoice {inv.number}, so {what}. Void the invoice first.")


def _event(ctx: Shop, o: Order, frm: str | None, to: str, note: str | None = None) -> None:
    ctx.db.add(OrderEvent(tenant_id=ctx.tid, order_id=o.id, from_status=frm, to_status=to, user_id=ctx.user.id,
                          user_name=ctx.user.name, note=note))


class LineIn(BaseModel):
    service_id: int
    qty: Decimal = Field(gt=0, le=100000)
    note: str | None = None
    unit_price: Decimal | None = None  # override, needs orders.discount


class TagIn(BaseModel):
    description: str | None = None
    note: str | None = None


class OrderIn(BaseModel):
    branch_id: int
    customer_id: int
    lines: list[LineIn] = Field(min_length=1, max_length=60)
    turnaround_id: int | None = None
    fulfilment: str = "collect"
    delivery_address: str | None = None
    bag_count: int = Field(1, ge=1, le=50)
    tags: list[TagIn] = []
    notes: str | None = None
    internal_notes: str | None = None
    discount: Decimal = Decimal(0)
    discount_reason: str | None = None
    due_at: datetime | None = None
    promo_code: str | None = None


def _same_discount(ctx: Shop, order_id: int | None, discount: Decimal) -> bool:
    """Staff may edit an order that a manager discounted, as long as they keep the manager's discount."""
    if not order_id:
        return False
    o = ctx.db.get(Order, order_id)
    return bool(o) and money(discount, ctx.tenant.currency) == o.discount - o.promo_discount


def _price_list(ctx: Shop, customer: Customer, branch_id: int) -> PriceList | None:
    if customer.price_list_id:
        pl = ctx.db.get(PriceList, customer.price_list_id)
        if pl and pl.is_active:
            return pl
    return ctx.db.scalar(select(PriceList).where(PriceList.tenant_id == ctx.tid, PriceList.branch_id == branch_id,
                                                 PriceList.is_active))


def _price(ctx: Shop, body: OrderIn, current_order_id: int | None = None, save: bool = False) -> "Priced":
    """Check the order against this shop's records and work out every amount."""
    db = ctx.db
    branch = db.get(Branch, body.branch_id)
    if not branch or not branch.is_active:
        raise HTTPException(422, "Pick an open branch.")
    _allowed_branch(ctx, branch.id)
    customer = db.get(Customer, body.customer_id)
    if not customer:
        raise HTTPException(422, "Pick a customer.")
    if body.fulfilment not in FULFILMENT:
        raise HTTPException(422, "Choose collect in store or delivery.")
    pl = _price_list(ctx, customer, branch.id)
    overrides = {i.service_id: i.price for i in db.scalars(select(PriceListItem).where(PriceListItem.price_list_id == pl.id))} if pl else {}
    rates = {r.id: r.rate for r in db.scalars(select(TaxRate).where(TaxRate.tenant_id == ctx.tid))}
    ids = {ln.service_id for ln in body.lines}
    services = {s.id: s for s in db.scalars(select(Service).where(Service.id.in_(ids)))}
    lines = []
    for ln in body.lines:
        s = services.get(ln.service_id)
        if not s:
            raise HTTPException(422, "One of the services isn't on this shop's list.")
        price = overrides.get(s.id, s.price)
        if ln.unit_price is not None and money(ln.unit_price, ctx.tenant.currency) != money(price, ctx.tenant.currency):
            if not ctx.can("orders.discount"):
                raise HTTPException(403, "Only a manager can change a service's price on an order.")
            if ln.unit_price < 0:
                raise HTTPException(422, "A price can't be negative.")
            price = ln.unit_price
        pl_line = pricing.Line(name=s.name, unit=s.unit, qty=ln.qty, unit_price=money(price, ctx.tenant.currency),
                               min_qty=s.min_qty, tax_rate=line_rate(ctx, s, rates))
        lines.append((pl_line, s, clean_text(ln.note, 300, "Line note")))
    turn = None
    if body.turnaround_id:
        turn = db.get(TurnaroundOption, body.turnaround_id)
        if not turn or not turn.is_active:
            raise HTTPException(422, "Pick a turnaround option from the list.")
    else:
        turn = db.scalar(select(TurnaroundOption).where(TurnaroundOption.tenant_id == ctx.tid, TurnaroundOption.is_default,
                                                        TurnaroundOption.is_active))
    if body.discount and not ctx.can("orders.discount") and not _same_discount(ctx, current_order_id, body.discount):
        raise HTTPException(403, "Only a manager can give a discount.")
    t = ctx.tenant
    args = {"surcharge_percent": turn.surcharge_percent if turn else 0, "surcharge_flat": turn.surcharge_flat if turn else 0,
            "prices_include_tax": t.prices_include_tax}
    totals = pricing.compute([x[0] for x in lines], t.currency, **args)
    promo, promo_amount = None, Decimal(0)
    if body.promo_code and body.promo_code.strip():
        promo, promo_amount = check_promo(ctx, body.promo_code, customer, totals.gross, current_order_id, lock=save)
    discount = min(money(body.discount or 0, t.currency) + promo_amount, totals.gross)
    if discount:
        totals = pricing.compute([x[0] for x in lines], t.currency, discount=discount, **args)
    return Priced(branch, customer, turn, lines, totals, pl, promo, promo_amount)


@dataclass
class Priced:
    branch: Branch
    customer: Customer
    turn: TurnaroundOption | None
    lines: list
    totals: pricing.Totals
    price_list: PriceList | None
    promo: PromoCode | None
    promo_amount: Decimal


def line_rate(ctx: Shop, s: Service, rates: dict[int, Decimal]) -> Decimal:
    """The tax rate for a service: none if it isn't taxed, its own rate if it has one, else the shop's rate."""
    if not s.taxable:
        return Decimal(0)
    if s.tax_rate_id and s.tax_rate_id in rates:
        return rates[s.tax_rate_id]
    return ctx.tenant.tax_rate


def check_promo(ctx: Shop, code: str, customer: Customer, gross: Decimal, current_order_id: int | None,
                lock: bool = False):
    """Check a promo code for this customer and order, and work out what it takes off."""
    stmt = select(PromoCode).where(PromoCode.tenant_id == ctx.tid, PromoCode.code == code.strip().upper())
    if lock:  # hold the code while the order is saved, so its last use can't be given away twice
        stmt = stmt.with_for_update(key_share=True).execution_options(populate_existing=True)
    p = ctx.db.scalar(stmt)
    bad = "That promo code isn't valid."
    if not p or not p.is_active:
        raise HTTPException(422, bad)
    today = datetime.now(zone(ctx.tenant.timezone)).date()
    if (p.starts_on and today < p.starts_on) or (p.ends_on and today > p.ends_on):
        raise HTTPException(422, "That promo code isn't valid today.")
    already = ctx.db.scalar(select(Order.promo_code_id).where(Order.id == (current_order_id or 0)))
    if p.max_uses is not None and p.uses >= p.max_uses and already != p.id:
        raise HTTPException(422, "That promo code has been used up.")
    if p.once_per_customer and ctx.db.scalar(select(func.count(Order.id)).where(
            Order.customer_id == customer.id, Order.promo_code_id == p.id, Order.status != "cancelled",
            Order.id != (current_order_id or 0))):
        raise HTTPException(422, "This customer has already used that promo code.")
    if p.min_total and gross < p.min_total:
        raise HTTPException(422, f"That promo code needs an order of at least {num(p.min_total)}.")
    amount = gross * p.value / 100 if p.kind == "percent" else p.value
    return p, min(money(amount, ctx.tenant.currency), gross)


def _totals_out(p: "Priced") -> dict:
    totals, turn, pl = p.totals, p.turn, p.price_list
    return {"subtotal": num(totals.subtotal), "surcharge": num(totals.surcharge), "discount": num(totals.discount),
            "promo_discount": num(p.promo_amount), "promo": p.promo.code if p.promo else None,
            "tax": num(totals.tax), "taxes": {k: num(v) for k, v in totals.taxes.items()}, "total": num(totals.total),
            "turnaround": turn.name if turn else None, "price_list": pl.name if pl else None,
            "lines": [{"name": ln.name, "unit": ln.unit, "qty": num(ln.qty), "charged_qty": num(ln.charged_qty),
                       "unit_price": num(ln.unit_price), "amount": num(ln.amount)} for ln in totals.lines]}


def order_out(ctx: Shop, o: Order, full: bool = True) -> dict:
    c, b = o.customer, o.branch
    now = datetime.now(UTC)
    out = {
        "id": o.id, "number": o.number, "ticket": ticket(ctx, o), "status": o.status, "fulfilment": o.fulfilment,
        "branch_id": o.branch_id, "branch_name": b.name, "branch_code": b.code,
        "customer": {"id": c.id, "code": c.code, "name": c.name, "phone": c.phone, "is_business": c.is_business,
                     "phone_display": format_phone(c.phone, ctx.tenant.country)},
        "received_at": iso(o.received_at), "due_at": iso(o.due_at), "ready_at": iso(o.ready_at),
        "completed_at": iso(o.completed_at), "cancelled_at": iso(o.cancelled_at), "cancel_reason": o.cancel_reason,
        "overdue": bool(o.due_at and o.status in ACTIVE[:4] and o.due_at < now),
        "at_partner": bool(o.sent_out_at and not o.returned_at), "on_account": o.on_account,
        "bag_count": o.bag_count, "rack": o.rack, "turnaround_name": o.turnaround_name, "total": num(o.total),
        "paid": num(o.paid), "balance": num(o.total - o.paid), "notes": o.notes,
        "item_summary": ", ".join(f"{num(ln.qty):g} {ln.unit} {ln.name}" if ln.unit in ("kg", "lb") else f"{num(ln.qty):g} × {ln.name}"
                                  for ln in o.lines if not ln.is_addon)[:200],
    }
    if not full:
        return out
    events = ctx.db.scalars(select(OrderEvent).where(OrderEvent.order_id == o.id).order_by(OrderEvent.at, OrderEvent.id)).all()
    pays = ctx.db.scalars(select(Payment).where(Payment.order_id == o.id).order_by(Payment.at, Payment.id)).all()
    return out | {
        **extras(ctx, o),
        "turnaround_id": o.turnaround_id, "delivery_address": o.delivery_address, "internal_notes": o.internal_notes,
        "subtotal": num(o.subtotal), "surcharge": num(o.surcharge), "discount": num(o.discount),
        "discount_reason": o.discount_reason, "tax": num(o.tax), "tax_rate": num(o.tax_rate),
        "prices_include_tax": o.prices_include_tax, "track_url": track_url(o.track_token),
        "customer": out["customer"] | {"email": c.email, "preferences": c.preferences or {}, "notes": c.notes},
        "branch": {"id": b.id, "name": b.name, "code": b.code, "address": address_line(b),
                   "phone_display": format_phone(b.phone, ctx.tenant.country), "email": b.email},
        "lines": [{"id": ln.id, "service_id": ln.service_id, "name": ln.name, "unit": ln.unit, "qty": num(ln.qty),
                   "charged_qty": num(ln.charged_qty), "unit_price": num(ln.unit_price), "amount": num(ln.amount),
                   "taxable": ln.taxable, "is_addon": ln.is_addon, "note": ln.note} for ln in o.lines],
        "tags": [{"id": tg.id, "position": tg.position, "code": tg.code, "description": tg.description, "note": tg.note}
                 for tg in o.tags],
        "events": [{"at": iso(e.at), "from": e.from_status, "to": e.to_status, "user_name": e.user_name, "note": e.note}
                   for e in events],
        "payments": [{"id": p.id, "at": iso(p.at), "kind": p.kind, "method": p.method, "amount": num(p.amount),
                      "reference": p.reference, "note": p.note, "user_name": p.user_name} for p in pays],
        "created_at": iso(o.created_at),
    }


def extras(ctx: Shop, o: Order) -> dict:
    """The parts of the order page that come from later features (filled in by order_extras)."""
    from everydaywash.routes.order_extras import order_extras
    return order_extras(ctx, o)


def _apply(ctx: Shop, o: Order, body: OrderIn, priced: "Priced") -> None:
    branch, customer, turn, lines, totals = priced.branch, priced.customer, priced.turn, priced.lines, priced.totals
    o.branch_id, o.customer_id = branch.id, customer.id
    o.fulfilment = body.fulfilment
    o.delivery_address = clean_text(body.delivery_address, 400, "Delivery address") if body.fulfilment == "delivery" else None
    if body.fulfilment == "delivery" and not o.delivery_address:
        parts = [customer.address_line1, customer.address_line2, customer.city, customer.postal_code]
        o.delivery_address = ", ".join(p for p in parts if p) or None
        if not o.delivery_address:
            raise HTTPException(422, "Add a delivery address, or save one on the customer.")
    o.turnaround_id, o.turnaround_name = (turn.id, turn.name) if turn else (None, None)
    o.notes = clean_text(body.notes, 1000, "Instructions")
    o.internal_notes = clean_text(body.internal_notes, 1000, "Internal notes")
    o.subtotal, o.surcharge, o.discount, o.tax, o.total = (totals.subtotal, totals.surcharge, totals.discount,
                                                           totals.tax, totals.total)
    o.discount_reason = clean_text(body.discount_reason, 120, "Discount reason") if totals.discount > priced.promo_amount else None
    old_promo = o.promo_code_id
    new_promo = priced.promo.id if priced.promo else None
    if old_promo != new_promo:
        if old_promo:
            ctx.db.execute(update(PromoCode).where(PromoCode.id == old_promo).values(uses=PromoCode.uses - 1))
        if new_promo:
            ctx.db.execute(update(PromoCode).where(PromoCode.id == new_promo).values(uses=PromoCode.uses + 1))
    o.promo_code_id = new_promo
    o.promo_code = priced.promo.code if priced.promo else None
    o.promo_discount = priced.promo_amount
    o.tax_rate, o.prices_include_tax = ctx.tenant.tax_rate, ctx.tenant.prices_include_tax
    o.lines.clear()
    ctx.db.flush()
    for i, (ln, s, note) in enumerate(lines):
        o.lines.append(OrderLine(tenant_id=ctx.tid, position=i, service_id=s.id, name=s.name, unit=s.unit, qty=ln.qty,
                                 charged_qty=ln.charged_qty, unit_price=ln.unit_price, amount=ln.amount,
                                 taxable=s.taxable, tax_rate=ln.tax_rate, is_addon=s.is_addon, note=note))
    if body.due_at:
        due = body.due_at if body.due_at.tzinfo else body.due_at.replace(tzinfo=zone(branch.timezone))
        o.due_at = due
    elif turn:
        o.due_at = ready_by(o.received_at, turn.hours, branch.hours or {}, branch.timezone)


def _set_tags(ctx: Shop, o: Order, count: int, tags: list[TagIn]) -> None:
    old = {tg.position: tg for tg in o.tags}
    for pos in list(old):
        if pos > count:
            o.tags.remove(old[pos])
    ctx.db.flush()
    for pos in range(1, count + 1):
        info = tags[pos - 1] if pos - 1 < len(tags) else TagIn()
        tg = old.get(pos)
        if not tg:
            tg = OrderTag(tenant_id=ctx.tid, position=pos, code=f"{o.number}-{pos}")
            o.tags.append(tg)
        tg.description = clean_text(info.description, 200, "Tag description") or tg.description
        tg.note = clean_text(info.note, 300, "Tag note") or tg.note
    o.bag_count = count


# ---------------------------------------------------------------- endpoints


@router.post("/orders/quote")
def quote(body: OrderIn, order_id: int | None = None, ctx: Shop = Depends(need("orders.create"))):
    p = _price(ctx, body, order_id)
    due = None
    if body.due_at:
        due = body.due_at
    elif p.turn:
        due = ready_by(datetime.now(UTC), p.turn.hours, p.branch.hours or {}, p.branch.timezone)
    return _totals_out(p) | {"due_at": iso(due)}


class FirstPayment(BaseModel):
    amount: Decimal = Field(gt=0)
    method: str
    reference: str | None = None


class NewOrderIn(OrderIn):
    payment: FirstPayment | None = None


@router.post("/orders")
def create_order(body: NewOrderIn, request: Request, ctx: Shop = Depends(need("orders.create"))):
    require_open(ctx)
    priced = _price(ctx, body, save=True)
    o = Order(tenant_id=ctx.tid, number=next_number(ctx.db, ctx.tid, "order", ORDER_START), status="received",
              received_at=datetime.now(UTC), track_token=secrets.token_urlsafe(12), created_by=ctx.user.id,
              branch_id=body.branch_id, customer_id=body.customer_id)
    ctx.db.add(o)
    _apply(ctx, o, body, priced)
    ctx.db.flush()
    _set_tags(ctx, o, body.bag_count, body.tags)
    _event(ctx, o, None, "received")
    notify.queue_order(ctx.db, ctx.tenant, o, "received")
    if body.payment:
        _pay(ctx, o, "payment", body.payment.amount, body.payment.method, body.payment.reference, None)
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "order", o.id,
                 f"Order {ticket(ctx, o)} for {o.customer.name}, {num(o.total)} {ctx.tenant.currency}", request=request)
    ctx.db.commit()
    ctx.db.refresh(o)
    return order_out(ctx, o)


@router.get("/orders/{order_id}")
def get_order(order_id: int, ctx: Shop = Depends(need("orders.view", "orders.own"))):
    return order_out(ctx, _order(ctx, order_id))


@router.put("/orders/{order_id}")
def edit_order(order_id: int, body: OrderIn, request: Request, ctx: Shop = Depends(need("orders.edit"))):
    o = _order(ctx, order_id, lock=True)
    if o.status in ("completed", "cancelled"):
        raise HTTPException(409, "This order is closed, so it can't be changed.")
    before = num(o.total)
    priced = _price(ctx, body, o.id, save=True)
    if priced.totals.total != o.total or priced.customer.id != o.customer_id:
        _not_invoiced(ctx, o, "its price or customer can't change")
    if priced.totals.total < o.paid:
        raise HTTPException(409, "The new total is less than what the customer has paid. Refund the difference first.")
    _apply(ctx, o, body, priced)
    _set_tags(ctx, o, body.bag_count, body.tags)
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "order", o.id, f"Order {ticket(ctx, o)} changed",
                 {"total": [before, num(o.total)]} if before != num(o.total) else None, request)
    ctx.db.commit()
    close_stale_links(ctx.db, ctx.tenant, order=o)
    ctx.db.refresh(o)
    return order_out(ctx, o)


LIST_LOAD = (selectinload(Order.customer), selectinload(Order.branch), selectinload(Order.lines))


def _list_stmt(ctx: Shop, status: str = "", q: str = "", branch_id: int | None = None):
    stmt = select(Order).join(Customer, Order.customer_id == Customer.id).where(Order.tenant_id == ctx.tid)
    if ctx.branch_ids():
        stmt = stmt.where(Order.branch_id.in_(ctx.branch_ids()))
    if branch_id:
        stmt = stmt.where(Order.branch_id == branch_id)
    if status == "active":
        stmt = stmt.where(Order.status.in_(ACTIVE))
    elif status == "unpaid":
        stmt = stmt.where(Order.status != "cancelled", Order.total > Order.paid)
    elif status == "overdue":
        stmt = stmt.where(Order.status.in_(ACTIVE[:4]), Order.due_at < datetime.now(UTC))
    elif status:
        stmt = stmt.where(Order.status == status)
    if q.strip():
        term = q.strip()
        digits = "".join(ch for ch in term if ch.isdigit())
        conds = [Customer.name.ilike(f"%{term}%"), Customer.code.ilike(f"%{term}%")]
        if digits:
            conds.append(Order.number == int(digits[-9:]))
            if len(digits) >= 4:
                conds.append(Customer.phone.like(f"%{digits.lstrip('0')}%"))
        tag = ctx.db.scalar(select(OrderTag.order_id).where(OrderTag.code == term.upper()))
        if tag:
            conds.append(Order.id == tag)
        stmt = stmt.where(or_(*conds))
    return stmt


@router.get("/orders")
def orders(status: str = "", q: str = "", branch_id: int | None = None, page: int = 1,
           ctx: Shop = Depends(need("orders.view"))):
    stmt = _list_stmt(ctx, status, q, branch_id)
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    per = 50
    rows = ctx.db.scalars(stmt.options(*LIST_LOAD).order_by(Order.received_at.desc(), Order.id.desc())
                          .offset((max(page, 1) - 1) * per).limit(per)).all()
    return {"total": total, "page": page, "per_page": per, "rows": [order_out(ctx, o, full=False) for o in rows]}


@router.get("/board")
def board(branch_id: int | None = None, ctx: Shop = Depends(need("orders.view"))):
    """Open orders by status, plus what was completed today."""
    stmt = _list_stmt(ctx, "active", "", branch_id).order_by(Order.due_at.asc().nulls_last(), Order.id)
    rows = ctx.db.scalars(stmt.options(*LIST_LOAD)).all()
    z = zone(ctx.tenant.timezone)
    start = datetime.now(z).replace(hour=0, minute=0, second=0, microsecond=0)
    done = ctx.db.scalars(_list_stmt(ctx, "completed", "", branch_id).options(*LIST_LOAD).where(Order.completed_at >= start)
                          .order_by(Order.completed_at.desc()).limit(50)).all()
    cols = {s: [] for s in FLOW}
    for o in rows:
        cols[o.status].append(order_out(ctx, o, full=False))
    cols["completed"] = [order_out(ctx, o, full=False) for o in done]
    return {"columns": [{"status": s, "orders": cols[s]} for s in FLOW]}


def award_points(ctx: Shop, o: Order) -> None:
    t = ctx.tenant
    if not t.loyalty_enabled or o.loyalty_awarded or not t.loyalty_spend_per_point or t.loyalty_spend_per_point <= 0:
        return
    pts = int(o.total // t.loyalty_spend_per_point)
    if pts > 0:
        ctx.db.add(LoyaltyEntry(tenant_id=ctx.tid, customer_id=o.customer_id, points=pts, reason="earned", order_id=o.id))
        o.loyalty_awarded = pts


def _close_stops(ctx: Shop, o: Order, status: str) -> None:
    """A finished or cancelled order has nothing left to deliver, so its open delivery stops close with it."""
    for p in ctx.db.scalars(select(Pickup).where(Pickup.order_id == o.id, Pickup.kind == "delivery",
                                                 Pickup.status.not_in(["done", "failed", "cancelled"])).with_for_update()):
        p.status = status
        if status == "done":
            p.completed_at = datetime.now(UTC)


class StatusIn(BaseModel):
    status: str
    note: str | None = None
    rack: str | None = None
    reason: str | None = None
    allow_unpaid: bool = False


@router.post("/orders/{order_id}/status")
def set_status(order_id: int, body: StatusIn, request: Request, ctx: Shop = Depends(need("orders.status"))):
    o = _order(ctx, order_id, lock=True)
    new, old = body.status, o.status
    if new == old:
        raise HTTPException(409, "The order already has that status.")
    if ctx.user.role == "driver" and (new not in DRIVER_STATUSES or o.fulfilment != "delivery"):
        raise HTTPException(403, "Drivers can only move delivery orders to out for delivery or completed.")
    if new == "cancelled":
        if not ctx.can("orders.cancel"):
            raise HTTPException(403, "Only a manager can cancel an order.")
        if old == "completed":
            raise HTTPException(409, "A completed order can't be cancelled.")
        if o.paid > 0:
            raise HTTPException(409, "Refund the customer's payments before cancelling.")
        _not_invoiced(ctx, o, "it can't be cancelled")
        reason = clean_text(body.reason, 300, "Reason", True)
        if o.promo_code_id:
            ctx.db.execute(update(PromoCode).where(PromoCode.id == o.promo_code_id, PromoCode.uses > 0)
                           .values(uses=PromoCode.uses - 1))
        _close_stops(ctx, o, "cancelled")
        o.status, o.cancelled_at, o.cancel_reason = "cancelled", datetime.now(UTC), reason
        _event(ctx, o, old, new, reason)
    else:
        if new not in FLOW:
            raise HTTPException(422, "That isn't a status.")
        if old == "cancelled":
            raise HTTPException(409, "This order was cancelled.")
        if new == "out_for_delivery" and o.fulfilment != "delivery":
            raise HTTPException(409, "This order is collected in store, so it doesn't go out for delivery.")
        i_old, i_new = FLOW.index(old), FLOW.index(new)
        if i_new < i_old:
            if old == "completed" and not ctx.can("orders.cancel"):
                raise HTTPException(403, "Only a manager can reopen a completed order.")
        on_account = False
        if new == "completed" and o.total > o.paid:
            if not body.allow_unpaid:
                if o.customer.is_business:
                    raise HTTPException(402, "This business customer still owes money. Take the payment, or hand over on account to bill it on their invoice.")
                raise HTTPException(402, "The customer still owes money on this order. Take the payment first.")
            on_account = o.customer.is_business
            if not on_account and not ctx.can("orders.complete_unpaid"):
                raise HTTPException(403, "Only a manager can hand over an order that isn't paid.")
        o.status = new
        if i_new >= FLOW.index("ready"):
            o.ready_at = o.ready_at or datetime.now(UTC)
        else:
            o.ready_at = None
        o.completed_at = datetime.now(UTC) if new == "completed" else None
        if body.rack is not None:
            o.rack = clean_text(body.rack, 30, "Rack")
        note = clean_text(body.note, 300, "Note")
        if new == "completed" and o.total > o.paid:
            o.on_account = on_account
            note = ("Handed over on account, to be invoiced. " if on_account else "Handed over unpaid. ") + (note or "")
            note = note.strip()
        _event(ctx, o, old, new, note)
        if new == "completed":
            award_points(ctx, o)
            _close_stops(ctx, o, "done")
        if new in ("ready", "out_for_delivery", "completed"):
            notify.queue_order(ctx.db, ctx.tenant, o, new)
    audit.record(ctx.db, ctx.tid, ctx.user, "status", "order", o.id, f"Order {ticket(ctx, o)}: {old} → {o.status}",
                 request=request)
    ctx.db.commit()
    close_stale_links(ctx.db, ctx.tenant, order=o)
    ctx.db.refresh(o)
    return order_out(ctx, o)


class PaymentIn(BaseModel):
    kind: str = "payment"
    amount: Decimal = Field(gt=0)
    method: str
    reference: str | None = None
    note: str | None = None


def _pay(ctx: Shop, o: Order, kind: str, amount: Decimal, method: str, reference: str | None, note: str | None,
         internal: bool = False) -> Payment:
    cur = ctx.tenant.currency
    amount = money(amount, cur)
    if amount <= 0:
        raise HTTPException(422, "Enter an amount.")
    if method not in PAY_METHODS or (method in ("package", "online") and not internal):
        raise HTTPException(422, "Pick how the customer paid.")
    if kind == "payment":
        if o.status == "cancelled":
            raise HTTPException(409, "This order was cancelled.")
        if amount > o.total - o.paid:
            raise HTTPException(422, f"That's more than the {num(o.total - o.paid)} still owed. Give the rest as change.")
        o.paid += amount
    elif kind == "refund":
        if not ctx.can("payments.refund"):
            raise HTTPException(403, "Only a manager can give refunds.")
        if amount > o.paid:
            raise HTTPException(422, "You can't refund more than the customer has paid.")
        o.paid -= amount
    else:
        raise HTTPException(422, "Payment kind must be payment or refund.")
    if method == "credit":
        lock_customer(ctx.db, o.customer_id)
        if kind == "payment":
            balance = credit_balance(ctx.db, o.customer_id)
            if amount > balance:
                raise HTTPException(422, f"The customer has only {num(balance)} in store credit.")
            ctx.db.add(CreditEntry(tenant_id=ctx.tid, customer_id=o.customer_id, change=-amount, reason="used", order_id=o.id))
        else:
            ctx.db.add(CreditEntry(tenant_id=ctx.tid, customer_id=o.customer_id, change=amount, reason="refund", order_id=o.id))
    p = Payment(tenant_id=ctx.tid, branch_id=o.branch_id, order_id=o.id, customer_id=o.customer_id, kind=kind,
                method=method, amount=amount, reference=clean_text(reference, 80, "Reference"),
                note=clean_text(note, 200, "Note"), user_id=ctx.user.id, user_name=ctx.user.name)
    ctx.db.add(p)
    inv = settle_invoice(ctx.db, o)
    if inv:
        p.invoice_id = inv.id
    return p


@router.post("/orders/{order_id}/payments")
def add_payment(order_id: int, body: PaymentIn, request: Request, ctx: Shop = Depends(need("payments.take"))):
    o = _order(ctx, order_id, lock=True)
    if body.method == "package" and body.kind == "refund":
        raise HTTPException(422, "Give package payments back from the order's payment list.")
    p = _pay(ctx, o, body.kind, body.amount, body.method, body.reference, body.note)
    audit.record(ctx.db, ctx.tid, ctx.user, body.kind, "order", o.id,
                 f"{'Payment' if body.kind == 'payment' else 'Refund'} of {num(p.amount)} {ctx.tenant.currency} "
                 f"({p.method}) on {ticket(ctx, o)}", request=request)
    ctx.db.commit()
    close_stale_links(ctx.db, ctx.tenant, order=o)
    ctx.db.refresh(o)
    return order_out(ctx, o)


@router.get("/scan")
def scan(code: str, ctx: Shop = Depends(need("orders.view", "orders.own"))):
    """Find an order from a scanned tag, ticket number or tracking QR."""
    c = code.strip()
    if "/t/" in c:
        o = ctx.db.scalar(select(Order).where(Order.track_token == c.rsplit("/t/", 1)[1].strip("/")))
    else:
        tag = ctx.db.scalar(select(OrderTag).where(OrderTag.code == c.upper()))
        if tag:
            o = ctx.db.get(Order, tag.order_id)
        else:
            digits = "".join(ch for ch in c if ch.isdigit())
            o = ctx.db.scalar(select(Order).where(Order.number == int(digits[-9:]))) if digits else None
    if not o:
        raise HTTPException(404, f"No order matches “{c}”.")
    _order(ctx, o.id)
    return {"id": o.id, "ticket": ticket(ctx, o)}


@router.get("/barcode.svg")
def barcode(code: str, height: int = 50, ctx: Shop = Depends(signed_in)):
    try:
        svg = code128_svg(code[:40], height=max(20, min(height, 200)))
    except ValueError:
        raise HTTPException(422, "Barcodes can hold letters, numbers and common symbols only.") from None
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/orders/{order_id}/qr.svg")
def order_qr(order_id: int, ctx: Shop = Depends(need("orders.view", "orders.own"))):
    o = _order(ctx, order_id)
    return Response(qr_svg(track_url(o.track_token)), media_type="image/svg+xml",
                    headers={"Cache-Control": "private, max-age=86400"})


# ---------------------------------------------------------------- dashboard


@router.get("/dashboard")
def dashboard(branch_id: int | None = None, ctx: Shop = Depends(need("orders.view"))):
    db = ctx.db
    z = zone(ctx.tenant.timezone)
    today = datetime.now(z).replace(hour=0, minute=0, second=0, microsecond=0)
    base = _list_stmt(ctx, "", "", branch_id)

    def count(stmt) -> int:
        return db.scalar(select(func.count()).select_from(stmt.subquery()))

    sub = base.subquery()
    by_status = dict(db.execute(select(sub.c.status, func.count()).group_by(sub.c.status)).all())
    out = {
        "received_today": count(base.where(Order.received_at >= today)),
        "ready_waiting": by_status.get("ready", 0),
        "in_progress": sum(by_status.get(s, 0) for s in ("received", "washing", "drying", "folding")),
        "out_for_delivery": by_status.get("out_for_delivery", 0),
        "overdue": count(_list_stmt(ctx, "overdue", "", branch_id)),
        "by_status": by_status,
    }
    unpaid = _list_stmt(ctx, "unpaid", "", branch_id).subquery()
    out["owed"] = num(money(db.scalar(select(func.coalesce(func.sum(unpaid.c.total - unpaid.c.paid), 0))) or 0,
                            ctx.tenant.currency))
    if ctx.can("reports.view"):
        pstmt = select(Payment).where(Payment.tenant_id == ctx.tid, Payment.at >= today - timedelta(days=13))
        if ctx.branch_ids():
            pstmt = pstmt.where(Payment.branch_id.in_(ctx.branch_ids()))
        if branch_id:
            pstmt = pstmt.where(Payment.branch_id == branch_id)
        days: dict[str, Decimal] = {}
        methods: dict[str, Decimal] = {}
        for p in db.scalars(pstmt):
            d = p.at.astimezone(z).date().isoformat()
            sign = 1 if p.kind == "payment" else -1
            days[d] = days.get(d, Decimal(0)) + sign * p.amount
            if p.at >= today:
                methods[p.method] = methods.get(p.method, Decimal(0)) + sign * p.amount
        series = []
        for i in range(13, -1, -1):
            d = (today - timedelta(days=i)).date().isoformat()
            series.append({"day": d, "amount": num(days.get(d, Decimal(0)))})
        out["takings_today"] = series[-1]["amount"]
        out["takings_by_method"] = {k: num(v) for k, v in methods.items()}
        out["takings_14d"] = series
    # set-up checklist for new shops
    priced = db.scalar(select(func.count(Service.id)).where(Service.tenant_id == ctx.tid, Service.is_active, Service.price > 0))
    branches = db.scalars(select(Branch).where(Branch.tenant_id == ctx.tid)).all()
    out["setup"] = {"prices": priced > 0, "hours": any(b.hours for b in branches),
                    "location": all(b.lat is not None for b in branches if b.is_active),
                    "listing_status": ctx.tenant.listing_status}
    return out
