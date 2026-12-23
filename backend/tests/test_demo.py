from everydaywash.demo import ADMIN_EMAIL, PASSWORD, load
from tests.conftest import Client, sign_in


def test_demo_loads_and_works():
    load()
    load()  # second run does nothing
    anon = Client()
    shops = anon.ok("get", "/api/public/shops")["shops"]
    assert len(shops) == 14 and len({s["country"] for s in shops}) == 10
    assert "fresh-folds-dubai" not in {s["shop"] for s in shops}
    main = sign_in("tycjdev", "owner@tycjdev.demo", PASSWORD)
    us = sign_in("rinse-repeat", "manager@rinserepeat.demo", PASSWORD)
    assert main.ok("get", "/api/s/tycjdev/session")["shop"]["currency"] == "USD"
    main_orders = main.ok("get", "/api/s/tycjdev/orders")
    us_orders = us.ok("get", "/api/s/rinse-repeat/orders")
    assert main_orders["total"] > 50 and us_orders["total"] > 50
    assert not {o["id"] for o in main_orders["rows"]} & {o["id"] for o in us_orders["rows"]}
    counter = sign_in("tycjdev", "counter@tycjdev.demo", PASSWORD)
    rows = counter.ok("get", "/api/s/tycjdev/orders", params={"status": "active"})["rows"]
    assert rows and {o["branch_code"] for o in rows} == {"CAP"}
    p = Client()
    p.ok("post", "/api/platform/login", json={"email": ADMIN_EMAIL, "password": PASSWORD})
    assert p.ok("get", "/api/platform/tenants")["summary"]["pending"] == 1
