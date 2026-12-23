"""Services, categories, price lists and turnaround options."""

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select

from everydaywash import audit
from everydaywash.auth import Shop, need, signed_in
from everydaywash.common import clean_text, num
from everydaywash.locale_data import money
from everydaywash.models import (
    CATEGORY_KINDS,
    UNITS,
    Branch,
    Customer,
    OrderLine,
    PriceList,
    PriceListItem,
    Service,
    ServiceCategory,
    TurnaroundOption,
)

router = APIRouter(prefix="/api/s/{slug}", tags=["catalogue"])


def service_out(s: Service) -> dict:
    return {"id": s.id, "category_id": s.category_id, "code": s.code, "name": s.name, "description": s.description,
            "unit": s.unit, "price": num(s.price), "min_qty": num(s.min_qty), "is_addon": s.is_addon,
            "taxable": s.taxable, "tax_rate_id": s.tax_rate_id, "is_public": s.is_public, "is_active": s.is_active, "sort": s.sort}


@router.get("/catalog")
def catalog(ctx: Shop = Depends(signed_in)):
    """Everything the order screen and the price pages need, in one call."""
    db, tid = ctx.db, ctx.tid
    cats = db.scalars(select(ServiceCategory).where(ServiceCategory.tenant_id == tid)
                      .order_by(ServiceCategory.sort, ServiceCategory.name)).all()
    svcs = db.scalars(select(Service).where(Service.tenant_id == tid).order_by(Service.sort, Service.name)).all()
    lists = db.scalars(select(PriceList).where(PriceList.tenant_id == tid).order_by(PriceList.name)).all()
    items = db.scalars(select(PriceListItem).where(PriceListItem.tenant_id == tid)).all()
    turn = db.scalars(select(TurnaroundOption).where(TurnaroundOption.tenant_id == tid)
                      .order_by(TurnaroundOption.sort, TurnaroundOption.hours.desc())).all()
    return {
        "categories": [{"id": c.id, "name": c.name, "kind": c.kind, "sort": c.sort} for c in cats],
        "services": [service_out(s) for s in svcs],
        "price_lists": [{"id": pl.id, "name": pl.name, "branch_id": pl.branch_id, "is_active": pl.is_active,
                         "prices": {str(i.service_id): num(i.price) for i in items if i.price_list_id == pl.id}}
                        for pl in lists],
        "turnaround": [turnaround_out(o) for o in turn],
        "units": list(UNITS), "kinds": list(CATEGORY_KINDS),
    }


def turnaround_out(o: TurnaroundOption) -> dict:
    return {"id": o.id, "name": o.name, "hours": o.hours, "surcharge_percent": num(o.surcharge_percent),
            "surcharge_flat": num(o.surcharge_flat), "is_default": o.is_default, "is_active": o.is_active,
            "sort": o.sort}


# ---------------------------------------------------------------- categories


class CategoryIn(BaseModel):
    name: str
    kind: str = "other"
    sort: int = 0


@router.post("/categories")
def add_category(body: CategoryIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    if body.kind not in CATEGORY_KINDS:
        raise HTTPException(422, "Pick a category type from the list.")
    name = clean_text(body.name, 80, "Category name", True)
    if ctx.db.scalar(select(ServiceCategory.id).where(ServiceCategory.tenant_id == ctx.tid, ServiceCategory.name == name)):
        raise HTTPException(409, "There's already a category with that name.")
    c = ServiceCategory(tenant_id=ctx.tid, name=name, kind=body.kind, sort=body.sort)
    ctx.db.add(c)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "category", c.id, f"Category {c.name} added", request=request)
    ctx.db.commit()
    return {"id": c.id, "name": c.name, "kind": c.kind, "sort": c.sort}


@router.put("/categories/{cat_id}")
def edit_category(cat_id: int, body: CategoryIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    c = ctx.db.get(ServiceCategory, cat_id)
    if not c:
        raise HTTPException(404, "No such category.")
    if body.kind not in CATEGORY_KINDS:
        raise HTTPException(422, "Pick a category type from the list.")
    name = clean_text(body.name, 80, "Category name", True)
    if ctx.db.scalar(select(ServiceCategory.id).where(ServiceCategory.tenant_id == ctx.tid, ServiceCategory.name == name,
                                                      ServiceCategory.id != c.id)):
        raise HTTPException(409, "There's already a category with that name.")
    changes = audit.diff(c, {"name": name, "kind": body.kind, "sort": body.sort})
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "category", c.id, f"Category {c.name} changed", changes, request)
    ctx.db.commit()
    return {"id": c.id, "name": c.name, "kind": c.kind, "sort": c.sort}


@router.delete("/categories/{cat_id}")
def delete_category(cat_id: int, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    c = ctx.db.get(ServiceCategory, cat_id)
    if not c:
        raise HTTPException(404, "No such category.")
    if ctx.db.scalar(select(func.count(Service.id)).where(Service.category_id == c.id)):
        raise HTTPException(409, "Move or remove this category's services first.")
    ctx.db.delete(c)
    audit.record(ctx.db, ctx.tid, ctx.user, "delete", "category", cat_id, f"Category {c.name} removed", request=request)
    ctx.db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- services


class ServiceIn(BaseModel):
    category_id: int
    code: str
    name: str
    description: str | None = None
    unit: str
    price: Decimal
    min_qty: Decimal | None = None
    is_addon: bool = False
    taxable: bool = True
    tax_rate_id: int | None = None
    is_public: bool = True
    is_active: bool = True
    sort: int = 0


def _service_data(ctx: Shop, body: ServiceIn, current: Service | None) -> dict:
    cat = ctx.db.get(ServiceCategory, body.category_id)
    if not cat:
        raise HTTPException(422, "Pick a category from the list.")
    if body.unit not in UNITS:
        raise HTTPException(422, "Pick a unit from the list.")
    code = (body.code or "").strip().upper()
    if not code or len(code) > 20 or any(not (ch.isalnum() or ch in "-_.") for ch in code):
        raise HTTPException(422, "Code: up to 20 letters, numbers, - _ or .")
    if ctx.db.scalar(select(Service.id).where(Service.tenant_id == ctx.tid, Service.code == code,
                                              Service.id != (current.id if current else 0))):
        raise HTTPException(409, "Another service already uses that code.")
    if body.price < 0:
        raise HTTPException(422, "The price can't be negative.")
    if body.min_qty is not None and body.min_qty < 0:
        raise HTTPException(422, "The minimum can't be negative.")
    if body.tax_rate_id is not None:
        from everydaywash.models import TaxRate
        if not ctx.db.get(TaxRate, body.tax_rate_id):
            raise HTTPException(422, "Pick a tax rate from the list.")
    return {"tax_rate_id": body.tax_rate_id if body.taxable else None, "category_id": cat.id, "code": code, "name": clean_text(body.name, 120, "Service name", True),
            "description": clean_text(body.description, 500, "Description"), "unit": body.unit,
            "price": money(body.price, ctx.tenant.currency), "min_qty": body.min_qty or None,
            "is_addon": body.is_addon, "taxable": body.taxable, "is_public": body.is_public,
            "is_active": body.is_active, "sort": body.sort}


@router.post("/services")
def add_service(body: ServiceIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    s = Service(tenant_id=ctx.tid, **_service_data(ctx, body, None))
    ctx.db.add(s)
    ctx.db.flush()
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "service", s.id, f"Service {s.name} added", request=request)
    ctx.db.commit()
    return service_out(s)


@router.put("/services/{service_id}")
def edit_service(service_id: int, body: ServiceIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    s = ctx.db.get(Service, service_id)
    if not s:
        raise HTTPException(404, "No such service.")
    changes = audit.diff(s, _service_data(ctx, body, s))
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "service", s.id, f"Service {s.name} changed", changes, request)
    ctx.db.commit()
    return service_out(s)


@router.delete("/services/{service_id}")
def delete_service(service_id: int, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    s = ctx.db.get(Service, service_id)
    if not s:
        raise HTTPException(404, "No such service.")
    if ctx.db.scalar(select(func.count(OrderLine.id)).where(OrderLine.service_id == s.id)):
        s.is_active = False
        msg = "used on orders, so it was switched off instead"
    else:
        ctx.db.delete(s)
        msg = "removed"
    audit.record(ctx.db, ctx.tid, ctx.user, "delete", "service", service_id, f"Service {s.name} {msg}", request=request)
    ctx.db.commit()
    return {"ok": True, "message": f"{s.name} was {msg}."}


# ---------------------------------------------------------------- price lists


class PriceListIn(BaseModel):
    name: str
    branch_id: int | None = None
    is_active: bool = True
    prices: dict[str, Decimal] = {}  # service id -> price; services left out use their own price


def _save_list(ctx: Shop, pl: PriceList, body: PriceListIn) -> None:
    name = clean_text(body.name, 80, "Price list name", True)
    if ctx.db.scalar(select(PriceList.id).where(PriceList.tenant_id == ctx.tid, PriceList.name == name,
                                                PriceList.id != (pl.id or 0))):
        raise HTTPException(409, "There's already a price list with that name.")
    if body.branch_id is not None:
        if not ctx.db.get(Branch, body.branch_id):
            raise HTTPException(422, "Pick a branch from the list.")
        if ctx.db.scalar(select(PriceList.id).where(PriceList.tenant_id == ctx.tid, PriceList.branch_id == body.branch_id,
                                                    PriceList.id != (pl.id or 0))):
            raise HTTPException(409, "That branch already has its own price list.")
    pl.name, pl.branch_id, pl.is_active = name, body.branch_id, body.is_active
    ctx.db.flush()
    services = set(ctx.db.scalars(select(Service.id).where(Service.tenant_id == ctx.tid)))
    existing = {i.service_id: i for i in ctx.db.scalars(select(PriceListItem).where(PriceListItem.price_list_id == pl.id))}
    wanted = {}
    for k, v in body.prices.items():
        sid = int(k)
        if sid not in services:
            raise HTTPException(422, "A price list can only price this shop's services.")
        if v < 0:
            raise HTTPException(422, "Prices can't be negative.")
        wanted[sid] = money(v, ctx.tenant.currency)
    for sid, item in existing.items():
        if sid not in wanted:
            ctx.db.delete(item)
    for sid, price in wanted.items():
        if sid in existing:
            existing[sid].price = price
        else:
            ctx.db.add(PriceListItem(tenant_id=ctx.tid, price_list_id=pl.id, service_id=sid, price=price))


@router.post("/price-lists")
def add_price_list(body: PriceListIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    pl = PriceList(tenant_id=ctx.tid, name="")
    ctx.db.add(pl)
    _save_list(ctx, pl, body)
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "price_list", pl.id, f"Price list {pl.name} added", request=request)
    ctx.db.commit()
    return {"id": pl.id}


@router.put("/price-lists/{list_id}")
def edit_price_list(list_id: int, body: PriceListIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    pl = ctx.db.get(PriceList, list_id)
    if not pl:
        raise HTTPException(404, "No such price list.")
    _save_list(ctx, pl, body)
    audit.record(ctx.db, ctx.tid, ctx.user, "update", "price_list", pl.id, f"Price list {pl.name} changed", request=request)
    ctx.db.commit()
    return {"id": pl.id}


@router.delete("/price-lists/{list_id}")
def delete_price_list(list_id: int, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    pl = ctx.db.get(PriceList, list_id)
    if not pl:
        raise HTTPException(404, "No such price list.")
    n = ctx.db.scalar(select(func.count(Customer.id)).where(Customer.price_list_id == pl.id))
    ctx.db.delete(pl)
    audit.record(ctx.db, ctx.tid, ctx.user, "delete", "price_list", list_id, f"Price list {pl.name} removed"
                 + (f"; {n} customers moved to standard prices" if n else ""), request=request)
    ctx.db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- turnaround


class TurnaroundIn(BaseModel):
    name: str
    hours: int
    surcharge_percent: Decimal = Decimal(0)
    surcharge_flat: Decimal = Decimal(0)
    is_default: bool = False
    is_active: bool = True
    sort: int = 0


def _turn_data(ctx: Shop, body: TurnaroundIn) -> dict:
    if not (1 <= body.hours <= 24 * 60):
        raise HTTPException(422, "Turnaround must be between 1 hour and 60 days.")
    if not (0 <= body.surcharge_percent <= 500) or body.surcharge_flat < 0:
        raise HTTPException(422, "Surcharges can't be negative (and at most 500%).")
    return {"name": clean_text(body.name, 60, "Name", True), "hours": body.hours,
            "surcharge_percent": body.surcharge_percent, "surcharge_flat": money(body.surcharge_flat, ctx.tenant.currency),
            "is_default": body.is_default, "is_active": body.is_active, "sort": body.sort}


def _one_default(ctx: Shop, keep: TurnaroundOption) -> None:
    if keep.is_default:
        for o in ctx.db.scalars(select(TurnaroundOption).where(TurnaroundOption.tenant_id == ctx.tid,
                                                               TurnaroundOption.id != keep.id)):
            o.is_default = False


@router.post("/turnaround")
def add_turnaround(body: TurnaroundIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    o = TurnaroundOption(tenant_id=ctx.tid, **_turn_data(ctx, body))
    ctx.db.add(o)
    ctx.db.flush()
    _one_default(ctx, o)
    audit.record(ctx.db, ctx.tid, ctx.user, "create", "turnaround", o.id, f"Turnaround {o.name} added", request=request)
    ctx.db.commit()
    return turnaround_out(o)


@router.put("/turnaround/{opt_id}")
def edit_turnaround(opt_id: int, body: TurnaroundIn, request: Request, ctx: Shop = Depends(need("catalog.edit"))):
    o = ctx.db.get(TurnaroundOption, opt_id)
    if not o:
        raise HTTPException(404, "No such turnaround option.")
    changes = audit.diff(o, _turn_data(ctx, body))
    _one_default(ctx, o)
    if changes:
        audit.record(ctx.db, ctx.tid, ctx.user, "update", "turnaround", o.id, f"Turnaround {o.name} changed", changes, request)
    ctx.db.commit()
    return turnaround_out(o)
