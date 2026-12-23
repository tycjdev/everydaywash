"""Database connection and the tenant scope.

Every connection switches to the app role (no superuser, no BYPASSRLS), so Postgres row-level security
applies to every statement. At the start of every transaction the session's scope is written to
transaction-local settings that the policies read:

    app.tenant_id   the one shop this work is for
    app.all_tenants 'on' only for platform work (the public map, platform admins, demo loading)

A session with neither sees no shop rows at all, so forgetting to set a scope fails closed.
"""

from collections.abc import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from everydaywash.config import get_settings


class Base(DeclarativeBase):
    pass


_s = get_settings()
engine = create_engine(_s.database_url, pool_pre_ping=True, pool_size=10, max_overflow=10)


@event.listens_for(engine, "connect")
def _use_app_role(dbapi_conn, _record):
    with dbapi_conn.cursor() as cur:
        cur.execute(f'SET ROLE "{_s.app_db_role}"')
    dbapi_conn.commit()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@event.listens_for(Session, "after_begin")
def _apply_scope(session: Session, _transaction, connection):
    tenant = session.info.get("tenant_id")
    connection.execute(text("SELECT set_config('app.tenant_id', :t, true), set_config('app.all_tenants', :a, true)"),
                       {"t": str(tenant) if tenant else "", "a": "on" if session.info.get("all_tenants") else ""})


def scope(db: Session, tenant_id: int | None = None, all_tenants: bool = False) -> Session:
    """Set who this session works for. Takes effect from the next transaction; ends the current one."""
    if db.in_transaction():
        db.rollback()
    db.info["tenant_id"] = tenant_id
    db.info["all_tenants"] = all_tenants
    return db


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def platform_session() -> Session:
    """A session for platform work across every shop."""
    return scope(SessionLocal(), all_tenants=True)
