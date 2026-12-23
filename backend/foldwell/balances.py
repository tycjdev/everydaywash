"""Customer balances kept as ledgers: store credit and loyalty points are the sum of their entries."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from foldwell.models import CreditEntry, LoyaltyEntry


def credit_balance(db: Session, customer_id: int) -> Decimal:
    return db.scalar(select(func.coalesce(func.sum(CreditEntry.change), 0)).where(CreditEntry.customer_id == customer_id)) or Decimal(0)


def points_balance(db: Session, customer_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(LoyaltyEntry.points), 0)).where(LoyaltyEntry.customer_id == customer_id)) or 0)
