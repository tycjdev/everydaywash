"""Shops paying the platform: plans, free trials, subscriptions and what happens when a shop stops paying.

Money goes through Paddle, which shows its own checkout, handles sales tax, and sends receipts. EverydayWash never
sees a card. A plan is switched on only by what Paddle itself says: a signed webhook, or an answer from its API.

Which shop a subscription belongs to comes from our own record of the checkout we started (plan_checkouts), never
from data the browser sent.

EVERYDAYWASH_BILLING picks the mode:
    off       plans and limits work, payment is arranged with the platform team (the admin records "paid up to")
    test      a pretend checkout inside the app, for trying things out: no card, no money, no Paddle account
    sandbox   Paddle's sandbox, with Paddle's test cards
    live      real payments
"""

import hashlib
import hmac
import json
import logging
import secrets
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from everydaywash import audit
from everydaywash.auth import Shop, need
from everydaywash.common import iso, num
from everydaywash.config import get_settings
from everydaywash.db import SessionLocal, scope
from everydaywash.locale_data import decimals
from everydaywash.models import Branch, Plan, PlanCheckout, Subscription, Tenant, User

log = logging.getLogger("everydaywash.billing")
router = APIRouter(tags=["billing"])

GRACE_DAYS = 7  # after a trial or paid period ends, before new orders pause
LIVE = ("active", "trialing", "past_due")


# ---------------------------------------------------------------- where a shop stands


def plan_out(pl: Plan) -> dict:
    return {"id": pl.id, "name": pl.name, "price": num(pl.price), "currency": pl.currency, "interval": pl.interval,
            "max_branches": pl.max_branches, "max_staff": pl.max_staff, "trial_days": pl.trial_days,
            "is_default": pl.is_default, "is_active": pl.is_active}


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=UTC)


def _when(v: str | None) -> datetime | None:
    return _aware(datetime.fromisoformat(v.replace("Z", "+00:00"))) if v else None


def subscription_of(db: Session, tenant_id: int, lock: bool = False) -> Subscription | None:
    stmt = select(Subscription).where(Subscription.tenant_id == tenant_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return db.scalar(stmt)


def billing(db: Session, t: Tenant) -> dict:
    """free, trial, paid, past_due (Paddle is retrying the card) or overdue. Overdue shops keep everything they have;
    GRACE_DAYS later they can't take new orders until they pay or move to a free plan."""
    pl = db.get(Plan, t.plan_id) if t.plan_id else None
    sub = subscription_of(db, t.id)
    now = datetime.now(UTC)
    trial = _aware(t.trial_ends_at)
    paid_end = datetime(t.paid_until.year, t.paid_until.month, t.paid_until.day, 23, 59, tzinfo=UTC) if t.paid_until else None
    ended = _aware(sub.ended_at) if sub and sub.status not in LIVE else None
    pauses_on, days_left = None, None
    if sub and sub.status in LIVE:
        state = "past_due" if sub.status == "past_due" else "paid"
        end = _aware(sub.current_period_end)
        days_left = max(0, (end - now).days) if end else None
    elif not pl or pl.price == 0:
        state = "free"
    elif paid_end and paid_end >= now:
        state, days_left = "paid", max(0, (t.paid_until - now.date()).days)
    elif trial and trial >= now:
        state, days_left = "trial", max(0, (trial - now).days)
    else:
        state = "overdue"
        since = max((d for d in (trial, paid_end, ended) if d), default=None)
        pauses_on = since + timedelta(days=GRACE_DAYS) if since else None
    return {"plan": plan_out(pl) if pl else None, "state": state, "trial_ends_at": iso(trial),
            "paid_until": t.paid_until.isoformat() if t.paid_until else None, "days_left": days_left,
            "pauses_on": iso(pauses_on), "orders_paused": bool(pauses_on and pauses_on <= now),
            "subscription": {"status": sub.status, "renews_at": None if sub.cancel_at else iso(_aware(sub.current_period_end)),
                             "ends_at": iso(_aware(sub.cancel_at))} if sub and sub.status in LIVE else None}


def require_open(ctx: Shop) -> None:
    """Refuse a new order once a shop is well past due. Everything already taken in can still be finished."""
    if billing(ctx.db, ctx.tenant)["orders_paused"]:
        raise HTTPException(402, "New orders are paused because this shop's plan isn't paid. The owner can fix it under "
                                 "Billing. Orders you already have can still be finished.")


def usage(db: Session, tenant_id: int) -> dict:
    return {"branches": db.scalar(select(func.count(Branch.id)).where(Branch.tenant_id == tenant_id, Branch.is_active)),
            "staff": db.scalar(select(func.count(User.id)).where(User.tenant_id == tenant_id, User.is_active))}


def check_fits(db: Session, tenant_id: int, pl: Plan) -> None:
    have = usage(db, tenant_id)
    for key, limit, one, many in (("branches", pl.max_branches, "branch", "branches"),
                                  ("staff", pl.max_staff, "staff account", "staff accounts")):
        if limit is not None and have[key] > limit:
            raise HTTPException(409, f"{pl.name} includes {limit} {one if limit == 1 else many} and you have {have[key]}. "
                                     "Turn some off first, or pick a bigger plan.")


def start_trial(db: Session, t: Tenant, plan_id: int | None = None) -> None:
    pl = db.scalar(select(Plan).where(Plan.id == plan_id, Plan.is_active)) if plan_id else None
    pl = pl or db.scalar(select(Plan).where(Plan.is_default, Plan.is_active))
    if pl:
        t.plan_id = pl.id
        t.trial_ends_at = datetime.now(UTC) + timedelta(days=pl.trial_days) if pl.price > 0 else None


# ---------------------------------------------------------------- Paddle


def mode() -> str:
    m = get_settings().billing.lower()
    return m if m in ("test", "sandbox", "live") else "off"


def paddle_call(method: str, path: str, body: dict | None = None) -> dict:
    """One call to Paddle's API; returns its `data`. Replaced in tests."""
    s = get_settings()
    base = "https://api.paddle.com" if mode() == "live" else "https://sandbox-api.paddle.com"
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, method=method)
    req.add_header("Authorization", f"Bearer {s.paddle_api_key}")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 (fixed Paddle URLs)
            return json.loads(r.read())["data"]
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read())["error"]
            code, detail = err.get("code"), err.get("detail")
        except Exception:
            code, detail = None, f"status {e.code}"
        log.warning("Paddle refused %s %s: %s %s", method, path, code, detail)
        raise HTTPException(502, f"Paddle refused that: {detail}") from None
    except OSError:
        raise HTTPException(502, "Paddle can't be reached right now. Try again in a minute.") from None


def verify(payload: bytes, header: str, secret: str, tolerance: int = 300) -> dict:
    """Paddle-Signature is `ts=…;h1=…`: an HMAC-SHA256 of `ts:body` made with the webhook's secret."""
    pairs = [p.split("=", 1) for p in header.split(";") if "=" in p]
    ts = next((v for k, v in pairs if k == "ts"), "")
    want = hmac.new(secret.encode(), ts.encode() + b":" + payload, hashlib.sha256).hexdigest()
    if not ts.isdigit() or abs(time.time() - int(ts)) > tolerance or not any(
            k == "h1" and hmac.compare_digest(want.encode(), v.encode()) for k, v in pairs):
        raise HTTPException(401, "Bad signature.")
    return json.loads(payload)


def apply_subscription(db: Session, tenant_id: int, data: dict, occurred: datetime | None = None, plan: Plan | None = None) -> None:
    """Bring our copy in line with what Paddle says. Safe to repeat, and an older message never undoes a newer one."""
    db.execute(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update())
    t = db.get(Tenant, tenant_id)
    sub = subscription_of(db, tenant_id, lock=True)
    at = _when(data.get("updated_at")) or occurred or datetime.now(UTC)
    status = data["status"]
    if sub and sub.paddle_id != data["id"]:
        if status not in LIVE:
            return  # news about an older subscription this shop has since replaced
        if sub.status in LIVE:
            log.warning("Shop %s has two live subscriptions: %s and %s", t.slug, sub.paddle_id, data["id"])
    elif sub and _aware(sub.changed_at) > at:
        return
    items = data.get("items") or []
    price = items[0].get("price", {}).get("id") if items else None
    plan = plan or (db.scalar(select(Plan).where(Plan.paddle_price_id == price)) if price else None)
    if not plan and price:
        log.warning("No plan has the Paddle price %s (shop %s)", price, t.slug)
    before = (sub.status, sub.plan_id, bool(sub.cancel_at)) if sub else None
    if not sub:
        sub = Subscription(tenant_id=tenant_id)
        db.add(sub)
    change = data.get("scheduled_change") or {}
    sub.paddle_id, sub.status, sub.changed_at = data["id"], status, at
    sub.customer_id = data.get("customer_id") or sub.customer_id
    if period := data.get("current_billing_period"):
        sub.current_period_end = _when(period.get("ends_at"))
    sub.cancel_at = _when(change.get("effective_at")) if change.get("action") in ("cancel", "pause") else None
    sub.ended_at = None if status in LIVE else (_when(data.get("canceled_at") or data.get("paused_at")) or at)
    if plan:
        sub.plan_id = plan.id
        if status in LIVE:
            t.plan_id = plan.id
    db.flush()
    if before != (sub.status, sub.plan_id, bool(sub.cancel_at)):
        name = plan.name if plan else "plan"
        words = {"active": f"{name} subscription active", "trialing": f"{name} subscription active", "past_due": "Subscription payment failed; retrying the card",
                 "paused": "Subscription paused", "canceled": "Subscription ended"}[status]
        if sub.cancel_at:
            words += f", ends {sub.cancel_at:%Y-%m-%d}"
        audit.record(db, tenant_id, None, "update", "billing", sub.id, words)


@router.post("/api/webhooks/paddle")
async def paddle_webhook(request: Request):
    secret = get_settings().paddle_webhook_secret
    if not secret or mode() not in ("sandbox", "live"):
        raise HTTPException(404, "Not found")
    event = verify(await request.body(), request.headers.get("paddle-signature", ""), secret)
    return await run_in_threadpool(_take_event, event)


def _take_event(event: dict) -> dict:
    kind, data = event.get("event_type", ""), event.get("data") or {}
    if not (kind.startswith("subscription.") or kind == "transaction.completed"):
        return {"ok": True}
    with SessionLocal() as db:
        scope(db, all_tenants=True)
        txn = data.get("id") if kind == "transaction.completed" else data.get("transaction_id")
        started = db.scalar(select(PlanCheckout).where(PlanCheckout.transaction_id == txn)) if txn else None
        sub_id = data.get("subscription_id") if kind == "transaction.completed" else data.get("id")
        if started and sub_id and started.subscription_id != sub_id:
            # The first message that ties a subscription to a shop. Messages can arrive out of order, so ones we
            # couldn't match before may be missing: ask Paddle how the subscription stands now. If that fails, the
            # error makes Paddle send this message again.
            tenant_id = started.tenant_id
            fresh = paddle_call("GET", f"/subscriptions/{sub_id}")
            started.subscription_id = sub_id
            apply_subscription(db, tenant_id, fresh)
            db.commit()
            return {"ok": True}
        if kind == "transaction.completed" or not sub_id:
            return {"ok": True}
        tenant_id = db.scalar(select(PlanCheckout.tenant_id).where(PlanCheckout.subscription_id == sub_id))
        if not tenant_id:
            return {"ok": True}  # another product on the same Paddle account
        apply_subscription(db, tenant_id, data, _when(event.get("occurred_at")))
        db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- the owner's billing page

owner = need("settings.edit")


class PlanPick(BaseModel):
    plan_id: int


def _overview(ctx: Shop) -> dict:
    s, m = get_settings(), mode()
    plans = ctx.db.scalars(select(Plan).where(Plan.is_active).order_by(Plan.price, Plan.id)).all()
    return billing(ctx.db, ctx.tenant) | {
        "email_verified": bool(ctx.tenant.email_verified_at), "usage": usage(ctx.db, ctx.tid), "mode": m,
        "plans": [plan_out(pl) | {"can_pay": pl.price > 0 and (m == "test" or (m != "off" and bool(pl.paddle_price_id)))} for pl in plans],
        "client_token": s.paddle_client_token if m in ("sandbox", "live") else None}


def _plan(ctx: Shop, plan_id: int, paid: bool | None = None) -> Plan:
    pl = ctx.db.scalar(select(Plan).where(Plan.id == plan_id, Plan.is_active))
    if not pl:
        raise HTTPException(404, "That plan isn't offered any more.")
    if paid and pl.price <= 0:
        raise HTTPException(409, f"{pl.name} is free, there is nothing to pay.")
    check_fits(ctx.db, ctx.tid, pl)
    return pl


def _live(ctx: Shop) -> Subscription:
    sub = subscription_of(ctx.db, ctx.tid, lock=True)
    if not sub or sub.status not in LIVE:
        raise HTTPException(409, "This shop has no active subscription.")
    return sub


@router.get("/api/s/{slug}/billing")
def shop_billing(ctx: Shop = Depends(owner)):
    return _overview(ctx)


@router.put("/api/s/{slug}/billing/plan")
def pick_plan(body: PlanPick, request: Request, ctx: Shop = Depends(owner)):
    """Change plan without paying: to a free plan, or between plans during the trial (which keeps its end date)."""
    sub = subscription_of(ctx.db, ctx.tid, lock=True)
    if sub and sub.status in LIVE:
        raise HTTPException(409, "You have a subscription. Change or cancel it instead.")
    pl = _plan(ctx, body.plan_id)
    t = ctx.tenant
    if pl.price > 0 and t.trial_ends_at is None:
        t.trial_ends_at = datetime.now(UTC) + timedelta(days=pl.trial_days)  # a shop's one free trial
    ended = t.trial_ends_at is None or _aware(t.trial_ends_at) < datetime.now(UTC)
    if pl.price > 0 and ended:
        raise HTTPException(402, "Your free trial is over. Subscribe to use this plan.")
    changes = audit.diff(t, {"plan_id": pl.id})
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "billing", t.id, f"Plan changed to {pl.name}", changes, request)
    ctx.db.commit()
    return _overview(ctx)


@router.post("/api/s/{slug}/billing/checkout")
def checkout(body: PlanPick, ctx: Shop = Depends(owner)):
    m = mode()
    if m == "off":
        raise HTTPException(409, "Online payment isn't set up here. Contact the platform team to pay.")
    pl = _plan(ctx, body.plan_id, paid=True)
    sub = subscription_of(ctx.db, ctx.tid)
    if sub and sub.status in LIVE:
        raise HTTPException(409, "You already have a subscription. Change its plan instead.")
    if m == "test":
        txn = "txn_test_" + secrets.token_hex(8)
    else:
        if not pl.paddle_price_id:
            raise HTTPException(409, f"{pl.name} can't be paid online yet. Contact the platform team.")
        txn = paddle_call("POST", "/transactions", {"items": [{"price_id": pl.paddle_price_id, "quantity": 1}],
                                                    "custom_data": {"shop": ctx.tenant.slug}})["id"]
    ctx.db.add(PlanCheckout(tenant_id=ctx.tid, plan_id=pl.id, transaction_id=txn))
    ctx.db.commit()
    return {"transaction_id": txn, "email": ctx.user.email, "mode": m}


class Confirm(BaseModel):
    transaction_id: str


@router.post("/api/s/{slug}/billing/confirm")
def confirm(body: Confirm, ctx: Shop = Depends(owner)):
    """After checkout, ask Paddle straight away instead of waiting for its webhook. Paddle decides, not the browser."""
    row = ctx.db.scalar(select(PlanCheckout).where(PlanCheckout.transaction_id == body.transaction_id, PlanCheckout.tenant_id == ctx.tid))
    if not row:
        raise HTTPException(404, "That checkout isn't from this shop.")
    m = mode()
    if m == "test":
        if not row.subscription_id:
            row.subscription_id = "sub_test_" + secrets.token_hex(8)
            now = datetime.now(UTC)
            pl = ctx.db.get(Plan, row.plan_id)
            apply_subscription(ctx.db, ctx.tid, {
                "id": row.subscription_id, "status": "active", "customer_id": "ctm_test",
                "current_billing_period": {"ends_at": (now + timedelta(days=365 if pl.interval == "year" else 30)).isoformat()}}, now, pl)
    elif m != "off":
        txn = paddle_call("GET", f"/transactions/{row.transaction_id}")
        if txn.get("subscription_id") and txn.get("status") in ("paid", "completed"):
            row.subscription_id = txn["subscription_id"]
            apply_subscription(ctx.db, ctx.tid, paddle_call("GET", f"/subscriptions/{row.subscription_id}"))
    ctx.db.commit()
    return _overview(ctx)


def _change_body(old: Plan | None, new: Plan) -> dict:
    # An upgrade is paid for now; after a downgrade the unused part comes off the next bill.
    up = not old or new.price >= old.price
    return {"items": [{"price_id": new.paddle_price_id, "quantity": 1}],
            "proration_billing_mode": "prorated_immediately" if up else "prorated_next_billing_period"}


def _changeable(ctx: Shop, plan_id: int) -> tuple[Subscription, Plan | None, Plan]:
    new = _plan(ctx, plan_id, paid=True)
    sub = _live(ctx)
    if sub.status == "past_due":
        raise HTTPException(409, "Your last payment didn't go through. Update your card first.")
    if sub.cancel_at:
        raise HTTPException(409, "This subscription is set to end. Keep it first, then change the plan.")
    if sub.plan_id == new.id:
        raise HTTPException(409, f"You're already on {new.name}.")
    if mode() in ("sandbox", "live") and not new.paddle_price_id:
        raise HTTPException(409, f"{new.name} can't be paid online yet. Contact the platform team.")
    if mode() == "off":
        raise HTTPException(409, "Online payment isn't set up here. Contact the platform team.")
    return sub, ctx.db.get(Plan, sub.plan_id) if sub.plan_id else None, new


@router.post("/api/s/{slug}/billing/change/preview")
def preview_change(body: PlanPick, ctx: Shop = Depends(owner)):
    sub, old, new = _changeable(ctx, body.plan_id)
    if mode() == "test":
        left = max(0, (_aware(sub.current_period_end) - datetime.now(UTC)).days + 1)
        share = Decimal(min(left, 30)) / 30
        due = max(Decimal(0), (new.price - (old.price if old else 0)) * share)
        return {"due_now": num(round(due, 2)), "currency": new.currency}
    data = paddle_call("PATCH", f"/subscriptions/{sub.paddle_id}/preview", _change_body(old, new))
    totals = ((data.get("immediate_transaction") or {}).get("details") or {}).get("totals") or {}
    cur = totals.get("currency_code") or data.get("currency_code") or new.currency
    return {"due_now": num(Decimal(totals.get("grand_total") or 0) / (10 ** decimals(cur))), "currency": cur}


@router.post("/api/s/{slug}/billing/change")
def change(body: PlanPick, ctx: Shop = Depends(owner)):
    sub, old, new = _changeable(ctx, body.plan_id)
    if mode() == "test":
        apply_subscription(ctx.db, ctx.tid, {"id": sub.paddle_id, "status": "active"}, None, new)
    else:
        apply_subscription(ctx.db, ctx.tid, paddle_call("PATCH", f"/subscriptions/{sub.paddle_id}", _change_body(old, new)), None, new)
    ctx.db.commit()
    return _overview(ctx)


@router.post("/api/s/{slug}/billing/cancel")
def cancel(ctx: Shop = Depends(owner)):
    """Stop renewing. The shop keeps its plan until the end of what it has paid for."""
    sub = _live(ctx)
    if not sub.cancel_at:
        if mode() == "test":
            data = {"id": sub.paddle_id, "status": sub.status,
                    "scheduled_change": {"action": "cancel", "effective_at": _aware(sub.current_period_end).isoformat()}}
        else:
            data = paddle_call("POST", f"/subscriptions/{sub.paddle_id}/cancel", {"effective_from": "next_billing_period"})
        apply_subscription(ctx.db, ctx.tid, data, None, ctx.db.get(Plan, sub.plan_id) if sub.plan_id else None)
        ctx.db.commit()
    return _overview(ctx)


@router.post("/api/s/{slug}/billing/keep")
def keep(ctx: Shop = Depends(owner)):
    """Change of heart: remove a cancellation that hasn't happened yet."""
    sub = _live(ctx)
    if sub.cancel_at:
        data = {"id": sub.paddle_id, "status": sub.status} if mode() == "test" else paddle_call(
            "PATCH", f"/subscriptions/{sub.paddle_id}", {"scheduled_change": None})
        apply_subscription(ctx.db, ctx.tid, data, None, ctx.db.get(Plan, sub.plan_id) if sub.plan_id else None)
        ctx.db.commit()
    return _overview(ctx)


@router.post("/api/s/{slug}/billing/portal")
def portal(ctx: Shop = Depends(owner)):
    """Paddle's own page for receipts and changing the card."""
    sub = subscription_of(ctx.db, ctx.tid)
    if not sub or not sub.customer_id:
        raise HTTPException(409, "There are no payments yet.")
    if mode() not in ("sandbox", "live"):
        raise HTTPException(409, "Receipts and cards live at Paddle, so there's nothing to open in test mode.")
    data = paddle_call("POST", f"/customers/{sub.customer_id}/portal-sessions", {"subscription_ids": [sub.paddle_id]})
    return {"url": data["urls"]["general"]["overview"]}


# ---------------------------------------------------------------- reminders, from the worker


def remind_owner(db: Session, t: Tenant) -> bool:
    """Email the owner once when the trial is about to end, and once when payment is due."""
    from everydaywash.routes.account import _base, _mail

    b = billing(db, t)
    link = f"{_base()}/s/{t.slug}/#/billing"
    if b["state"] == "trial" and b["days_left"] <= 3:
        key, subject = f"trial:{b['trial_ends_at'][:10]}", f"Your {b['plan']['name']} trial for {t.name} ends on {b['trial_ends_at'][:10]}"
        text = "To keep going, subscribe or move to a free plan. Nothing is charged unless you subscribe."
    elif b["state"] in ("overdue", "past_due"):
        key, subject = f"{b['state']}:{(b['pauses_on'] or '')[:10]}", f"Payment is due for {t.name}"
        text = ("Your last payment didn't go through. Please update your card." if b["state"] == "past_due" else
                f"Your plan isn't paid. From {(b['pauses_on'] or '')[:10] or 'soon'} you won't be able to take new orders until you "
                "subscribe or move to a free plan. Your orders, customers and records stay as they are.")
    else:
        return False
    if t.billing_notice == key:
        return False
    to = db.scalars(select(User.email).where(User.tenant_id == t.id, User.role == "owner", User.is_active)).all()
    t.billing_notice = key
    db.commit()
    for email in to:
        _mail(email, subject, f"Hi,\n\n{text}\n\n{link}\n")
    return True
