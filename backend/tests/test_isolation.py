"""Shops must never see or change each other's data, at the API and in the database itself."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from everydaywash.db import SessionLocal, scope
from everydaywash.models import Customer
from tests.conftest import Client, add_user, branch_id, customer, order, owner_engine, set_price, sign_in, signup

SHOP_TABLES_SQL = """
    SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind = 'r'
      AND EXISTS (SELECT 1 FROM information_schema.columns k
                  WHERE k.table_schema = 'public' AND k.table_name = c.relname AND k.column_name = 'tenant_id')
      AND c.relname NOT IN ('sessions', 'auth_tokens')  -- sign-in records, looked up by token hash before any shop is known
"""


def two_shops():
    a = signup("alpha", "Alpha Wash")
    b = signup("bravo", "Bravo Laundry", country="US", currency="USD", tz="America/Chicago", locale="en-US",
               lat=30.27, lng=-97.74, tax_rate=8.25, prices_include_tax=False)
    for c, s in ((a, "alpha"), (b, "bravo")):
        set_price(c, s, "WF", 60 if s == "alpha" else 2.5)
    ca = customer(a, "alpha", "Ana Alpha", "0917 111 2222")
    cb = customer(b, "bravo", "Ben Bravo", "+1 512 555 0199")
    oa = order(a, "alpha", ca["id"], [("WF", 5)])
    ob = order(b, "bravo", cb["id"], [("WF", 8)])
    return a, b, ca, cb, oa, ob


def test_every_shop_table_has_forced_row_level_security():
    with owner_engine.connect() as c:
        rows = c.execute(text(SHOP_TABLES_SQL)).all()
    assert len(rows) >= 29
    missing = [name for name, on, forced in rows if not (on and forced)]
    assert not missing, f"tables without forced RLS: {missing}"
    with owner_engine.connect() as c:
        role = c.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'everydaywash_app'")).one()
    assert role == (False, False)


def test_app_connections_run_as_the_restricted_role():
    with SessionLocal() as db:
        assert db.scalar(text("SELECT current_user")) == "everydaywash_app"


def test_api_cannot_reach_another_shops_records():
    a, b, ca, cb, oa, ob = two_shops()
    assert b.get(f"/api/s/bravo/orders/{oa['id']}").status_code == 404
    assert b.get(f"/api/s/bravo/customers/{ca['id']}").status_code == 404
    assert b.put(f"/api/s/bravo/customers/{ca['id']}", json={"name": "Hacked"}).status_code == 404
    assert b.post(f"/api/s/bravo/orders/{oa['id']}/status", json={"status": "ready"}).status_code == 404
    assert b.post(f"/api/s/bravo/orders/{oa['id']}/payments", json={"amount": 1, "method": "cash"}).status_code == 404
    assert b.get(f"/api/s/bravo/orders/{oa['id']}/qr.svg").status_code == 404
    names = [r["name"] for r in b.ok("get", "/api/s/bravo/customers")["rows"]]
    assert names == ["Ben Bravo"]
    assert [r["id"] for r in b.ok("get", "/api/s/bravo/orders")["rows"]] == [ob["id"]]
    # both shops number from 1001, so the same tag code finds each shop's own order
    assert oa["tags"][0]["code"] == ob["tags"][0]["code"]
    assert b.ok("get", "/api/s/bravo/scan", params={"code": oa["tags"][0]["code"]})["id"] == ob["id"]
    # an order can't be created for another shop's customer, branch or service
    a_branch = branch_id(a, "alpha")
    assert b.post("/api/s/bravo/orders", json={"branch_id": a_branch, "customer_id": cb["id"],
                                               "lines": [{"service_id": oa["lines"][0]["service_id"], "qty": 1}]}).status_code == 422
    assert b.post("/api/s/bravo/orders", json={"branch_id": branch_id(b, "bravo"), "customer_id": ca["id"],
                                               "lines": [{"service_id": ob["lines"][0]["service_id"], "qty": 1}]}).status_code == 422
    assert b.post("/api/s/bravo/orders", json={"branch_id": branch_id(b, "bravo"), "customer_id": cb["id"],
                                               "lines": [{"service_id": oa["lines"][0]["service_id"], "qty": 1}]}).status_code == 422
    # A's records are untouched
    assert a.ok("get", f"/api/s/alpha/customers/{ca['id']}")["name"] == "Ana Alpha"


def test_a_session_only_works_at_its_own_shop():
    a, b, *_ = two_shops()
    # Alpha's browser has no Bravo cookie, so it is signed out at Bravo
    assert a.get("/api/s/bravo/orders").status_code == 401
    # even a stolen Alpha cookie sent under Bravo's cookie name is refused
    alpha_token = next(v for k, v in a.c.cookies.items() if k.startswith("ew_s"))
    thief = Client()
    bravo_id = b.ok("get", "/api/s/bravo/session")["shop"]["id"]
    thief.c.cookies.set(f"ew_s{bravo_id}", alpha_token)
    assert thief.get("/api/s/bravo/orders").status_code == 401
    # the same email can have separate accounts at two shops
    add_user(a, "alpha", "staff", email="sam@example.com")
    add_user(b, "bravo", "staff", email="sam@example.com")
    assert sign_in("alpha", "sam@example.com").ok("get", "/api/s/alpha/session")["shop"]["slug"] == "alpha"


def test_database_hides_other_shops_rows_on_every_table():
    a, b, ca, cb, oa, ob = two_shops()
    with owner_engine.connect() as c:
        tables = [r[0] for r in c.execute(text(SHOP_TABLES_SQL))]
        alpha_id = c.execute(text("SELECT id FROM tenants WHERE slug='alpha'")).scalar()
        bravo_id = c.execute(text("SELECT id FROM tenants WHERE slug='bravo'")).scalar()
        # the owner sees both shops' rows, so the checks below are meaningful
        assert c.execute(text("SELECT count(DISTINCT tenant_id) FROM orders")).scalar() == 2
    with SessionLocal() as db:
        scope(db, alpha_id)
        for t in tables:
            assert db.scalar(text(f"SELECT count(*) FROM {t} WHERE tenant_id <> :a"), {"a": alpha_id}) == 0, t
        assert db.scalar(text("SELECT count(*) FROM orders")) == 1
        assert db.scalar(text("SELECT count(*) FROM customers")) == 1
        # updates and deletes can't reach Bravo's rows either
        assert db.execute(text("UPDATE customers SET name='x' WHERE tenant_id=:b"), {"b": bravo_id}).rowcount == 0
        assert db.execute(text("DELETE FROM orders WHERE tenant_id=:b"), {"b": bravo_id}).rowcount == 0
        db.commit()
    with SessionLocal() as db:
        scope(db, alpha_id)
        with pytest.raises((ProgrammingError, DBAPIError), match="row-level security"):
            db.add(Customer(tenant_id=bravo_id, code="X1", name="Planted"))
            db.flush()
        db.rollback()
    with SessionLocal() as db:  # no scope at all: nothing is visible
        for t in tables:
            assert db.scalar(text(f"SELECT count(*) FROM {t}")) == 0, t
        assert db.execute(text("UPDATE tenants SET name='x'")).rowcount == 0
        db.rollback()
    with owner_engine.connect() as c:
        assert c.execute(text("SELECT name FROM customers WHERE id=:i"), {"i": cb["id"]}).scalar() == "Ben Bravo"


def test_scope_cannot_be_changed_from_inside_a_query():
    """Settings are transaction-local and re-applied at every transaction start."""
    a, b, *_ = two_shops()
    with owner_engine.connect() as c:
        alpha_id = c.execute(text("SELECT id FROM tenants WHERE slug='alpha'")).scalar()
    with SessionLocal() as db:
        scope(db, alpha_id)
        db.execute(text("SELECT 1"))
        db.commit()
        # a new transaction gets the scope back from the session, not from a leftover setting
        assert db.scalar(text("SELECT current_setting('app.tenant_id', true)")) == str(alpha_id)
    with SessionLocal() as db:
        assert db.scalar(text("SELECT coalesce(current_setting('app.tenant_id', true), '')")) == ""


def test_staff_limited_to_a_branch_only_see_that_branch():
    a = signup("alpha")
    set_price(a, "alpha", "WF", 60)
    main = branch_id(a, "alpha")
    second = a.ok("post", "/api/s/alpha/branches", json={"name": "Second", "code": "S2", "lat": 14.6, "lng": 121.0})
    c = customer(a, "alpha")
    o1 = order(a, "alpha", c["id"], [("WF", 3)], branch_id=main)
    o2 = order(a, "alpha", c["id"], [("WF", 3)], branch_id=second["id"])
    s = add_user(a, "alpha", "staff", branch_ids=[second["id"]])
    assert [r["id"] for r in s.ok("get", "/api/s/alpha/orders")["rows"]] == [o2["id"]]
    assert s.get(f"/api/s/alpha/orders/{o1['id']}").status_code == 403
    r = s.post("/api/s/alpha/orders", json={"branch_id": main, "customer_id": c["id"],
                                            "lines": [{"service_id": o1["lines"][0]["service_id"], "qty": 1}]})
    assert r.status_code == 403
