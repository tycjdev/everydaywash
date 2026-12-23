"""Customer messages and system email.

Messages go into the notifications outbox first and a worker sends them, so a slow SMS provider never holds up
the counter. Nothing is sent unless the platform has a provider set up (EVERYDAYWASH_SMTP_URL, EVERYDAYWASH_SMS_PROVIDER)
and the shop has switched the channel and the event on. Customers can opt out per channel.
"""

import base64
import json
import logging
import smtplib
import ssl
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import UTC, datetime
from email.message import EmailMessage

from babel.dates import format_skeleton, format_time
from babel.numbers import format_currency
from sqlalchemy import select
from sqlalchemy.orm import Session

from everydaywash.config import get_settings
from everydaywash.locale_data import zone
from everydaywash.models import Customer, Notification, Order, Tenant

log = logging.getLogger("everydaywash.notify")

EVENTS = {
    "received": "Order received",
    "ready": "Ready for pickup",
    "out_for_delivery": "Out for delivery",
    "completed": "Completed (asks for a review)",
    "reminder": "Reminder when an order waits too long",
    "booking": "Pickup booking confirmed",
}
DEFAULT_TEMPLATES = {
    "received": "Hi {first_name}, {shop} has your laundry. Ticket {ticket}, ready {due}. Track it: {track_url}",
    "ready": "Hi {first_name}, your laundry ({ticket}) is ready at {branch}.{balance_text} Track it: {track_url}",
    "out_for_delivery": "Hi {first_name}, your laundry ({ticket}) is on its way to you.",
    "completed": "Thank you {first_name}! Order {ticket} is complete. Tell us how we did: {track_url}",
    "reminder": "Hi {first_name}, your laundry ({ticket}) has been ready since {ready_date}. Please collect it at {branch}.",
    "booking": "Hi {first_name}, {shop} will pick up your laundry {window}.",
}
PLACEHOLDERS = ["first_name", "name", "shop", "branch", "ticket", "due", "ready_date", "total", "balance", "balance_text",
                "track_url", "window"]

# test hooks: with the "memory" provider, sent messages land here instead of leaving the server
SENT: list[dict] = []


def _loc(t: Tenant) -> str:
    return (t.locale or "en").replace("-", "_")


def when(t: Tenant, dt: datetime | None, tz: str | None = None) -> str:
    if not dt:
        return ""
    try:
        z = zone(tz or t.timezone)
        local = dt.astimezone(z)
        return f"{format_skeleton('MMMEd', local, locale=_loc(t))} {format_time(local, 'short', tzinfo=z, locale=_loc(t))}"
    except Exception:
        return dt.astimezone(zone(tz or t.timezone)).strftime("%Y-%m-%d %H:%M")


def money(t: Tenant, v) -> str:
    try:
        return format_currency(v, t.currency, locale=_loc(t))
    except Exception:
        return f"{v} {t.currency}"


def render(template: str, values: dict) -> str:
    return template.format_map(defaultdict(str, values)).strip()


def order_values(t: Tenant, o: Order) -> dict:
    from everydaywash.routes.orders import track_url

    balance = o.total - o.paid
    return {
        "first_name": (o.customer.name or "").split(" ")[0], "name": o.customer.name, "shop": t.name,
        "branch": o.branch.name, "ticket": f"{t.ticket_prefix}{o.number}", "due": when(t, o.due_at, o.branch.timezone),
        "ready_date": when(t, o.ready_at, o.branch.timezone), "total": money(t, o.total), "balance": money(t, balance),
        "balance_text": f" Still to pay: {money(t, balance)}." if balance > 0 else "", "track_url": track_url(o.track_token),
    }


def template_for(t: Tenant, event: str) -> str:
    return (t.templates or {}).get(event) or DEFAULT_TEMPLATES[event]


def queue(db: Session, t: Tenant, customer: Customer | None, event: str, values: dict, order: Order | None = None) -> int:
    """Put a message in the outbox for every channel the shop and the customer allow. Returns how many."""
    if event not in (t.notify_events or []) or customer is None:
        return 0
    body = render(template_for(t, event), values)
    n = 0
    if t.notify_sms and customer.notify_sms and customer.phone:
        db.add(Notification(tenant_id=t.id, customer_id=customer.id, order_id=order.id if order else None, channel="sms",
                            to=customer.phone, body=body, kind=event))
        n += 1
    if t.notify_email and customer.notify_email and customer.email:
        db.add(Notification(tenant_id=t.id, customer_id=customer.id, order_id=order.id if order else None, channel="email",
                            to=customer.email, body=body, kind=event, subject=f"{t.name}: {EVENTS[event]}"))
        n += 1
    return n


def queue_order(db: Session, t: Tenant, o: Order, event: str) -> int:
    return queue(db, t, o.customer, event, order_values(t, o), o)


# ---------------------------------------------------------------- senders


def send_email(to: str, subject: str, body: str, reply_to: str | None = None) -> None:
    s = get_settings()
    url = s.smtp_url
    if not url:
        raise RuntimeError("No email server is set up (EVERYDAYWASH_SMTP_URL).")
    if url == "memory://":
        SENT.append({"channel": "email", "to": to, "subject": subject, "body": body})
        return
    if url == "log://":
        log.info("email to %s: %s\n%s", to, subject, body)
        return
    u = urllib.parse.urlparse(url)
    msg = EmailMessage()
    msg["From"] = s.mail_from
    msg["To"] = to
    msg["Subject"] = subject
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)
    ctx = ssl.create_default_context()
    if u.scheme == "smtps":
        server = smtplib.SMTP_SSL(u.hostname, u.port or 465, context=ctx, timeout=20)
    else:
        server = smtplib.SMTP(u.hostname, u.port or 587, timeout=20)
        server.starttls(context=ctx)
    with server:
        if u.username:
            server.login(urllib.parse.unquote(u.username), urllib.parse.unquote(u.password or ""))
        server.send_message(msg)


def send_sms(to: str, body: str) -> None:
    s = get_settings()
    p = s.sms_provider
    if p in ("", "none"):
        raise RuntimeError("No SMS provider is set up (EVERYDAYWASH_SMS_PROVIDER).")
    if p == "memory":
        SENT.append({"channel": "sms", "to": to, "body": body})
        return
    if p == "log":
        log.info("sms to %s: %s", to, body)
        return
    if p == "twilio":
        data = urllib.parse.urlencode({"To": to, "From": s.sms_from, "Body": body}).encode()
        req = urllib.request.Request(f"https://api.twilio.com/2010-04-01/Accounts/{s.twilio_account_sid}/Messages.json",
                                     data=data, method="POST")
        auth = base64.b64encode(f"{s.twilio_account_sid}:{s.twilio_auth_token}".encode()).decode()
        req.add_header("Authorization", f"Basic {auth}")
    elif p == "webhook":
        req = urllib.request.Request(s.sms_webhook_url, data=json.dumps({"to": to, "from": s.sms_from, "body": body}).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
        if s.sms_webhook_token:
            req.add_header("Authorization", f"Bearer {s.sms_webhook_token}")
    else:
        raise RuntimeError(f"Unknown SMS provider {p!r}.")
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 (fixed provider URLs)
        if r.status >= 300:
            raise RuntimeError(f"SMS provider answered {r.status}.")


def send_pending(db: Session, limit: int = 200) -> dict:
    """Send queued messages (platform scope: every shop). Failed sends are retried up to 3 times."""
    rows = db.scalars(select(Notification).where(Notification.status == "queued").order_by(Notification.id)
                      .limit(limit).with_for_update(skip_locked=True)).all()
    done = {"sent": 0, "failed": 0, "skipped": 0}
    for n in rows:
        try:
            if n.channel == "sms":
                send_sms(n.to, n.body)
            else:
                t = db.get(Tenant, n.tenant_id)
                send_email(n.to, n.subject or t.name, n.body, reply_to=t.contact_email)
            n.status, n.sent_at, n.error = "sent", datetime.now(UTC), None
            done["sent"] += 1
        except RuntimeError as e:  # not set up: nothing to retry
            n.status, n.error = "skipped", str(e)[:300]
            done["skipped"] += 1
        except Exception as e:  # network or provider trouble
            n.attempts += 1
            n.error = str(e)[:300]
            if n.attempts >= 3:
                n.status = "failed"
                done["failed"] += 1
    db.commit()
    return done
