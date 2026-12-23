"""Running the shop floor: washers and dryers with their loads, supplies with low-stock alerts, partners work
is sent out to, and the staff time clock with quick PIN switching at a shared counter."""

import csv
import io
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from everydaywash import audit
from everydaywash.auth import Shop, need, shop_cookie, signed_in, start_session
from everydaywash.common import clean_email, clean_text, csv_safe, iso, login_throttle, num
from everydaywash.locale_data import normalize_phone, zone
from everydaywash.models import Branch, Machine, MachineLoad, Order, Partner, Supply, SupplyMove, TimeEntry, User
from everydaywash.security import hash_password, verify_password

router = APIRouter(prefix="/api/s/{slug}", tags=["operations"])


def _branch_ok(ctx: Shop, branch_id: int) -> Branch:
    b = ctx.db.get(Branch, branch_id)
    if not b:
        raise HTTPException(422, "Pick a branch.")
    if ctx.branch_ids() and b.id not in ctx.branch_ids():
        raise HTTPException(403, "You work at other branches.")
    return b


# ---------------------------------------------------------------- machines and loads


class MachineIn(BaseModel):
    branch_id: int
    code: str
    kind: str
    make_model: str | None = None
    capacity_kg: Decimal | None = None
    status: str = "available"
    notes: str | None = None


def machine_out(m: Machine, load: MachineLoad | None, order_ticket: str | None) -> dict:
    return {"id": m.id, "branch_id": m.branch_id, "code": m.code, "kind": m.kind, "make_model": m.make_model,
            "capacity_kg": num(m.capacity_kg), "status": m.status, "notes": m.notes,
            "load": {"id": load.id, "cycle": load.cycle, "started_at": iso(load.started_at), "order_id": load.order_id,
                     "ticket": order_ticket} if load else None}


@router.get("/machines")
def machines(branch_id: int | None = None, ctx: Shop = Depends(need("orders.view"))):
    stmt = select(Machine).where(Machine.tenant_id == ctx.tid)
    if branch_id:
        stmt = stmt.where(Machine.branch_id == branch_id)
    if ctx.branch_ids():
        stmt = stmt.where(Machine.branch_id.in_(ctx.branch_ids()))
    out = []
    for m in ctx.db.scalars(stmt.order_by(Machine.branch_id, Machine.kind.desc(), Machine.code)):
        load = ctx.db.scalar(select(MachineLoad).where(MachineLoad.machine_id == m.id, MachineLoad.ended_at.is_(None)))
        ticket = None
        if load and load.order_id:
            o = ctx.db.get(Order, load.order_id)
            ticket = f"{ctx.tenant.ticket_prefix}{o.number}" if o else None
        out.append(machine_out(m, load, ticket))
    return out


def _machine_data(ctx: Shop, body: MachineIn, current: Machine | None) -> dict:
    _branch_ok(ctx, body.branch_id)
    if body.kind not in ("washer", "dryer", "press", "other"):
        raise HTTPException(422, "Pick washer, dryer, press or other.")
    if body.status not in ("available", "in_use", "out_of_order"):
        raise HTTPException(422, "Pick a status.")
    code = clean_text(body.code, 20, "Machine number", True).upper()
    if ctx.db.scalar(select(Machine.id).where(Machine.tenant_id == ctx.tid, Machine.branch_id == body.branch_id,
                                              Machine.code == code, Machine.id != (current.id if current else 0))):
        raise HTTPException(409, "Another machine at this branch has that number.")
    return {"branch_id": body.branch_id, "code": code, "kind": body.kind, "make_model": clean_text(body.make_model, 120, "Make"),
            "capacity_kg": body.capacity_kg, "status": body.status, "notes": clean_text(body.notes, 300, "Notes")}


@router.post("/machines")
def add_machine(body: MachineIn, request: Request, ctx: Shop = Depends(need("branches.edit"))):
    m = Machine(tenant_id=ctx.tid, **_machine_data(ctx, body, None))
    ctx.db.add(m)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "machine", m.id, f"{m.kind.title()} {m.code} added", request=request)
    ctx.db.commit()
    return machine_out(m, None, None)


@router.put("/machines/{machine_id}")
def edit_machine(machine_id: int, body: MachineIn, request: Request, ctx: Shop = Depends(need("machines.use"))):
    m = ctx.db.get(Machine, machine_id)
    if not m:
        raise HTTPException(404, "No such machine.")
    _branch_ok(ctx, m.branch_id)
    data = _machine_data(ctx, body, m)
    if not ctx.can("branches.edit"):  # counter staff may only report a machine broken or fixed
        data = {"status": data["status"], "notes": data["notes"]}
    changes = audit.diff(m, data)
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "machine", m.id, f"{m.kind.title()} {m.code} changed", changes, request)
    ctx.db.commit()
    return machine_out(m, None, None)


class LoadIn(BaseModel):
    order_id: int | None = None
    ticket: str | None = None
    cycle: str | None = None


@router.post("/machines/{machine_id}/start")
def start_load(machine_id: int, body: LoadIn, request: Request, ctx: Shop = Depends(need("machines.use"))):
    m = ctx.db.scalar(select(Machine).where(Machine.id == machine_id).with_for_update())
    if not m:
        raise HTTPException(404, "No such machine.")
    _branch_ok(ctx, m.branch_id)
    if m.status == "out_of_order":
        raise HTTPException(409, "This machine is out of order.")
    if m.status == "in_use":
        raise HTTPException(409, "This machine is already running.")
    o = None
    if body.order_id:
        o = ctx.db.get(Order, body.order_id)
    elif body.ticket and body.ticket.strip():
        digits = "".join(c for c in body.ticket if c.isdigit())
        o = ctx.db.scalar(select(Order).where(Order.tenant_id == ctx.tid, Order.number == int(digits[-9:]))) if digits else None
        if not o:
            raise HTTPException(404, f"No order matches “{body.ticket.strip()}”.")
    if o and o.status in ("completed", "cancelled"):
        raise HTTPException(409, "That order is closed.")
    if o and o.branch_id != m.branch_id:
        raise HTTPException(409, "That order is at another branch. Check the ticket number.")
    load = MachineLoad(tenant_id=ctx.tid, machine_id=m.id, order_id=o.id if o else None, cycle=clean_text(body.cycle, 60, "Cycle"),
                       user_id=ctx.user.id)
    ctx.db.add(load)
    m.status = "in_use"
    # the order moves along with the machine it goes into
    step = {"washer": "washing", "dryer": "drying"}.get(m.kind)
    if o and step and o.status in ("received", "washing") and o.status != step:
        from everydaywash.routes.orders import FLOW, _event
        if FLOW.index(step) > FLOW.index(o.status):
            _event(ctx, o, o.status, step, f"In {m.kind} {m.code}")
            o.status = step
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "machine", m.id, f"{m.kind.title()} {m.code} started", request=request)
    ctx.db.commit()
    return {"ok": True}


@router.post("/machines/{machine_id}/finish")
def finish_load(machine_id: int, request: Request, ctx: Shop = Depends(need("machines.use"))):
    m = ctx.db.scalar(select(Machine).where(Machine.id == machine_id).with_for_update())
    if not m:
        raise HTTPException(404, "No such machine.")
    _branch_ok(ctx, m.branch_id)
    load = ctx.db.scalar(select(MachineLoad).where(MachineLoad.machine_id == m.id, MachineLoad.ended_at.is_(None)))
    if load:
        load.ended_at = datetime.now(UTC)
    if m.status == "in_use":
        m.status = "available"
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "machine", m.id, f"{m.kind.title()} {m.code} finished", request=request)
    ctx.db.commit()
    return {"ok": True}


@router.get("/machines/{machine_id}/history")
def machine_history(machine_id: int, ctx: Shop = Depends(need("orders.view"))):
    m = ctx.db.get(Machine, machine_id)
    if not m:
        raise HTTPException(404, "No such machine.")
    _branch_ok(ctx, m.branch_id)
    rows = ctx.db.execute(select(MachineLoad, Order.number).join(Order, MachineLoad.order_id == Order.id, isouter=True)
                          .where(MachineLoad.machine_id == m.id).order_by(MachineLoad.started_at.desc()).limit(100)).all()
    return [{"started_at": iso(ld.started_at), "ended_at": iso(ld.ended_at), "cycle": ld.cycle,
             "ticket": f"{ctx.tenant.ticket_prefix}{n}" if n else None} for ld, n in rows]


# ---------------------------------------------------------------- supplies


class SupplyIn(BaseModel):
    branch_id: int
    name: str
    unit: str
    reorder_at: Decimal | None = None
    unit_cost: Decimal | None = None


def supply_out(s: Supply) -> dict:
    return {"id": s.id, "branch_id": s.branch_id, "name": s.name, "unit": s.unit, "on_hand": num(s.on_hand),
            "reorder_at": num(s.reorder_at), "unit_cost": num(s.unit_cost),
            "low": s.reorder_at is not None and s.on_hand <= s.reorder_at}


@router.get("/supplies")
def supplies(branch_id: int | None = None, low: bool = False, ctx: Shop = Depends(need("supplies.manage"))):
    stmt = select(Supply).where(Supply.tenant_id == ctx.tid)
    if branch_id:
        stmt = stmt.where(Supply.branch_id == branch_id)
    if ctx.branch_ids():
        stmt = stmt.where(Supply.branch_id.in_(ctx.branch_ids()))
    rows = [supply_out(s) for s in ctx.db.scalars(stmt.order_by(Supply.name))]
    return [r for r in rows if r["low"]] if low else rows


@router.post("/supplies")
def add_supply(body: SupplyIn, request: Request, ctx: Shop = Depends(need("supplies.manage"))):
    _branch_ok(ctx, body.branch_id)
    s = Supply(tenant_id=ctx.tid, branch_id=body.branch_id, name=clean_text(body.name, 120, "Name", True),
               unit=clean_text(body.unit, 20, "Unit", True), reorder_at=body.reorder_at, unit_cost=body.unit_cost, on_hand=0)
    ctx.db.add(s)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "supply", s.id, f"Supply {s.name} added", request=request)
    ctx.db.commit()
    return supply_out(s)


@router.put("/supplies/{supply_id}")
def edit_supply(supply_id: int, body: SupplyIn, request: Request, ctx: Shop = Depends(need("supplies.manage"))):
    s = ctx.db.get(Supply, supply_id)
    if not s:
        raise HTTPException(404, "No such supply.")
    _branch_ok(ctx, s.branch_id)
    changes = audit.diff(s, {"name": clean_text(body.name, 120, "Name", True), "unit": clean_text(body.unit, 20, "Unit", True),
                             "reorder_at": body.reorder_at, "unit_cost": body.unit_cost})
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "supply", s.id, f"Supply {s.name} changed", changes, request)
    ctx.db.commit()
    return supply_out(s)


class MoveIn(BaseModel):
    reason: str
    qty: Decimal = Field(ge=0)


@router.post("/supplies/{supply_id}/moves")
def move_supply(supply_id: int, body: MoveIn, request: Request, ctx: Shop = Depends(need("supplies.manage"))):
    """received / used / waste change the stock by qty; count sets it to qty."""
    s = ctx.db.scalar(select(Supply).where(Supply.id == supply_id).with_for_update())
    if not s:
        raise HTTPException(404, "No such supply.")
    _branch_ok(ctx, s.branch_id)
    if body.reason not in ("received", "used", "waste", "count"):
        raise HTTPException(422, "Pick received, used, waste or count.")
    change = body.qty if body.reason == "received" else (body.qty - s.on_hand if body.reason == "count" else -body.qty)
    if s.on_hand + change < 0:
        raise HTTPException(422, f"There are only {num(s.on_hand)} {s.unit} on hand.")
    s.on_hand += change
    ctx.db.add(SupplyMove(tenant_id=ctx.tid, supply_id=s.id, change=change, reason=body.reason, user_id=ctx.user.id))
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "supply", s.id, f"{s.name}: {body.reason} {num(body.qty)} {s.unit}",
                 request=request)
    ctx.db.commit()
    return supply_out(s)


@router.get("/supplies/{supply_id}/moves")
def supply_moves(supply_id: int, ctx: Shop = Depends(need("supplies.manage"))):
    s = ctx.db.get(Supply, supply_id)
    if not s:
        raise HTTPException(404, "No such supply.")
    _branch_ok(ctx, s.branch_id)
    rows = ctx.db.execute(select(SupplyMove, User.name).join(User, SupplyMove.user_id == User.id, isouter=True)
                          .where(SupplyMove.supply_id == supply_id).order_by(SupplyMove.at.desc()).limit(100)).all()
    return [{"at": iso(m.at), "change": num(m.change), "reason": m.reason, "user_name": n} for m, n in rows]


# ---------------------------------------------------------------- partners


class PartnerIn(BaseModel):
    name: str
    kind: str = "plant"
    phone: str | None = None
    email: str | None = None
    notes: str | None = None
    is_active: bool = True


def partner_out(p: Partner) -> dict:
    return {"id": p.id, "name": p.name, "kind": p.kind, "phone": p.phone, "email": p.email, "notes": p.notes, "is_active": p.is_active}


@router.get("/partners")
def partners(ctx: Shop = Depends(need("orders.view"))):
    return [partner_out(p) for p in ctx.db.scalars(select(Partner).where(Partner.tenant_id == ctx.tid).order_by(Partner.name))]


def _partner_data(ctx: Shop, body: PartnerIn) -> dict:
    if body.kind not in ("plant", "tailor", "shoes", "other"):
        raise HTTPException(422, "Pick what kind of partner it is.")
    return {"name": clean_text(body.name, 120, "Name", True), "kind": body.kind,
            "phone": normalize_phone(body.phone, ctx.tenant.country), "email": clean_email(body.email, required=False),
            "notes": clean_text(body.notes, 300, "Notes"), "is_active": body.is_active}


@router.post("/partners")
def add_partner(body: PartnerIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    p = Partner(tenant_id=ctx.tid, **_partner_data(ctx, body))
    ctx.db.add(p)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "partner", p.id, f"Partner {p.name} added", request=request)
    ctx.db.commit()
    return partner_out(p)


@router.put("/partners/{partner_id}")
def edit_partner(partner_id: int, body: PartnerIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    p = ctx.db.get(Partner, partner_id)
    if not p:
        raise HTTPException(404, "No such partner.")
    changes = audit.diff(p, _partner_data(ctx, body))
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "partner", p.id, f"Partner {p.name} changed", changes, request)
    ctx.db.commit()
    return partner_out(p)


# ---------------------------------------------------------------- time clock


def _open_entry(ctx: Shop, user_id: int) -> TimeEntry | None:
    return ctx.db.scalar(select(TimeEntry).where(TimeEntry.user_id == user_id, TimeEntry.clock_out.is_(None)))


@router.get("/time/me")
def my_time(ctx: Shop = Depends(signed_in)):
    e = _open_entry(ctx, ctx.user.id)
    return {"clocked_in": bool(e), "since": iso(e.clock_in) if e else None}


class ClockIn(BaseModel):
    branch_id: int | None = None
    note: str | None = None


@router.post("/time/clock-in")
def clock_in(body: ClockIn, request: Request, ctx: Shop = Depends(signed_in)):
    if _open_entry(ctx, ctx.user.id):
        raise HTTPException(409, "You're already clocked in.")
    if body.branch_id:
        _branch_ok(ctx, body.branch_id)
    e = TimeEntry(tenant_id=ctx.tid, user_id=ctx.user.id, branch_id=body.branch_id, clock_in=datetime.now(UTC),
                  note=clean_text(body.note, 200, "Note"))
    ctx.db.add(e)
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "time", ctx.user.id, f"{ctx.user.name} clocked in", request=request)
    ctx.db.commit()
    return {"clocked_in": True, "since": iso(e.clock_in)}


@router.post("/time/clock-out")
def clock_out(request: Request, ctx: Shop = Depends(signed_in)):
    e = _open_entry(ctx, ctx.user.id)
    if not e:
        raise HTTPException(409, "You're not clocked in.")
    e.clock_out = datetime.now(UTC)
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "time", ctx.user.id, f"{ctx.user.name} clocked out", request=request)
    ctx.db.commit()
    return {"clocked_in": False, "since": None}


def _hours(e: TimeEntry, until: datetime) -> float:
    end = e.clock_out or until
    return round((end - e.clock_in).total_seconds() / 3600, 2)


@router.get("/time")
def timesheet(start: date, end: date, user_id: int | None = None, format: str = "json",
              ctx: Shop = Depends(need("people.manage"))):
    z = zone(ctx.tenant.timezone)
    a = datetime.combine(start, datetime.min.time(), z)
    b = datetime.combine(end, datetime.min.time(), z) + timedelta(days=1)
    stmt = select(TimeEntry, User).join(User, TimeEntry.user_id == User.id).where(
        TimeEntry.tenant_id == ctx.tid, TimeEntry.clock_in >= a, TimeEntry.clock_in < b)
    if user_id:
        stmt = stmt.where(TimeEntry.user_id == user_id)
    rows = ctx.db.execute(stmt.order_by(User.name, TimeEntry.clock_in)).all()
    now = datetime.now(UTC)
    entries = [{"id": e.id, "user_id": u.id, "user_name": u.name, "clock_in": iso(e.clock_in), "clock_out": iso(e.clock_out),
                "hours": _hours(e, now), "open": e.clock_out is None, "note": e.note, "edited_by": e.edited_by} for e, u in rows]
    totals: dict[str, float] = {}
    for x in entries:
        totals[x["user_name"]] = round(totals.get(x["user_name"], 0) + x["hours"], 2)
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Person", "Clock in", "Clock out", "Hours", "Note"])
        for e, u in rows:
            w.writerow([csv_safe(u.name), e.clock_in.astimezone(z).strftime("%Y-%m-%d %H:%M"),
                        e.clock_out.astimezone(z).strftime("%Y-%m-%d %H:%M") if e.clock_out else "", _hours(e, now),
                        csv_safe(e.note or "")])
        w.writerow([])
        for name, h in totals.items():
            w.writerow([csv_safe(name), "", "Total", h, ""])
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="hours-{start}-{end}.csv"'})
    return {"entries": entries, "totals": [{"user_name": k, "hours": v} for k, v in totals.items()]}


class TimeFix(BaseModel):
    clock_in: datetime
    clock_out: datetime | None = None
    note: str | None = None


@router.put("/time/{entry_id}")
def fix_time(entry_id: int, body: TimeFix, request: Request, ctx: Shop = Depends(need("people.manage"))):
    e = ctx.db.get(TimeEntry, entry_id)
    if not e:
        raise HTTPException(404, "No such time entry.")
    if body.clock_out and body.clock_out <= body.clock_in:
        raise HTTPException(422, "Clock out must be after clock in.")
    changes = audit.diff(e, {"clock_in": body.clock_in, "clock_out": body.clock_out, "note": clean_text(body.note, 200, "Note")})
    e.edited_by = ctx.user.name
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "time", e.id, "Time entry corrected", changes, request)
    ctx.db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- PIN quick switch


class PinSet(BaseModel):
    pin: str | None


@router.put("/me/pin")
def set_pin(body: PinSet, request: Request, ctx: Shop = Depends(signed_in)):
    if body.pin:
        if not body.pin.isdigit() or not 4 <= len(body.pin) <= 8:
            raise HTTPException(422, "Use 4 to 8 digits for your PIN.")
        ctx.user.pin_hash = hash_password(body.pin)
    else:
        ctx.user.pin_hash = None
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "user", ctx.user.id, f"{ctx.user.name} {'set' if body.pin else 'removed'} a PIN",
                 request=request)
    ctx.db.commit()
    return {"ok": True, "has_pin": bool(ctx.user.pin_hash)}


@router.get("/switch-users")
def switch_users(ctx: Shop = Depends(signed_in)):
    """People who can quick-switch in on this counter: same branches, with a PIN set."""
    rows = ctx.db.scalars(select(User).where(User.tenant_id == ctx.tid, User.is_active, User.pin_hash.is_not(None))
                          .order_by(User.name)).all()
    return [{"id": u.id, "name": u.name, "role": u.role} for u in rows]


class PinIn(BaseModel):
    user_id: int
    pin: str


@router.post("/auth/pin")
def pin_switch(body: PinIn, request: Request, response: Response, ctx: Shop = Depends(signed_in)):
    """Hand a signed-in counter over to a colleague with their PIN. Works only from a browser that is already
    signed in to this shop, so a PIN alone never gets anyone in from outside."""
    key = f"pin|{ctx.tid}|{request.client.host if request.client else ''}"
    if login_throttle.blocked(key):
        raise HTTPException(429, "Too many tries. Wait 15 minutes, or sign in with email and password.")
    u = ctx.db.get(User, body.user_id)
    if not u or not u.is_active or not u.pin_hash or not verify_password(body.pin, u.pin_hash):
        login_throttle.fail(key)
        raise HTTPException(401, "That PIN isn't right.")
    login_throttle.clear(key)
    from everydaywash.auth import end_session
    end_session(ctx.db, request, response, shop_cookie(ctx.tid))
    sess = start_session(ctx.db, request, response, user=u)
    audit.record(ctx.db, ctx.tid, u, "login", "user", u.id, f"{u.name} switched in with their PIN", request=request)
    ctx.db.commit()
    from everydaywash.routes.shop import _payload
    ctx.user, ctx.sess = u, sess
    return _payload(ctx)
