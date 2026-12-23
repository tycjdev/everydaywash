"""Accounts: forgotten passwords and email checks (shop staff and platform admins), the platform's plans and
trials, and custom domains.

Reset and check links are single-use, expire, and only their hash is stored. A forgotten-password request answers
the same way whether or not the email exists, so it can't be used to find out who works where.
"""

import logging
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from everydaywash import audit, notify
from everydaywash.auth import Platform, Shop, need, platform_admin, platform_context, shop_context
from everydaywash.common import Throttle, clean_text, iso, num
from everydaywash.config import get_settings
from everydaywash.db import get_db, platform_session, scope
from everydaywash.models import AuthSession, AuthToken, Branch, Plan, PlatformUser, Tenant, User
from everydaywash.security import hash_password, hash_token, new_token, password_problem

log = logging.getLogger("everydaywash.account")
router = APIRouter(tags=["accounts"])
forgot_throttle = Throttle(5, 3600)

RESET_HOURS = 2
VERIFY_DAYS = 7


def _base() -> str:
    return get_settings().public_url.rstrip("/")


def _mail(to: str, subject: str, body: str) -> bool:
    """Account mail goes out straight away (not through a shop's outbox). Without an email server the link is
    written to the server log, so a self-hosted install can still recover an account."""
    try:
        notify.send_email(to, subject, body)
        return True
    except RuntimeError:
        log.warning("No email server set up. %s for %s:\n%s", subject, to, body)
        return False
    except Exception:
        log.exception("Could not send %r to %s", subject, to)
        return False


def _issue(db: Session, purpose: str, hours: float, **who) -> str:
    token = new_token()
    db.add(AuthToken(token_hash=hash_token(token), purpose=purpose, expires_at=datetime.now(UTC) + timedelta(hours=hours), **who))
    return token


def _redeem(db: Session, token: str, purpose: str) -> AuthToken:
    row = db.scalar(select(AuthToken).where(AuthToken.token_hash == hash_token(token or ""), AuthToken.purpose == purpose)
                    .with_for_update())
    exp = row.expires_at if row and row.expires_at.tzinfo else (row.expires_at.replace(tzinfo=UTC) if row else None)
    if not row or row.used_at or exp < datetime.now(UTC):
        raise HTTPException(410, "This link has expired or was already used. Ask for a new one.")
    row.used_at = datetime.now(UTC)
    return row


def _throttled(request: Request, key: str) -> None:
    k = f"{key}|{request.client.host if request.client else ''}"
    if forgot_throttle.blocked(k):
        raise HTTPException(429, "Too many requests. Wait an hour and try again.")
    forgot_throttle.fail(k)


# ---------------------------------------------------------------- shop staff


class ForgotIn(BaseModel):
    email: str


SENT_MSG = "If that email belongs to someone at this shop, a reset link is on its way. It works for 2 hours."


@router.post("/api/s/{slug}/auth/forgot")
def shop_forgot(body: ForgotIn, request: Request, ctx: Shop = Depends(shop_context)):
    email = (body.email or "").strip().lower()
    _throttled(request, f"forgot|{ctx.tid}|{email}")
    u = ctx.db.scalar(select(User).where(User.tenant_id == ctx.tid, User.email == email, User.is_active))
    if u:
        token = _issue(ctx.db, "reset", RESET_HOURS, tenant_id=ctx.tid, user_id=u.id)
        ctx.db.commit()
        _mail(u.email, f"Reset your {ctx.tenant.name} password",
              f"Hi {u.name.split(' ')[0]},\n\nSomeone asked to reset your password for {ctx.tenant.name} on EverydayWash. "
              f"If it was you, open this link within {RESET_HOURS} hours:\n\n{_base()}/s/{ctx.tenant.slug}/#/reset/{token}\n\n"
              "If it wasn't you, you can ignore this email. Your password stays the same.")
    return {"ok": True, "message": SENT_MSG}


class ResetIn(BaseModel):
    token: str
    password: str


@router.post("/api/s/{slug}/auth/reset")
def shop_reset(body: ResetIn, request: Request, ctx: Shop = Depends(shop_context)):
    if p := password_problem(body.password):
        raise HTTPException(422, p)
    row = _redeem(ctx.db, body.token, "reset")
    u = ctx.db.get(User, row.user_id) if row.tenant_id == ctx.tid else None
    if not u or not u.is_active:
        raise HTTPException(410, "This link has expired or was already used. Ask for a new one.")
    u.password_hash = hash_password(body.password)
    u.must_change_password = False
    ctx.db.execute(delete(AuthSession).where(AuthSession.user_id == u.id))  # sign out everywhere
    audit.record(ctx.db, ctx.tid, u, "update", "user", u.id, f"{u.name} reset their password by email", request=request)
    ctx.db.commit()
    return {"ok": True, "email": u.email}


def send_shop_verify(db: Session, t: Tenant, to: str, name: str) -> bool:
    token = _issue(db, "verify", VERIFY_DAYS * 24, tenant_id=t.id)
    db.commit()
    return _mail(to, f"Confirm the email for {t.name}",
                 f"Hi {name.split(' ')[0]},\n\nPlease confirm that {to} is the right contact for {t.name} on EverydayWash:\n\n"
                 f"{_base()}/verify/{token}\n\nThe link works for {VERIFY_DAYS} days.")


@router.post("/api/s/{slug}/auth/verify-email")
def resend_verify(ctx: Shop = Depends(need("settings.edit"))):
    if ctx.tenant.email_verified_at:
        return {"ok": True, "verified": True}
    to = ctx.tenant.contact_email or ctx.user.email
    sent = send_shop_verify(ctx.db, ctx.tenant, to, ctx.user.name)
    return {"ok": True, "verified": False, "sent_to": to, "mailed": sent}


@router.post("/api/public/verify/{token}")
def verify_email(token: str, db: Session = Depends(get_db)):
    scope(db, all_tenants=True)
    row = _redeem(db, token, "verify")
    t = db.get(Tenant, row.tenant_id)
    if not t:
        raise HTTPException(410, "This link has expired or was already used.")
    t.email_verified_at = t.email_verified_at or datetime.now(UTC)
    db.commit()
    return {"ok": True, "shop": t.name, "slug": t.slug}


# ---------------------------------------------------------------- platform admins


@router.post("/api/platform/forgot")
def platform_forgot(body: ForgotIn, request: Request, p: Platform = Depends(platform_context)):
    email = (body.email or "").strip().lower()
    _throttled(request, f"pforgot|{email}")
    u = p.db.scalar(select(PlatformUser).where(PlatformUser.email == email, PlatformUser.is_active))
    if u:
        token = _issue(p.db, "reset", RESET_HOURS, platform_user_id=u.id)
        p.db.commit()
        _mail(u.email, "Reset your EverydayWash admin password",
              f"Hi {u.name.split(' ')[0]},\n\nOpen this link within {RESET_HOURS} hours to choose a new password:\n\n"
              f"{_base()}/admin/reset/{token}\n\nIf you didn't ask for this, ignore this email.")
    return {"ok": True, "message": "If that email belongs to a platform admin, a reset link is on its way."}


@router.post("/api/platform/reset")
def platform_reset(body: ResetIn, request: Request, p: Platform = Depends(platform_context)):
    if prob := password_problem(body.password):
        raise HTTPException(422, prob)
    row = _redeem(p.db, body.token, "reset")
    u = p.db.get(PlatformUser, row.platform_user_id) if row.platform_user_id else None
    if not u or not u.is_active:
        raise HTTPException(410, "This link has expired or was already used. Ask for a new one.")
    u.password_hash = hash_password(body.password)
    p.db.execute(delete(AuthSession).where(AuthSession.platform_user_id == u.id))
    audit.record(p.db, None, u, "update", "platform_user", u.id, f"Platform admin {u.name} reset their password", request=request)
    p.db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- plans, trials and limits


def plan_out(pl: Plan) -> dict:
    return {"id": pl.id, "name": pl.name, "price": num(pl.price), "currency": pl.currency, "interval": pl.interval,
            "max_branches": pl.max_branches, "max_staff": pl.max_staff, "trial_days": pl.trial_days,
            "is_default": pl.is_default, "is_active": pl.is_active}


def billing(db: Session, t: Tenant) -> dict:
    """Where the shop stands with the platform. The platform bills shops itself (by invoice or its own card
    processor) and records here how far the shop has paid; nothing is charged automatically."""
    pl = db.get(Plan, t.plan_id) if t.plan_id else None
    now = datetime.now(UTC)

    def aware(d):
        return d if d is None or d.tzinfo else d.replace(tzinfo=UTC)

    trial, paid = aware(t.trial_ends_at), t.paid_until
    if not pl or pl.price == 0:
        state = "free"
    elif paid and paid >= now.date():
        state = "paid"
    elif trial and trial >= now:
        state = "trial"
    else:
        state = "overdue"
    days_left = None
    if state == "trial":
        days_left = max(0, (trial - now).days)
    elif state == "paid":
        days_left = max(0, (paid - now.date()).days)
    return {"plan": plan_out(pl) if pl else None, "state": state, "trial_ends_at": iso(trial), "paid_until": paid.isoformat() if paid else None,
            "days_left": days_left}


def check_limit(ctx: Shop, what: str) -> None:
    """Refuse a new branch or staff account past the shop's plan limit."""
    pl = ctx.db.get(Plan, ctx.tenant.plan_id) if ctx.tenant.plan_id else None
    if not pl:
        return
    if what == "branches" and pl.max_branches is not None:
        n = ctx.db.scalar(select(func.count(Branch.id)).where(Branch.tenant_id == ctx.tid, Branch.is_active))
        if n >= pl.max_branches:
            raise HTTPException(402, f"Your {pl.name} plan includes {pl.max_branches} branch"
                                     f"{'es' if pl.max_branches != 1 else ''}. Ask the platform team about a bigger plan.")
    if what == "staff" and pl.max_staff is not None:
        n = ctx.db.scalar(select(func.count(User.id)).where(User.tenant_id == ctx.tid, User.is_active))
        if n >= pl.max_staff:
            raise HTTPException(402, f"Your {pl.name} plan includes {pl.max_staff} staff accounts. "
                                     "Turn off someone who has left, or ask the platform team about a bigger plan.")


def start_trial(db: Session, t: Tenant) -> None:
    pl = db.scalar(select(Plan).where(Plan.is_default, Plan.is_active))
    if pl:
        t.plan_id = pl.id
        t.trial_ends_at = datetime.now(UTC) + timedelta(days=pl.trial_days) if pl.price > 0 else None


@router.get("/api/s/{slug}/billing")
def shop_billing(ctx: Shop = Depends(need("settings.edit"))):
    return billing(ctx.db, ctx.tenant) | {"email_verified": bool(ctx.tenant.email_verified_at)}


@router.get("/api/platform/plans")
def plans(p: Platform = Depends(platform_admin)):
    rows = p.db.scalars(select(Plan).order_by(Plan.price, Plan.name)).all()
    counts = dict(p.db.execute(select(Tenant.plan_id, func.count()).group_by(Tenant.plan_id)).all())
    return [plan_out(pl) | {"shops": counts.get(pl.id, 0)} for pl in rows]


class PlanIn(BaseModel):
    name: str
    price: Decimal = Decimal(0)
    currency: str = "USD"
    interval: str = "month"
    max_branches: int | None = None
    max_staff: int | None = None
    trial_days: int = 30
    is_default: bool = False
    is_active: bool = True


def _plan_data(p: Platform, body: PlanIn, current: Plan | None) -> dict:
    from everydaywash.locale_data import currency_codes
    if body.currency.upper() not in currency_codes():
        raise HTTPException(422, "Choose a currency from the list.")
    if body.interval not in ("month", "year"):
        raise HTTPException(422, "Bill monthly or yearly.")
    if body.price < 0 or not 0 <= body.trial_days <= 365:
        raise HTTPException(422, "Price can't be negative, and trials run 0 to 365 days.")
    for v in (body.max_branches, body.max_staff):
        if v is not None and v < 1:
            raise HTTPException(422, "Limits must be at least 1, or empty for no limit.")
    name = clean_text(body.name, 60, "Plan name", True)
    if p.db.scalar(select(Plan.id).where(func.lower(Plan.name) == name.lower(), Plan.id != (current.id if current else 0))):
        raise HTTPException(409, "Another plan has that name.")
    return {"name": name, "price": body.price, "currency": body.currency.upper(), "interval": body.interval,
            "max_branches": body.max_branches, "max_staff": body.max_staff, "trial_days": body.trial_days,
            "is_default": body.is_default, "is_active": body.is_active}


def _one_default(p: Platform, pl: Plan) -> None:
    if pl.is_default:
        for other in p.db.scalars(select(Plan).where(Plan.id != pl.id, Plan.is_default)):
            other.is_default = False


@router.post("/api/platform/plans")
def add_plan(body: PlanIn, request: Request, p: Platform = Depends(platform_admin)):
    pl = Plan(**_plan_data(p, body, None))
    p.db.add(pl)
    p.db.flush()
    _one_default(p, pl)
    audit.record(p.db, None, p.user, "create", "plan", pl.id, f"Plan {pl.name} added", request=request)
    p.db.commit()
    return plan_out(pl)


@router.put("/api/platform/plans/{plan_id}")
def edit_plan(plan_id: int, body: PlanIn, request: Request, p: Platform = Depends(platform_admin)):
    pl = p.db.get(Plan, plan_id)
    if not pl:
        raise HTTPException(404, "No such plan.")
    changes = audit.diff(pl, _plan_data(p, body, pl))
    _one_default(p, pl)
    if changes:
        audit.record(p.db, None, p.user, "update", "plan", pl.id, f"Plan {pl.name} changed", changes, request)
    p.db.commit()
    return plan_out(pl)


class TenantPlanIn(BaseModel):
    plan_id: int | None
    trial_ends_at: datetime | None = None
    paid_until: date | None = None


@router.put("/api/platform/tenants/{tenant_id}/plan")
def set_tenant_plan(tenant_id: int, body: TenantPlanIn, request: Request, p: Platform = Depends(platform_admin)):
    t = p.db.get(Tenant, tenant_id)
    if not t:
        raise HTTPException(404, "No such shop.")
    if body.plan_id is not None and not p.db.get(Plan, body.plan_id):
        raise HTTPException(422, "Pick a plan.")
    changes = audit.diff(t, {"plan_id": body.plan_id, "trial_ends_at": body.trial_ends_at, "paid_until": body.paid_until})
    if changes:
        audit.record(p.db, t.id, p.user, "update", "shop", t.id, f"Platform admin changed {t.name}'s plan", changes, request)
    p.db.commit()
    return billing(p.db, t)


# ---------------------------------------------------------------- custom domains

DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def clean_domain(v: str | None) -> str | None:
    d = (v or "").strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0].rstrip(".")
    if not d:
        return None
    if not DOMAIN.match(d):
        raise HTTPException(422, "Write the domain like laundry.example.com, without https://.")
    base = get_settings().base_domain.lower().strip(".")
    if base and (d == base or d.endswith("." + base)):
        raise HTTPException(422, f"Addresses under {base} are already yours through your shop's web address.")
    return d


class DomainIn(BaseModel):
    custom_domain: str | None


@router.put("/api/s/{slug}/domain")
def set_domain(body: DomainIn, request: Request, ctx: Shop = Depends(need("settings.edit"))):
    d = clean_domain(body.custom_domain)
    if d:
        with platform_session() as pdb:  # the uniqueness check has to see other shops' domains
            clash = pdb.scalar(select(Tenant.id).where(Tenant.custom_domain == d, Tenant.id != ctx.tid))
        if clash:
            raise HTTPException(409, "Another shop already uses that domain.")
    changes = audit.diff(ctx.tenant, {"custom_domain": d})
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "settings", ctx.tid, "Custom domain changed", changes, request)
    ctx.db.commit()
    return {"custom_domain": ctx.tenant.custom_domain, "cname_target": get_settings().base_domain or None}


@router.get("/api/public/domain-check")
def domain_check(domain: str, db: Session = Depends(get_db)):
    """For a reverse proxy that issues certificates on demand (Caddy's on_demand_tls "ask"): 200 only for a
    domain a shop has registered, so nobody can make the server request certificates for random names."""
    scope(db, all_tenants=True)
    ok = db.scalar(select(Tenant.id).where(Tenant.custom_domain == domain.strip().lower(), Tenant.status == "active"))
    if not ok:
        raise HTTPException(404, "Unknown domain.")
    return {"ok": True}
