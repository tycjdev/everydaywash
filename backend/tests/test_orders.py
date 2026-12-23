import threading
from datetime import date

from tests.conftest import Client, add_user, branch_id, customer, order, service_id, set_price, signup


def test_pricing_minimum_express_and_included_tax(shop):
    set_price(shop, "suds", "WF", 65, min_qty=3)
    set_price(shop, "suds", "AO-SOFT", 20)
    c = customer(shop, "suds")
    cat = shop.ok("get", "/api/s/suds/catalog")
    next_day = next(t for t in cat["turnaround"] if t["name"] == "Next day")  # +25%
    o = order(shop, "suds", c["id"], [("WF", 2.4), ("AO-SOFT", 1)], turnaround_id=next_day["id"])
    wf = o["lines"][0]
    assert wf["charged_qty"] == 3 and wf["amount"] == 195  # minimum 3 kg
    assert o["subtotal"] == 215 and o["surcharge"] == 53.75
    assert o["total"] == 268.75  # prices include 12% VAT
    assert o["tax"] == round(268.75 - 268.75 / 1.12, 2)
    assert o["balance"] == 268.75 and o["ticket"] == "SL-1001"
    assert [t["code"] for t in o["tags"]] == ["1001-1"]
    assert o["events"][0]["to"] == "received" and o["due_at"]


def test_tax_added_on_top_and_currency_without_decimals():
    us = signup("tex", "Tex Wash", country="US", currency="USD", tz="America/Chicago", locale="en-US",
                tax_rate=8.25, prices_include_tax=False, weight_unit="lb")
    set_price(us, "tex", "WF", 1.99)
    o = order(us, "tex", customer(us, "tex", phone="(512) 555-0100")["id"], [("WF", 12.5)])
    assert o["lines"][0]["unit"] == "lb" and o["subtotal"] == 24.88
    assert o["tax"] == 2.05 and o["total"] == 26.93
    jp = signup("tokyo", "Tokyo Coin", country="JP", currency="JPY", tz="Asia/Tokyo", locale="ja-JP", tax_rate=10)
    set_price(jp, "tokyo", "WF", 333)
    o = order(jp, "tokyo", customer(jp, "tokyo", phone="03-1234-5678")["id"], [("WF", 2.5)])
    assert o["total"] == 833 and o["tax"] == 76  # whole yen


def test_payments_status_flow_and_completion(shop):
    set_price(shop, "suds", "WF", 50)
    c = customer(shop, "suds")
    o = order(shop, "suds", c["id"], [("WF", 4)], payment={"amount": 50, "method": "cash"})
    assert o["paid"] == 50 and o["balance"] == 150
    url = f"/api/s/suds/orders/{o['id']}"
    assert shop.post(url + "/payments", json={"amount": 151, "method": "cash"}).status_code == 422
    for s in ("washing", "drying", "folding"):
        o = shop.ok("post", url + "/status", json={"status": s})
    o = shop.ok("post", url + "/status", json={"status": "ready", "rack": "B-12"})
    assert o["ready_at"] and o["rack"] == "B-12"
    assert shop.post(url + "/status", json={"status": "out_for_delivery"}).status_code == 409  # not a delivery
    r = shop.post(url + "/status", json={"status": "completed"})
    assert r.status_code == 402
    staff = add_user(shop, "suds", "staff")
    assert staff.post(url + "/status", json={"status": "completed", "allow_unpaid": True}).status_code == 403
    o = staff.ok("post", url + "/payments", json={"amount": 150, "method": "ewallet", "reference": "GC-123"})
    assert o["balance"] == 0
    o = staff.ok("post", url + "/status", json={"status": "completed"})
    assert o["completed_at"] and [e["to"] for e in o["events"]][-1] == "completed"
    # staff can't refund or reopen; managers can
    assert staff.post(url + "/payments", json={"kind": "refund", "amount": 10, "method": "cash"}).status_code == 403
    assert staff.post(url + "/status", json={"status": "ready"}).status_code == 403
    mgr = add_user(shop, "suds", "manager")
    o = mgr.ok("post", url + "/status", json={"status": "ready"})
    assert o["completed_at"] is None and o["status"] == "ready"


def test_cancel_needs_manager_reason_and_no_payments(shop):
    set_price(shop, "suds", "WF", 50)
    c = customer(shop, "suds")
    o = order(shop, "suds", c["id"], [("WF", 4)], payment={"amount": 20, "method": "card"})
    url = f"/api/s/suds/orders/{o['id']}"
    staff = add_user(shop, "suds", "staff")
    assert staff.post(url + "/status", json={"status": "cancelled", "reason": "x"}).status_code == 403
    assert shop.post(url + "/status", json={"status": "cancelled", "reason": "Customer changed mind"}).status_code == 409
    shop.ok("post", url + "/payments", json={"kind": "refund", "amount": 20, "method": "card"})
    assert shop.post(url + "/status", json={"status": "cancelled"}).status_code == 422  # reason needed
    o = shop.ok("post", url + "/status", json={"status": "cancelled", "reason": "Customer changed mind"})
    assert o["status"] == "cancelled" and o["paid"] == 0
    assert shop.post(url + "/payments", json={"amount": 5, "method": "cash"}).status_code == 409


def test_staff_cannot_discount_or_override_prices_and_drivers_are_limited(shop):
    set_price(shop, "suds", "WF", 50)
    c = customer(shop, "suds", address_line1="12 Mango St", city="Makati")
    staff = add_user(shop, "suds", "staff")
    body = {"branch_id": branch_id(shop, "suds"), "customer_id": c["id"],
            "lines": [{"service_id": service_id(shop, "suds", "WF"), "qty": 2}]}
    assert staff.post("/api/s/suds/orders", json={**body, "discount": 10}).status_code == 403
    assert staff.post("/api/s/suds/orders", json={**body, "lines": [{**body["lines"][0], "unit_price": 1}]}).status_code == 403
    o = shop.ok("post", "/api/s/suds/orders", json={**body, "discount": 10, "discount_reason": "Loyal",
                                                    "fulfilment": "delivery"})
    assert o["total"] == 90 and o["delivery_address"] == "12 Mango St, Makati"
    driver = add_user(shop, "suds", "driver")
    day = date.today().isoformat()
    route = shop.ok("post", "/api/s/suds/routes", json={"branch_id": o["branch_id"], "day": day,
                                                        "driver_id": driver.ok("get", "/api/s/suds/session")["user"]["id"]})
    shop.ok("post", "/api/s/suds/pickups", json={"branch_id": o["branch_id"], "customer_id": c["id"], "order_id": o["id"], "day": day,
                                                 "kind": "delivery", "start": "09:00", "end": "11:00", "route_id": route["id"]})
    url = f"/api/s/suds/orders/{o['id']}/status"
    assert driver.post(url, json={"status": "washing"}).status_code == 403
    shop.ok("post", url, json={"status": "ready"})
    driver.ok("post", url, json={"status": "out_for_delivery"})
    assert driver.post("/api/s/suds/orders", json=body).status_code == 403
    assert driver.get("/api/s/suds/users").status_code == 403


def test_editing_an_order_reprices_it_and_keeps_tags(shop):
    set_price(shop, "suds", "WF", 50)
    c = customer(shop, "suds")
    o = order(shop, "suds", c["id"], [("WF", 2)], bag_count=2, payment={"amount": 100, "method": "cash"})
    assert [t["code"] for t in o["tags"]] == ["1001-1", "1001-2"]
    body = {"branch_id": o["branch_id"], "customer_id": c["id"], "bag_count": 3,
            "lines": [{"service_id": o["lines"][0]["service_id"], "qty": 5.2}]}
    o2 = shop.ok("put", f"/api/s/suds/orders/{o['id']}", json=body)
    assert o2["total"] == 260 and o2["balance"] == 160 and len(o2["tags"]) == 3
    body["lines"][0]["qty"] = 1
    assert shop.put(f"/api/s/suds/orders/{o['id']}", json=body).status_code == 409  # below what was paid


def test_order_numbers_never_clash_under_load(shop):
    set_price(shop, "suds", "WF", 50)
    c = customer(shop, "suds")
    body = {"branch_id": branch_id(shop, "suds"), "customer_id": c["id"],
            "lines": [{"service_id": service_id(shop, "suds", "WF"), "qty": 1}]}
    results = []

    def make():
        cl = Client()
        cl.c.cookies.update(shop.c.cookies)
        cl.csrf = dict(shop.csrf)
        results.append(cl.post("/api/s/suds/orders", json=body))

    threads = [threading.Thread(target=make) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(r.status_code == 200 for r in results), [r.text for r in results if r.status_code != 200]
    assert sorted(r.json()["number"] for r in results) == list(range(1001, 1009))


def test_board_scan_dashboard_and_print_codes(shop):
    set_price(shop, "suds", "WF", 50)
    c = customer(shop, "suds")
    o = order(shop, "suds", c["id"], [("WF", 3)], bag_count=2)
    board = shop.ok("get", "/api/s/suds/board")
    cols = {col["status"]: col["orders"] for col in board["columns"]}
    assert [x["id"] for x in cols["received"]] == [o["id"]]
    assert shop.ok("get", "/api/s/suds/scan", params={"code": "1001-2"})["id"] == o["id"]
    assert shop.ok("get", "/api/s/suds/scan", params={"code": "SL-1001"})["id"] == o["id"]
    assert shop.ok("get", "/api/s/suds/scan", params={"code": o["track_url"]})["id"] == o["id"]
    assert shop.get("/api/s/suds/barcode.svg", params={"code": "1001-1"}).text.startswith("<svg")
    assert "<svg" in shop.get(f"/api/s/suds/orders/{o['id']}/qr.svg").text
    d = shop.ok("get", "/api/s/suds/dashboard")
    assert d["received_today"] == 1 and d["in_progress"] == 1 and d["owed"] == 150
    assert d["setup"]["prices"] and d["setup"]["listing_status"] == "pending"
    assert len(d["takings_14d"]) == 14


def test_customer_phone_is_stored_in_international_form_and_unique(shop):
    c = customer(shop, "suds", phone="0917 555 0101")
    assert c["phone"] == "+639175550101" and c["code"] == "C00001"
    assert shop.post("/api/s/suds/customers", json={"name": "Twin", "phone": "+63 917 555 0101"}).status_code == 409
    assert shop.post("/api/s/suds/customers", json={"name": "Bad", "phone": "12"}).status_code == 422
    found = shop.ok("get", "/api/s/suds/customers", params={"q": "0917 555"})["rows"]
    assert [x["id"] for x in found] == [c["id"]]


def test_public_tracking(shop):
    set_price(shop, "suds", "WF", 50)
    c = customer(shop, "suds", name="Maria Clara Santos", phone="0917 555 0101")
    o = order(shop, "suds", c["id"], [("WF", 3)])
    anon = Client()
    token = anon.ok("post", "/api/public/track", json={"shop": "suds", "ticket": "SL-1001", "phone_last4": "0101"})["token"]
    t = anon.ok("get", f"/api/public/track/{token}")
    assert t["ticket"] == "SL-1001" and t["status"] == "received" and t["customer_first_name"] == "Maria"
    assert "phone" not in t and "Santos" not in str(t)
    assert anon.post("/api/public/track", json={"shop": "suds", "ticket": "1001", "phone_last4": "9999"}).status_code == 404
    assert o["track_url"] == f"http://test.local/t/{token}"
