"""The public side: map of laundromats, shop pages, order tracking and shop sign-up.

These routes read across every shop, so each one picks its fields by hand and only shows branches that the
shop made public, from shops that are active and approved for the map.
"""

import math
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from everydaywash import audit
from everydaywash import hours as hrs
from everydaywash.auth import start_session
from everydaywash.common import (
    clean_email,
    clean_latlng,
    clean_slug,
    clean_text,
    iso,
    num,
    signup_throttle,
    slugify,
    track_throttle,
)
from everydaywash.config import get_settings
from everydaywash.db import get_db, scope
from everydaywash.hours import clean_hours
from everydaywash.locale_data import (
    check_locale,
    check_timezone,
    countries,
    country_codes,
    currency_codes,
    currency_list,
    decimals,
    format_phone,
    normalize_phone,
)
from everydaywash.models import (
    Branch,
    BranchPhoto,
    Order,
    OrderEvent,
    Service,
    ServiceCategory,
    Tenant,
    TurnaroundOption,
    User,
)
from everydaywash.security import hash_password, password_problem
from everydaywash.starter import add_starter_catalog
from everydaywash.views import address_line

router = APIRouter(prefix="/api/public", tags=["public"])

STATUS_LABEL = {"received": "Received", "washing": "Washing", "drying": "Drying", "folding": "Folding",
                "ready": "Ready for pickup", "out_for_delivery": "Out for delivery", "completed": "Completed",
                "cancelled": "Cancelled"}


def public_db(db: Session = Depends(get_db)) -> Session:
    return scope(db, all_tenants=True)


def _listed():
    return (Tenant.status == "active") & (Tenant.listing_status == "approved")


@router.get("/config")
def config():
    s = get_settings()
    return {"tile_url": s.tile_url, "tile_attribution": s.tile_attribution, "tile_max_zoom": s.tile_max_zoom,
            "geocoder_url": s.geocoder_url or None, "base_domain": s.base_domain or None,
            "signups_open": s.signups_open, "public_url": s.public_url}


@router.get("/plans")
def public_plans(db: Session = Depends(public_db)):
    from everydaywash.models import Plan
    from everydaywash.platform_billing import GRACE_DAYS, plan_out
    rows = db.scalars(select(Plan).where(Plan.is_active).order_by(Plan.price, Plan.id)).all()
    return {"plans": [plan_out(p) for p in rows], "grace_days": GRACE_DAYS}


@router.get("/countries")
def list_countries():
    return {"countries": countries(), "currencies": currency_list()}


def _kinds(db: Session, tenant_ids: list[int]) -> dict[int, set[str]]:
    if not tenant_ids:
        return {}
    rows = db.execute(select(ServiceCategory.tenant_id, ServiceCategory.kind).join(
        Service, Service.category_id == ServiceCategory.id).where(
        ServiceCategory.tenant_id.in_(tenant_ids), Service.is_active, Service.is_public, Service.price > 0).distinct())
    out: dict[int, set[str]] = {}
    for tid, kind in rows:
        out.setdefault(tid, set()).add(kind)
    return out


def _from_prices(db: Session, tenant_ids: list[int]) -> dict[int, dict]:
    """The cheapest wash & fold price per shop, for "from 65/kg" on map cards."""
    if not tenant_ids:
        return {}
    rows = db.execute(select(Service.tenant_id, Service.unit, func.min(Service.price)).join(
        ServiceCategory, Service.category_id == ServiceCategory.id).where(
        Service.tenant_id.in_(tenant_ids), ServiceCategory.kind == "wash_fold", Service.is_active,
        Service.is_public, Service.price > 0, Service.unit.in_(["kg", "lb", "load"])).group_by(
        Service.tenant_id, Service.unit))
    out = {}
    for tid, unit, price in rows:
        if tid not in out or price < out[tid]["amount"]:
            out[tid] = {"amount": price, "unit": unit}
    return {k: {"amount": num(v["amount"]), "unit": v["unit"]} for k, v in out.items()}


def _km(lat1, lng1, lat2, lng2) -> float:
    p = math.pi / 180
    a = 0.5 - math.cos((lat2 - lat1) * p) / 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * (1 - math.cos((lng2 - lng1) * p)) / 2
    return 12742 * math.asin(math.sqrt(a))


@router.get("/shops")
def map_shops(q: str = "", lat: float | None = None, lng: float | None = None, radius_km: float | None = None,
              services: str = "", open_now: bool = False, delivery: bool = False, self_service: bool = False,
              drop_off: bool = False, bbox: str = "", limit: int = Query(500, le=1000),
              db: Session = Depends(public_db)):
    """Branches for the map. bbox is west,south,east,north."""
    stmt = select(Branch, Tenant).join(Tenant, Branch.tenant_id == Tenant.id).where(
        _listed(), Branch.is_public, Branch.is_active, Branch.lat.is_not(None), Branch.lng.is_not(None))
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Tenant.name.ilike(like), Branch.name.ilike(like), Branch.city.ilike(like),
                              Branch.region.ilike(like), Branch.address_line1.ilike(like), Branch.postal_code.ilike(like)))
    if bbox:
        try:
            w, s, e, n = (float(x) for x in bbox.split(","))
        except ValueError:
            raise HTTPException(422, "bbox must be west,south,east,north.") from None
        stmt = stmt.where(Branch.lat.between(s, n))
        stmt = stmt.where(Branch.lng.between(w, e) if w <= e else or_(Branch.lng >= w, Branch.lng <= e))
    if delivery:
        stmt = stmt.where(Branch.pickup_delivery)
    if self_service:
        stmt = stmt.where(Branch.self_service)
    if drop_off:
        stmt = stmt.where(Branch.drop_off)
    rows = db.execute(stmt).all()
    tids = list({t.id for _, t in rows})
    kinds = _kinds(db, tids)
    prices = _from_prices(db, tids)
    from everydaywash.routes.public_extras import rating_summary
    ratings = rating_summary(db, tids or [0])
    photos = dict(db.execute(select(BranchPhoto.branch_id, func.min(BranchPhoto.id)).where(
        BranchPhoto.branch_id.in_([b.id for b, _ in rows] or [0])).group_by(BranchPhoto.branch_id)).all())
    wanted = {k for k in services.split(",") if k}
    out = []
    now = datetime.now(UTC)
    for b, t in rows:
        # self-service depends on the branch having machines, not on the shop's price list
        k = (kinds.get(t.id, set()) - {"self_service"}) | ({"self_service"} if b.self_service else set())
        if wanted and not wanted <= k:
            continue
        st = hrs.status(b.hours or {}, b.timezone, now)
        if open_now and not st["open"]:
            continue
        dist = _km(lat, lng, b.lat, b.lng) if lat is not None and lng is not None else None
        if radius_km and dist is not None and dist > radius_km:
            continue
        out.append({
            "id": b.id, "shop": t.slug, "branch": b.slug, "name": t.name,
            "branch_name": b.name if b.name != t.name else None, "address": address_line(b), "city": b.city,
            "country": b.country, "lat": b.lat, "lng": b.lng, "open": st, "kinds": sorted(k),
            "self_service": b.self_service, "drop_off": b.drop_off, "pickup_delivery": b.pickup_delivery,
            "distance_km": round(dist, 2) if dist is not None else None, "photo_id": photos.get(b.id),
            "color": t.brand_color, "currency": t.currency, "locale": t.locale, "timezone": b.timezone,
            "from_price": prices.get(t.id) if t.show_prices_public else None,
            "rating": ratings.get(t.id, {}).get("rating"), "reviews": ratings.get(t.id, {}).get("reviews", 0),
        })
    out.sort(key=lambda r: (r["distance_km"] if r["distance_km"] is not None else 0, r["name"].lower()))
    return {"shops": out[:limit], "total": len(out)}


def _public_branch(db: Session, shop: str, branch: str | None) -> tuple[Tenant, Branch]:
    t = db.scalar(select(Tenant).where(Tenant.slug == shop.lower(), _listed()))
    if not t:
        raise HTTPException(404, "We couldn't find that laundromat. It may have moved or closed.")
    stmt = select(Branch).where(Branch.tenant_id == t.id, Branch.is_public, Branch.is_active)
    if branch:
        stmt = stmt.where(Branch.slug == branch.lower())
    b = db.scalar(stmt.order_by(Branch.id))
    if not b:
        raise HTTPException(404, "We couldn't find that laundromat. It may have moved or closed.")
    return t, b


@router.get("/shops/{shop}")
@router.get("/shops/{shop}/{branch}")
def shop_page(shop: str, branch: str | None = None, db: Session = Depends(public_db)):
    from everydaywash.routes.public_extras import public_reviews
    t, b = _public_branch(db, shop, branch)
    cats = db.scalars(select(ServiceCategory).where(ServiceCategory.tenant_id == t.id).order_by(
        ServiceCategory.sort, ServiceCategory.name)).all()
    svcs = db.scalars(select(Service).where(Service.tenant_id == t.id, Service.is_active, Service.is_public,
                                            Service.price > 0).order_by(Service.sort, Service.name)).all()
    groups = []
    for c in cats:
        items = [{"name": s.name, "description": s.description, "unit": s.unit, "min_qty": num(s.min_qty),
                  "is_addon": s.is_addon, "price": num(s.price) if t.show_prices_public else None}
                 for s in svcs if s.category_id == c.id]
        if items:
            groups.append({"name": c.name, "kind": c.kind, "services": items})
    turn = db.scalars(select(TurnaroundOption).where(TurnaroundOption.tenant_id == t.id, TurnaroundOption.is_active)
                      .order_by(TurnaroundOption.sort)).all()
    others = db.scalars(select(Branch).where(Branch.tenant_id == t.id, Branch.is_public, Branch.is_active,
                                             Branch.id != b.id).order_by(Branch.name)).all()
    photos = db.execute(select(BranchPhoto.id, BranchPhoto.caption).where(BranchPhoto.branch_id == b.id)
                        .order_by(BranchPhoto.sort, BranchPhoto.id)).all()
    return {
        "shop": {"slug": t.slug, "name": t.name, "color": t.brand_color, "website": t.website,
                 "currency": t.currency, "currency_decimals": decimals(t.currency), "locale": t.locale,
                 "tax_name": t.tax_name, "tax_rate": num(t.tax_rate), "prices_include_tax": t.prices_include_tax,
                 "show_prices": t.show_prices_public, "verified": bool(t.verified_at)},
        "branch": {"slug": b.slug, "name": b.name, "address": address_line(b), "address_line1": b.address_line1,
                   "address_line2": b.address_line2, "city": b.city, "region": b.region, "postal_code": b.postal_code,
                   "country": b.country, "lat": b.lat, "lng": b.lng, "timezone": b.timezone, "hours": b.hours or {},
                   "open": hrs.status(b.hours or {}, b.timezone), "description": b.description,
                   "phone": b.phone if b.show_phone else None,
                   "phone_display": format_phone(b.phone, t.country) if b.show_phone else None,
                   "email": b.email if b.show_email else None, "self_service": b.self_service,
                   "drop_off": b.drop_off, "pickup_delivery": b.pickup_delivery, "delivery_note": b.delivery_note},
        "services": groups,
        "turnaround": [{"name": o.name, "hours": o.hours, "surcharge_percent": num(o.surcharge_percent),
                        "surcharge_flat": num(o.surcharge_flat)} for o in turn] if t.show_prices_public else [],
        "photos": [{"id": pid, "caption": cap} for pid, cap in photos],
        "other_branches": [{"slug": o.slug, "name": o.name, "city": o.city} for o in others],
        "reviews": public_reviews(db, t, 10),
    }


@router.get("/photos/{photo_id}")
def photo(photo_id: int, db: Session = Depends(public_db)):
    row = db.execute(select(BranchPhoto, Branch, Tenant).join(Branch, BranchPhoto.branch_id == Branch.id)
                     .join(Tenant, Branch.tenant_id == Tenant.id)
                     .where(BranchPhoto.id == photo_id, _listed(), Branch.is_public, Branch.is_active)).first()
    if not row:
        raise HTTPException(404, "No such photo.")
    p = row[0]
    return Response(p.data, media_type=p.content_type, headers={"Cache-Control": "public, max-age=86400"})


# ---------------------------------------------------------------- order tracking


class TrackIn(BaseModel):
    shop: str
    ticket: str
    phone_last4: str


@router.post("/track")
def find_order(body: TrackIn, request: Request, db: Session = Depends(public_db)):
    key = request.client.host if request.client else "?"
    if track_throttle.blocked(key):
        raise HTTPException(429, "Too many lookups. Wait a few minutes and try again.")
    track_throttle.fail(key)
    t = db.scalar(select(Tenant).where(Tenant.slug == body.shop.lower(), Tenant.status == "active"))
    digits = "".join(ch for ch in body.ticket if ch.isdigit())
    last4 = "".join(ch for ch in body.phone_last4 if ch.isdigit())
    if not t or not digits or len(last4) != 4:
        raise HTTPException(404, "We couldn't find that order. Check the ticket number and phone digits.")
    o = db.scalar(select(Order).where(Order.tenant_id == t.id, Order.number == int(digits[-9:])))
    if not o or not o.customer.phone or not o.customer.phone.endswith(last4):
        raise HTTPException(404, "We couldn't find that order. Check the ticket number and phone digits.")
    return {"token": o.track_token}


@router.get("/track/{token}")
def track(token: str, db: Session = Depends(public_db)):
    o = db.scalar(select(Order).where(Order.track_token == token))
    if not o:
        raise HTTPException(404, "We couldn't find that order. The link may be mistyped.")
    t = db.get(Tenant, o.tenant_id)
    b = o.branch
    events = db.scalars(select(OrderEvent).where(OrderEvent.order_id == o.id).order_by(OrderEvent.at)).all()
    first = (o.customer.name or "").split(" ")[0]
    flow = ["received", "washing", "drying", "folding", "ready"]
    flow += ["out_for_delivery", "completed"] if o.fulfilment == "delivery" else ["completed"]
    return {
        "ticket": f"{t.ticket_prefix}{o.number}", "status": o.status, "status_label": STATUS_LABEL[o.status],
        "flow": [{"status": s, "label": STATUS_LABEL[s] if not (s == "ready" and o.fulfilment == "delivery") else "Ready"}
                 for s in flow],
        "customer_first_name": first, "received_at": iso(o.received_at), "due_at": iso(o.due_at),
        "ready_at": iso(o.ready_at), "completed_at": iso(o.completed_at), "fulfilment": o.fulfilment,
        "bags": o.bag_count, "total": num(o.total), "balance": num(o.total - o.paid),
        "history": [{"status": e.to_status, "label": STATUS_LABEL.get(e.to_status, e.to_status), "at": iso(e.at)}
                    for e in events],
        "shop": {"name": t.name, "slug": t.slug, "color": t.brand_color, "currency": t.currency, "locale": t.locale,
                 "listed": t.listing_status == "approved"},
        "branch": {"name": b.name, "slug": b.slug, "address": address_line(b),
                   "phone": b.phone if b.show_phone else None,
                   "phone_display": format_phone(b.phone, t.country) if b.show_phone else None,
                   "hours": b.hours or {}, "timezone": b.timezone, "open": hrs.status(b.hours or {}, b.timezone)},
    }


# ---------------------------------------------------------------- sign-up


@router.get("/slug-available")
def slug_available(slug: str, db: Session = Depends(public_db)):
    try:
        s = clean_slug(slug)
    except HTTPException as e:
        return {"available": False, "reason": e.detail}
    taken = db.scalar(select(func.count(Tenant.id)).where(Tenant.slug == s)) > 0
    return {"available": not taken, "slug": s, "reason": "That address is taken." if taken else None}


class SignupBranch(BaseModel):
    name: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    region: str | None = None
    postal_code: str | None = None
    lat: float | None = None
    lng: float | None = None
    phone: str | None = None
    hours: dict | None = None
    self_service: bool = False
    drop_off: bool = True
    pickup_delivery: bool = False


class SignupIn(BaseModel):
    shop_name: str
    slug: str
    country: str
    currency: str
    timezone: str
    locale: str
    weight_unit: str = "kg"
    tax_name: str = "Tax"
    tax_rate: Decimal = Decimal(0)
    prices_include_tax: bool = True
    owner_name: str
    email: str
    password: str
    branch: SignupBranch
    list_on_map: bool = True
    plan_id: int | None = None


@router.post("/signup")
def signup(body: SignupIn, request: Request, response: Response, db: Session = Depends(public_db)):
    s = get_settings()
    if not s.signups_open:
        raise HTTPException(403, "New shops can't sign up right now.")
    ip = request.client.host if request.client else "?"
    if signup_throttle.blocked(ip):
        raise HTTPException(429, "Too many sign-ups from this connection. Try again later.")
    slug = clean_slug(body.slug)
    if db.scalar(select(func.count(Tenant.id)).where(Tenant.slug == slug)):
        raise HTTPException(409, "That web address is taken. Try another.")
    country = (body.country or "").upper()
    if country not in country_codes():
        raise HTTPException(422, "Choose your country from the list.")
    currency = (body.currency or "").upper()
    if currency not in currency_codes():
        raise HTTPException(422, "Choose your currency from the list.")
    if body.weight_unit not in ("kg", "lb"):
        raise HTTPException(422, "Weight unit must be kg or lb.")
    if not (0 <= body.tax_rate <= 100):
        raise HTTPException(422, "The tax rate must be between 0 and 100 percent.")
    if p := password_problem(body.password):
        raise HTTPException(422, p)
    email = clean_email(body.email)
    lat, lng = clean_latlng(body.branch.lat, body.branch.lng)
    if lat is None:
        raise HTTPException(422, "Put your shop on the map: search for the address or drop the pin.")
    name = clean_text(body.shop_name, 120, "Shop name", True)
    tz = check_timezone(body.timezone)
    initials = "".join(w[0] for w in name.split() if w[:1].isalnum()).upper()[:3] or "LS"
    t = Tenant(slug=slug, name=name, country=country, currency=currency, locale=check_locale(body.locale),
               timezone=tz, weight_unit=body.weight_unit,
               tax_name=clean_text(body.tax_name, 30, "Tax name") or "Tax", tax_rate=body.tax_rate,
               prices_include_tax=body.prices_include_tax, ticket_prefix=f"{initials}-",
               listing_status="approved" if s.auto_approve else "pending", contact_email=email,
               verified_at=None, signup_ip=ip)
    db.add(t)
    db.flush()
    bn = clean_text(body.branch.name, 120, "Branch name") or name
    br = Branch(tenant_id=t.id, slug=slugify(body.branch.city or bn) or "main", name=bn, code="M",
                address_line1=clean_text(body.branch.address_line1, 200, "Address"),
                address_line2=clean_text(body.branch.address_line2, 200, "Address line 2"),
                city=clean_text(body.branch.city, 100, "City"), region=clean_text(body.branch.region, 100, "Region"),
                postal_code=clean_text(body.branch.postal_code, 20, "Postal code"), country=country, lat=lat, lng=lng,
                timezone=tz, phone=normalize_phone(body.branch.phone, country), email=email,
                hours=clean_hours(body.branch.hours), self_service=body.branch.self_service,
                drop_off=body.branch.drop_off, pickup_delivery=body.branch.pickup_delivery,
                is_public=body.list_on_map)
    db.add(br)
    owner = User(tenant_id=t.id, email=email, name=clean_text(body.owner_name, 120, "Your name", True), role="owner",
                 password_hash=hash_password(body.password))
    db.add(owner)
    db.flush()
    add_starter_catalog(db, t)
    from everydaywash.platform_billing import start_trial
    from everydaywash.routes.account import send_shop_verify
    start_trial(db, t, body.plan_id)
    audit.record(db, t.id, owner, "create", "shop", t.id, f"{t.name} signed up", request=request)
    db.commit()
    send_shop_verify(db, t, email, owner.name)
    signup_throttle.fail(ip)
    scope(db, t.id)
    start_session(db, request, response, user=owner)
    return {"slug": t.slug, "app_url": f"/s/{t.slug}/", "listing_status": t.listing_status}
