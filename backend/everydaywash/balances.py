"""Customer balances kept as ledgers: store credit and loyalty points are the sum of their entries."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from everydaywash.models import CreditEntry, Customer, LoyaltyEntry


def lock_customer(db: Session, customer_id: int) -> None:
    """Make other counters wait until this change to the customer's balance is saved, so it can't be spent twice."""
    db.execute(select(Customer.id).where(Customer.id == customer_id).with_for_update(key_share=True))


def credit_balance(db: Session, customer_id: int) -> Decimal:
    return db.scalar(select(func.coalesce(func.sum(CreditEntry.change), 0)).where(CreditEntry.customer_id == customer_id)) or Decimal(0)


def points_balance(db: Session, customer_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(LoyaltyEntry.points), 0)).where(LoyaltyEntry.customer_id == customer_id)) or 0)
