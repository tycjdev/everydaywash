"""More things you can do with an order: condition photos, splitting, sending out to a partner, paying with a
prepaid package, and online payment links."""

from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select

from everydaywash import audit, pricing
from everydaywash.auth import Shop, need
from everydaywash.balances import credit_balance, points_balance
from everydaywash.common import clean_text, iso, num
from everydaywash.locale_data import money, zone
from everydaywash.models import (
    CustomerPackage,
    Invoice,
    InvoiceLine,
    Machine,
    MachineLoad,
    Order,
    OrderLine,
    OrderPhoto,
    Package,
    Partner,
    Payment,
    PaymentLink,
    Review,
)
from everydaywash.online_payments import close_stale_links, create_order_link
from everydaywash.routes import orders as O
from everydaywash.routes.customers import next_number
from everydaywash.routes.shop import MAX_PHOTO, image_type

router = APIRouter(prefix="/api/s/{slug}", tags=["orders"])


def taxes_of(o: Order, currency: str) -> dict[str, float]:
    sub = sum((ln.amount for ln in o.lines), Decimal(0))
    if not sub:
        return {}
    factor = (sub + o.surcharge - o.discount) / sub
    by: dict[Decimal, Decimal] = {}
    for ln in o.lines:
        if ln.tax_rate:
            by[ln.tax_rate] = by.get(ln.tax_rate, Decimal(0)) + ln.amount * factor
    out = {}
    for rate, base in by.items():
        r = rate / 100
        out[str(rate.normalize())] = num(money(base - base / (1 + r) if o.prices_include_tax else base * r, currency))
    return out


def order_extras(ctx: Shop, o: Order) -> dict:
    db = ctx.db
    partner = db.get(Partner, o.partner_id) if o.partner_id else None
    photos = db.execute(select(OrderPhoto.id, OrderPhoto.caption, OrderPhoto.created_at, OrderPhoto.user_name)
                        .where(OrderPhoto.order_id == o.id).order_by(OrderPhoto.id)).all()
    loads = db.execute(select(MachineLoad, Machine).join(Machine, MachineLoad.machine_id == Machine.id)
                       .where(MachineLoad.order_id == o.id).order_by(MachineLoad.started_at)).all()
    inv = db.execute(select(Invoice).join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id)
                     .where(InvoiceLine.order_id == o.id, Invoice.status != "void")).scalars().first()
    link = db.scalar(select(PaymentLink).where(PaymentLink.order_id == o.id, PaymentLink.status == "open")
                     .order_by(PaymentLink.id.desc()))
    review = db.scalar(select(Review).where(Review.order_id == o.id))
    splits = db.execute(select(Order.id, Order.number).where(Order.split_from_id == o.id)).all()
    parent = db.execute(select(Order.id, Order.number).where(Order.id == o.split_from_id)).first() if o.split_from_id else None
    pf = ctx.tenant.ticket_prefix
    return {
        "promo_code": o.promo_code, "promo_discount": num(o.promo_discount), "taxes": taxes_of(o, ctx.tenant.currency),
        "partner": {"id": partner.id, "name": partner.name} if partner else None,
        "sent_out_at": iso(o.sent_out_at), "returned_at": iso(o.returned_at),
        "split_from": {"id": parent[0], "ticket": f"{pf}{parent[1]}"} if parent else None,
        "splits": [{"id": i, "ticket": f"{pf}{n}"} for i, n in splits],
        "photos": [{"id": i, "caption": c, "at": iso(a), "user_name": u} for i, c, a, u in photos],
        "loads": [{"id": ld.id, "machine": m.code, "kind": m.kind, "cycle": ld.cycle, "started_at": iso(ld.started_at),
                   "ended_at": iso(ld.ended_at)} for ld, m in loads],
        "invoice": {"id": inv.id, "number": inv.number, "status": inv.status} if inv else None,
        "payment_link": link.url if link else None,
        "review": {"rating": review.rating, "comment": review.comment} if review else None,
        "customer_credit": num(credit_balance(db, o.customer_id)), "customer_points": points_balance(db, o.customer_id),
        "packages": [{"id": cp.id, "name": p.name, "remaining": num(cp.remaining_qty), "unit": p.quota_unit,
                      "expires_on": iso(cp.expires_on)}
                     for cp, p in db.execute(select(CustomerPackage, Package).join(Package, CustomerPackage.package_id == Package.id)
                                             .where(CustomerPackage.customer_id == o.customer_id,
                                                    CustomerPackage.remaining_qty > 0)).all()],
    }


# ---------------------------------------------------------------- photos


@router.post("/orders/{order_id}/photos")
async def add_photo(order_id: int, request: Request, ctx: Shop = Depends(need("orders.edit"))):
    """The body is the photo itself (JPEG, PNG or WebP, up to 3 MB)."""
    o = O._order(ctx, order_id)
    data = await request.body()
    if len(data) > MAX_PHOTO:
        raise HTTPException(413, "That photo is over 3 MB. Use a smaller one.")
    ct = image_type(data)
    if not ct:
        raise HTTPException(415, "Use a JPEG, PNG or WebP photo.")
    if ctx.db.scalar(select(func.count(OrderPhoto.id)).where(OrderPhoto.order_id == o.id)) >= 20:
        raise HTTPException(409, "An order can have up to 20 photos.")
    p = OrderPhoto(tenant_id=ctx.tid, order_id=o.id, content_type=ct, data=data, user_name=ctx.user.name,
                   caption=clean_text(request.query_params.get("caption"), 200, "Caption"))
    ctx.db.add(p)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "order", o.id, f"Photo added to {O.ticket(ctx, o)}", request=request)
    ctx.db.commit()
    return {"id": p.id, "caption": p.caption}


@router.get("/order-photos/{photo_id}")
def get_photo(photo_id: int, ctx: Shop = Depends(need("orders.view", "orders.own"))):
    p = ctx.db.get(OrderPhoto, photo_id)
    if not p:
        raise HTTPException(404, "No such photo.")
    O._order(ctx, p.order_id)
    return Response(p.data, media_type=p.content_type, headers={"Cache-Control": "private, max-age=3600"})


@router.delete("/order-photos/{photo_id}")
def delete_photo(photo_id: int, request: Request, ctx: Shop = Depends(need("orders.edit"))):
    p = ctx.db.get(OrderPhoto, photo_id)
    if not p:
        raise HTTPException(404, "No such photo.")
    O._order(ctx, p.order_id)
    ctx.db.delete(p)
    audit.record(ctx.db, ctx.tid, ctx.user, "delete", "order", p.order_id, "Order photo removed", request=request)
    ctx.db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- split


class SplitIn(BaseModel):
    line_ids: list[int]
    bag_count: int = 1


def reprice_stored(ctx: Shop, o: Order) -> None:
    """Work the totals out again from the order's own lines (after a split)."""
    lines = [pricing.Line(name=ln.name, unit=ln.unit, qty=ln.charged_qty, unit_price=ln.unit_price, tax_rate=ln.tax_rate)
             for ln in o.lines]
    pct = Decimal(0)
    if o.subtotal and o.surcharge:
        pct = o.surcharge / o.subtotal * 100
    t0 = pricing.compute(lines, ctx.tenant.currency, surcharge_percent=pct, prices_include_tax=o.prices_include_tax)
    t = pricing.compute(lines, ctx.tenant.currency, surcharge_percent=pct, prices_include_tax=o.prices_include_tax,
                        discount=min(o.discount, t0.gross))
    o.subtotal, o.surcharge, o.discount, o.tax, o.total = t.subtotal, t.surcharge, t.discount, t.tax, t.total
    o.promo_discount = min(o.promo_discount, o.discount)


@router.post("/orders/{order_id}/split")
def split(order_id: int, body: SplitIn, request: Request, ctx: Shop = Depends(need("orders.edit"))):
    """Move some lines to a new order, for example when part of it is ready earlier."""
    o = O._order(ctx, order_id, lock=True)
    if o.status in ("completed", "cancelled"):
        raise HTTPException(409, "This order is closed, so it can't be split.")
    O._not_invoiced(ctx, o, "it can't be split")
    moving = [ln for ln in o.lines if ln.id in set(body.line_ids)]
    if not moving or len(moving) == len(o.lines):
        raise HTTPException(422, "Pick some of the order's lines to move, but not all of them.")
    if not (1 <= body.bag_count <= 50):
        raise HTTPException(422, "Bags must be between 1 and 50.")
    new = Order(tenant_id=ctx.tid, number=next_number(ctx.db, ctx.tid, "order", O.ORDER_START), status=o.status,
                branch_id=o.branch_id, customer_id=o.customer_id, fulfilment=o.fulfilment, delivery_address=o.delivery_address,
                turnaround_id=o.turnaround_id, turnaround_name=o.turnaround_name, received_at=o.received_at, due_at=o.due_at,
                ready_at=o.ready_at, notes=o.notes, internal_notes=o.internal_notes, tax_rate=o.tax_rate,
                prices_include_tax=o.prices_include_tax, track_token=O.secrets.token_urlsafe(12), created_by=ctx.user.id,
                split_from_id=o.id, discount=0)
    ctx.db.add(new)
    ctx.db.flush()
    # the new order keeps its share of the surcharge; discounts stay on the original order
    new.subtotal = sum((ln.amount for ln in moving), Decimal(0))
    new.surcharge = money(o.surcharge * new.subtotal / o.subtotal, ctx.tenant.currency) if o.subtotal else Decimal(0)
    for i, ln in enumerate(moving):
        o.lines.remove(ln)
        ctx.db.flush()
        new.lines.append(OrderLine(tenant_id=ctx.tid, position=i, service_id=ln.service_id, name=ln.name, unit=ln.unit,
                                   qty=ln.qty, charged_qty=ln.charged_qty, unit_price=ln.unit_price, amount=ln.amount,
                                   taxable=ln.taxable, tax_rate=ln.tax_rate, is_addon=ln.is_addon, note=ln.note))
    reprice_stored(ctx, o)
    reprice_stored(ctx, new)
    if o.total < o.paid:
        raise HTTPException(409, "The customer has paid more than what would be left on this order. Refund the difference first.")
    ctx.db.flush()
    O._set_tags(ctx, new, body.bag_count, [])
    O._event(ctx, new, None, new.status, f"Split from {O.ticket(ctx, o)}")
    O._event(ctx, o, o.status, o.status, f"Lines moved to {O.ticket(ctx, new)}")
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "order", o.id, f"Order {O.ticket(ctx, o)} split into {O.ticket(ctx, new)}",
                 request=request)
    ctx.db.commit()
    close_stale_links(ctx.db, ctx.tenant, order=o)
    ctx.db.refresh(new)
    return O.order_out(ctx, new)


# ---------------------------------------------------------------- partners: send out and back


class SendOutIn(BaseModel):
    partner_id: int
    note: str | None = None


@router.post("/orders/{order_id}/send-out")
def send_out(order_id: int, body: SendOutIn, request: Request, ctx: Shop = Depends(need("orders.edit"))):
    o = O._order(ctx, order_id, lock=True)
    p = ctx.db.get(Partner, body.partner_id)
    if not p or not p.is_active:
        raise HTTPException(422, "Pick a partner from the list.")
    if o.status in ("completed", "cancelled"):
        raise HTTPException(409, "This order is closed.")
    o.partner_id, o.sent_out_at, o.returned_at = p.id, datetime.now(UTC), None
    O._event(ctx, o, o.status, o.status, f"Sent to {p.name}" + (f": {clean_text(body.note, 200, 'Note')}" if body.note else ""))
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "order", o.id, f"{O.ticket(ctx, o)} sent to {p.name}", request=request)
    ctx.db.commit()
    ctx.db.refresh(o)
    return O.order_out(ctx, o)


@router.post("/orders/{order_id}/back")
def back_in(order_id: int, request: Request, ctx: Shop = Depends(need("orders.edit"))):
    o = O._order(ctx, order_id, lock=True)
    if not o.sent_out_at or o.returned_at:
        raise HTTPException(409, "This order isn't out with a partner.")
    o.returned_at = datetime.now(UTC)
    partner = ctx.db.get(Partner, o.partner_id)
    O._event(ctx, o, o.status, o.status, f"Back from {partner.name if partner else 'partner'}")
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "order", o.id, f"{O.ticket(ctx, o)} back from partner", request=request)
    ctx.db.commit()
    ctx.db.refresh(o)
    return O.order_out(ctx, o)


# ---------------------------------------------------------------- prepaid packages


class UsePackageIn(BaseModel):
    customer_package_id: int


@router.post("/orders/{order_id}/use-package")
def use_package(order_id: int, body: UsePackageIn, request: Request, ctx: Shop = Depends(need("payments.take"))):
    """Pay for the order's lines in the package's unit (for example kg) from the customer's prepaid package."""
    o = O._order(ctx, order_id, lock=True)
    cp = ctx.db.scalar(select(CustomerPackage).where(CustomerPackage.id == body.customer_package_id).with_for_update())
    if not cp or cp.customer_id != o.customer_id:
        raise HTTPException(422, "Pick one of this customer's packages.")
    pkg = ctx.db.get(Package, cp.package_id)
    today = datetime.now(zone(ctx.tenant.timezone)).date()
    if cp.expires_on and cp.expires_on < today:
        raise HTTPException(409, "That package has expired.")
    if not pkg.quota_unit or not cp.remaining_qty or cp.remaining_qty <= 0:
        raise HTTPException(409, "That package has nothing left to use.")
    if ctx.db.scalar(select(func.count(Payment.id)).where(Payment.order_id == o.id, Payment.method == "package",
                                                          Payment.kind == "payment")):
        raise HTTPException(409, "A package has already paid for this order.")
    eligible = [ln for ln in o.lines if ln.unit == pkg.quota_unit and not ln.is_addon]
    qty = sum((ln.charged_qty for ln in eligible), Decimal(0))
    if not qty:
        raise HTTPException(409, f"Nothing on this order is charged per {pkg.quota_unit}.")
    covered = min(qty, cp.remaining_qty)
    value = sum((ln.amount for ln in eligible), Decimal(0)) * covered / qty
    if o.prices_include_tax is False:  # the package covers the tax on what it pays for too
        value = value * o.total / max(o.total - o.tax, Decimal("0.001"))
    value = min(money(value, ctx.tenant.currency), o.total - o.paid)
    if value <= 0:
        raise HTTPException(409, "Nothing is left to pay on this order.")
    cp.remaining_qty -= covered
    p = O._pay(ctx, o, "payment", value, "package", f"package:{cp.id}:{covered}", f"{num(covered)} {pkg.quota_unit} from {pkg.name}",
               internal=True)
    audit.record(ctx.db, ctx.tid, ctx.user, "payment", "order", o.id,
                 f"{num(covered)} {pkg.quota_unit} of {pkg.name} used on {O.ticket(ctx, o)} ({num(p.amount)})", request=request)
    ctx.db.commit()
    close_stale_links(ctx.db, ctx.tenant, order=o)
    ctx.db.refresh(o)
    return O.order_out(ctx, o)


@router.post("/orders/{order_id}/payments/{payment_id}/reverse")
def reverse_package(order_id: int, payment_id: int, request: Request, ctx: Shop = Depends(need("payments.refund"))):
    """Give a package payment back: the amount leaves the order and the quantity returns to the package."""
    o = O._order(ctx, order_id, lock=True)
    pay = ctx.db.get(Payment, payment_id)
    if not pay or pay.order_id != o.id or pay.method != "package" or pay.kind != "payment":
        raise HTTPException(404, "No such package payment.")
    if ctx.db.scalar(select(func.count(Payment.id)).where(Payment.order_id == o.id, Payment.method == "package",
                                                          Payment.kind == "refund", Payment.reference == pay.reference)):
        raise HTTPException(409, "That package payment was already given back.")
    _, cp_id, qty = pay.reference.split(":")
    cp = ctx.db.scalar(select(CustomerPackage).where(CustomerPackage.id == int(cp_id)).with_for_update())
    if cp:
        cp.remaining_qty = (cp.remaining_qty or 0) + Decimal(qty)
    O._pay(ctx, o, "refund", pay.amount, "package", pay.reference, "Given back to the package", internal=True)
    audit.record(ctx.db, ctx.tid, ctx.user, "refund", "order", o.id, f"Package payment given back on {O.ticket(ctx, o)}",
                 request=request)
    ctx.db.commit()
    ctx.db.refresh(o)
    return O.order_out(ctx, o)


# ---------------------------------------------------------------- online payment links


@router.post("/orders/{order_id}/payment-link")
def payment_link(order_id: int, request: Request, ctx: Shop = Depends(need("payments.take"))):
    o = O._order(ctx, order_id, lock=True)
    link = create_order_link(ctx.db, ctx.tenant, o)
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "payment_link", link.id,
                 f"Online payment link for {O.ticket(ctx, o)}: {num(link.amount)} {link.currency}", request=request)
    ctx.db.commit()
    close_stale_links(ctx.db, ctx.tenant, order=o)
    return {"url": link.url, "amount": num(link.amount)}
