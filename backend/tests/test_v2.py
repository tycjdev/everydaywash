"""The second wave of features: tax rates, promos, packages, credit and points, invoices, cash-up, deliveries,
machines, supplies, partners, time clock, messages, reviews, online payment, accounts, plans and reports."""

import hashlib
import hmac
import json
import time
from datetime import UTC, date, datetime, timedelta

from everydaywash import notify, online_payments
from everydaywash.config import get_settings
from everydaywash.db import platform_session
from everydaywash.models import AuthToken, Order
from everydaywash.security import hash_token
from everydaywash.worker import hourly, send_messages
from tests.conftest import PASSWORD, Client, add_user, branch_id, customer, order, service_id, set_price, signup

S = "/api/s/suds"


def done(c: Client, o: dict) -> dict:
    o = c.ok("get", f"{S}/orders/{o['id']}")
    if o["balance"] > 0:
        c.ok("post", f"{S}/orders/{o['id']}/payments", json={"kind": "payment", "amount": o["balance"], "method": "cash"})
    for st in ("washing", "drying", "folding", "ready", "completed"):
        o = c.ok("post", f"{S}/orders/{o['id']}/status", json={"status": st})
    return o


def test_several_tax_rates_and_promo_codes(shop):
    rate = shop.ok("post", f"{S}/tax-rates", json={"name": "Reduced", "rate": 5})
    set_price(shop, "suds", "WF", 100)
    set_price(shop, "suds", "AO-SOFT", 50, tax_rate_id=rate["id"])
    shop.ok("post", f"{S}/promos", json={"code": "welcome10", "kind": "percent", "value": 10, "once_per_customer": True})
    c = customer(shop, "suds")
    o = order(shop, "suds", c["id"], [("WF", 2), ("AO-SOFT", 1)], promo_code="WELCOME10")
    assert o["subtotal"] == 250 and o["discount"] == 25 and o["promo_discount"] == 25 and o["total"] == 225
    assert set(o["taxes"]) == {"12", "5"}  # VAT inside the price, each rate on its own share
    assert o["taxes"]["12"] == round(180 - 180 / 1.12, 2) and o["taxes"]["5"] == round(45 - 45 / 1.05, 2)
    # once per customer
    r = shop.post(f"{S}/orders", json={"branch_id": branch_id(shop, "suds"), "customer_id": c["id"], "promo_code": "WELCOME10",
                                       "lines": [{"service_id": service_id(shop, "suds", "WF"), "qty": 1}]})
    assert r.status_code == 422 and "already" in r.json()["detail"]
    # a code that doesn't exist
    r = shop.post(f"{S}/orders/quote", json={"branch_id": branch_id(shop, "suds"), "customer_id": c["id"], "promo_code": "NOPE",
                                             "lines": [{"service_id": service_id(shop, "suds", "WF"), "qty": 1}]})
    assert r.status_code == 422


def test_packages_credit_points_and_loyalty(shop):
    set_price(shop, "suds", "WF", 50)
    shop.ok("put", f"{S}/settings", json={**_settings(shop), "loyalty_enabled": True, "loyalty_spend_per_point": 100,
                                          "loyalty_point_value": 1})
    bundle = shop.ok("post", f"{S}/packages", json={"name": "10 kg bundle", "price": 400, "quota_qty": 10, "quota_unit": "kg",
                                                    "valid_days": 60})
    credit = shop.ok("post", f"{S}/packages", json={"name": "Prepaid 500", "price": 450, "credit_amount": 500})
    c = customer(shop, "suds")
    b = branch_id(shop, "suds")
    w = shop.ok("post", f"{S}/customers/{c['id']}/packages", json={"package_id": bundle["id"], "method": "cash", "branch_id": b})
    w = shop.ok("post", f"{S}/customers/{c['id']}/packages", json={"package_id": credit["id"], "method": "card", "branch_id": b})
    assert w["credit"] == 500 and w["packages"][0]["remaining"] == 10
    o = order(shop, "suds", c["id"], [("WF", 4)])  # 200
    o = shop.ok("post", f"{S}/orders/{o['id']}/use-package", json={"customer_package_id": w["packages"][0]["id"]})
    assert o["paid"] == 200 and o["packages"][0]["remaining"] == 6
    o2 = order(shop, "suds", c["id"], [("WF", 3)])  # 150, paid from store credit
    o2 = shop.ok("post", f"{S}/orders/{o2['id']}/payments", json={"kind": "payment", "amount": 150, "method": "credit"})
    assert o2["customer_credit"] == 350
    done(shop, o2)
    w = shop.ok("get", f"{S}/customers/{c['id']}/wallet")
    assert w["points"] == 1  # 150 spent, 1 point per 100
    w = shop.ok("post", f"{S}/customers/{c['id']}/redeem", json={"points": 1})
    assert w["points"] == 0 and w["credit"] == 351
    # counter staff can't give credit away
    staff = add_user(shop, "suds", "staff")
    assert staff.post(f"{S}/customers/{c['id']}/credit", json={"change": 100}).status_code == 403


def test_business_invoice_on_account(shop):
    set_price(shop, "suds", "WF", 100)
    biz = customer(shop, "suds", name="Hotel Uno", phone="0917 555 0199", is_business=True)
    o1, o2 = (order(shop, "suds", biz["id"], [("WF", n)]) for n in (2, 3))
    for o in (o1, o2):
        for st in ("washing", "drying", "folding", "ready"):
            shop.ok("post", f"{S}/orders/{o['id']}/status", json={"status": st})
    # a business customer can take the order now and pay on the monthly invoice
    staff = add_user(shop, "suds", "staff")
    for o in (o1, o2):
        assert staff.ok("post", f"{S}/orders/{o['id']}/status", json={"status": "completed", "allow_unpaid": True})["on_account"]
    tomorrow = (date.today() + timedelta(days=2)).isoformat()
    gen = shop.ok("post", f"{S}/invoices/generate", json={"customer_id": biz["id"], "up_to": tomorrow})
    inv = gen["invoices"][0]
    assert inv["total"] == 500 and inv["status"] == "open"
    inv = shop.ok("post", f"{S}/invoices/{inv['id']}/payments", json={"amount": 300, "method": "bank"})
    assert inv["paid"] == 300 and inv["status"] == "open"
    inv = shop.ok("post", f"{S}/invoices/{inv['id']}/payments", json={"amount": 200, "method": "bank"})
    assert inv["status"] == "paid"
    assert shop.ok("get", f"{S}/orders/{o2['id']}")["balance"] == 0
    # nothing left to invoice
    assert shop.post(f"{S}/invoices/generate", json={"customer_id": biz["id"], "up_to": tomorrow}).status_code == 409


def test_cash_up_and_reports(shop):
    set_price(shop, "suds", "WF", 50)
    c = customer(shop, "suds")
    order(shop, "suds", c["id"], [("WF", 4)], payment={"amount": 200, "method": "cash"})
    order(shop, "suds", c["id"], [("WF", 2)], payment={"amount": 100, "method": "card"})
    b = branch_id(shop, "suds")
    today = datetime.now(UTC).astimezone().date()
    from everydaywash.locale_data import zone
    today = datetime.now(zone("Asia/Manila")).date()
    cu = shop.ok("get", f"{S}/cash-up", params={"branch_id": b, "day": today.isoformat()})
    assert cu["expected_cash"] == 200
    cu = shop.ok("post", f"{S}/cash-up", json={"branch_id": b, "day": today.isoformat(), "opening_float": 500, "counted_cash": 690})
    assert cu["difference"] == -10
    s = shop.ok("get", f"{S}/reports/summary", params={"start": today.isoformat(), "end": today.isoformat()})
    assert s["orders"] == 2 and s["sales"] == 300 and s["money_in"] == 300
    m = shop.ok("get", f"{S}/reports/sales", params={"start": today.isoformat(), "end": today.isoformat(), "group": "method"})
    assert dict((r[0], r[2]) for r in m["rows"]) == {"cash": 200, "card": 100}
    for g in ("day", "service", "branch", "staff", "customer"):
        assert shop.ok("get", f"{S}/reports/sales", params={"start": today.isoformat(), "end": today.isoformat(), "group": g})["rows"]
    csv = shop.get(f"{S}/reports/sales", params={"start": today.isoformat(), "end": today.isoformat(), "format": "csv"})
    assert csv.status_code == 200 and "text/csv" in csv.headers["content-type"] and "Sales" in csv.text
    assert "SL-1001" in shop.get(f"{S}/export/orders", params={"start": today.isoformat(), "end": today.isoformat()}).text
    assert "Cora Customer" in shop.get(f"{S}/export/customers").text
    assert add_user(shop, "suds", "staff").get(f"{S}/reports/summary", params={"start": "2026-01-01", "end": "2026-01-02"}).status_code == 403


def test_pickups_routes_driver_and_repeating(shop):
    b = branch_id(shop, "suds")
    br = shop.ok("get", f"{S}/branches")[0]
    shop.ok("put", f"{S}/branches/{b}", json={**{k: br[k] for k in br if k not in ("id", "photos", "open", "address",
                                                                                     "phone_display", "country")},
                                               "pickup_delivery": True})
    c = customer(shop, "suds", address_line1="12 Jupiter St", lat=14.56, lng=121.03)
    c2 = customer(shop, "suds", name="Dan Two", phone="0917 555 0102", address_line1="8 Mars St", lat=14.50, lng=121.0)
    day = (date.today() + timedelta(days=1)).isoformat()
    p1 = shop.ok("post", f"{S}/pickups", json={"branch_id": b, "customer_id": c["id"], "kind": "pickup", "day": day,
                                                "start": "09:00", "end": "11:00"})
    p2 = shop.ok("post", f"{S}/pickups", json={"branch_id": b, "customer_id": c2["id"], "kind": "pickup", "day": day,
                                                "start": "09:00", "end": "12:00"})
    assert p1["address"].startswith("12 Jupiter St")
    driver = add_user(shop, "suds", "driver")
    drivers = [u for u in shop.ok("get", f"{S}/users") if u["role"] == "driver"]
    r = shop.ok("post", f"{S}/routes", json={"branch_id": b, "day": day, "driver_id": drivers[0]["id"], "name": "Morning"})
    for p in (p1, p2):
        shop.ok("put", f"{S}/pickups/{p['id']}", json={"branch_id": b, "customer_id": p["customer"]["id"], "kind": "pickup",
                                                       "day": day, "start": "09:00", "end": "12:00", "address": p["address"],
                                                       "route_id": r["id"]})
    shop.ok("post", f"{S}/routes/{r['id']}/optimize")
    mine = driver.ok("get", f"{S}/my-route", params={"day": day})
    assert len(mine["routes"][0]["stops"]) == 2
    stop = mine["routes"][0]["stops"][0]
    assert driver.ok("post", f"{S}/pickups/{stop['id']}/status", json={"status": "done", "proof_name": "Guard"})["status"] == "done"
    # a driver can't touch stops on someone else's route
    other = shop.ok("post", f"{S}/pickups", json={"branch_id": b, "customer_id": c["id"], "kind": "pickup", "day": day,
                                                   "start": "13:00", "end": "14:00"})
    assert driver.post(f"{S}/pickups/{other['id']}/status", json={"status": "done"}).status_code == 403
    # repeating pickups create the coming weeks' stops once
    rec = shop.ok("post", f"{S}/recurring", json={"branch_id": b, "customer_id": c2["id"], "weekday": 2, "start": "08:00",
                                                   "end": "10:00", "starts_on": date.today().isoformat(), "address": "Hotel Uno"})
    assert rec["id"]
    with platform_session() as db:
        from everydaywash.models import Pickup
        made = db.query(Pickup).filter(Pickup.source == "recurring").count()
    assert made == 2  # the next two weeks are on the board straight away
    assert shop.ok("post", f"{S}/recurring/generate")["created"] == 0


def test_public_booking_confirm_and_review(shop):
    set_price(shop, "suds", "WF", 50)
    b = branch_id(shop, "suds")
    br = shop.ok("get", f"{S}/branches")[0]
    shop.ok("put", f"{S}/branches/{b}", json={**{k: br[k] for k in br if k not in ("id", "photos", "open", "address",
                                                                                     "phone_display", "country")},
                                               "pickup_delivery": True})
    with platform_session() as db:
        from everydaywash.models import Tenant
        db.query(Tenant).update({"listing_status": "approved"})
        db.commit()
    shop.ok("put", f"{S}/messages/settings", json={"notify_email": True, "notify_sms": True, "reminder_days": 3,
                                                   "notify_events": ["booking", "ready", "completed", "received"]})
    guest = Client()
    day = (date.today() + timedelta(days=2)).isoformat()
    r = guest.ok("post", "/api/public/shops/suds/makati/book", json={"name": "Gina Guest", "phone": "0917 555 0177", "day": day,
                                                                     "start": "10:00", "end": "12:00", "address": "4 Leaf St"})
    assert "confirm" in r["message"]
    req = next(p for p in shop.ok("get", f"{S}/pickups", params={"status": "requested"})["pickups"])
    assert req["customer"]["name"] == "Gina Guest" and req["source"] == "online"
    shop.ok("post", f"{S}/pickups/{req['id']}/confirm")
    assert send_messages()["sent"] == 1 and notify.SENT[-1]["to"] == "+639175550177"
    # review: only after the order is complete, once
    o = order(shop, "suds", req["customer"]["id"], [("WF", 2)])
    token = o["track_url"].rsplit("/", 1)[1]
    assert guest.post(f"/api/public/track/{token}/review", json={"rating": 5}).status_code == 409
    done(shop, o)
    assert guest.ok("get", f"/api/public/track/{token}/extras")["can_review"]
    guest.ok("post", f"/api/public/track/{token}/review", json={"rating": 4, "comment": "Lovely and soft"})
    assert guest.post(f"/api/public/track/{token}/review", json={"rating": 1}).status_code == 409
    page = guest.ok("get", "/api/public/shops/suds")
    assert page["reviews"]["rating"] == 4.0 and page["reviews"]["items"][0]["comment"] == "Lovely and soft"
    assert guest.ok("get", "/api/public/shops")["shops"][0]["rating"] == 4.0
    # the shop can reply and report, but not delete; the platform decides
    rv = shop.ok("get", f"{S}/reviews")["reviews"][0]
    shop.ok("put", f"{S}/reviews/{rv['id']}/reply", json={"reply": "Thanks Gina!"})
    shop.ok("post", f"{S}/reviews/{rv['id']}/report", json={"reason": "Testing the report"})
    admin = _admin()
    rep = admin.ok("get", "/api/platform/reviews")
    assert rep[0]["report_reason"] == "Testing the report"
    admin.ok("put", f"/api/platform/reviews/{rep[0]['id']}", json={"status": "hidden"})
    assert guest.ok("get", "/api/public/shops/suds")["reviews"]["reviews"] == 0


def test_messages_templates_campaigns_and_unsubscribe(shop):
    set_price(shop, "suds", "WF", 50)
    # nothing goes out until the shop switches events on
    c = customer(shop, "suds", email="cora@example.com", marketing_sms=True)
    order(shop, "suds", c["id"], [("WF", 2)])
    assert send_messages()["sent"] == 0
    shop.ok("put", f"{S}/messages/settings", json={
        "notify_email": True, "notify_sms": True, "notify_events": ["received", "ready"], "reminder_days": 2,
        "templates": {"ready": "Hello {first_name}! {ticket} is ready at {branch}.{balance_text}"}})
    o = order(shop, "suds", c["id"], [("WF", 2)])
    for st in ("washing", "drying", "folding", "ready"):
        shop.ok("post", f"{S}/orders/{o['id']}/status", json={"status": st})
    assert send_messages()["sent"] == 4  # received + ready, by text and email
    ready = [m for m in notify.SENT if m["channel"] == "sms"][-1]["body"]
    assert ready.startswith("Hello Cora! SL-1002 is ready at Main.") and "Still to pay" in ready
    box = shop.ok("get", f"{S}/messages/outbox")
    assert {m["status"] for m in box} == {"sent"}
    # a bad template is refused
    assert shop.put(f"{S}/messages/settings", json={"notify_email": True, "notify_sms": True, "notify_events": [],
                                                    "templates": {"ready": "Oops {first_name"}}).status_code == 422
    # campaigns reach only customers who agreed, and carry an unsubscribe link
    customer(shop, "suds", name="No Thanks", phone="0917 555 0111")
    assert shop.ok("get", f"{S}/campaigns/audience", params={"audience": "all", "channel": "sms"})["count"] == 1
    camp = shop.ok("post", f"{S}/campaigns", json={"name": "Blanket week", "channel": "sms",
                                                   "body": "Hi {first_name}, blankets 20% off this week."})
    camp = shop.ok("post", f"{S}/campaigns/{camp['id']}/send")
    assert camp["recipients"] == 1 and camp["status"] == "sent"
    assert shop.post(f"{S}/campaigns/{camp['id']}/send").status_code == 409
    send_messages()
    body = notify.SENT[-1]["body"]
    token = body.rsplit("/unsubscribe/", 1)[1].strip()
    guest = Client()
    assert guest.ok("get", f"/api/public/unsubscribe/{token}")["marketing_sms"] is True
    assert guest.ok("post", f"/api/public/unsubscribe/{token}")["marketing_sms"] is False
    assert shop.ok("get", f"{S}/campaigns/audience", params={"audience": "all", "channel": "sms"})["count"] == 0


def test_reminders_and_worker(shop):
    set_price(shop, "suds", "WF", 50)
    shop.ok("put", f"{S}/messages/settings", json={"notify_email": False, "notify_sms": True, "reminder_days": 2,
                                                   "notify_events": ["reminder"]})
    c = customer(shop, "suds")
    o = order(shop, "suds", c["id"], [("WF", 2)])
    for st in ("washing", "drying", "folding", "ready"):
        shop.ok("post", f"{S}/orders/{o['id']}/status", json={"status": st})
    with platform_session() as db:
        db.query(Order).update({"ready_at": datetime.now(UTC) - timedelta(days=3)})
        db.commit()
    assert hourly()["reminders"] == 1
    assert hourly()["reminders"] == 0  # only once per order
    send_messages()
    assert "has been ready since" in notify.SENT[-1]["body"]


def test_machines_supplies_partners_and_split(shop):
    set_price(shop, "suds", "WF", 50)
    set_price(shop, "suds", "DC-SH", 80)
    b = branch_id(shop, "suds")
    w = shop.ok("post", f"{S}/machines", json={"branch_id": b, "code": "w1", "kind": "washer", "capacity_kg": 18})
    c = customer(shop, "suds")
    o = order(shop, "suds", c["id"], [("WF", 4), ("DC-SH", 2)])
    shop.ok("post", f"{S}/machines/{w['id']}/start", json={"ticket": o["ticket"], "cycle": "Warm 40"})
    assert shop.ok("get", f"{S}/orders/{o['id']}")["status"] == "washing"
    assert shop.post(f"{S}/machines/{w['id']}/start", json={}).status_code == 409
    m = shop.ok("get", f"{S}/machines")[0]
    assert m["status"] == "in_use" and m["load"]["ticket"] == o["ticket"]
    shop.ok("post", f"{S}/machines/{w['id']}/finish")
    assert shop.ok("get", f"{S}/orders/{o['id']}")["loads"][0]["machine"] == "W1"
    # supplies
    s = shop.ok("post", f"{S}/supplies", json={"branch_id": b, "name": "Detergent", "unit": "L", "reorder_at": 10})
    s = shop.ok("post", f"{S}/supplies/{s['id']}/moves", json={"reason": "received", "qty": 25})
    s = shop.ok("post", f"{S}/supplies/{s['id']}/moves", json={"reason": "used", "qty": 18})
    assert s["on_hand"] == 7 and s["low"]
    assert shop.post(f"{S}/supplies/{s['id']}/moves", json={"reason": "used", "qty": 50}).status_code == 422
    assert [x["name"] for x in shop.ok("get", f"{S}/supplies", params={"low": True})] == ["Detergent"]
    # partner: shirts go out to the dry-cleaning plant
    p = shop.ok("post", f"{S}/partners", json={"name": "Metro Plant", "kind": "plant"})
    shirts = next(ln for ln in o["lines"] if ln["name"].lower().startswith("shirt") or ln["unit"] == "piece")
    part = shop.ok("post", f"{S}/orders/{o['id']}/split", json={"line_ids": [shirts["id"]], "bag_count": 1})
    assert part["total"] == 160 and part["split_from"]["ticket"] == o["ticket"]
    assert shop.ok("get", f"{S}/orders/{o['id']}")["total"] == 200
    part = shop.ok("post", f"{S}/orders/{part['id']}/send-out", json={"partner_id": p["id"]})
    assert part["partner"]["name"] == "Metro Plant" and part["at_partner"]
    assert not shop.ok("post", f"{S}/orders/{part['id']}/back")["at_partner"]


def test_time_clock_and_pin_switch(shop):
    staff = add_user(shop, "suds", "staff")
    staff.ok("post", f"{S}/time/clock-in", json={})
    assert staff.post(f"{S}/time/clock-in", json={}).status_code == 409
    assert staff.ok("get", f"{S}/time/me")["clocked_in"]
    staff.ok("post", f"{S}/time/clock-out")
    today = date.today()
    sheet = shop.ok("get", f"{S}/time", params={"start": (today - timedelta(days=1)).isoformat(),
                                                "end": (today + timedelta(days=1)).isoformat()})
    assert sheet["entries"][0]["user_name"] == "Staff"
    assert staff.get(f"{S}/time", params={"start": today.isoformat(), "end": today.isoformat()}).status_code == 403
    # PIN switch at a shared counter: works only from a browser already signed in to this shop
    staff.ok("put", f"{S}/me/pin", json={"pin": "2468"})
    sid = next(u["id"] for u in shop.ok("get", f"{S}/switch-users"))
    assert shop.post(f"{S}/auth/pin", json={"user_id": sid, "pin": "0000"}).status_code == 401
    me = shop.ok("post", f"{S}/auth/pin", json={"user_id": sid, "pin": "2468"})
    assert me["user"]["role"] == "staff"
    assert Client().post(f"{S}/auth/pin", json={"user_id": sid, "pin": "2468"}).status_code == 401
    assert shop.put(f"{S}/me/pin", json={"pin": "12"}).status_code == 422


def test_password_reset_and_email_check():
    shop = signup()
    mail = next(m for m in notify.SENT if "Confirm the email" in m["subject"])
    token = mail["body"].split("/verify/")[1].split()[0]
    assert Client().ok("post", f"/api/public/verify/{token}")["slug"] == "suds"
    assert Client().post(f"/api/public/verify/{token}").status_code == 410
    assert shop.ok("get", f"{S}/billing")["email_verified"]
    guest = Client()
    # the answer is the same for an unknown email
    a = guest.ok("post", f"{S}/auth/forgot", json={"email": "nobody@suds.test"})
    b = guest.ok("post", f"{S}/auth/forgot", json={"email": "owner@suds.test"})
    assert a == b
    reset = notify.SENT[-1]
    token = reset["body"].split("#/reset/")[1].split()[0]
    assert guest.post(f"{S}/auth/reset", json={"token": token, "password": "short"}).status_code == 422
    guest.ok("post", f"{S}/auth/reset", json={"token": token, "password": "New-password-77"})
    assert guest.post(f"{S}/auth/reset", json={"token": token, "password": "New-password-78"}).status_code == 410
    assert shop.get(f"{S}/orders").status_code == 401  # old sessions end
    Client().ok("post", f"{S}/auth/login", json={"email": "owner@suds.test", "password": "New-password-77"})
    # expired links don't work
    guest.ok("post", f"{S}/auth/forgot", json={"email": "owner@suds.test"})
    token = notify.SENT[-1]["body"].split("#/reset/")[1].split()[0]
    with platform_session() as db:
        db.query(AuthToken).filter(AuthToken.token_hash == hash_token(token)).update({"expires_at": datetime.now(UTC) - timedelta(minutes=1)})
        db.commit()
    assert guest.post(f"{S}/auth/reset", json={"token": token, "password": "New-password-79"}).status_code == 410


def test_plans_trials_and_limits():
    admin = _admin()
    starter = admin.ok("post", "/api/platform/plans", json={"name": "Starter", "price": 29, "max_branches": 1, "max_staff": 2,
                                                            "trial_days": 14, "is_default": True})
    shop = signup()
    bill = shop.ok("get", f"{S}/billing")
    assert bill["plan"]["name"] == "Starter" and bill["state"] == "trial" and bill["days_left"] in (13, 14)
    br = shop.ok("get", f"{S}/branches")[0]
    r = shop.post(f"{S}/branches", json={**{k: br[k] for k in br if k not in ("id", "photos", "open", "address", "phone_display",
                                                                              "country", "slug")}, "name": "Second", "code": "B2"})
    assert r.status_code == 402 and "Starter" in r.json()["detail"]
    add_user(shop, "suds", "staff")
    assert shop.post(f"{S}/users", json={"email": "x@suds.test", "name": "X", "role": "staff", "password": PASSWORD}).status_code == 402
    tid = shop.ok("get", f"{S}/session")["shop"]["id"]
    paid = (date.today() + timedelta(days=30)).isoformat()
    assert admin.ok("put", f"/api/platform/tenants/{tid}/plan", json={"plan_id": starter["id"], "paid_until": paid})["state"] == "paid"
    assert shop.ok("get", f"{S}/session")["billing"]["state"] == "paid"


def test_custom_domain_and_subdomain(shop):
    get_settings().base_domain = "everydaywash.test"
    try:
        assert shop.put(f"{S}/domain", json={"custom_domain": "suds.everydaywash.test"}).status_code == 422
        assert shop.ok("put", f"{S}/domain", json={"custom_domain": "https://Laundry.Suds-Example.com/"})["custom_domain"] == \
            "laundry.suds-example.com"
        other = signup("bravo", "Bravo")
        assert other.put("/api/s/bravo/domain", json={"custom_domain": "laundry.suds-example.com"}).status_code == 409
        assert Client().get("/api/public/domain-check", params={"domain": "laundry.suds-example.com"}).status_code == 200
        assert Client().get("/api/public/domain-check", params={"domain": "evil.example.com"}).status_code == 404
    finally:
        get_settings().base_domain = ""


def test_online_payment_link_and_signed_webhook(shop, monkeypatch):
    s = get_settings()
    s.stripe_secret_key, s.stripe_webhook_secret = "sk_test_x", "whsec_test"
    calls = []

    def fake(path, data, account):
        calls.append((path, data, account))
        return {"id": f"cs_test_{len(calls)}", "url": f"https://checkout.stripe.test/{len(calls)}"}

    monkeypatch.setattr(online_payments, "stripe_call", fake)
    set_price(shop, "suds", "WF", 50)
    c = customer(shop, "suds")
    o = order(shop, "suds", c["id"], [("WF", 3)])
    assert shop.post(f"{S}/orders/{o['id']}/payment-link").status_code == 409  # no Stripe account yet
    admin = _admin()
    tid = shop.ok("get", f"{S}/session")["shop"]["id"]
    assert admin.patch(f"/api/platform/tenants/{tid}", json={"stripe_account_id": "nope"}).status_code == 422
    admin.ok("patch", f"/api/platform/tenants/{tid}", json={"stripe_account_id": "acct_1TestShop99"})
    link = shop.ok("post", f"{S}/orders/{o['id']}/payment-link")
    assert link["amount"] == 150 and calls[-1][2] == "acct_1TestShop99"
    assert calls[-1][1]["line_items[0][price_data][unit_amount]"] == 15000
    token = o["track_url"].rsplit("/", 1)[1]
    assert Client().ok("post", f"/api/public/track/{token}/pay")["url"] == link["url"]  # the open link is reused

    def hook(event, secret="whsec_test"):
        body = json.dumps(event).encode()
        ts = int(time.time())
        sig = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
        return Client().c.post("/api/webhooks/stripe", content=body, headers={"stripe-signature": f"t={ts},v1={sig}"})

    event = {"type": "checkout.session.completed", "data": {"object": {"id": "cs_test_1", "payment_status": "paid",
                                                                       "payment_intent": "pi_123"}}}
    assert hook(event, secret="wrong").status_code == 400
    assert hook(event).status_code == 200
    assert hook(event).status_code == 200  # Stripe retries; paid only once
    o = shop.ok("get", f"{S}/orders/{o['id']}")
    assert o["paid"] == 150 and [p["method"] for p in o["payments"]] == ["online"]


def test_new_tables_are_isolated():
    a = signup("alpha", "Alpha")
    b = signup("bravo", "Bravo")
    for c, slug in ((a, "alpha"), (b, "bravo")):
        c.ok("post", f"/api/s/{slug}/partners", json={"name": f"{slug} plant"})
        c.ok("post", f"/api/s/{slug}/promos", json={"code": "SAME", "kind": "amount", "value": 5})
        c.ok("post", f"/api/s/{slug}/machines", json={"branch_id": branch_id(c, slug), "code": "W1", "kind": "washer"})
    assert [p["name"] for p in a.ok("get", "/api/s/alpha/partners")] == ["alpha plant"]
    assert len(a.ok("get", "/api/s/alpha/promos")) == 1
    bm = b.ok("get", "/api/s/bravo/machines")[0]
    assert a.post(f"/api/s/alpha/machines/{bm['id']}/start", json={}).status_code == 404


# ---------------------------------------------------------------- helpers


def _admin() -> Client:
    from everydaywash.cli import ensure_admin
    ensure_admin("root@platform.test", "Root", PASSWORD)
    c = Client()
    c.ok("post", "/api/platform/login", json={"email": "root@platform.test", "password": PASSWORD})
    return c


def _settings(c: Client) -> dict:
    s = c.ok("get", f"{S}/session")["shop"]
    keys = ("name", "country", "currency", "locale", "timezone", "weight_unit", "tax_name", "tax_rate", "prices_include_tax",
            "tax_number", "ticket_prefix", "receipt_footer", "contact_email", "contact_phone", "website", "show_prices_public",
            "brand_color")
    return {k: s[k] for k in keys}
