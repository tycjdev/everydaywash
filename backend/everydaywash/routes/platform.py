"""Platform admins: approve shops for the public map, verify them, suspend or restore them."""

import re
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select

from everydaywash import audit
from everydaywash.auth import PLATFORM_COOKIE, Platform, end_session, platform_admin, platform_context, start_session
from everydaywash.common import clean_text, iso, login_throttle
from everydaywash.models import Branch, Customer, Order, PlatformUser, Tenant, User
from everydaywash.security import verify_password

router = APIRouter(prefix="/api/platform", tags=["platform"])


def _me(p: Platform) -> dict:
    return {"user": {"id": p.user.id, "name": p.user.name, "email": p.user.email} if p.user else None,
            "csrf": p.sess.csrf_token if p.sess else None}


@router.get("/session")
def session(p: Platform = Depends(platform_context)):
    return _me(p)


class LoginIn(BaseModel):
    email: str
    password: str


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, p: Platform = Depends(platform_context)):
    email = (body.email or "").strip().lower()
    key = f"platform|{email}|{request.client.host if request.client else ''}"
    if login_throttle.blocked(key):
        raise HTTPException(429, "Too many tries. Wait 15 minutes and try again.")
    u = p.db.scalar(select(PlatformUser).where(PlatformUser.email == email))
    if not verify_password(body.password, u.password_hash if u else None) or not u or not u.is_active:
        login_throttle.fail(key)
        raise HTTPException(401, "That email and password don't match a platform admin.")
    login_throttle.clear(key)
    audit.record(p.db, None, u, "login", "platform_user", u.id, f"Platform admin {u.name} signed in", request=request)
    p.sess = start_session(p.db, request, response, platform_user=u)
    p.user = u
    return _me(p)


@router.post("/logout")
def logout(request: Request, response: Response, p: Platform = Depends(platform_context)):
    end_session(p.db, request, response, PLATFORM_COOKIE)
    return {"ok": True}


def _tenant_row(t: Tenant, counts: dict) -> dict:
    return {"id": t.id, "slug": t.slug, "name": t.name, "status": t.status, "listing_status": t.listing_status,
            "listing_note": t.listing_note, "verified": bool(t.verified_at), "verified_at": iso(t.verified_at),
            "country": t.country, "currency": t.currency, "created_at": iso(t.created_at),
            "contact_email": t.contact_email, "email_verified": bool(t.email_verified_at), "custom_domain": t.custom_domain,
            "plan_id": t.plan_id, "trial_ends_at": iso(t.trial_ends_at), "paid_until": t.paid_until.isoformat() if t.paid_until else None,
            "stripe_account_id": t.stripe_account_id,
            **counts.get(t.id, {"branches": 0, "staff": 0, "customers": 0, "orders": 0})}


@router.get("/tenants")
def tenants(status: str = "", q: str = "", p: Platform = Depends(platform_admin)):
    stmt = select(Tenant).order_by(Tenant.created_at.desc())
    if status in ("pending", "approved", "rejected"):
        stmt = stmt.where(Tenant.listing_status == status)
    elif status == "suspended":
        stmt = stmt.where(Tenant.status == "suspended")
    if q.strip():
        stmt = stmt.where(Tenant.name.ilike(f"%{q.strip()}%") | Tenant.slug.ilike(f"%{q.strip()}%"))
    rows = p.db.scalars(stmt).all()
    counts: dict[int, dict] = {}
    for model, key in ((Branch, "branches"), (User, "staff"), (Customer, "customers"), (Order, "orders")):
        for tid, n in p.db.execute(select(model.tenant_id, func.count()).group_by(model.tenant_id)):
            counts.setdefault(tid, {"branches": 0, "staff": 0, "customers": 0, "orders": 0})[key] = n
    summary = dict(p.db.execute(select(Tenant.listing_status, func.count()).group_by(Tenant.listing_status)).all())
    return {"tenants": [_tenant_row(t, counts) for t in rows],
            "summary": {"pending": summary.get("pending", 0), "approved": summary.get("approved", 0),
                        "rejected": summary.get("rejected", 0),
                        "suspended": p.db.scalar(select(func.count()).where(Tenant.status == "suspended"))}}


class TenantChange(BaseModel):
    listing_status: str | None = None
    listing_note: str | None = None
    status: str | None = None
    verified: bool | None = None
    stripe_account_id: str | None = None


@router.patch("/tenants/{tenant_id}")
def change_tenant(tenant_id: int, body: TenantChange, request: Request, p: Platform = Depends(platform_admin)):
    t = p.db.get(Tenant, tenant_id)
    if not t:
        raise HTTPException(404, "No such shop.")
    data = {}
    if body.listing_status is not None:
        if body.listing_status not in ("pending", "approved", "rejected"):
            raise HTTPException(422, "Listing must be pending, approved or rejected.")
        data["listing_status"] = body.listing_status
    if body.listing_note is not None:
        data["listing_note"] = clean_text(body.listing_note, 300, "Note")
    if body.status is not None:
        if body.status not in ("active", "suspended"):
            raise HTTPException(422, "Status must be active or suspended.")
        data["status"] = body.status
    if body.stripe_account_id is not None:
        # set by the platform, never by the shop, so a shop can't point its customers' payments at another account
        acct = body.stripe_account_id.strip() or None
        if acct and not re.fullmatch(r"acct_[A-Za-z0-9]{6,40}", acct):
            raise HTTPException(422, "A Stripe account ID looks like acct_1AbC23dEfGh.")
        data["stripe_account_id"] = acct
    if body.verified is not None:
        data["verified_at"] = (t.verified_at or datetime.now(UTC)) if body.verified else None
    changes = audit.diff(t, data)
    if changes:
        audit.record(p.db, t.id, p.user, "update", "shop", t.id, f"Platform admin changed {t.name}",
                     changes=changes, request=request)
    p.db.commit()
    return _tenant_row(t, {})


# ---------------------------------------------------------------- reviews shops reported


@router.get("/reviews")
def reported_reviews(status: str = "reported", p: Platform = Depends(platform_admin)):
    from everydaywash.models import Review
    stmt = select(Review, Tenant.name, Tenant.slug).join(Tenant, Review.tenant_id == Tenant.id)
    if status in ("reported", "hidden", "published"):
        stmt = stmt.where(Review.status == status)
    rows = p.db.execute(stmt.order_by(Review.created_at.desc()).limit(200)).all()
    return [{"id": r.id, "shop": name, "slug": slug, "rating": r.rating, "comment": r.comment, "author": r.author,
             "reply": r.reply, "status": r.status, "report_reason": r.report_reason, "created_at": iso(r.created_at)}
            for r, name, slug in rows]


class ReviewDecision(BaseModel):
    status: str


@router.put("/reviews/{review_id}")
def decide_review(review_id: int, body: ReviewDecision, request: Request, p: Platform = Depends(platform_admin)):
    from everydaywash.models import Review
    r = p.db.get(Review, review_id)
    if not r:
        raise HTTPException(404, "No such review.")
    if body.status not in ("published", "hidden"):
        raise HTTPException(422, "Keep the review published or hide it.")
    r.status = body.status
    audit.record(p.db, r.tenant_id, p.user, "update", "review", r.id,
                 f"Platform admin {'hid' if body.status == 'hidden' else 'kept'} a reported review", request=request)
    p.db.commit()
    return {"ok": True, "status": r.status}
