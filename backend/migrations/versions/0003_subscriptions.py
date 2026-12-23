"""Shops pay for their plan: subscriptions and the checkouts that started them.

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

from everydaywash.config import get_settings

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

TABLES = ("subscriptions", "plan_checkouts")


def upgrade() -> None:
    op.add_column("plans", sa.Column("paddle_price_id", sa.String(40), nullable=True))
    op.add_column("tenants", sa.Column("billing_notice", sa.String(40), nullable=True))
    op.create_table(
        "subscriptions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("plans.id", ondelete="SET NULL"), nullable=True),
        sa.Column("paddle_id", sa.String(40), nullable=False, unique=True),
        sa.Column("customer_id", sa.String(40), nullable=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "plan_checkouts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("plans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("transaction_id", sa.String(40), nullable=False, unique=True),
        sa.Column("subscription_id", sa.String(40), nullable=True, index=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    role = get_settings().app_db_role
    for t in TABLES:
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {t} TO "{role}"')
        op.execute(f'GRANT USAGE, SELECT ON SEQUENCE {t}_id_seq TO "{role}"')
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY shop_isolation ON {t} USING (tenant_id = ew_tenant() OR ew_all()) "
                   f"WITH CHECK (tenant_id = ew_tenant() OR ew_all())")


def downgrade() -> None:
    for t in reversed(TABLES):
        op.drop_table(t)
    op.drop_column("tenants", "billing_notice")
    op.drop_column("plans", "paddle_price_id")
