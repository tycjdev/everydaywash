"""Customers: contact details, preferences and their order history."""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from everydaywash import audit
from everydaywash.auth import Shop, need
from everydaywash.common import clean_email, clean_latlng, clean_text, iso, new_unsubscribe_token, num
from everydaywash.locale_data import format_phone, normalize_phone
from everydaywash.models import Counter, Customer, CustomerAddress, Order, PriceList

router = APIRouter(prefix="/api/s/{slug}", tags=["customers"])

PREF_KEYS = {"detergent", "softener", "fold", "starch", "hangers", "water", "drying", "other"}


def next_number(db: Session, tenant_id: int, name: str, start: int = 1) -> int:
    """Next number in a per-shop sequence. The upsert takes a row lock, so two counters never get the same."""
    stmt = insert(Counter).values(tenant_id=tenant_id, name=name, value=start).on_conflict_do_update(
        index_elements=[Counter.tenant_id, Counter.name], set_={"value": Counter.value + 1}).returning(Counter.value)
    return db.execute(stmt).scalar_one()


def customer_out(c: Customer, country: str, extra: dict | None = None) -> dict:
    return {"id": c.id, "code": c.code, "name": c.name, "phone": c.phone, "phone_display": format_phone(c.phone, country),
            "email": c.email, "address_line1": c.address_line1, "address_line2": c.address_line2, "city": c.city,
            "postal_code": c.postal_code, "lat": c.lat, "lng": c.lng, "notes": c.notes, "preferences": c.preferences or {},
            "price_list_id": c.price_list_id, "is_business": c.is_business, "tax_number": c.tax_number,
            "marketing_sms": c.marketing_sms, "marketing_email": c.marketing_email, "notify_sms": c.notify_sms,
            "notify_email": c.notify_email, "is_active": c.is_active, "created_at": iso(c.created_at), **(extra or {})}


def _stats(db: Session, ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    rows = db.execute(select(Order.customer_id, func.count(Order.id), func.max(Order.received_at),
                             func.coalesce(func.sum(Order.total - Order.paid).filter(Order.status != "cancelled"), 0))
                      .where(Order.customer_id.in_(ids)).group_by(Order.customer_id))
    return {cid: {"orders": n, "last_order_at": iso(last), "balance": num(bal)} for cid, n, last, bal in rows}


@router.get("/customers")
def customers(q: str = "", page: int = 1, ctx: Shop = Depends(need("customers.view"))):
    stmt = select(Customer).where(Customer.tenant_id == ctx.tid)
    if q.strip():
        term = q.strip()
        like = f"%{term}%"
        digits = "".join(ch for ch in term if ch.isdigit())
        conds = [Customer.name.ilike(like), Customer.email.ilike(like), Customer.code.ilike(like)]
        if len(digits) >= 3:
            conds.append(Customer.phone.like(f"%{digits.lstrip('0')}%"))
        stmt = stmt.where(or_(*conds))
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    per = 50
    rows = ctx.db.scalars(stmt.order_by(Customer.name).offset((max(page, 1) - 1) * per).limit(per)).all()
    stats = _stats(ctx.db, [c.id for c in rows])
    return {"total": total, "page": page, "per_page": per,
            "rows": [customer_out(c, ctx.tenant.country, stats.get(c.id, {"orders": 0, "balance": 0, "last_order_at": None}))
                     for c in rows]}


class CustomerIn(BaseModel):
    name: str
    phone: str | None = None
    email: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    postal_code: str | None = None
    lat: float | None = None
    lng: float | None = None
    notes: str | None = None
    preferences: dict = {}
    price_list_id: int | None = None
    is_business: bool = False
    tax_number: str | None = None
    marketing_sms: bool = False
    marketing_email: bool = False
    notify_sms: bool = True
    notify_email: bool = True
    is_active: bool = True


def _data(ctx: Shop, body: CustomerIn, current: Customer | None) -> dict:
    phone = normalize_phone(body.phone, ctx.tenant.country)
    if phone:
        other = ctx.db.scalar(select(Customer).where(Customer.tenant_id == ctx.tid, Customer.phone == phone,
                                                     Customer.id != (current.id if current else 0)))
        if other:
            raise HTTPException(409, f"That phone number already belongs to {other.name} ({other.code}).")
    if body.price_list_id is not None and not ctx.db.get(PriceList, body.price_list_id):
        raise HTTPException(422, "Pick a price list from the list.")
    prefs = {k: clean_text(str(v), 200, "Preference") for k, v in (body.preferences or {}).items()
             if k in PREF_KEYS and v not in (None, "")}
    lat, lng = clean_latlng(body.lat, body.lng)
    return {"name": clean_text(body.name, 120, "Name", True), "phone": phone,
            "email": clean_email(body.email, required=False),
            "address_line1": clean_text(body.address_line1, 200, "Address"),
            "address_line2": clean_text(body.address_line2, 200, "Address line 2"),
            "city": clean_text(body.city, 100, "City"), "postal_code": clean_text(body.postal_code, 20, "Postal code"),
            "lat": lat, "lng": lng, "notes": clean_text(body.notes, 1000, "Notes"), "preferences": prefs,
            "price_list_id": body.price_list_id, "is_business": body.is_business,
            "tax_number": clean_text(body.tax_number, 40, "Tax number"), "marketing_sms": body.marketing_sms,
            "marketing_email": body.marketing_email, "notify_sms": body.notify_sms, "notify_email": body.notify_email,
            "is_active": body.is_active}


@router.post("/customers")
def add_customer(body: CustomerIn, request: Request, ctx: Shop = Depends(need("customers.edit"))):
    data = _data(ctx, body, None)
    n = next_number(ctx.db, ctx.tid, "customer", 1)
    c = Customer(tenant_id=ctx.tid, code=f"C{n:05d}", unsubscribe_token=new_unsubscribe_token(), **data)
    ctx.db.add(c)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "customer", c.id, f"Customer {c.name} added", request=request)
    ctx.db.commit()
    return customer_out(c, ctx.tenant.country, {"orders": 0, "balance": 0, "last_order_at": None})


def _get(ctx: Shop, customer_id: int) -> Customer:
    c = ctx.db.get(Customer, customer_id)
    if not c:
        raise HTTPException(404, "No such customer.")
    return c


@router.get("/customers/{customer_id}")
def customer(customer_id: int, ctx: Shop = Depends(need("customers.view"))):
    c = _get(ctx, customer_id)
    stmt = select(Order).where(Order.customer_id == c.id)
    if ctx.branch_ids():
        stmt = stmt.where(Order.branch_id.in_(ctx.branch_ids()))
    orders = ctx.db.scalars(stmt.order_by(Order.received_at.desc()).limit(100)).all()
    t = ctx.tenant
    return customer_out(c, t.country, _stats(ctx.db, [c.id]).get(c.id, {"orders": 0, "balance": 0, "last_order_at": None})) | {
        "history": [{"id": o.id, "ticket": f"{t.ticket_prefix}{o.number}", "status": o.status,
                     "received_at": iso(o.received_at), "due_at": iso(o.due_at), "total": num(o.total),
                     "balance": num(o.total - o.paid), "branch_id": o.branch_id} for o in orders]}


@router.put("/customers/{customer_id}")
def edit_customer(customer_id: int, body: CustomerIn, request: Request, ctx: Shop = Depends(need("customers.edit"))):
    c = _get(ctx, customer_id)
    changes = audit.diff(c, _data(ctx, body, c))
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "customer", c.id, f"Customer {c.name} changed", changes, request)
    ctx.db.commit()
    return customer_out(c, ctx.tenant.country, _stats(ctx.db, [c.id]).get(c.id, {"orders": 0, "balance": 0}))


# ---------------------------------------------------------------- several addresses per customer


class AddressIn(BaseModel):
    label: str
    address_line1: str
    address_line2: str | None = None
    city: str | None = None
    postal_code: str | None = None
    lat: float | None = None
    lng: float | None = None
    notes: str | None = None
    is_default: bool = False


def address_out(a: CustomerAddress) -> dict:
    return {"id": a.id, "label": a.label, "address_line1": a.address_line1, "address_line2": a.address_line2, "city": a.city,
            "postal_code": a.postal_code, "lat": a.lat, "lng": a.lng, "notes": a.notes, "is_default": a.is_default,
            "text": ", ".join(x for x in [a.address_line1, a.address_line2, a.city, a.postal_code] if x)}


@router.get("/customers/{customer_id}/addresses")
def addresses(customer_id: int, ctx: Shop = Depends(need("customers.view"))):
    _get(ctx, customer_id)
    rows = ctx.db.scalars(select(CustomerAddress).where(CustomerAddress.customer_id == customer_id)
                          .order_by(CustomerAddress.is_default.desc(), CustomerAddress.label)).all()
    return [address_out(a) for a in rows]


def _save_address(ctx: Shop, c: Customer, a: CustomerAddress, body: AddressIn) -> None:
    lat, lng = clean_latlng(body.lat, body.lng)
    a.label = clean_text(body.label, 40, "Label", True)
    a.address_line1 = clean_text(body.address_line1, 200, "Address", True)
    a.address_line2 = clean_text(body.address_line2, 200, "Address line 2")
    a.city = clean_text(body.city, 100, "City")
    a.postal_code = clean_text(body.postal_code, 20, "Postal code")
    a.lat, a.lng = lat, lng
    a.notes = clean_text(body.notes, 300, "Notes")
    a.is_default = body.is_default
    if body.is_default:
        for other in ctx.db.scalars(select(CustomerAddress).where(CustomerAddress.customer_id == c.id, CustomerAddress.id != (a.id or 0))):
            other.is_default = False


@router.post("/customers/{customer_id}/addresses")
def add_address(customer_id: int, body: AddressIn, request: Request, ctx: Shop = Depends(need("customers.edit"))):
    c = _get(ctx, customer_id)
    a = CustomerAddress(tenant_id=ctx.tid, customer_id=c.id, label="", address_line1="")
    ctx.db.add(a)
    _save_address(ctx, c, a, body)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "customer", c.id, f"Address {a.label} added for {c.name}", request=request)
    ctx.db.commit()
    return address_out(a)


@router.put("/customers/{customer_id}/addresses/{address_id}")
def edit_address(customer_id: int, address_id: int, body: AddressIn, request: Request, ctx: Shop = Depends(need("customers.edit"))):
    c = _get(ctx, customer_id)
    a = ctx.db.get(CustomerAddress, address_id)
    if not a or a.customer_id != c.id:
        raise HTTPException(404, "No such address.")
    _save_address(ctx, c, a, body)
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "customer", c.id, f"Address {a.label} changed for {c.name}", request=request)
    ctx.db.commit()
    return address_out(a)


@router.delete("/customers/{customer_id}/addresses/{address_id}")
def delete_address(customer_id: int, address_id: int, request: Request, ctx: Shop = Depends(need("customers.edit"))):
    c = _get(ctx, customer_id)
    a = ctx.db.get(CustomerAddress, address_id)
    if not a or a.customer_id != c.id:
        raise HTTPException(404, "No such address.")
    ctx.db.delete(a)
    audit.record(ctx.db, ctx.tid, ctx.user, "delete", "customer", c.id, f"Address removed for {c.name}", request=request)
    ctx.db.commit()
    return {"ok": True}
