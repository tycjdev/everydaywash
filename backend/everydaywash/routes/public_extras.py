"""Public actions beyond looking: book a pickup, review a finished order, pay online, unsubscribe from marketing.

Like the rest of the public side these run across every shop, so each one finds its shop first and only touches
that shop's rows. A review can only come from the tracking link of a completed order, so every review is from a
real customer of that branch.
"""

from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from everydaywash import online_payments
from everydaywash.common import Throttle, clean_email, clean_latlng, clean_text, iso, new_unsubscribe_token
from everydaywash.locale_data import normalize_phone, zone
from everydaywash.models import Branch, Customer, Order, Pickup, Review, Tenant
from everydaywash.routes.public import _public_branch, public_db

router = APIRouter(prefix="/api/public", tags=["public"])

book_throttle = Throttle(6, 3600)
review_throttle = Throttle(10, 3600)


def rating_summary(db: Session, tenant_ids: list[int]) -> dict[int, dict]:
    rows = db.execute(select(Review.tenant_id, func.avg(Review.rating), func.count()).where(
        Review.tenant_id.in_(tenant_ids), Review.status != "hidden").group_by(Review.tenant_id)).all()
    return {tid: {"rating": round(float(a), 1), "reviews": n} for tid, a, n in rows}


def public_reviews(db: Session, t: Tenant, limit: int = 20) -> dict:
    rows = db.execute(select(Review, Branch.name).join(Branch, Review.branch_id == Branch.id)
                      .where(Review.tenant_id == t.id, Review.status != "hidden")
                      .order_by(Review.created_at.desc()).limit(limit)).all()
    s = rating_summary(db, [t.id]).get(t.id, {"rating": None, "reviews": 0})
    return {**s, "items": [{"rating": r.rating, "comment": r.comment, "author": r.author, "branch": bn,
                            "reply": r.reply, "created_at": iso(r.created_at)} for r, bn in rows]}


@router.get("/reviews/{shop}")
def shop_reviews(shop: str, db: Session = Depends(public_db)):
    t, _ = _public_branch(db, shop, None)
    return public_reviews(db, t, 50)


# ---------------------------------------------------------------- booking


class BookIn(BaseModel):
    name: str
    phone: str
    email: str | None = None
    address: str
    lat: float | None = None
    lng: float | None = None
    day: date
    start: str
    end: str
    notes: str | None = None
    marketing: bool = False


@router.post("/shops/{shop}/{branch}/book")
def book_pickup(shop: str, branch: str, body: BookIn, request: Request, db: Session = Depends(public_db)):
    """Ask a branch to collect laundry. The shop confirms it before anything is promised."""
    ip = request.client.host if request.client else "?"
    if book_throttle.blocked(ip):
        raise HTTPException(429, "Too many requests from this connection. Please call the shop instead.")
    t, b = _public_branch(db, shop, branch)
    if not b.pickup_delivery:
        raise HTTPException(409, "This branch doesn't collect laundry. You can drop it off instead.")
    today = datetime.now(zone(b.timezone)).date()
    if body.day < today or body.day > today + timedelta(days=30):
        raise HTTPException(422, "Pick a day in the next 30 days.")
    from everydaywash.routes.delivery import window
    ws, we = window(b, body.day, body.start, body.end)
    if ws < datetime.now(UTC):
        raise HTTPException(422, "That time has passed. Pick a later one.")
    phone = normalize_phone(body.phone, t.country)
    if not phone:
        raise HTTPException(422, "Enter a phone number the driver can call.")
    name = clean_text(body.name, 120, "Name", True)
    email = clean_email(body.email, required=False)
    lat, lng = clean_latlng(body.lat, body.lng)
    address = clean_text(body.address, 300, "Address", True)
    book_throttle.fail(ip)
    c = db.scalar(select(Customer).where(Customer.tenant_id == t.id, Customer.phone == phone))
    if not c:
        from everydaywash.routes.customers import next_number
        n = next_number(db, t.id, "customer", 1)
        c = Customer(tenant_id=t.id, code=f"C{n:05d}", name=name, phone=phone, email=email,
                     address_line1=address, lat=lat, lng=lng, marketing_sms=body.marketing, marketing_email=body.marketing and bool(email),
                     unsubscribe_token=new_unsubscribe_token(), notes="Added from an online pickup request")
        db.add(c)
        db.flush()
    elif email and not c.email:
        c.email = email
    p = Pickup(tenant_id=t.id, branch_id=b.id, customer_id=c.id, kind="pickup", address=address, lat=lat, lng=lng,
               window_start=ws, window_end=we, status="requested", source="online", contact_name=name, contact_phone=phone,
               notes=clean_text(body.notes, 500, "Notes"))
    db.add(p)
    db.commit()
    return {"ok": True, "message": f"Thanks {name.split(' ')[0]}. {t.name} will confirm your pickup by text or call."}


# ---------------------------------------------------------------- reviews and online payment, from a tracking link


def _tracked(db: Session, token: str) -> tuple[Order, Tenant]:
    o = db.scalar(select(Order).where(Order.track_token == token))
    if not o:
        raise HTTPException(404, "We couldn't find that order. The link may be mistyped.")
    return o, db.get(Tenant, o.tenant_id)


@router.get("/track/{token}/extras")
def track_extras(token: str, db: Session = Depends(public_db)):
    o, t = _tracked(db, token)
    r = db.scalar(select(Review).where(Review.order_id == o.id))
    return {"can_review": o.status == "completed" and r is None,
            "review": {"rating": r.rating, "comment": r.comment, "reply": r.reply} if r else None,
            "can_pay_online": online_payments.available(t) and o.status != "cancelled" and o.total - o.paid > 0}


class ReviewIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = None
    author: str | None = None


@router.post("/track/{token}/review")
def leave_review(token: str, body: ReviewIn, request: Request, db: Session = Depends(public_db)):
    ip = request.client.host if request.client else "?"
    if review_throttle.blocked(ip):
        raise HTTPException(429, "Too many reviews from this connection. Try again later.")
    o, t = _tracked(db, token)
    if o.status != "completed":
        raise HTTPException(409, "You can review this order once it's complete.")
    if db.scalar(select(Review.id).where(Review.order_id == o.id)):
        raise HTTPException(409, "You've already reviewed this order. Thank you!")
    review_throttle.fail(ip)
    first = (o.customer.name or "Customer").split(" ")[0]
    author = clean_text(body.author, 60, "Name") or first
    db.add(Review(tenant_id=t.id, branch_id=o.branch_id, order_id=o.id, rating=body.rating,
                  comment=clean_text(body.comment, 1000, "Comment"), author=author))
    db.commit()
    return {"ok": True}


@router.post("/track/{token}/pay")
def pay_online(token: str, db: Session = Depends(public_db)):
    o, t = _tracked(db, token)
    if not online_payments.available(t):
        raise HTTPException(409, "This shop doesn't take online payments yet. You can pay at the counter.")
    if o.total - o.paid <= 0:
        raise HTTPException(409, "This order is already paid.")
    link = online_payments.create_order_link(db, t, o)
    db.commit()
    return {"url": link.url}


# ---------------------------------------------------------------- unsubscribe


def _unsub(db: Session, token: str) -> tuple[Customer, Tenant]:
    if not token or len(token) < 16:
        raise HTTPException(404, "That link isn't valid.")
    c = db.scalar(select(Customer).where(Customer.unsubscribe_token == token))
    if not c:
        raise HTTPException(404, "That link isn't valid.")
    return c, db.get(Tenant, c.tenant_id)


@router.get("/unsubscribe/{token}")
def unsubscribe_info(token: str, db: Session = Depends(public_db)):
    c, t = _unsub(db, token)
    return {"shop": t.name, "marketing_sms": c.marketing_sms, "marketing_email": c.marketing_email}


@router.post("/unsubscribe/{token}")
def unsubscribe(token: str, db: Session = Depends(public_db)):
    c, t = _unsub(db, token)
    c.marketing_sms = c.marketing_email = False
    db.commit()
    return {"shop": t.name, "marketing_sms": False, "marketing_email": False}
