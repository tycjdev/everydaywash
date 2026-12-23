"""Online card payments with Stripe Checkout through Stripe Connect.

Each shop is paid into its own connected Stripe account (tenants.stripe_account_id, set by a platform admin),
so EverydayWash never holds shops' money. A payment link opens Stripe's own page; Stripe tells us it was paid with a
signed webhook, and only then is the payment recorded.
"""

import hashlib
import hmac
import json
import logging
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from everydaywash import audit
from everydaywash.billing_sync import live_invoice, settle_invoice
from everydaywash.config import get_settings
from everydaywash.db import SessionLocal, scope
from everydaywash.locale_data import decimals
from everydaywash.models import CreditEntry, Invoice, InvoiceLine, Order, Payment, PaymentLink, Tenant

log = logging.getLogger("everydaywash.payments")

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])
API = "https://api.stripe.com/v1/"


def available(t: Tenant) -> bool:
    return bool(get_settings().stripe_secret_key and t.stripe_account_id)


def stripe_call(path: str, data: dict, account: str) -> dict:
    """POST to Stripe's API for a connected account. Replaced in tests."""
    req = urllib.request.Request(API + path, data=urllib.parse.urlencode(data).encode(), method="POST")
    req.add_header("Authorization", f"Bearer {get_settings().stripe_secret_key}")
    req.add_header("Stripe-Account", account)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 (fixed Stripe URL)
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read())["error"]["message"]
        except Exception:
            msg = f"Stripe answered {e.code}."
        raise HTTPException(502, f"The payment provider refused: {msg}") from None
    except OSError:
        raise HTTPException(502, "The payment provider can't be reached right now. Try again in a minute.") from None


def minor(amount: Decimal, currency: str) -> int:
    return int((amount * (10 ** decimals(currency))).to_integral_value())


def _create(db: Session, t: Tenant, amount: Decimal, name: str, back_url: str, **ref) -> PaymentLink:
    if not available(t):
        raise HTTPException(409, "Online payments aren't set up for this shop yet. The platform team links the shop's Stripe account.")
    if amount <= 0:
        raise HTTPException(409, "Nothing is left to pay.")
    sess = stripe_call("checkout/sessions", {
        "mode": "payment", "line_items[0][quantity]": 1,
        "line_items[0][price_data][currency]": t.currency.lower(),
        "line_items[0][price_data][unit_amount]": minor(amount, t.currency),
        "line_items[0][price_data][product_data][name]": name,
        "success_url": back_url + "?paid=1", "cancel_url": back_url,
        "metadata[tenant_id]": t.id, **{f"metadata[{k}]": v for k, v in ref.items()},
    }, t.stripe_account_id)
    link = PaymentLink(tenant_id=t.id, provider="stripe", provider_ref=sess["id"], url=sess["url"], amount=amount,
                       currency=t.currency, **ref)
    db.add(link)
    db.flush()
    return link


def create_order_link(db: Session, t: Tenant, o: Order) -> PaymentLink:
    from everydaywash.routes.orders import track_url

    if o.status == "cancelled":
        raise HTTPException(409, "This order was cancelled.")
    balance = o.total - o.paid
    open_link = db.scalar(select(PaymentLink).where(PaymentLink.order_id == o.id, PaymentLink.status == "open",
                                                    PaymentLink.amount == balance))
    if open_link:
        return open_link
    return _create(db, t, balance, f"{t.name} · order {t.ticket_prefix}{o.number}", track_url(o.track_token), order_id=o.id)


def create_invoice_link(db: Session, t: Tenant, inv: Invoice) -> PaymentLink:
    open_link = db.scalar(select(PaymentLink).where(PaymentLink.invoice_id == inv.id, PaymentLink.status == "open",
                                                    PaymentLink.amount == inv.total - inv.paid))
    if open_link:
        return open_link
    base = get_settings().public_url.rstrip("/")
    return _create(db, t, inv.total - inv.paid, f"{t.name} · invoice {inv.number}", f"{base}/s/{t.slug}/", invoice_id=inv.id)


def close_stale_links(db: Session, t: Tenant, order: Order | None = None, invoice: Invoice | None = None) -> None:
    """Switch off card links that no longer match what is owed, so nobody pays an old amount. Runs after the change
    itself is saved: if Stripe can't be reached the order is still right, and a late payment becomes store credit."""
    what, closed = (order, "cancelled") if order is not None else (invoice, "void")
    mine = PaymentLink.order_id == what.id if order is not None else PaymentLink.invoice_id == what.id
    owed = Decimal(0) if what.status == closed else what.total - what.paid
    links = db.scalars(select(PaymentLink).where(mine, PaymentLink.status == "open", PaymentLink.amount != owed)).all()
    for link in links:
        try:
            stripe_call(f"checkout/sessions/{link.provider_ref}/expire", {}, t.stripe_account_id)
        except HTTPException as e:
            log.warning("Could not close payment link %s: %s", link.id, e.detail)
        link.status = "expired"
    if links:
        db.commit()


def verify(payload: bytes, header: str, secret: str, tolerance: int = 300) -> dict:
    """Check Stripe's signature header (t=…,v1=…) the way Stripe documents it."""
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    try:
        ts = int(parts["t"])
    except (KeyError, ValueError):
        raise HTTPException(400, "Bad signature.") from None
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    sigs = [v for k, v in (p.split("=", 1) for p in header.split(",") if "=" in p) if k == "v1"]
    if not any(hmac.compare_digest(expected, s) for s in sigs) or abs(time.time() - ts) > tolerance:
        raise HTTPException(400, "Bad signature.")
    return json.loads(payload)


def record_paid(db: Session, link: PaymentLink, reference: str) -> None:
    """Record a paid link on its order or invoice (db is scoped to the link's shop). Money that is no longer owed,
    because the customer also paid in cash or the order was cancelled, is kept as the customer's store credit."""
    link.status, link.paid_at = "paid", datetime.now(UTC)
    db.flush()
    applied, order, inv = Decimal(0), None, None
    if link.order_id:
        order = db.scalar(select(Order).where(Order.id == link.order_id).with_for_update()
                          .execution_options(populate_existing=True))
        if order.status != "cancelled":
            applied = max(min(link.amount, order.total - order.paid), Decimal(0))
        if applied > 0:
            order.paid += applied
            inv = settle_invoice(db, order)
            db.add(Payment(tenant_id=order.tenant_id, branch_id=order.branch_id, order_id=order.id,
                           customer_id=order.customer_id, kind="payment", method="online", amount=applied,
                           reference=reference[:80], user_name="Online payment", invoice_id=inv.id if inv else None))
        branch_id, customer_id = order.branch_id, order.customer_id
    else:
        from everydaywash.routes.money import apply_invoice_payment
        inv = db.scalar(select(Invoice).where(Invoice.id == link.invoice_id).with_for_update()
                        .execution_options(populate_existing=True))
        if inv.status == "open":
            applied = apply_invoice_payment(db, inv, link.amount, "online", reference[:80], None)
        customer_id = inv.customer_id
        branch_id = db.scalar(select(Order.branch_id).join(InvoiceLine, InvoiceLine.order_id == Order.id)
                              .where(InvoiceLine.invoice_id == inv.id).limit(1))
    extra = link.amount - applied
    if extra > 0:
        db.add(Payment(tenant_id=link.tenant_id, branch_id=branch_id, customer_id=customer_id, kind="payment", method="online",
                       amount=extra, reference=reference[:80], user_name="Online payment",
                       note="Paid online but no longer owed, kept as store credit"))
        db.add(CreditEntry(tenant_id=link.tenant_id, customer_id=customer_id, change=extra, reason="online",
                           order_id=link.order_id))
    audit.record(db, link.tenant_id, None, "payment", "payment_link", link.id, f"Paid online: {link.amount} {link.currency}"
                 + (f"; {extra} was no longer owed and became store credit" if extra > 0 else ""))


@router.post("/stripe")
async def stripe_webhook(request: Request):
    secret = get_settings().stripe_webhook_secret
    if not secret:
        raise HTTPException(404, "Not found")
    event = verify(await request.body(), request.headers.get("stripe-signature", ""), secret)
    if event.get("type") not in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
        return {"ok": True}
    obj = event.get("data", {}).get("object", {})
    if obj.get("payment_status") != "paid":
        return {"ok": True}
    with SessionLocal() as db:
        scope(db, all_tenants=True)
        link = db.scalar(select(PaymentLink).where(PaymentLink.provider_ref == obj.get("id")))
        if not link or link.status == "paid":
            return {"ok": True}
        scope(db, link.tenant_id)
        # the same order everyone locks in: invoice, order, then the link
        if link.order_id:
            live_invoice(db, link.order_id, lock=True)
            db.execute(select(Order.id).where(Order.id == link.order_id).with_for_update())
        else:
            db.execute(select(Invoice.id).where(Invoice.id == link.invoice_id).with_for_update())
        link = db.scalar(select(PaymentLink).where(PaymentLink.id == link.id).with_for_update()
                         .execution_options(populate_existing=True))
        if link.status != "paid":
            record_paid(db, link, obj.get("payment_intent") or obj.get("id"))
            db.commit()
    return {"ok": True}
