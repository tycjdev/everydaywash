"""Customer messages: which events send texts or emails, their wording, the outbox, marketing campaigns
(only to customers who agreed to marketing, always with an unsubscribe link), and customer reviews."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select

from everydaywash import audit, notify
from everydaywash.auth import Shop, need
from everydaywash.common import clean_text, iso
from everydaywash.config import get_settings
from everydaywash.models import Branch, Campaign, Customer, Notification, Order, Review

router = APIRouter(prefix="/api/s/{slug}", tags=["messages"])


def channels_ready() -> dict:
    s = get_settings()
    return {"email": bool(s.smtp_url), "sms": s.sms_provider not in ("", "none")}


def _settings_out(ctx: Shop) -> dict:
    t = ctx.tenant
    return {"notify_email": t.notify_email, "notify_sms": t.notify_sms, "notify_events": list(t.notify_events or []),
            "templates": {k: notify.template_for(t, k) for k in notify.EVENTS},
            "defaults": notify.DEFAULT_TEMPLATES, "events": notify.EVENTS, "placeholders": notify.PLACEHOLDERS,
            "reminder_days": t.reminder_days, "providers": channels_ready()}


@router.get("/messages/settings")
def message_settings(ctx: Shop = Depends(need("messages.manage"))):
    return _settings_out(ctx)


class MessageSettingsIn(BaseModel):
    notify_email: bool
    notify_sms: bool
    notify_events: list[str]
    templates: dict[str, str] = {}
    reminder_days: int | None = None


@router.put("/messages/settings")
def save_message_settings(body: MessageSettingsIn, request: Request, ctx: Shop = Depends(need("messages.manage"))):
    t = ctx.tenant
    events = [e for e in body.notify_events if e in notify.EVENTS]
    templates = {}
    for k, v in (body.templates or {}).items():
        if k not in notify.EVENTS:
            continue
        text = clean_text(v, 600, f"Message for “{notify.EVENTS[k]}”")
        if not text or text == notify.DEFAULT_TEMPLATES[k]:
            continue
        try:
            notify.render(text, {})
        except (ValueError, IndexError) as e:
            raise HTTPException(422, f"The message for “{notify.EVENTS[k]}” has a stray {{ or }}.") from e
        templates[k] = text
    if body.reminder_days is not None and not 1 <= body.reminder_days <= 90:
        raise HTTPException(422, "Send the reminder after 1 to 90 days.")
    changes = audit.diff(t, {"notify_email": body.notify_email, "notify_sms": body.notify_sms, "notify_events": events,
                             "templates": templates, "reminder_days": body.reminder_days})
    if changes:
        audit.record(ctx.db, t.id, ctx.user, "update", "settings", t.id, "Customer message settings changed", changes, request)
    ctx.db.commit()
    return _settings_out(ctx)


@router.get("/messages/outbox")
def outbox(status: str = "", page: int = 1, ctx: Shop = Depends(need("messages.manage"))):
    stmt = select(Notification, Customer.name).join(Customer, Notification.customer_id == Customer.id, isouter=True).where(
        Notification.tenant_id == ctx.tid)
    if status:
        stmt = stmt.where(Notification.status == status)
    rows = ctx.db.execute(stmt.order_by(Notification.id.desc()).offset((max(page, 1) - 1) * 50).limit(50)).all()
    return [{"id": n.id, "channel": n.channel, "to": n.to, "customer_name": name, "kind": n.kind, "subject": n.subject,
             "body": n.body, "status": n.status, "error": n.error, "created_at": iso(n.created_at), "sent_at": iso(n.sent_at)}
            for n, name in rows]


class TestIn(BaseModel):
    event: str
    channel: str
    to: str


@router.post("/messages/test")
def test_message(body: TestIn, request: Request, ctx: Shop = Depends(need("messages.manage"))):
    """Send one sample of a message to the staff member's own phone or email, right away."""
    if body.event not in notify.EVENTS or body.channel not in ("sms", "email"):
        raise HTTPException(422, "Pick a message and a channel.")
    t = ctx.tenant
    sample = {"first_name": ctx.user.name.split(" ")[0], "name": ctx.user.name, "shop": t.name, "branch": "Main",
              "ticket": f"{t.ticket_prefix}1001", "due": notify.when(t, datetime.now(UTC) + timedelta(days=1)),
              "ready_date": notify.when(t, datetime.now(UTC)), "total": notify.money(t, 250), "balance": notify.money(t, 0),
              "balance_text": "", "track_url": f"{get_settings().public_url.rstrip('/')}/track/sample", "window": "tomorrow 9:00-11:00"}
    text = notify.render(notify.template_for(t, body.event), sample)
    try:
        if body.channel == "sms":
            from everydaywash.locale_data import normalize_phone
            notify.send_sms(normalize_phone(body.to, t.country) or "", text)
        else:
            from everydaywash.common import clean_email
            notify.send_email(clean_email(body.to), f"{t.name}: {notify.EVENTS[body.event]} (test)", text)
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e
    except Exception as e:
        raise HTTPException(502, f"The provider didn't accept it: {e}") from e
    audit.record(ctx.db, t.id, ctx.user, "create", "message", None, f"Test {body.channel} sent", request=request)
    ctx.db.commit()
    return {"ok": True, "text": text}


# ---------------------------------------------------------------- campaigns


def _audience(ctx: Shop, audience: str, channel: str):
    stmt = select(Customer).where(Customer.tenant_id == ctx.tid, Customer.is_active)
    if channel == "sms":
        stmt = stmt.where(Customer.marketing_sms, Customer.phone.is_not(None))
    else:
        stmt = stmt.where(Customer.marketing_email, Customer.email.is_not(None))
    if audience == "business":
        stmt = stmt.where(Customer.is_business)
    elif audience == "inactive_30":
        recent = select(Order.customer_id).where(Order.tenant_id == ctx.tid,
                                                 Order.received_at >= datetime.now(UTC) - timedelta(days=30))
        stmt = stmt.where(Customer.id.not_in(recent))
    elif audience != "all":
        raise HTTPException(422, "Pick who the campaign goes to.")
    return stmt


def campaign_out(c: Campaign) -> dict:
    return {"id": c.id, "name": c.name, "channel": c.channel, "subject": c.subject, "body": c.body, "audience": c.audience,
            "status": c.status, "recipients": c.recipients, "created_at": iso(c.created_at), "sent_at": iso(c.sent_at),
            "user_name": c.user_name}


@router.get("/campaigns")
def campaigns(ctx: Shop = Depends(need("messages.manage"))):
    return [campaign_out(c) for c in ctx.db.scalars(select(Campaign).where(Campaign.tenant_id == ctx.tid)
                                                    .order_by(Campaign.id.desc()))]


@router.get("/campaigns/audience")
def audience_size(audience: str = "all", channel: str = "sms", ctx: Shop = Depends(need("messages.manage"))):
    stmt = _audience(ctx, audience, channel)
    return {"count": ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))}


class CampaignIn(BaseModel):
    name: str
    channel: str
    subject: str | None = None
    body: str
    audience: str = "all"


def _campaign_data(ctx: Shop, body: CampaignIn) -> dict:
    if body.channel not in ("sms", "email"):
        raise HTTPException(422, "Pick text message or email.")
    _audience(ctx, body.audience, body.channel)
    return {"name": clean_text(body.name, 120, "Name", True), "channel": body.channel,
            "subject": clean_text(body.subject, 200, "Subject", body.channel == "email"),
            "body": clean_text(body.body, 1500 if body.channel == "email" else 480, "Message", True), "audience": body.audience}


@router.post("/campaigns")
def add_campaign(body: CampaignIn, request: Request, ctx: Shop = Depends(need("messages.manage"))):
    c = Campaign(tenant_id=ctx.tid, user_name=ctx.user.name, **_campaign_data(ctx, body))
    ctx.db.add(c)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "campaign", c.id, f"Campaign {c.name} drafted", request=request)
    ctx.db.commit()
    return campaign_out(c)


@router.put("/campaigns/{campaign_id}")
def edit_campaign(campaign_id: int, body: CampaignIn, ctx: Shop = Depends(need("messages.manage"))):
    c = ctx.db.get(Campaign, campaign_id)
    if not c:
        raise HTTPException(404, "No such campaign.")
    if c.status != "draft":
        raise HTTPException(409, "This campaign has gone out already.")
    for k, v in _campaign_data(ctx, body).items():
        setattr(c, k, v)
    ctx.db.commit()
    return campaign_out(c)


def unsubscribe_url(token: str) -> str:
    return f"{get_settings().public_url.rstrip('/')}/unsubscribe/{token}"


@router.post("/campaigns/{campaign_id}/send")
def send_campaign(campaign_id: int, request: Request, ctx: Shop = Depends(need("messages.manage"))):
    """Queue the campaign for every customer in its audience. The worker sends it; each message ends with an
    unsubscribe link, which is required for marketing in most countries."""
    c = ctx.db.scalar(select(Campaign).where(Campaign.id == campaign_id).with_for_update())
    if not c:
        raise HTTPException(404, "No such campaign.")
    if c.status != "draft":
        raise HTTPException(409, "This campaign has gone out already.")
    if not channels_ready()[c.channel]:
        raise HTTPException(409, "The platform has no " + ("SMS provider" if c.channel == "sms" else "email server") +
                            " set up, so nothing can be sent yet.")
    n = 0
    for cust in ctx.db.scalars(_audience(ctx, c.audience, c.channel)):
        text = notify.render(c.body, {"first_name": (cust.name or "").split(" ")[0], "name": cust.name, "shop": ctx.tenant.name})
        stop = unsubscribe_url(cust.unsubscribe_token)
        text += f"\n\nStop: {stop}" if c.channel == "sms" else f"\n\nYou get this because you agreed to news from {ctx.tenant.name}. Unsubscribe: {stop}"
        ctx.db.add(Notification(tenant_id=ctx.tid, customer_id=cust.id, channel=c.channel,
                                to=cust.phone if c.channel == "sms" else cust.email, body=text, subject=c.subject,
                                kind="campaign", campaign_id=c.id))
        n += 1
    c.status, c.recipients, c.sent_at = "sent", n, datetime.now(UTC)
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "campaign", c.id, f"Campaign {c.name} sent to {n} customers", request=request)
    ctx.db.commit()
    return campaign_out(c)


# ---------------------------------------------------------------- reviews


def review_out(r: Review, branch_name: str | None = None, ticket: str | None = None) -> dict:
    return {"id": r.id, "branch_id": r.branch_id, "branch_name": branch_name, "ticket": ticket, "rating": r.rating,
            "comment": r.comment, "author": r.author, "reply": r.reply, "replied_at": iso(r.replied_at), "status": r.status,
            "report_reason": r.report_reason, "created_at": iso(r.created_at)}


@router.get("/reviews")
def reviews(ctx: Shop = Depends(need("orders.view"))):
    rows = ctx.db.execute(select(Review, Branch.name, Order.number).join(Branch, Review.branch_id == Branch.id)
                          .join(Order, Review.order_id == Order.id).where(Review.tenant_id == ctx.tid)
                          .order_by(Review.created_at.desc()).limit(200)).all()
    avg = ctx.db.scalar(select(func.avg(Review.rating)).where(Review.tenant_id == ctx.tid, Review.status != "hidden"))
    return {"average": round(float(avg), 2) if avg else None, "count": len(rows),
            "reviews": [review_out(r, bn, f"{ctx.tenant.ticket_prefix}{num}") for r, bn, num in rows]}


class ReplyIn(BaseModel):
    reply: str | None


@router.put("/reviews/{review_id}/reply")
def reply_review(review_id: int, body: ReplyIn, request: Request, ctx: Shop = Depends(need("messages.manage"))):
    r = ctx.db.get(Review, review_id)
    if not r:
        raise HTTPException(404, "No such review.")
    r.reply = clean_text(body.reply, 1000, "Reply")
    r.replied_at = datetime.now(UTC) if r.reply else None
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "review", r.id, "Replied to a review", request=request)
    ctx.db.commit()
    return review_out(r)


class ReportIn(BaseModel):
    reason: str


@router.post("/reviews/{review_id}/report")
def report_review(review_id: int, body: ReportIn, request: Request, ctx: Shop = Depends(need("messages.manage"))):
    """A shop can't delete a review. It can ask the platform team to look at one (abuse, wrong shop, personal data)."""
    r = ctx.db.get(Review, review_id)
    if not r:
        raise HTTPException(404, "No such review.")
    if r.status == "hidden":
        raise HTTPException(409, "The platform team has already hidden this review.")
    r.status = "reported"
    r.report_reason = clean_text(body.reason, 300, "Reason", True)
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "review", r.id, "Review reported to the platform team", request=request)
    ctx.db.commit()
    return review_out(r)
