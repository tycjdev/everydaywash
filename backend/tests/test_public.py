from datetime import UTC, datetime

from everydaywash import hours
from everydaywash.cli import ensure_admin
from everydaywash.config import get_settings
from tests.conftest import PASSWORD, Client, branch_id, set_price, signup

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def platform():
    ensure_admin("root@platform.test", "Root", PASSWORD)
    p = Client()
    p.ok("post", "/api/platform/login", json={"email": "root@platform.test", "password": PASSWORD})
    return p


def tid(slug):
    p = platform()
    return next(t["id"] for t in p.ok("get", "/api/platform/tenants")["tenants"] if t["slug"] == slug), p


def test_signup_checks_and_slug_rules():
    anon = Client()
    assert anon.ok("get", "/api/public/slug-available", params={"slug": "admin"})["available"] is False
    signup("bubbles")
    assert anon.ok("get", "/api/public/slug-available", params={"slug": "bubbles"})["available"] is False
    base = {"shop_name": "X", "slug": "bubbles", "country": "PH", "currency": "PHP", "timezone": "Asia/Manila",
            "locale": "en-PH", "owner_name": "O", "email": "o@x.test", "password": PASSWORD,
            "branch": {"lat": 1, "lng": 1}}
    assert anon.post("/api/public/signup", json=base).status_code == 409
    for change, code in (({"slug": "a"}, 422), ({"slug": "new-one", "country": "XX"}, 422),
                         ({"slug": "new-one", "currency": "ZZZ"}, 422), ({"slug": "new-one", "timezone": "Mars/Base"}, 422),
                         ({"slug": "new-one", "password": "short"}, 422),
                         ({"slug": "new-one", "branch": {"lat": None, "lng": None}}, 422)):
        assert anon.post("/api/public/signup", json={**base, **change}).status_code == code, change


def test_only_approved_shops_are_on_the_map_and_admins_decide():
    a = signup("alpha", "Alpha Wash")
    set_price(a, "alpha", "WF", 60)
    anon = Client()
    assert anon.ok("get", "/api/public/shops")["shops"] == []
    assert anon.get("/api/public/shops/alpha").status_code == 404
    t_id, p = tid("alpha")
    assert Client().get("/api/platform/tenants").status_code == 401
    p.ok("patch", f"/api/platform/tenants/{t_id}", json={"listing_status": "approved", "verified": True})
    shops = anon.ok("get", "/api/public/shops")["shops"]
    assert [s["shop"] for s in shops] == ["alpha"]
    assert shops[0]["from_price"] == {"amount": 60, "unit": "kg"} and "wash_fold" in shops[0]["kinds"]
    page = anon.ok("get", "/api/public/shops/alpha")
    assert page["shop"]["verified"] and page["services"][0]["services"][0]["price"] == 60
    # services without a price are not shown
    assert all(s["price"] for g in page["services"] for s in g["services"])
    # shop hides prices, hides a branch, then gets suspended
    settings = a.ok("get", "/api/s/alpha/session")["shop"]
    body = {k: settings[k] for k in ("name", "country", "currency", "locale", "timezone", "weight_unit", "tax_name",
                                     "tax_rate", "prices_include_tax", "ticket_prefix", "brand_color")}
    a.ok("put", "/api/s/alpha/settings", json={**body, "show_prices_public": False})
    assert anon.ok("get", "/api/public/shops/alpha")["services"][0]["services"][0]["price"] is None
    p.ok("patch", f"/api/platform/tenants/{t_id}", json={"status": "suspended"})
    assert anon.ok("get", "/api/public/shops")["shops"] == []
    assert a.get("/api/s/alpha/orders").status_code == 403


def test_auto_approve_setting():
    get_settings().auto_approve = True
    signup("beta")
    assert [s["shop"] for s in Client().ok("get", "/api/public/shops")["shops"]] == ["beta"]


def test_map_filters_near_me_and_open_now():
    get_settings().auto_approve = True
    a = signup("manila", lat=14.55, lng=121.02, hours={d: [["00:00", "24:00"]] for d in hours.DAYS})
    set_price(a, "manila", "WF", 60)
    b = signup("austin", country="US", currency="USD", tz="America/Chicago", locale="en-US", lat=30.27, lng=-97.74,
               hours={}, city="Austin")
    bid = branch_id(b, "austin")
    br = b.ok("get", "/api/s/austin/branches")[0]
    br.update(self_service=True, pickup_delivery=True)
    b.ok("put", f"/api/s/austin/branches/{bid}", json=br)
    anon = Client()
    near = anon.ok("get", "/api/public/shops", params={"lat": 30.3, "lng": -97.7})["shops"]
    assert [s["shop"] for s in near] == ["austin", "manila"] and near[0]["distance_km"] < 10
    assert [s["shop"] for s in anon.ok("get", "/api/public/shops", params={"delivery": True})["shops"]] == ["austin"]
    assert [s["shop"] for s in anon.ok("get", "/api/public/shops", params={"services": "wash_fold"})["shops"]] == ["manila"]
    assert [s["shop"] for s in anon.ok("get", "/api/public/shops", params={"open_now": True})["shops"]] == ["manila"]
    assert [s["shop"] for s in anon.ok("get", "/api/public/shops", params={"bbox": "120,10,125,20"})["shops"]] == ["manila"]
    assert [s["shop"] for s in anon.ok("get", "/api/public/shops", params={"q": "austin"})["shops"]] == ["austin"]


def test_photos_are_checked_and_only_public_when_listed():
    get_settings().auto_approve = True
    a = signup("alpha")
    bid = branch_id(a, "alpha")
    url = f"/api/s/alpha/branches/{bid}/photos"
    assert a.post(url, content=b"<svg onload=alert(1)>", headers={"content-type": "image/svg+xml"}).status_code == 415
    pid = a.ok("post", url, content=PNG, headers={"content-type": "image/png"})["id"]
    anon = Client()
    assert anon.get(f"/api/public/photos/{pid}").headers["content-type"] == "image/png"
    br = a.ok("get", "/api/s/alpha/branches")[0]
    a.ok("put", f"/api/s/alpha/branches/{bid}", json={**br, "is_public": False})
    assert anon.get(f"/api/public/photos/{pid}").status_code == 404


def test_hours_open_status_and_due_times():
    h = {"mon": [["08:00", "20:00"]], "fri": [["18:00", "02:00"]]}
    tz = "Asia/Manila"
    mon_noon = datetime(2026, 12, 21, 4, 0, tzinfo=UTC)  # Mon 12:00 in Manila
    st = hours.status(h, tz, mon_noon)
    assert st["open"] and st["closes_at"].startswith("2026-12-21T20:00")
    sat_1am = datetime(2026, 12, 25, 17, 0, tzinfo=UTC)  # Sat 01:00, still Friday's late period
    assert hours.status(h, tz, sat_1am)["open"]
    st = hours.status(h, tz, datetime(2026, 12, 22, 4, 0, tzinfo=UTC))  # Tue noon, closed until Fri 18:00
    assert not st["open"] and st["opens_at"].startswith("2026-12-25T18:00")
    due = hours.ready_by(mon_noon, 10, h, tz)  # Mon 22:00 is closed -> Fri 18:00
    assert due.isoformat().startswith("2026-12-25T18:00")
    assert hours.status({}, tz)["known"] is False
