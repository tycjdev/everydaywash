"""Background jobs, run by `python -m everydaywash.cli worker` (its own container in docker-compose).

Every minute it sends queued customer messages; every hour it queues reminders for orders left waiting too long
and creates the coming two weeks of pickups from repeating schedules. Each shop's work runs in that shop's scope.
"""

import logging
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from everydaywash import notify
from everydaywash.db import SessionLocal, platform_session, scope
from everydaywash.models import Notification, Order, Tenant
from everydaywash.platform_billing import remind_owner

log = logging.getLogger("everydaywash.worker")


def send_messages() -> dict:
    with platform_session() as db:
        return notify.send_pending(db)


def remind(db, t: Tenant) -> int:
    """Queue one reminder per order that has been ready for longer than the shop's reminder_days."""
    if not t.reminder_days or "reminder" not in (t.notify_events or []):
        return 0
    cutoff = datetime.now(UTC) - timedelta(days=t.reminder_days)
    already = select(Notification.order_id).where(Notification.tenant_id == t.id, Notification.kind == "reminder",
                                                  Notification.order_id.is_not(None))
    n = 0
    for o in db.scalars(select(Order).where(Order.tenant_id == t.id, Order.status == "ready", Order.ready_at < cutoff,
                                            Order.fulfilment != "delivery", Order.id.not_in(already)).limit(500)):
        n += notify.queue_order(db, t, o, "reminder")
    return n


def hourly() -> dict:
    from everydaywash.routes.delivery import generate

    done = {"reminders": 0, "pickups": 0, "payment_reminders": 0}
    with platform_session() as db:
        shops = db.scalars(select(Tenant.id).where(Tenant.status == "active")).all()
    for tid in shops:
        with SessionLocal() as db:
            scope(db, tid)
            t = db.get(Tenant, tid)
            try:
                done["reminders"] += remind(db, t)
                done["pickups"] += generate(db, t)
                db.commit()
                done["payment_reminders"] += remind_owner(db, t)
            except Exception:
                db.rollback()
                log.exception("Hourly jobs failed for shop %s", t.slug)
    return done


def run_forever() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    last_hourly = 0.0
    log.info("Worker started")
    while True:
        try:
            sent = send_messages()
            if any(sent.values()):
                log.info("Messages: %s", sent)
            if time.monotonic() - last_hourly > 3600:
                log.info("Hourly jobs: %s", hourly())
                last_hourly = time.monotonic()
        except Exception:
            log.exception("Worker pass failed; trying again in a minute")
        time.sleep(60)
