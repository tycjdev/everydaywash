from foldwell.demo import ADMIN_EMAIL, PASSWORD, load
from tests.conftest import Client, sign_in


def test_demo_loads_and_works():
    load()
    load()  # second run does nothing
    anon = Client()
    shops = anon.ok("get", "/api/public/shops")["shops"]
    assert len(shops) == 13 and len({s["country"] for s in shops}) == 10
    assert "fresh-folds-dubai" not in {s["shop"] for s in shops}
    ph = sign_in("bubble-lane", "owner@bubblelane.demo", PASSWORD)
    us = sign_in("rinse-repeat", "manager@rinserepeat.demo", PASSWORD)
    assert ph.ok("get", "/api/s/bubble-lane/session")["shop"]["currency"] == "PHP"
    ph_orders = ph.ok("get", "/api/s/bubble-lane/orders")
    us_orders = us.ok("get", "/api/s/rinse-repeat/orders")
    assert ph_orders["total"] > 50 and us_orders["total"] > 50
    assert not {o["id"] for o in ph_orders["rows"]} & {o["id"] for o in us_orders["rows"]}
    counter = sign_in("bubble-lane", "counter@bubblelane.demo", PASSWORD)
    rows = counter.ok("get", "/api/s/bubble-lane/orders", params={"status": "active"})["rows"]
    assert rows and {o["branch_code"] for o in rows} == {"MKT"}
    p = Client()
    p.ok("post", "/api/platform/login", json={"email": ADMIN_EMAIL, "password": PASSWORD})
    assert p.ok("get", "/api/platform/tenants")["summary"]["pending"] == 1
