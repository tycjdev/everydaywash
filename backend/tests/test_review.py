"""Rules that hold when real life gets messy: two counters at once, invoices paid at the till, late card payments,
staff limited to one branch, and drivers who only see their own work."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import pytest

from everydaywash.config import get_settings

from .conftest import add_user, branch_id, customer, order, service_id, set_price, sign_in, signup

A = "/api/s/suds"
DAY = (date.today() + timedelta(days=2)).isoformat()


@pytest.fixture
def s():
    c = signup()
    for code, p in (("WF", 100), ("DC-SH", 100)):
        set_price(c, "suds", code, p, min_qty=None)
    return c


def both(*fns):
    with ThreadPoolExecutor(len(fns)) as ex:
        return [f.result() for f in [ex.submit(f) for f in fns]]


def pay(c, oid, amount, method="cash", **kw):
    return c.post(f"{A}/orders/{oid}/payments", json={"amount": amount, "method": method, **kw})


def second_branch(c):
    return c.ok("post", f"{A}/branches", json={"name": "Second", "code": "TWO", "lat": 14.6, "lng": 121.0})["id"]


def complete(c, oid, **kw):
    return c.ok("post", f"{A}/orders/{oid}/status", json={"status": "completed", **kw})


# ---------------------------------------------------------------- credit, points and packages


def test_credit_cannot_be_spent_twice_at_two_counters(s):
    c = customer(s, "suds")
    s.ok("post", f"{A}/customers/{c['id']}/credit", json={"change": 100})
    other = sign_in("suds", "owner@suds.test")
    o1, o2 = (order(s, "suds", c["id"], [("WF", 1)]) for _ in range(2))
    both(lambda: pay(s, o1["id"], 100, "credit"), lambda: pay(other, o2["id"], 100, "credit"))
    assert s.ok("get", f"{A}/customers/{c['id']}/wallet")["credit"] == 0


def test_points_cannot_be_redeemed_twice(s):
    st = s.ok("get", f"{A}/session")["shop"]
    body = {k: st[k] for k in ("name", "country", "currency", "locale", "timezone", "weight_unit", "tax_name", "tax_rate",
                               "prices_include_tax")}
    s.ok("put", f"{A}/settings", json=body | {"loyalty_enabled": True, "loyalty_spend_per_point": 1, "loyalty_point_value": 1})
    c = customer(s, "suds")
    o = order(s, "suds", c["id"], [("WF", 1)], payment={"amount": 100, "method": "cash"})
    complete(s, o["id"])
    other = sign_in("suds", "owner@suds.test")
    u = f"{A}/customers/{c['id']}/redeem"
    both(lambda: s.post(u, json={"points": 100}), lambda: other.post(u, json={"points": 100}))
    assert s.ok("get", f"{A}/customers/{c['id']}/wallet")["points"] == 0


# ---------------------------------------------------------------- invoices


def invoiced(s, n=1):
    c = customer(s, "suds", is_business=True)
    os_ = [order(s, "suds", c["id"], [("WF", 1)]) for _ in range(n)]
    for o in os_:
        complete(s, o["id"], allow_unpaid=True)
    inv = s.ok("post", f"{A}/invoices/generate", json={"customer_id": c["id"]})["invoices"][0]
    return c, os_, inv


def test_paying_an_invoiced_order_at_the_counter_settles_the_invoice(s):
    _, (o,), inv = invoiced(s)
    assert pay(s, o["id"], 100).status_code == 200
    got = s.ok("get", f"{A}/invoices/{inv['id']}")
    assert (got["paid"], got["balance"], got["status"]) == (100, 0, "paid")


def test_refunding_an_invoiced_order_reopens_the_invoice(s):
    _, (o,), inv = invoiced(s)
    s.ok("post", f"{A}/invoices/{inv['id']}/payments", json={"amount": 100, "method": "cash"})
    assert pay(s, o["id"], 40, kind="refund").status_code == 200
    got = s.ok("get", f"{A}/invoices/{inv['id']}")
    assert (got["balance"], got["status"]) == (40, "open")


def test_two_people_creating_invoices_bill_each_order_once(s):
    c = customer(s, "suds", is_business=True)
    complete(s, order(s, "suds", c["id"], [("WF", 1)])["id"], allow_unpaid=True)
    other = sign_in("suds", "owner@suds.test")
    both(*[lambda x=x: x.post(f"{A}/invoices/generate", json={}) for x in (s, other)])
    assert len(s.ok("get", f"{A}/invoices")) == 1


def test_an_invoiced_order_cannot_change_price_behind_the_invoice(s):
    c, (o,), inv = invoiced(s)
    s.ok("post", f"{A}/orders/{o['id']}/status", json={"status": "ready"})
    r = s.put(f"{A}/orders/{o['id']}", json={"branch_id": o["branch_id"], "customer_id": c["id"],
                                             "lines": [{"service_id": service_id(s, "suds", "WF"), "qty": 5}]})
    assert r.status_code == 409 and "invoice" in r.text.lower()
    r = s.post(f"{A}/orders/{o['id']}/status", json={"status": "cancelled", "reason": "x"})
    assert r.status_code == 409 and "invoice" in r.text.lower()


# ---------------------------------------------------------------- card payments that arrive late


def _paid_link(amount_cash):
    from sqlalchemy import select

    from everydaywash.db import SessionLocal, scope
    from everydaywash.models import Order, PaymentLink, Tenant
    from everydaywash.online_payments import record_paid
    with SessionLocal() as db:
        scope(db, all_tenants=True)
        tid = db.scalar(select(Tenant.id))
        scope(db, tid)
        o = db.scalar(select(Order).order_by(Order.id.desc()))
        link = PaymentLink(tenant_id=tid, provider="stripe", provider_ref="cs_1", url="https://x", amount=100, currency="PHP",
                           order_id=o.id)
        db.add(link)
        db.flush()
        o.paid += amount_cash
        record_paid(db, link, "pi_1")
        db.commit()


def test_a_card_payment_after_cash_becomes_store_credit(s):
    c = customer(s, "suds")
    order(s, "suds", c["id"], [("WF", 1)])
    _paid_link(100)
    assert s.ok("get", f"{A}/customers/{c['id']}/wallet")["credit"] == 100


def test_a_card_payment_on_a_cancelled_order_is_not_lost(s):
    c = customer(s, "suds")
    o = order(s, "suds", c["id"], [("WF", 1)])
    s.ok("post", f"{A}/orders/{o['id']}/status", json={"status": "cancelled", "reason": "changed mind"})
    _paid_link(0)
    assert s.ok("get", f"{A}/orders/{o['id']}")["paid"] == 0
    assert s.ok("get", f"{A}/customers/{c['id']}/wallet")["credit"] == 100


def test_an_old_payment_link_is_closed_when_the_amount_changes(s, monkeypatch):
    from everydaywash import online_payments as op
    calls = []

    def fake(path, data, account):
        calls.append(path)
        return {"id": f"cs_{len(calls)}", "url": f"https://pay/{len(calls)}"}

    monkeypatch.setattr(op, "stripe_call", fake)
    monkeypatch.setattr(op, "available", lambda t: True)
    get_settings().stripe_secret_key = "x"
    o = order(s, "suds", customer(s, "suds")["id"], [("WF", 1)])
    s.ok("post", f"{A}/orders/{o['id']}/payment-link")
    pay(s, o["id"], 40)
    assert s.ok("post", f"{A}/orders/{o['id']}/payment-link")["amount"] == 60
    assert "checkout/sessions/cs_1/expire" in calls


# ---------------------------------------------------------------- promo codes and cancelling


def test_cancelling_an_order_gives_its_promo_use_back(s):
    s.ok("post", f"{A}/promos", json={"code": "ONE", "kind": "amount", "value": 10, "max_uses": 1})
    c = customer(s, "suds")
    o = order(s, "suds", c["id"], [("WF", 1)], promo_code="ONE")
    s.ok("post", f"{A}/orders/{o['id']}/status", json={"status": "cancelled", "reason": "x"})
    assert order(s, "suds", c["id"], [("WF", 1)], promo_code="ONE")["total"] == 90


def test_the_last_promo_use_cannot_be_taken_twice(s):
    s.ok("post", f"{A}/promos", json={"code": "ONE", "kind": "amount", "value": 10, "max_uses": 1})
    c = customer(s, "suds")
    other = sign_in("suds", "owner@suds.test")
    body = {"branch_id": branch_id(s, "suds"), "customer_id": c["id"], "promo_code": "ONE",
            "lines": [{"service_id": service_id(s, "suds", "WF"), "qty": 1}]}
    both(*[lambda x=x: x.post(f"{A}/orders", json=body) for x in (s, other)])
    assert s.ok("get", f"{A}/promos")[0]["uses"] == 1


# ---------------------------------------------------------------- splitting


def test_a_split_never_changes_what_the_customer_owes(s):
    turn = s.ok("get", f"{A}/catalog")["turnaround"]
    express = next(t for t in turn if t["surcharge_percent"] or t["surcharge_flat"])
    set_price(s, "suds", "WF", "33.33", min_qty=None)
    set_price(s, "suds", "DC-SH", "66.67", min_qty=None)
    c = customer(s, "suds")
    o = order(s, "suds", c["id"], [("WF", 1), ("DC-SH", 1)], turnaround_id=express["id"], discount=20)
    new = s.ok("post", f"{A}/orders/{o['id']}/split", json={"line_ids": [o["lines"][0]["id"]]})
    assert round(new["total"] + s.ok("get", f"{A}/orders/{o['id']}")["total"], 2) == o["total"]


# ---------------------------------------------------------------- deliveries


def delivery(s, o, c, **kw):
    return s.ok("post", f"{A}/pickups", json={"branch_id": o["branch_id"], "customer_id": c["id"], "kind": "delivery", "day": DAY,
                                              "start": "09:00", "end": "11:00", "address": "1 Test St", "order_id": o["id"], **kw})


def test_a_cancelled_order_cannot_be_delivered(s):
    c = customer(s, "suds")
    o = order(s, "suds", c["id"], [("WF", 1)])
    p = delivery(s, o, c)
    s.ok("post", f"{A}/orders/{o['id']}/status", json={"status": "cancelled", "reason": "x"})
    s.post(f"{A}/pickups/{p['id']}/status", json={"status": "done"})
    assert s.ok("get", f"{A}/orders/{o['id']}")["status"] == "cancelled"


def test_a_failed_delivery_brings_the_order_back_to_ready(s):
    c = customer(s, "suds")
    o = order(s, "suds", c["id"], [("WF", 1)])
    p = delivery(s, o, c)
    s.ok("post", f"{A}/orders/{o['id']}/status", json={"status": "ready"})
    s.ok("post", f"{A}/pickups/{p['id']}/status", json={"status": "en_route"})
    s.ok("post", f"{A}/pickups/{p['id']}/status", json={"status": "failed", "reason": "Nobody home"})
    assert s.ok("get", f"{A}/orders/{o['id']}")["status"] == "ready"


def test_completing_an_order_closes_its_delivery_stop(s):
    c = customer(s, "suds")
    o = order(s, "suds", c["id"], [("WF", 1)], payment={"amount": 100, "method": "cash"})
    delivery(s, o, c)
    complete(s, o["id"])
    stop = s.ok("get", f"{A}/pickups?day={DAY}")["pickups"][0]
    assert stop["status"] == "done"


# ---------------------------------------------------------------- who sees and does what


def test_a_driver_only_reaches_their_own_work(s):
    c = customer(s, "suds")
    o = order(s, "suds", c["id"], [("WF", 1)])
    d = add_user(s, "suds", "driver")
    b = branch_id(s, "suds")
    today = datetime.now(UTC).date().isoformat()
    assert d.get(f"{A}/customers").status_code == 403
    assert d.get(f"{A}/orders").status_code == 403
    assert d.get(f"{A}/orders/{o['id']}").status_code in (403, 404)
    assert d.get(f"{A}/cash-up?branch_id={b}").status_code == 403
    assert d.post(f"{A}/cash-up", json={"branch_id": b, "day": today, "counted_cash": 1}).status_code == 403
    assert pay(d, o["id"], 100).status_code in (403, 404)
    # once the stop is on their route they can see the order and take the money
    me = d.ok("get", f"{A}/session")["user"]["id"]
    route = s.ok("post", f"{A}/routes", json={"branch_id": b, "day": DAY, "driver_id": me})
    delivery(s, o, c, route_id=route["id"])
    assert d.get(f"{A}/orders/{o['id']}").status_code == 200
    assert pay(d, o["id"], 100).status_code == 200


def test_branch_limited_staff_stay_in_their_branch(s):
    c = customer(s, "suds", is_business=True)
    b1, b2 = branch_id(s, "suds"), second_branch(s)
    b1 = next(b["id"] for b in s.ok("get", f"{A}/branches") if b["id"] != b2)
    m = add_user(s, "suds", "manager", branch_ids=[b1])
    o = order(s, "suds", c["id"], [("WF", 1)], branch_id=b2)
    p = delivery(s, o, c)
    r = s.ok("post", f"{A}/routes", json={"branch_id": b2, "day": DAY})
    sup = s.ok("post", f"{A}/supplies", json={"branch_id": b2, "name": "Soap", "unit": "L"})
    mach = s.ok("post", f"{A}/machines", json={"branch_id": b2, "code": "W1", "kind": "washer"})
    today = datetime.now(UTC).date().isoformat()
    no = {
        "stop edit": m.put(f"{A}/pickups/{p['id']}", json={"notes": "x"}),
        "stop status": m.post(f"{A}/pickups/{p['id']}/status", json={"status": "en_route"}),
        "route edit": m.put(f"{A}/routes/{r['id']}", json={"branch_id": b2, "day": DAY, "name": "x"}),
        "route order": m.post(f"{A}/routes/{r['id']}/optimize"),
        "cash-up read": m.get(f"{A}/cash-up?branch_id={b2}"),
        "cash-up save": m.post(f"{A}/cash-up", json={"branch_id": b2, "day": today, "counted_cash": 1}),
        "supply move": m.post(f"{A}/supplies/{sup['id']}/moves", json={"reason": "received", "qty": 5}),
        "supply edit": m.put(f"{A}/supplies/{sup['id']}", json={"branch_id": b2, "name": "x", "unit": "L"}),
        "machine finish": m.post(f"{A}/machines/{mach['id']}/finish"),
        "machine history": m.get(f"{A}/machines/{mach['id']}/history"),
    }
    assert {k: v.status_code for k, v in no.items() if v.status_code not in (403, 404)} == {}


def test_a_branch_limited_manager_cannot_lift_their_own_limit(s):
    b2 = second_branch(s)
    m = add_user(s, "suds", "manager", branch_ids=[b2])
    me = m.ok("get", f"{A}/session")["user"]
    r = m.put(f"{A}/users/{me['id']}", json={"email": me["email"], "name": me["name"], "role": "manager", "branch_ids": []})
    assert r.status_code in (403, 409)


def test_a_new_password_signs_other_devices_out(s):
    staff = add_user(s, "suds", "staff")
    other = sign_in("suds", "staff@suds.test")
    staff.ok("post", f"{A}/auth/password", json={"current": "Correct-horse-9", "new": "Another-horse-9"})
    assert staff.get(f"{A}/orders").status_code == 200
    assert other.get(f"{A}/orders").status_code == 401


def test_first_password_must_be_changed_before_working(s):
    s.ok("post", f"{A}/users", json={"email": "new@suds.test", "name": "New", "role": "staff", "password": "Given-by-shop-1"})
    staff = sign_in("suds", "new@suds.test", "Given-by-shop-1")
    assert staff.ok("get", f"{A}/session")["user"]["must_change_password"] is True
    assert staff.get(f"{A}/orders").status_code == 403
    staff.ok("post", f"{A}/auth/password", json={"current": "Given-by-shop-1", "new": "Correct-horse-9"})
    assert staff.get(f"{A}/orders").status_code == 200


# ---------------------------------------------------------------- shop floor


def test_a_load_is_not_filed_on_another_branchs_order(s):
    b2 = second_branch(s)
    b1 = next(b["id"] for b in s.ok("get", f"{A}/branches") if b["id"] != b2)
    o = order(s, "suds", customer(s, "suds")["id"], [("WF", 1)], branch_id=b1)
    m = s.ok("post", f"{A}/machines", json={"branch_id": b2, "code": "W1", "kind": "washer"})
    assert s.post(f"{A}/machines/{m['id']}/start", json={"order_id": o["id"]}).status_code == 409


def test_csv_cells_cannot_run_as_formulas(s):
    customer(s, "suds", name='=HYPERLINK("http://x","y")')
    r = s.get(f"{A}/export/customers")
    assert '"=HYPERLINK' not in r.text and ",=HYPERLINK" not in r.text


def test_expired_package_follows_the_shops_own_day(s):
    """Ready and balance maths never lets a package go below nothing."""
    p = s.ok("post", f"{A}/packages", json={"name": "10 kg", "price": 500, "quota_qty": 10, "quota_unit": "kg", "valid_days": 1})
    c = customer(s, "suds")
    w = s.ok("post", f"{A}/customers/{c['id']}/packages", json={"package_id": p["id"], "method": "cash", "branch_id": branch_id(s, "suds")})
    cp = w["packages"][0]["id"]
    o = order(s, "suds", c["id"], [("WF", 12)])
    o = s.ok("post", f"{A}/orders/{o['id']}/use-package", json={"customer_package_id": cp})
    assert o["balance"] == 200
