"""Online card payments with Stripe Checkout through Stripe Connect.

Each shop is paid into its own connected Stripe account (tenants.stripe_account_id, set by a platform admin),
so Foldwell never holds shops' money. A payment link opens Stripe's own page; Stripe tells us it was paid with a
signed webhook, and only then is the payment recorded.
"""

import hashlib
import hmac
import json
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from foldwell import audit
from foldwell.config import get_settings
from foldwell.db import SessionLocal, scope
from foldwell.locale_data import decimals
from foldwell.models import Invoice, Order, Payment, PaymentLink, Tenant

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
    from foldwell.routes.orders import track_url

    if o.status == "cancelled":
        raise HTTPException(409, "This order was cancelled.")
    balance = o.total - o.paid
    open_link = db.scalar(select(PaymentLink).where(PaymentLink.order_id == o.id, PaymentLink.status == "open",
                                                    PaymentLink.amount == balance))
    if open_link:
        return open_link
    return _create(db, t, balance, f"{t.name} · order {t.ticket_prefix}{o.number}", track_url(o.track_token), order_id=o.id)


def create_invoice_link(db: Session, t: Tenant, inv: Invoice) -> PaymentLink:
    base = get_settings().public_url.rstrip("/")
    return _create(db, t, inv.total - inv.paid, f"{t.name} · invoice {inv.number}", f"{base}/s/{t.slug}/", invoice_id=inv.id)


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
    """Record a paid link as payments on its order or invoice (db is scoped to the link's shop)."""
    link.status, link.paid_at = "paid", datetime.now(UTC)
    if link.order_id:
        o = db.scalar(select(Order).where(Order.id == link.order_id).with_for_update())
        amount = min(link.amount, o.total - o.paid)
        if amount > 0:
            db.add(Payment(tenant_id=o.tenant_id, branch_id=o.branch_id, order_id=o.id, customer_id=o.customer_id, kind="payment",
                           method="online", amount=amount, reference=reference[:80], user_name="Online payment"))
            o.paid += amount
    elif link.invoice_id:
        from foldwell.routes.money import apply_invoice_payment
        inv = db.scalar(select(Invoice).where(Invoice.id == link.invoice_id).with_for_update())
        apply_invoice_payment(db, inv, link.amount, "online", reference[:80], None)
    audit.record(db, link.tenant_id, None, "payment", "payment_link", link.id, f"Paid online: {link.amount} {link.currency}")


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
        link = db.scalar(select(PaymentLink).where(PaymentLink.id == link.id).with_for_update())
        if link.status != "paid":
            record_paid(db, link, obj.get("payment_intent") or obj.get("id"))
            db.commit()
    return {"ok": True}
