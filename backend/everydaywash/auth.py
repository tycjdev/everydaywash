"""Who is calling, for which shop, and what they may do.

Shop staff sign in at /api/s/<shop>/auth/login. Their session cookie is named after the shop, so one browser
can be signed in to two shops at once without mixing them up. Platform admins have their own cookie. Every
change needs the CSRF token from the session as the X-CSRF-Token header.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from everydaywash.config import get_settings
from everydaywash.db import get_db, scope
from everydaywash.models import AuthSession, PlatformUser, Tenant, User
from everydaywash.security import hash_token, new_token

PLATFORM_COOKIE = "ew_platform"
CSRF_HEADER = "x-csrf-token"
SAFE = {"GET", "HEAD", "OPTIONS"}

ALL_PERMS = {
    "orders.view", "orders.create", "orders.edit", "orders.status", "orders.cancel", "orders.discount",
    "orders.complete_unpaid", "payments.take", "payments.refund", "customers.view", "customers.edit",
    "catalog.edit", "branches.edit", "people.manage", "settings.edit", "reports.view", "audit.view",
    "deliveries.manage", "deliveries.drive", "machines.use", "supplies.manage", "messages.manage",
    "payments.counter", "orders.own",
}
COUNTER = {"orders.view", "orders.create", "orders.edit", "orders.status", "payments.take", "customers.view",
           "customers.edit", "deliveries.manage", "machines.use", "supplies.manage", "payments.counter"}
# What each role may do. The web pages read this too, so buttons match the server.
PERMISSIONS: dict[str, set[str]] = {
    "owner": ALL_PERMS,
    "manager": ALL_PERMS - {"settings.edit"},
    "staff": COUNTER,
    # orders.own: only the orders on their own routes. payments.take without payments.counter: money on those
    # orders, but no cash-up, packages or invoices.
    "driver": {"orders.own", "orders.status", "payments.take", "deliveries.drive"},
}
# Drivers move orders only along the delivery part of the flow.
DRIVER_STATUSES = {"out_for_delivery", "completed"}


def can(user: User, perm: str) -> bool:
    return perm in PERMISSIONS.get(user.role, set())


def shop_cookie(tenant_id: int) -> str:
    return f"ew_s{tenant_id}"


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _ip(request: Request | None) -> str | None:
    return request.client.host if request and request.client else None


def start_session(db: Session, request: Request, response: Response, *, user: User | None = None,
                  platform_user: PlatformUser | None = None) -> AuthSession:
    s = get_settings()
    token = new_token()
    sess = AuthSession(token_hash=hash_token(token), csrf_token=new_token(), ip=_ip(request),
                       tenant_id=user.tenant_id if user else None, user_id=user.id if user else None,
                       platform_user_id=platform_user.id if platform_user else None,
                       expires_at=datetime.now(UTC) + timedelta(days=s.session_days))
    db.add(sess)
    (user or platform_user).last_login_at = datetime.now(UTC)
    db.commit()
    name = shop_cookie(user.tenant_id) if user else PLATFORM_COOKIE
    response.set_cookie(name, token, httponly=True, samesite="lax", secure=s.cookie_secure,
                        max_age=s.session_days * 86400, path="/")
    return sess


def end_session(db: Session, request: Request, response: Response, cookie: str) -> None:
    token = request.cookies.get(cookie)
    if token:
        sess = db.scalar(select(AuthSession).where(AuthSession.token_hash == hash_token(token)))
        if sess:
            db.delete(sess)
            db.commit()
    response.delete_cookie(cookie, path="/")


def _find(db: Session, request: Request, cookie: str) -> AuthSession | None:
    token = request.cookies.get(cookie)
    if not token:
        return None
    sess = db.scalar(select(AuthSession).where(AuthSession.token_hash == hash_token(token)))
    if sess is None or _aware(sess.expires_at) < datetime.now(UTC):
        return None
    if request.method not in SAFE and request.headers.get(CSRF_HEADER) != sess.csrf_token:
        raise HTTPException(403, "Your session check failed. Reload the page and try again.")
    return sess


# ---------------------------------------------------------------- shops


@dataclass
class Shop:
    """The request's shop, its signed-in user (if any) and a database session scoped to that shop."""

    db: Session
    tenant: Tenant
    user: User | None = None
    sess: AuthSession | None = None

    @property
    def tid(self) -> int:
        return self.tenant.id

    def can(self, perm: str) -> bool:
        return bool(self.user) and can(self.user, perm)

    def branch_ids(self) -> list[int] | None:
        """Branches this user is limited to, or None for every branch."""
        return list(self.user.branch_ids) if self.user and self.user.branch_ids else None


def find_tenant(db: Session, slug: str) -> Tenant:
    tenant = db.scalar(select(Tenant).where(Tenant.slug == slug.lower()))
    if tenant is None:
        raise HTTPException(404, "There's no shop at this address.")
    return tenant


def shop_context(slug: str, request: Request, db: Session = Depends(get_db)) -> Shop:
    """Resolve the shop from the URL and scope the database to it. Signing in is optional here."""
    tenant = find_tenant(db, slug)
    scope(db, tenant.id)
    ctx = Shop(db=db, tenant=tenant)
    sess = _find(db, request, shop_cookie(tenant.id))
    if sess and sess.tenant_id == tenant.id and sess.user_id:
        user = db.get(User, sess.user_id)
        if user and user.is_active and user.tenant_id == tenant.id:
            ctx.user, ctx.sess = user, sess
    return ctx


def signed_in_any(ctx: Shop = Depends(shop_context)) -> Shop:
    """Signed in, even if the first password still has to be changed (only the change-password page uses this)."""
    if ctx.user is None:
        raise HTTPException(401, "Please sign in.")
    if ctx.tenant.status != "active":
        raise HTTPException(403, "This shop's account is suspended. Contact the platform team.")
    return ctx


def signed_in(ctx: Shop = Depends(signed_in_any)) -> Shop:
    if ctx.user.must_change_password:
        raise HTTPException(403, "Choose your own password first.")
    return ctx


def need(*perms: str):
    """Dependency: signed in to this shop with this permission (or any one of several)."""

    def dep(ctx: Shop = Depends(signed_in)) -> Shop:
        if not any(can(ctx.user, p) for p in perms):
            raise HTTPException(403, "Your role can't do that. Ask the shop owner or a manager if you need it.")
        return ctx

    return dep


# ---------------------------------------------------------------- platform admins


@dataclass
class Platform:
    db: Session
    user: PlatformUser | None
    sess: AuthSession | None


def platform_context(request: Request, db: Session = Depends(get_db)) -> Platform:
    scope(db, all_tenants=True)
    sess = _find(db, request, PLATFORM_COOKIE)
    user = db.get(PlatformUser, sess.platform_user_id) if sess and sess.platform_user_id else None
    if user and not user.is_active:
        user = None
    return Platform(db=db, user=user, sess=sess if user else None)


def platform_admin(p: Platform = Depends(platform_context)) -> Platform:
    if p.user is None:
        raise HTTPException(401, "Please sign in.")
    return p
