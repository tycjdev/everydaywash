"""A shop's own account: sign-in, settings, branches, photos, people and the audit log."""
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import delete, func, select

from everydaywash import audit
from everydaywash.auth import Shop, end_session, need, shop_context, shop_cookie, signed_in, signed_in_any, start_session
from everydaywash.common import clean_color, clean_email, clean_latlng, clean_slug, clean_text, iso, login_throttle, slugify
from everydaywash.hours import clean_hours
from everydaywash.locale_data import check_locale, check_timezone, country_codes, currency_codes, normalize_phone
from everydaywash.models import ROLES, AuditEvent, AuthSession, Branch, BranchPhoto, Order, User
from everydaywash.security import hash_password, password_problem, verify_password
from everydaywash.views import branch_out, tenant_settings, user_out

router = APIRouter(prefix="/api/s/{slug}", tags=["shop"])


def _payload(ctx: Shop) -> dict:
    branches = ctx.db.scalars(select(Branch).where(Branch.tenant_id == ctx.tid).order_by(Branch.name)).all()
    from everydaywash.routes.account import billing
    return {"shop": tenant_settings(ctx.tenant), "user": user_out(ctx.user) if ctx.user else None,
            "billing": billing(ctx.db, ctx.tenant) if ctx.user else None,
            "csrf": ctx.sess.csrf_token if ctx.sess else None,
            "branches": [{"id": b.id, "name": b.name, "code": b.code, "slug": b.slug, "is_active": b.is_active,
                          "timezone": b.timezone} for b in branches] if ctx.user else []}


@router.get("/session")
def get_session(ctx: Shop = Depends(shop_context)):
    if ctx.user is None:
        t = ctx.tenant
        return {"shop": {"slug": t.slug, "name": t.name, "brand_color": t.brand_color, "status": t.status,
                         "locale": t.locale}, "user": None, "csrf": None, "branches": []}
    return _payload(ctx)


class LoginIn(BaseModel):
    email: str
    password: str


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, ctx: Shop = Depends(shop_context)):
    email = (body.email or "").strip().lower()
    key = f"{ctx.tid}|{email}|{request.client.host if request.client else ''}"
    if login_throttle.blocked(key):
        raise HTTPException(429, "Too many tries. Wait 15 minutes and try again.")
    user = ctx.db.scalar(select(User).where(User.tenant_id == ctx.tid, User.email == email))
    if not verify_password(body.password, user.password_hash if user else None) or not user or not user.is_active:
        login_throttle.fail(key)
        raise HTTPException(401, "That email and password don't match an active account at this shop.")
    if ctx.tenant.status != "active":
        raise HTTPException(403, "This shop's account is suspended. Contact the platform team.")
    login_throttle.clear(key)
    audit.record(ctx.db, ctx.tid, user, "login", "user", user.id, f"{user.name} signed in", request=request)
    ctx.sess = start_session(ctx.db, request, response, user=user)
    ctx.user = user
    return _payload(ctx)


@router.post("/auth/logout")
def logout(request: Request, response: Response, ctx: Shop = Depends(shop_context)):
    end_session(ctx.db, request, response, shop_cookie(ctx.tid))
    return {"ok": True}


class PasswordIn(BaseModel):
    current: str
    new: str


@router.post("/auth/password")
def change_password(body: PasswordIn, request: Request, ctx: Shop = Depends(signed_in_any)):
    u = ctx.user
    if not verify_password(body.current, u.password_hash):
        raise HTTPException(403, "Your current password is not right.")
    if p := password_problem(body.new):
        raise HTTPException(422, p)
    if body.new == body.current:
        raise HTTPException(422, "Choose a new password, not the current one.")
    u.password_hash = hash_password(body.new)
    u.must_change_password = False
    ctx.db.execute(delete(AuthSession).where(AuthSession.user_id == u.id, AuthSession.id != ctx.sess.id))  # other devices
    audit.record(ctx.db, ctx.tid, u, "update", "user", u.id, f"{u.name} changed their password", request=request)
    ctx.db.commit()
    return {"ok": True, "user": user_out(u)}


class MeIn(BaseModel):
    name: str
    phone: str | None = None


@router.patch("/me")
def update_me(body: MeIn, ctx: Shop = Depends(signed_in)):
    ctx.user.name = clean_text(body.name, 120, "Name", True)
    ctx.user.phone = normalize_phone(body.phone, ctx.tenant.country)
    ctx.db.commit()
    return user_out(ctx.user)


# ---------------------------------------------------------------- shop settings


class SettingsIn(BaseModel):
    name: str
    country: str
    currency: str
    locale: str
    timezone: str
    weight_unit: str
    tax_name: str
    tax_rate: Decimal
    prices_include_tax: bool
    tax_number: str | None = None
    ticket_prefix: str = ""
    receipt_footer: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    website: str | None = None
    show_prices_public: bool = True
    brand_color: str = "#0b7285"
    loyalty_enabled: bool | None = None
    loyalty_spend_per_point: Decimal | None = None
    loyalty_point_value: Decimal | None = None
    invoice_terms_days: int | None = None


@router.put("/settings")
def save_settings(body: SettingsIn, request: Request, ctx: Shop = Depends(need("settings.edit"))):
    t = ctx.tenant
    country = body.country.upper()
    if country not in country_codes():
        raise HTTPException(422, "Choose your country from the list.")
    if body.currency.upper() not in currency_codes():
        raise HTTPException(422, "Choose your currency from the list.")
    if body.currency.upper() != t.currency and ctx.db.scalar(select(func.count(Order.id)).where(Order.tenant_id == t.id)):
        raise HTTPException(409, "The currency can't change once you have orders, because past amounts would be wrong.")
    if body.weight_unit not in ("kg", "lb"):
        raise HTTPException(422, "Weight unit must be kg or lb.")
    if not (0 <= body.tax_rate <= 100):
        raise HTTPException(422, "The tax rate must be between 0 and 100 percent.")
    prefix = (body.ticket_prefix or "").strip().upper()
    if len(prefix) > 6 or any(not (c.isalnum() or c in "-/") for c in prefix):
        raise HTTPException(422, "Ticket prefix: up to 6 letters, numbers, - or /.")
    website = clean_text(body.website, 200, "Website")
    if website and not website.startswith(("https://", "http://")):
        website = "https://" + website
    data = {
        "name": clean_text(body.name, 120, "Shop name", True), "country": country, "currency": body.currency.upper(),
        "locale": check_locale(body.locale), "timezone": check_timezone(body.timezone), "weight_unit": body.weight_unit,
        "tax_name": clean_text(body.tax_name, 30, "Tax name") or "Tax", "tax_rate": body.tax_rate,
        "prices_include_tax": body.prices_include_tax, "tax_number": clean_text(body.tax_number, 40, "Tax number"),
        "ticket_prefix": prefix, "receipt_footer": clean_text(body.receipt_footer, 500, "Receipt footer"),
        "contact_email": clean_email(body.contact_email, required=False),
        "contact_phone": normalize_phone(body.contact_phone, country), "website": website,
        "show_prices_public": body.show_prices_public, "brand_color": clean_color(body.brand_color),
    }
    if body.loyalty_enabled is not None:
        if body.loyalty_enabled and not (body.loyalty_spend_per_point and body.loyalty_spend_per_point > 0
                                         and body.loyalty_point_value is not None and body.loyalty_point_value >= 0):
            raise HTTPException(422, "Loyalty: say how much a customer spends for one point and what a point is worth.")
        data |= {"loyalty_enabled": body.loyalty_enabled, "loyalty_spend_per_point": body.loyalty_spend_per_point,
                 "loyalty_point_value": body.loyalty_point_value}
    if body.invoice_terms_days is not None:
        if not 0 <= body.invoice_terms_days <= 120:
            raise HTTPException(422, "Invoice terms: 0 to 120 days.")
        data["invoice_terms_days"] = body.invoice_terms_days
    changes = audit.diff(t, data)
    if changes:
        audit.record(ctx.db, t.id, ctx.user, "update", "settings", t.id, "Shop settings changed", changes, request)
    ctx.db.commit()
    return tenant_settings(t)


# ---------------------------------------------------------------- branches


class BranchIn(BaseModel):
    name: str
    code: str
    slug: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    region: str | None = None
    postal_code: str | None = None
    lat: float | None = None
    lng: float | None = None
    timezone: str | None = None
    phone: str | None = None
    email: str | None = None
    hours: dict | None = None
    description: str | None = None
    self_service: bool = False
    drop_off: bool = True
    pickup_delivery: bool = False
    delivery_note: str | None = None
    is_public: bool = True
    show_phone: bool = True
    show_email: bool = True
    is_active: bool = True


def _branch_data(ctx: Shop, body: BranchIn, current: Branch | None) -> dict:
    lat, lng = clean_latlng(body.lat, body.lng)
    code = (body.code or "").strip().upper()
    if not code or len(code) > 6 or not code.isalnum():
        raise HTTPException(422, "Branch code: 1 to 6 letters or numbers. It is printed on tickets.")
    name = clean_text(body.name, 120, "Branch name", True)
    slug = clean_slug(body.slug or slugify(name) or "branch", "Branch web address")
    for col, val, label in ((Branch.code, code, "code"), (Branch.slug, slug, "web address")):
        clash = ctx.db.scalar(select(Branch.id).where(Branch.tenant_id == ctx.tid, col == val,
                                                      Branch.id != (current.id if current else 0)))
        if clash:
            raise HTTPException(409, f"Another branch already uses that {label}.")
    if body.is_public and lat is None:
        raise HTTPException(422, "Put the branch on the map before making it public.")
    return {
        "name": name, "code": code, "slug": slug, "address_line1": clean_text(body.address_line1, 200, "Address"),
        "address_line2": clean_text(body.address_line2, 200, "Address line 2"),
        "city": clean_text(body.city, 100, "City"), "region": clean_text(body.region, 100, "Region"),
        "postal_code": clean_text(body.postal_code, 20, "Postal code"), "lat": lat, "lng": lng,
        "timezone": check_timezone(body.timezone or ctx.tenant.timezone),
        "phone": normalize_phone(body.phone, ctx.tenant.country), "email": clean_email(body.email, required=False),
        "hours": clean_hours(body.hours), "description": clean_text(body.description, 1000, "Description"),
        "self_service": body.self_service, "drop_off": body.drop_off, "pickup_delivery": body.pickup_delivery,
        "delivery_note": clean_text(body.delivery_note, 200, "Delivery note"), "is_public": body.is_public,
        "show_phone": body.show_phone, "show_email": body.show_email, "is_active": body.is_active,
    }


def _photos(ctx: Shop, branch_id: int) -> list[dict]:
    rows = ctx.db.execute(select(BranchPhoto.id, BranchPhoto.caption).where(BranchPhoto.branch_id == branch_id)
                          .order_by(BranchPhoto.sort, BranchPhoto.id)).all()
    return [{"id": i, "caption": c} for i, c in rows]


@router.get("/branches")
def branches(ctx: Shop = Depends(signed_in)):
    rows = ctx.db.scalars(select(Branch).where(Branch.tenant_id == ctx.tid).order_by(Branch.name)).all()
    return [branch_out(b, ctx.tenant) | {"photos": _photos(ctx, b.id)} for b in rows]


@router.post("/branches")
def add_branch(body: BranchIn, request: Request, ctx: Shop = Depends(need("branches.edit"))):
    from everydaywash.routes.account import check_limit
    check_limit(ctx, "branches")
    b = Branch(tenant_id=ctx.tid, country=ctx.tenant.country, **_branch_data(ctx, body, None))
    ctx.db.add(b)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "branch", b.id, f"Branch {b.name} added", request=request)
    ctx.db.commit()
    return branch_out(b, ctx.tenant) | {"photos": []}


def _branch(ctx: Shop, branch_id: int) -> Branch:
    b = ctx.db.get(Branch, branch_id)
    if not b or b.tenant_id != ctx.tid:
        raise HTTPException(404, "No such branch.")
    if ctx.branch_ids() and b.id not in ctx.branch_ids():
        raise HTTPException(403, "You work at other branches.")
    return b


@router.put("/branches/{branch_id}")
def edit_branch(branch_id: int, body: BranchIn, request: Request, ctx: Shop = Depends(need("branches.edit"))):
    b = _branch(ctx, branch_id)
    data = _branch_data(ctx, body, b)
    if not data["is_active"] and b.is_active:
        others = ctx.db.scalar(select(func.count(Branch.id)).where(Branch.tenant_id == ctx.tid, Branch.is_active,
                                                                   Branch.id != b.id))
        if not others:
            raise HTTPException(409, "Keep at least one branch open.")
    changes = audit.diff(b, data)
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "branch", b.id, f"Branch {b.name} changed", changes, request)
    ctx.db.commit()
    return branch_out(b, ctx.tenant) | {"photos": _photos(ctx, b.id)}


IMAGE_TYPES = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG\r\n\x1a\n": "image/png"}
MAX_PHOTO = 3 * 1024 * 1024


def image_type(data: bytes) -> str | None:
    for magic, ct in IMAGE_TYPES.items():
        if data.startswith(magic):
            return ct
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@router.post("/branches/{branch_id}/photos")
async def add_photo(branch_id: int, request: Request, ctx: Shop = Depends(need("branches.edit"))):
    """The request body is the image itself (JPEG, PNG or WebP, up to 3 MB)."""
    b = _branch(ctx, branch_id)
    data = await request.body()
    if len(data) > MAX_PHOTO:
        raise HTTPException(413, "That photo is over 3 MB. Use a smaller one.")
    ct = image_type(data)
    if not ct:
        raise HTTPException(415, "Use a JPEG, PNG or WebP photo.")
    if ctx.db.scalar(select(func.count(BranchPhoto.id)).where(BranchPhoto.branch_id == b.id)) >= 8:
        raise HTTPException(409, "A branch can have up to 8 photos. Remove one first.")
    caption = clean_text(request.query_params.get("caption"), 200, "Caption")
    p = BranchPhoto(tenant_id=ctx.tid, branch_id=b.id, content_type=ct, data=data, caption=caption,
                    sort=ctx.db.scalar(select(func.coalesce(func.max(BranchPhoto.sort), 0)).where(
                        BranchPhoto.branch_id == b.id)) + 1)
    ctx.db.add(p)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "photo", p.id, f"Photo added to {b.name}", request=request)
    ctx.db.commit()
    return {"id": p.id, "caption": p.caption}


@router.get("/photos/{photo_id}")
def get_photo(photo_id: int, ctx: Shop = Depends(signed_in)):
    p = ctx.db.get(BranchPhoto, photo_id)
    if not p:
        raise HTTPException(404, "No such photo.")
    return Response(p.data, media_type=p.content_type, headers={"Cache-Control": "private, max-age=3600"})


@router.delete("/photos/{photo_id}")
def delete_photo(photo_id: int, request: Request, ctx: Shop = Depends(need("branches.edit"))):
    p = ctx.db.get(BranchPhoto, photo_id)
    if not p:
        raise HTTPException(404, "No such photo.")
    _branch(ctx, p.branch_id)
    ctx.db.delete(p)
    audit.record(ctx.db, ctx.tid, ctx.user, "delete", "photo", photo_id, "Photo removed", request=request)
    ctx.db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- people


class UserIn(BaseModel):
    email: str
    name: str
    role: str
    phone: str | None = None
    password: str | None = None
    branch_ids: list[int] = []
    is_active: bool = True


def _check_role(ctx: Shop, role: str, target: User | None = None) -> None:
    if role not in ROLES:
        raise HTTPException(422, "Role must be owner, manager, staff or driver.")
    if (role == "owner" or (target and target.role == "owner")) and ctx.user.role != "owner":
        raise HTTPException(403, "Only an owner can add or change owners.")


def _check_branches(ctx: Shop, ids: list[int]) -> list[int]:
    ids = sorted(set(ids))
    if ids:
        found = set(ctx.db.scalars(select(Branch.id).where(Branch.tenant_id == ctx.tid, Branch.id.in_(ids))))
        if found != set(ids):
            raise HTTPException(422, "Pick branches from the list.")
    return ids


def _check_reach(ctx: Shop, ids: list[int] | None) -> None:
    """Someone limited to some branches can only manage people inside those branches."""
    mine = ctx.branch_ids()
    if mine and (not ids or not set(ids) <= set(mine)):
        raise HTTPException(403, "You can only manage people who work at your own branches.")


@router.get("/users")
def users(ctx: Shop = Depends(need("people.manage"))):
    return [user_out(u) for u in ctx.db.scalars(select(User).where(User.tenant_id == ctx.tid).order_by(User.name))]


@router.post("/users")
def add_user(body: UserIn, request: Request, ctx: Shop = Depends(need("people.manage"))):
    from everydaywash.routes.account import check_limit
    check_limit(ctx, "staff")
    _check_role(ctx, body.role)
    _check_reach(ctx, body.branch_ids)
    email = clean_email(body.email)
    if ctx.db.scalar(select(User.id).where(User.tenant_id == ctx.tid, User.email == email)):
        raise HTTPException(409, "Someone at this shop already uses that email.")
    if p := password_problem(body.password or ""):
        raise HTTPException(422, f"First password: {p}")
    u = User(tenant_id=ctx.tid, email=email, name=clean_text(body.name, 120, "Name", True), role=body.role,
             phone=normalize_phone(body.phone, ctx.tenant.country), password_hash=hash_password(body.password),
             branch_ids=_check_branches(ctx, body.branch_ids) or None, must_change_password=True)
    ctx.db.add(u)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "user", u.id, f"{u.name} added as {u.role}", request=request)
    ctx.db.commit()
    return user_out(u)


@router.put("/users/{user_id}")
def edit_user(user_id: int, body: UserIn, request: Request, ctx: Shop = Depends(need("people.manage"))):
    u = ctx.db.get(User, user_id)
    if not u or u.tenant_id != ctx.tid:
        raise HTTPException(404, "No such person.")
    _check_role(ctx, body.role, u)
    email = clean_email(body.email)
    if ctx.db.scalar(select(User.id).where(User.tenant_id == ctx.tid, User.email == email, User.id != u.id)):
        raise HTTPException(409, "Someone at this shop already uses that email.")
    if u.id == ctx.user.id and (body.role != u.role or not body.is_active):
        raise HTTPException(409, "You can't change your own role or switch yourself off.")
    if u.id == ctx.user.id and ctx.branch_ids() and set(body.branch_ids) != set(ctx.branch_ids()):
        raise HTTPException(409, "You can't change which branches you work at. Ask someone who manages every branch.")
    _check_reach(ctx, u.branch_ids)
    _check_reach(ctx, body.branch_ids)
    if u.role == "owner" and (body.role != "owner" or not body.is_active):
        owners = ctx.db.scalar(select(func.count(User.id)).where(User.tenant_id == ctx.tid, User.role == "owner",
                                                                 User.is_active, User.id != u.id))
        if not owners:
            raise HTTPException(409, "The shop needs at least one active owner.")
    data = {"email": email, "name": clean_text(body.name, 120, "Name", True), "role": body.role,
            "phone": normalize_phone(body.phone, ctx.tenant.country),
            "branch_ids": _check_branches(ctx, body.branch_ids) or None, "is_active": body.is_active}
    changes = audit.diff(u, data)
    if body.password:
        if p := password_problem(body.password):
            raise HTTPException(422, f"New password: {p}")
        u.password_hash = hash_password(body.password)
        u.must_change_password = True
        keep = ctx.sess.id if u.id == ctx.user.id else 0
        ctx.db.execute(delete(AuthSession).where(AuthSession.user_id == u.id, AuthSession.id != keep))
        changes["password"] = ["…", "reset"]
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "user", u.id, f"{u.name} changed", changes, request)
    ctx.db.commit()
    return user_out(u)


# ---------------------------------------------------------------- audit log


@router.get("/audit")
def audit_log(page: int = 1, entity: str = "", q: str = "", ctx: Shop = Depends(need("audit.view"))):
    stmt = select(AuditEvent).where(AuditEvent.tenant_id == ctx.tid)
    if entity:
        stmt = stmt.where(AuditEvent.entity == entity)
    if q.strip():
        stmt = stmt.where(AuditEvent.summary.ilike(f"%{q.strip()}%") | AuditEvent.user_name.ilike(f"%{q.strip()}%"))
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    per = 50
    rows = ctx.db.scalars(stmt.order_by(AuditEvent.at.desc(), AuditEvent.id.desc()).offset((max(page, 1) - 1) * per)
                          .limit(per)).all()
    return {"total": total, "page": page, "per_page": per,
            "rows": [{"id": e.id, "at": iso(e.at), "user_name": e.user_name, "action": e.action, "entity": e.entity,
                      "entity_id": e.entity_id, "summary": e.summary, "changes": e.changes, "ip": e.ip} for e in rows]}
