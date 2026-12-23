"""Keeps an invoice in step with its orders. An order can be paid at the counter, by card link or through its
invoice; whichever way the money comes, the invoice shows what is really still owed."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from everydaywash.models import Invoice, InvoiceLine, Order


def live_invoice(db: Session, order_id: int, lock: bool = False) -> Invoice | None:
    """The invoice this order is billed on, leaving out voided ones."""
    stmt = (select(Invoice).join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id)
            .where(InvoiceLine.order_id == order_id, Invoice.status != "void").limit(1))
    if lock:
        stmt = stmt.with_for_update(of=Invoice).execution_options(populate_existing=True)
    return db.scalars(stmt).first()


def settle_invoice(db: Session, order: Order) -> Invoice | None:
    """Work out the invoice's paid amount again after money moved on one of its orders."""
    db.flush()
    inv = live_invoice(db, order.id, lock=True)
    if not inv:
        return None
    rows = db.execute(select(InvoiceLine.amount, Order.total - Order.paid)
                      .join(Order, InvoiceLine.order_id == Order.id).where(InvoiceLine.invoice_id == inv.id)).all()
    owed = sum(max(min(billed, left), 0) for billed, left in rows)
    inv.paid = inv.total - owed
    inv.status = "paid" if owed == 0 else "open"
    return inv
