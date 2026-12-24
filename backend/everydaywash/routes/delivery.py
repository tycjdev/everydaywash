"""Pickup and delivery: jobs in time windows, drivers' routes in a sensible order, the driver's own list with
proof of delivery, recurring pickups, and bookings customers make on the public page."""

import math
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from everydaywash import audit, notify
from everydaywash.auth import Shop, need
from everydaywash.common import clean_latlng, clean_text, iso
from everydaywash.locale_data import format_phone, zone
from everydaywash.models import (
    Branch,
    Customer,
    CustomerAddress,
    Order,
    OrderEvent,
    Pickup,
    RecurringPickup,
    Route,
    Tenant,
    User,
)
from everydaywash.routes import orders as O

router = APIRouter(prefix="/api/s/{slug}", tags=["pickup and delivery"])
STATUSES = ("requested", "scheduled", "en_route", "done", "failed", "cancelled")


def window(branch: Branch, day: date, start: str, end: str) -> tuple[datetime, datetime]:
    """A time window on a day, in the branch's own time zone."""
    try:
        a = dtime.fromisoformat(start)
        b = dtime.fromisoformat(end)
    except ValueError:
        raise HTTPException(422, "Write times as HH:MM.") from None
    z = zone(branch.timezone)
    ws, we = datetime.combine(day, a, z), datetime.combine(day, b, z)
    if we <= ws:
        raise HTTPException(422, "The window must end after it starts.")
    return ws, we


def pickup_out(ctx: Shop, p: Pickup, c: Customer | None = None, o: Order | None = None) -> dict:
    c = c or ctx.db.get(Customer, p.customer_id)
    o = o or (ctx.db.get(Order, p.order_id) if p.order_id else None)
    return {"id": p.id, "kind": p.kind, "status": p.status, "source": p.source, "branch_id": p.branch_id, "route_id": p.route_id,
            "sequence": p.sequence, "address": p.address, "lat": p.lat, "lng": p.lng, "window_start": iso(p.window_start),
            "window_end": iso(p.window_end), "notes": p.notes, "proof_name": p.proof_name, "fail_reason": p.fail_reason,
            "completed_at": iso(p.completed_at),
            "customer": {"id": c.id, "name": c.name, "phone": c.phone, "phone_display": format_phone(c.phone, ctx.tenant.country)},
            "order": {"id": o.id, "ticket": f"{ctx.tenant.ticket_prefix}{o.number}", "status": o.status,
                      "balance": float(o.total - o.paid)} if o else None}


def _branch(ctx: Shop, branch_id: int) -> Branch:
    b = ctx.db.get(Branch, branch_id)
    if not b:
        raise HTTPException(422, "Pick a branch.")
    ids = ctx.branch_ids()
    if ids and b.id not in ids:
        raise HTTPException(403, "You work at other branches.")
    return b


def _day_range(b_tz: str, day: date) -> tuple[datetime, datetime]:
    z = zone(b_tz)
    s = datetime.combine(day, dtime(0), z)
    return s, s + timedelta(days=1)


@router.get("/pickups")
def pickups(day: date | None = None, status: str = "", branch_id: int | None = None,
            ctx: Shop = Depends(need("deliveries.manage"))):
    stmt = select(Pickup).where(Pickup.tenant_id == ctx.tid)
    if status == "requested":
        stmt = stmt.where(Pickup.status == "requested")
    else:
        day = day or datetime.now(zone(ctx.tenant.timezone)).date()
        a, b = _day_range(ctx.tenant.timezone, day)
        stmt = stmt.where(Pickup.window_start >= a - timedelta(hours=14), Pickup.window_start < b + timedelta(hours=14))
        if status:
            stmt = stmt.where(Pickup.status == status)
    if branch_id:
        stmt = stmt.where(Pickup.branch_id == branch_id)
    if ctx.branch_ids():
        stmt = stmt.where(Pickup.branch_id.in_(ctx.branch_ids()))
    rows = ctx.db.scalars(stmt.order_by(Pickup.route_id.nulls_first(), Pickup.sequence.nulls_last(), Pickup.window_start)).all()
    if status != "requested" and day:  # keep only jobs whose window starts on this day in their branch's zone
        tzs = {b.id: b.timezone for b in ctx.db.scalars(select(Branch).where(Branch.tenant_id == ctx.tid))}
        rows = [p for p in rows if p.window_start.astimezone(zone(tzs.get(p.branch_id, ctx.tenant.timezone))).date() == day]
    routes = ctx.db.scalars(select(Route).where(Route.tenant_id == ctx.tid, Route.day == day)).all() if day else []
    if ctx.branch_ids():
        routes = [r for r in routes if r.branch_id in ctx.branch_ids()]
    drivers = {u.id: u.name for u in ctx.db.scalars(select(User).where(User.tenant_id == ctx.tid))}
    return {"day": iso(day), "pickups": [pickup_out(ctx, p) for p in rows],
            "routes": [{"id": r.id, "name": r.name, "branch_id": r.branch_id, "driver_id": r.driver_id,
                        "driver_name": drivers.get(r.driver_id), "status": r.status} for r in routes]}


class PickupIn(BaseModel):
    branch_id: int
    customer_id: int
    kind: str
    day: date
    start: str
    end: str
    address_id: int | None = None
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    order_id: int | None = None
    notes: str | None = None
    route_id: int | None = None


def _resolve_address(ctx: Shop, c: Customer, body) -> tuple[str, float | None, float | None]:
    if body.address_id:
        a = ctx.db.get(CustomerAddress, body.address_id)
        if not a or a.customer_id != c.id:
            raise HTTPException(422, "Pick one of the customer's addresses.")
        text = ", ".join(x for x in [a.address_line1, a.address_line2, a.city, a.postal_code] if x)
        if a.notes:
            text += f" ({a.notes})"
        return text, a.lat, a.lng
    text = clean_text(body.address, 400, "Address")
    lat, lng = clean_latlng(body.lat, body.lng)
    if not text:
        text = ", ".join(x for x in [c.address_line1, c.address_line2, c.city, c.postal_code] if x)
        lat, lng = (lat, lng) if lat is not None else (c.lat, c.lng)
    if not text:
        raise HTTPException(422, "Add an address for the pickup or delivery.")
    return text, lat, lng


@router.post("/pickups")
def add_pickup(body: PickupIn, request: Request, ctx: Shop = Depends(need("deliveries.manage"))):
    b = _branch(ctx, body.branch_id)
    c = ctx.db.get(Customer, body.customer_id)
    if not c:
        raise HTTPException(422, "Pick a customer.")
    if body.kind not in ("pickup", "delivery"):
        raise HTTPException(422, "Choose pickup or delivery.")
    o = None
    if body.order_id:
        o = ctx.db.get(Order, body.order_id)
        if not o or o.customer_id != c.id:
            raise HTTPException(422, "That order belongs to someone else.")
        if o.status in ("completed", "cancelled"):
            raise HTTPException(409, f"That order is already {o.status}.")
    elif body.kind == "delivery":
        raise HTTPException(422, "A delivery needs the order it delivers.")
    ws, we = window(b, body.day, body.start, body.end)
    addr, lat, lng = _resolve_address(ctx, c, body)
    p = Pickup(tenant_id=ctx.tid, branch_id=b.id, customer_id=c.id, order_id=o.id if o else None, kind=body.kind, address=addr,
               lat=lat, lng=lng, window_start=ws, window_end=we, notes=clean_text(body.notes, 300, "Notes"), status="scheduled")
    if body.route_id:
        _route(ctx, body.route_id)
        p.route_id = body.route_id
    ctx.db.add(p)
    ctx.db.flush()
    if o and body.kind == "delivery" and o.fulfilment != "delivery":
        o.fulfilment, o.delivery_address = "delivery", addr
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "pickup", p.id, f"{body.kind.title()} for {c.name} on {body.day}", request=request)
    ctx.db.commit()
    return pickup_out(ctx, p, c, o)


class PickupEdit(BaseModel):
    day: date | None = None
    start: str | None = None
    end: str | None = None
    route_id: int | None = None
    sequence: int | None = None
    notes: str | None = None
    address: str | None = None


def _pickup(ctx: Shop, pickup_id: int, lock: bool = False) -> Pickup:
    stmt = select(Pickup).where(Pickup.id == pickup_id)
    p = ctx.db.scalar(stmt.with_for_update().execution_options(populate_existing=True) if lock else stmt)
    if not p:
        raise HTTPException(404, "No such pickup or delivery.")
    if ctx.user.role != "driver":  # a driver's reach is their route, checked where it matters
        _branch(ctx, p.branch_id)
    return p


@router.put("/pickups/{pickup_id}")
def edit_pickup(pickup_id: int, body: PickupEdit, request: Request, ctx: Shop = Depends(need("deliveries.manage"))):
    p = _pickup(ctx, pickup_id, lock=True)
    b = ctx.db.get(Branch, p.branch_id)
    if body.day and body.start and body.end:
        p.window_start, p.window_end = window(b, body.day, body.start, body.end)
    fields = body.model_fields_set
    if "route_id" in fields:
        if body.route_id:
            _route(ctx, body.route_id)
        p.route_id = body.route_id
    if "sequence" in fields:
        p.sequence = body.sequence
    if "notes" in fields:
        p.notes = clean_text(body.notes, 300, "Notes")
    if "address" in fields and body.address:
        p.address = clean_text(body.address, 400, "Address")
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "pickup", p.id, f"{p.kind.title()} #{p.id} changed", request=request)
    ctx.db.commit()
    return pickup_out(ctx, p)


@router.post("/pickups/{pickup_id}/confirm")
def confirm(pickup_id: int, request: Request, ctx: Shop = Depends(need("deliveries.manage"))):
    p = _pickup(ctx, pickup_id, lock=True)
    if p.status != "requested":
        raise HTTPException(409, "Only online requests need confirming.")
    p.status = "scheduled"
    c = ctx.db.get(Customer, p.customer_id)
    b = ctx.db.get(Branch, p.branch_id)
    notify.queue(ctx.db, ctx.tenant, c, "booking", {
        "first_name": c.name.split(" ")[0], "name": c.name, "shop": ctx.tenant.name, "branch": b.name,
        "window": f"{notify.when(ctx.tenant, p.window_start, b.timezone)} – {notify.when(ctx.tenant, p.window_end, b.timezone)}"})
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "pickup", p.id, f"Online pickup request from {c.name} confirmed", request=request)
    ctx.db.commit()
    return pickup_out(ctx, p, c)


class StatusIn(BaseModel):
    status: str
    proof_name: str | None = None
    reason: str | None = None


@router.post("/pickups/{pickup_id}/status")
def pickup_status(pickup_id: int, body: StatusIn, request: Request,
                  ctx: Shop = Depends(need("deliveries.manage", "deliveries.drive"))):
    p = _pickup(ctx, pickup_id)
    # the order is locked before its stop, the same way round as on the order page
    o = ctx.db.scalar(select(Order).where(Order.id == p.order_id).with_for_update()) if p.order_id else None
    p = _pickup(ctx, pickup_id, lock=True)
    driver = ctx.user.role == "driver"
    if driver:
        r = ctx.db.get(Route, p.route_id) if p.route_id else None
        if not r or r.driver_id != ctx.user.id:
            raise HTTPException(403, "This stop isn't on your route.")
    elif not ctx.can("deliveries.manage"):
        raise HTTPException(403, "Your role can't do that.")
    if body.status not in ("en_route", "done", "failed", "cancelled", "scheduled"):
        raise HTTPException(422, "That isn't a status for a pickup or delivery.")
    if body.status == "cancelled" and driver:
        raise HTTPException(403, "Ask the shop to cancel a stop.")
    if p.status in ("done", "cancelled") and body.status != "scheduled":
        raise HTTPException(409, "This stop is closed.")
    if o and p.kind == "delivery" and o.status == "cancelled" and body.status != "cancelled":
        raise HTTPException(409, "This order was cancelled, so there's nothing to deliver.")
    now = datetime.now(UTC)
    if body.status == "done" and p.kind == "delivery" and o:
        if o.total > o.paid and not o.customer.is_business:
            raise HTTPException(402, "The customer still owes money on this order. Take the payment before handing it over.")
        if o.status != "completed":
            ctx.db.add(OrderEvent(tenant_id=ctx.tid, order_id=o.id, from_status=o.status, to_status="completed", user_id=ctx.user.id,
                                  user_name=ctx.user.name, note=f"Delivered, received by {clean_text(body.proof_name, 120, 'Name') or 'customer'}"))
            o.on_account = o.total > o.paid
            o.status, o.completed_at = "completed", now
            o.ready_at = o.ready_at or now
            O.award_points(ctx, o)
            notify.queue_order(ctx.db, ctx.tenant, o, "completed")
    if body.status == "en_route" and p.kind == "delivery" and o and o.status == "ready":
        ctx.db.add(OrderEvent(tenant_id=ctx.tid, order_id=o.id, from_status="ready", to_status="out_for_delivery",
                              user_id=ctx.user.id, user_name=ctx.user.name))
        o.status = "out_for_delivery"
        notify.queue_order(ctx.db, ctx.tenant, o, "out_for_delivery")
    if body.status in ("failed", "cancelled", "scheduled") and p.kind == "delivery" and o and o.status == "out_for_delivery":
        ctx.db.add(OrderEvent(tenant_id=ctx.tid, order_id=o.id, from_status=o.status, to_status="ready", user_id=ctx.user.id,
                              user_name=ctx.user.name, note={"failed": "Couldn't be delivered, back at the shop",
                                                             "cancelled": "Delivery cancelled"}.get(body.status)))
        o.status = "ready"
    if body.status == "failed":
        p.fail_reason = clean_text(body.reason, 200, "Reason", True)
    if body.status == "done":
        p.proof_name = clean_text(body.proof_name, 120, "Received by")
        p.completed_at = now
    p.status = body.status
    audit.record(ctx.db, ctx.tid, ctx.user, "status", "pickup", p.id, f"{p.kind.title()} #{p.id}: {body.status}", request=request)
    ctx.db.commit()
    return pickup_out(ctx, p)


# ---------------------------------------------------------------- routes


class RouteIn(BaseModel):
    branch_id: int
    day: date
    driver_id: int | None = None
    name: str | None = None


def _route(ctx: Shop, route_id: int) -> Route:
    r = ctx.db.get(Route, route_id)
    if not r:
        raise HTTPException(422, "No such route.")
    _branch(ctx, r.branch_id)
    return r


@router.post("/routes")
def add_route(body: RouteIn, request: Request, ctx: Shop = Depends(need("deliveries.manage"))):
    b = _branch(ctx, body.branch_id)
    if body.driver_id:
        d = ctx.db.get(User, body.driver_id)
        if not d or not d.is_active:
            raise HTTPException(422, "Pick a driver from the list.")
    r = Route(tenant_id=ctx.tid, branch_id=b.id, day=body.day, driver_id=body.driver_id,
              name=clean_text(body.name, 80, "Name") or f"{b.name} {body.day.isoformat()}")
    ctx.db.add(r)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "route", r.id, f"Route {r.name} added", request=request)
    ctx.db.commit()
    return {"id": r.id, "name": r.name}


@router.put("/routes/{route_id}")
def edit_route(route_id: int, body: RouteIn, request: Request, ctx: Shop = Depends(need("deliveries.manage"))):
    r = _route(ctx, route_id)
    if body.driver_id and not ctx.db.get(User, body.driver_id):
        raise HTTPException(422, "Pick a driver from the list.")
    r.driver_id, r.day = body.driver_id, body.day
    r.name = clean_text(body.name, 80, "Name") or r.name
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "route", r.id, f"Route {r.name} changed", request=request)
    ctx.db.commit()
    return {"id": r.id, "name": r.name}


def _km(a, b) -> float:
    p = math.pi / 180
    x = 0.5 - math.cos((b[0] - a[0]) * p) / 2 + math.cos(a[0] * p) * math.cos(b[0] * p) * (1 - math.cos((b[1] - a[1]) * p)) / 2
    return 12742 * math.asin(math.sqrt(x))


@router.post("/routes/{route_id}/optimize")
def optimize(route_id: int, request: Request, ctx: Shop = Depends(need("deliveries.manage"))):
    """Order the stops by always driving to the nearest next stop, starting from the branch. Stops are kept
    inside their time windows where that clashes with distance: earlier windows go first."""
    r = _route(ctx, route_id)
    b = ctx.db.get(Branch, r.branch_id)
    stops = ctx.db.scalars(select(Pickup).where(Pickup.route_id == r.id, Pickup.status.in_(["scheduled", "en_route"]))).all()
    placed = [s for s in stops if s.lat is not None]
    unplaced = sorted((s for s in stops if s.lat is None), key=lambda s: s.window_start)
    order = []
    here = (b.lat, b.lng) if b.lat is not None else ((placed[0].lat, placed[0].lng) if placed else None)
    remaining = sorted(placed, key=lambda s: s.window_start)
    while remaining:
        first_window = remaining[0].window_start
        group = [s for s in remaining if s.window_start == first_window]  # same window: nearest first
        nxt = min(group, key=lambda s: _km(here, (s.lat, s.lng)))
        order.append(nxt)
        remaining.remove(nxt)
        here = (nxt.lat, nxt.lng)
    total = 0.0
    prev = (b.lat, b.lng) if b.lat is not None else None
    # stops already done keep their numbers, the rest follow on
    done = ctx.db.scalar(select(func.max(Pickup.sequence)).where(Pickup.route_id == r.id, Pickup.status.not_in(["scheduled", "en_route"]))) or 0
    for i, s in enumerate(order + unplaced, start=done + 1):
        s.sequence = i
        if prev and s.lat is not None:
            total += _km(prev, (s.lat, s.lng))
            prev = (s.lat, s.lng)
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "route", r.id, f"Route {r.name} put in order", request=request)
    ctx.db.commit()
    return {"stops": len(order + unplaced), "km": round(total, 1)}


@router.get("/my-route")
def my_route(day: date | None = None, ctx: Shop = Depends(need("deliveries.drive"))):
    day = day or datetime.now(zone(ctx.tenant.timezone)).date()
    routes = ctx.db.scalars(select(Route).where(Route.tenant_id == ctx.tid, Route.day == day,
                                                Route.driver_id == ctx.user.id)).all()
    out = []
    for r in routes:
        b = ctx.db.get(Branch, r.branch_id)
        stops = ctx.db.scalars(select(Pickup).where(Pickup.route_id == r.id).order_by(Pickup.sequence.nulls_last(),
                                                                                      Pickup.window_start)).all()
        out.append({"id": r.id, "name": r.name, "branch": {"name": b.name, "lat": b.lat, "lng": b.lng, "timezone": b.timezone},
                    "stops": [pickup_out(ctx, p) for p in stops]})
    return {"day": iso(day), "routes": out}


# ---------------------------------------------------------------- recurring pickups


class RecurringIn(BaseModel):
    branch_id: int
    customer_id: int
    weekday: int
    every_weeks: int = 1
    start: str
    end: str
    starts_on: date
    ends_on: date | None = None
    address_id: int | None = None
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    notes: str | None = None
    is_active: bool = True


def recurring_out(r: RecurringPickup, c: Customer) -> dict:
    return {"id": r.id, "branch_id": r.branch_id, "customer": {"id": c.id, "name": c.name}, "weekday": r.weekday,
            "every_weeks": r.every_weeks, "start": r.window_start.strftime("%H:%M"), "end": r.window_end.strftime("%H:%M"),
            "starts_on": iso(r.starts_on), "ends_on": iso(r.ends_on), "address": r.address, "notes": r.notes,
            "is_active": r.is_active}


@router.get("/recurring")
def recurring(ctx: Shop = Depends(need("deliveries.manage"))):
    rows = ctx.db.execute(select(RecurringPickup, Customer).join(Customer, RecurringPickup.customer_id == Customer.id)
                          .where(RecurringPickup.tenant_id == ctx.tid,
                                 RecurringPickup.branch_id.in_(ctx.branch_ids()) if ctx.branch_ids() else True)
                          .order_by(RecurringPickup.weekday)).all()
    return [recurring_out(r, c) for r, c in rows]


def _recurring_data(ctx: Shop, body: RecurringIn) -> dict:
    _branch(ctx, body.branch_id)
    c = ctx.db.get(Customer, body.customer_id)
    if not c:
        raise HTTPException(422, "Pick a customer.")
    if not (0 <= body.weekday <= 6) or not (1 <= body.every_weeks <= 8):
        raise HTTPException(422, "Pick a day of the week, and every 1 to 8 weeks.")
    try:
        a, b = dtime.fromisoformat(body.start), dtime.fromisoformat(body.end)
    except ValueError:
        raise HTTPException(422, "Write times as HH:MM.") from None
    if b <= a:
        raise HTTPException(422, "The window must end after it starts.")
    addr, lat, lng = _resolve_address(ctx, c, body)
    return {"branch_id": body.branch_id, "customer_id": c.id, "weekday": body.weekday, "every_weeks": body.every_weeks,
            "window_start": a, "window_end": b, "starts_on": body.starts_on, "ends_on": body.ends_on, "address": addr,
            "lat": lat, "lng": lng, "notes": clean_text(body.notes, 300, "Notes"), "is_active": body.is_active}


@router.post("/recurring")
def add_recurring(body: RecurringIn, request: Request, ctx: Shop = Depends(need("deliveries.manage"))):
    r = RecurringPickup(tenant_id=ctx.tid, **_recurring_data(ctx, body))
    ctx.db.add(r)
    ctx.db.flush()
    generate(ctx.db, ctx.tenant, days=14, only=r.id)
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "recurring", r.id, "Recurring pickup added", request=request)
    ctx.db.commit()
    return recurring_out(r, ctx.db.get(Customer, r.customer_id))


@router.put("/recurring/{rec_id}")
def edit_recurring(rec_id: int, body: RecurringIn, request: Request, ctx: Shop = Depends(need("deliveries.manage"))):
    r = ctx.db.get(RecurringPickup, rec_id)
    if not r:
        raise HTTPException(404, "No such recurring pickup.")
    _branch(ctx, r.branch_id)
    for k, v in _recurring_data(ctx, body).items():
        setattr(r, k, v)
    # future pickups not yet on a route follow the new schedule
    for p in ctx.db.scalars(select(Pickup).where(Pickup.recurring_id == r.id, Pickup.status == "scheduled",
                                                 Pickup.route_id.is_(None), Pickup.window_start > datetime.now(UTC))):
        ctx.db.delete(p)
    ctx.db.flush()
    if r.is_active:
        generate(ctx.db, ctx.tenant, days=14, only=r.id)
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "recurring", r.id, "Recurring pickup changed", request=request)
    ctx.db.commit()
    return recurring_out(r, ctx.db.get(Customer, r.customer_id))


def generate(db: Session, t: Tenant, days: int = 14, only: int | None = None) -> int:
    """Create the pickups that recurring schedules need over the next `days` days (db scoped to the shop)."""
    stmt = select(RecurringPickup).where(RecurringPickup.tenant_id == t.id, RecurringPickup.is_active)
    if only:
        stmt = stmt.where(RecurringPickup.id == only)
    made = 0
    today = datetime.now(zone(t.timezone)).date()
    for r in db.scalars(stmt):
        b = db.get(Branch, r.branch_id)
        z = zone(b.timezone)
        for i in range(days):
            d = today + timedelta(days=i)
            if d.weekday() != r.weekday or d < r.starts_on or (r.ends_on and d > r.ends_on):
                continue
            if ((d - r.starts_on).days // 7) % r.every_weeks:
                continue
            ws, we = datetime.combine(d, r.window_start, z), datetime.combine(d, r.window_end, z)
            exists = db.scalar(select(Pickup.id).where(Pickup.recurring_id == r.id, Pickup.window_start == ws))
            if exists:
                continue
            db.add(Pickup(tenant_id=t.id, branch_id=r.branch_id, customer_id=r.customer_id, kind="pickup", address=r.address,
                          lat=r.lat, lng=r.lng, window_start=ws, window_end=we, notes=r.notes, status="scheduled",
                          source="recurring", recurring_id=r.id))
            made += 1
    db.flush()
    return made


@router.post("/recurring/generate")
def generate_now(ctx: Shop = Depends(need("deliveries.manage"))):
    n = generate(ctx.db, ctx.tenant)
    ctx.db.commit()
    return {"created": n}


@router.get("/drivers")
def drivers(ctx: Shop = Depends(need("deliveries.manage"))):
    """People who can be put on a route: drivers first, then anyone else who might drive."""
    rows = ctx.db.scalars(select(User).where(User.tenant_id == ctx.tid, User.is_active).order_by(User.name)).all()
    rows.sort(key=lambda u: u.role != "driver")
    return [{"id": u.id, "name": u.name, "role": u.role} for u in rows]
