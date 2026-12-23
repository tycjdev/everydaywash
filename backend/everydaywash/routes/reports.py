"""Reports and exports. Days are counted in the shop's own time zone; every table can be downloaded as CSV.

Sales count orders by the day they were received (what the shop booked); money in counts payments by the day
they were taken, net of refunds. Cancelled orders are left out of sales.
"""

import csv
import io
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import case, func, select

from everydaywash.auth import Shop, need
from everydaywash.common import csv_safe, num
from everydaywash.locale_data import zone
from everydaywash.models import Branch, Customer, Order, OrderLine, Payment, User

router = APIRouter(prefix="/api/s/{slug}", tags=["reports"])

GROUPS = {"day": "Day", "service": "Service", "method": "Payment method", "branch": "Branch", "staff": "Staff member",
          "customer": "Customer"}


def _bounds(ctx: Shop, start: date, end: date) -> tuple[datetime, datetime]:
    if end < start:
        raise HTTPException(422, "The end date is before the start date.")
    if (end - start).days > 400:
        raise HTTPException(422, "Pick at most about a year at a time.")
    z = zone(ctx.tenant.timezone)
    return datetime.combine(start, datetime.min.time(), z), datetime.combine(end + timedelta(days=1), datetime.min.time(), z)


def _csv(name: str, header: list[str], rows: list[list]) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows([csv_safe(v) for v in r] for r in rows)
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


def _branch_filter(ctx: Shop, col, branch_id: int | None):
    ids = ctx.branch_ids()
    if branch_id:
        if ids and branch_id not in ids:
            raise HTTPException(403, "You work at other branches.")
        return col == branch_id
    return col.in_(ids) if ids else True


@router.get("/reports/summary")
def summary(start: date, end: date, branch_id: int | None = None, ctx: Shop = Depends(need("reports.view"))):
    a, b = _bounds(ctx, start, end)
    bf = _branch_filter(ctx, Order.branch_id, branch_id)
    live = (Order.tenant_id == ctx.tid) & (Order.received_at >= a) & (Order.received_at < b) & (Order.status != "cancelled") & bf
    orders, sales, tax, discount = ctx.db.execute(select(func.count(Order.id), func.coalesce(func.sum(Order.total), 0),
                                                         func.coalesce(func.sum(Order.tax), 0),
                                                         func.coalesce(func.sum(Order.discount), 0)).where(live)).one()
    pf = (Payment.tenant_id == ctx.tid) & (Payment.at >= a) & (Payment.at < b) & _branch_filter(ctx, Payment.branch_id, branch_id)
    signed = case((Payment.kind == "refund", -Payment.amount), else_=Payment.amount)
    money_in = ctx.db.scalar(select(func.coalesce(func.sum(signed), 0)).where(pf, Payment.method.not_in(["credit", "package"])))
    cancelled = ctx.db.scalar(select(func.count(Order.id)).where(
        Order.tenant_id == ctx.tid, Order.received_at >= a, Order.received_at < b, Order.status == "cancelled", bf))
    new_customers = ctx.db.scalar(select(func.count(Customer.id)).where(Customer.tenant_id == ctx.tid, Customer.created_at >= a,
                                                                        Customer.created_at < b))
    owed = ctx.db.scalar(select(func.coalesce(func.sum(Order.total - Order.paid), 0)).where(
        Order.tenant_id == ctx.tid, Order.status != "cancelled", Order.total > Order.paid, bf))
    overdue = ctx.db.scalar(select(func.count(Order.id)).where(
        Order.tenant_id == ctx.tid, Order.status.not_in(["ready", "out_for_delivery", "completed", "cancelled"]),
        Order.due_at < func.now(), bf))
    return {"orders": orders, "sales": num(sales), "tax": num(tax), "discounts": num(discount),
            "average_order": num(Decimal(sales) / orders) if orders else 0, "money_in": num(money_in),
            "cancelled": cancelled, "new_customers": new_customers, "owed_now": num(owed), "late_now": overdue}


@router.get("/reports/sales")
def sales(start: date, end: date, group: str = "day", branch_id: int | None = None, format: str = "json",
          ctx: Shop = Depends(need("reports.view"))):
    if group not in GROUPS:
        raise HTTPException(422, "Group by day, service, payment method, branch, staff member or customer.")
    a, b = _bounds(ctx, start, end)
    tz = ctx.tenant.timezone
    if group == "method":
        signed = case((Payment.kind == "refund", -Payment.amount), else_=Payment.amount)
        stmt = select(Payment.method, func.count(Payment.id), func.coalesce(func.sum(signed), 0)).where(
            Payment.tenant_id == ctx.tid, Payment.at >= a, Payment.at < b, _branch_filter(ctx, Payment.branch_id, branch_id)
        ).group_by(Payment.method).order_by(func.sum(signed).desc())
        head = ["Payment method", "Payments", "Amount"]
    elif group == "service":
        stmt = select(OrderLine.name, func.count(func.distinct(OrderLine.order_id)), func.coalesce(func.sum(OrderLine.amount), 0),
                      func.coalesce(func.sum(OrderLine.charged_qty), 0)).join(Order, OrderLine.order_id == Order.id).where(
            Order.tenant_id == ctx.tid, Order.received_at >= a, Order.received_at < b, Order.status != "cancelled",
            _branch_filter(ctx, Order.branch_id, branch_id)).group_by(OrderLine.name).order_by(func.sum(OrderLine.amount).desc())
        head = ["Service", "Orders", "Amount (before tax and discounts)", "Quantity"]
    else:
        key = {"day": func.date(func.timezone(tz, Order.received_at)), "branch": Branch.name, "staff": User.name,
               "customer": Customer.name}[group]
        stmt = select(key, func.count(Order.id), func.coalesce(func.sum(Order.total), 0)).select_from(Order)
        if group == "branch":
            stmt = stmt.join(Branch, Order.branch_id == Branch.id)
        elif group == "staff":
            stmt = stmt.join(User, Order.created_by == User.id, isouter=True)
        elif group == "customer":
            stmt = stmt.join(Customer, Order.customer_id == Customer.id)
        stmt = stmt.where(Order.tenant_id == ctx.tid, Order.received_at >= a, Order.received_at < b, Order.status != "cancelled",
                          _branch_filter(ctx, Order.branch_id, branch_id)).group_by(key)
        stmt = stmt.order_by(key) if group == "day" else stmt.order_by(func.sum(Order.total).desc())
        if group == "customer":
            stmt = stmt.limit(500)
        head = [GROUPS[group], "Orders", "Sales"]
    rows = [[(r[0].isoformat() if isinstance(r[0], date) else (r[0] or "(none)")), r[1], num(r[2]), *[num(x) for x in r[3:]]]
            for r in ctx.db.execute(stmt).all()]
    if format == "csv":
        return _csv(f"sales-by-{group}-{start}-{end}", head, rows)
    return {"group": group, "columns": head, "rows": rows, "total": num(sum(Decimal(str(r[2])) for r in rows))}


@router.get("/export/orders")
def export_orders(start: date, end: date, ctx: Shop = Depends(need("reports.view"))):
    a, b = _bounds(ctx, start, end)
    z = zone(ctx.tenant.timezone)
    rows = ctx.db.execute(select(Order, Customer.name, Branch.name).join(Customer, Order.customer_id == Customer.id)
                          .join(Branch, Order.branch_id == Branch.id)
                          .where(Order.tenant_id == ctx.tid, Order.received_at >= a, Order.received_at < b,
                                 _branch_filter(ctx, Order.branch_id, None)).order_by(Order.number)).all()

    def d(x):
        return x.astimezone(z).strftime("%Y-%m-%d %H:%M") if x else ""

    return _csv(f"orders-{start}-{end}", ["Ticket", "Branch", "Customer", "Status", "Received", "Due", "Completed", "Subtotal",
                                          "Surcharge", "Discount", "Promo", "Tax", "Total", "Paid", "Balance", "Fulfilment"],
                [[f"{ctx.tenant.ticket_prefix}{o.number}", bn, cn, o.status, d(o.received_at), d(o.due_at), d(o.completed_at),
                  num(o.subtotal), num(o.surcharge), num(o.discount), o.promo_code or "", num(o.tax), num(o.total), num(o.paid),
                  num(o.total - o.paid), o.fulfilment] for o, cn, bn in rows])


@router.get("/export/customers")
def export_customers(ctx: Shop = Depends(need("reports.view"))):
    rows = ctx.db.scalars(select(Customer).where(Customer.tenant_id == ctx.tid).order_by(Customer.code)).all()
    return _csv("customers", ["Code", "Name", "Phone", "Email", "Address", "City", "Business", "Tax number", "Texts OK",
                              "Emails OK", "Active"],
                [[c.code, c.name, c.phone or "", c.email or "", c.address_line1 or "", c.city or "", "yes" if c.is_business else "",
                  c.tax_number or "", "yes" if c.marketing_sms else "", "yes" if c.marketing_email else "",
                  "yes" if c.is_active else "no"] for c in rows])
