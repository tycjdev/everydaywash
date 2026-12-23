import os
import subprocess
from pathlib import Path

import pytest

os.environ["EVERYDAYWASH_DATABASE_URL"] = os.environ.get(
    "EVERYDAYWASH_TEST_DATABASE_URL", "postgresql+psycopg://everydaywash:everydaywash@localhost:5432/everydaywash_test")
os.environ["EVERYDAYWASH_PUBLIC_URL"] = "http://test.local"

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from everydaywash import notify  # noqa: E402
from everydaywash.common import login_throttle, signup_throttle, track_throttle  # noqa: E402
from everydaywash.config import get_settings  # noqa: E402
from everydaywash.main import app  # noqa: E402

PASSWORD = "Correct-horse-9"
FIRST_PASSWORD = "Given-by-shop-1"
ROOT = Path(__file__).resolve().parents[1]
owner_engine = create_engine(os.environ["EVERYDAYWASH_DATABASE_URL"])  # the migration user, for setup only


@pytest.fixture(scope="session", autouse=True)
def migrated():
    with owner_engine.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    subprocess.run(["alembic", "upgrade", "head"], cwd=ROOT, check=True, env=os.environ.copy())
    yield


@pytest.fixture(autouse=True)
def fresh_db(migrated):
    with owner_engine.begin() as c:
        tables = [r[0] for r in c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public'"))]
        c.execute(text(f"TRUNCATE {', '.join(t for t in tables if t != 'alembic_version')} RESTART IDENTITY CASCADE"))
    from everydaywash.routes.account import forgot_throttle
    from everydaywash.routes.public_extras import book_throttle, review_throttle
    for t in (login_throttle, signup_throttle, track_throttle, forgot_throttle, book_throttle, review_throttle):
        t.reset()
    s = get_settings()
    s.auto_approve = False
    s.smtp_url, s.sms_provider, s.stripe_secret_key, s.stripe_webhook_secret = "memory://", "memory", "", ""
    s.billing, s.paddle_api_key, s.paddle_client_token, s.paddle_webhook_secret = "off", "", "", ""
    notify.SENT.clear()
    yield


class Client:
    """A test browser: keeps cookies and the CSRF token for each shop (and the platform)."""

    def __init__(self):
        self.c = TestClient(app)
        self.csrf: dict[str, str] = {}

    def _key(self, url):
        parts = url.split("/")
        return parts[3] if url.startswith("/api/s/") else ("platform" if url.startswith("/api/platform") else "")

    def _h(self, url):
        tok = self.csrf.get(self._key(url))
        return {"x-csrf-token": tok} if tok else {}

    def _remember(self, url, r):
        if r.status_code == 200 and "json" in r.headers.get("content-type", "") and isinstance(r.json(), dict) and r.json().get("csrf"):
            self.csrf[self._key(url)] = r.json()["csrf"]
        return r

    def get(self, url, **kw):
        return self._remember(url, self.c.get(url, **kw))

    def post(self, url, **kw):
        return self._remember(url, self.c.post(url, headers={**self._h(url), **kw.pop("headers", {})}, **kw))

    def put(self, url, **kw):
        return self.c.put(url, headers=self._h(url), **kw)

    def patch(self, url, **kw):
        return self.c.patch(url, headers=self._h(url), **kw)

    def delete(self, url, **kw):
        return self.c.delete(url, headers=self._h(url), **kw)

    def ok(self, method, url, **kw):
        r = getattr(self, method)(url, **kw)
        assert r.status_code == 200, f"{method.upper()} {url} -> {r.status_code} {r.text}"
        return r.json()


def signup(slug="suds", name="Suds Laundry", country="PH", currency="PHP", tz="Asia/Manila", locale="en-PH",
           email=None, lat=14.55, lng=121.02, **kw) -> Client:
    c = Client()
    body = {"shop_name": name, "slug": slug, "country": country, "currency": currency, "timezone": tz,
            "locale": locale, "owner_name": "Olive Owner", "email": email or f"owner@{slug}.test", "password": PASSWORD,
            "tax_name": kw.pop("tax_name", "VAT"), "tax_rate": kw.pop("tax_rate", 12),
            "prices_include_tax": kw.pop("prices_include_tax", True), "weight_unit": kw.pop("weight_unit", "kg"),
            "branch": {"name": kw.pop("branch_name", "Main"), "city": kw.pop("city", "Makati"), "lat": lat, "lng": lng,
                       "hours": kw.pop("hours", {d: [["08:00", "20:00"]] for d in ("mon", "tue", "wed", "thu", "fri", "sat")})}}
    body.update(kw)
    c.ok("post", "/api/public/signup", json=body)
    c.ok("get", f"/api/s/{slug}/session")
    return c


def sign_in(slug, email, password=PASSWORD) -> Client:
    c = Client()
    c.ok("post", f"/api/s/{slug}/auth/login", json={"email": email, "password": password})
    return c


def add_user(owner: Client, slug: str, role: str, email=None, branch_ids=()) -> Client:
    email = email or f"{role}@{slug}.test"
    owner.ok("post", f"/api/s/{slug}/users", json={"email": email, "name": role.title(), "role": role,
                                                    "password": FIRST_PASSWORD, "branch_ids": list(branch_ids)})
    c = sign_in(slug, email, FIRST_PASSWORD)  # everyone replaces the password they were given before working
    c.ok("post", f"/api/s/{slug}/auth/password", json={"current": FIRST_PASSWORD, "new": PASSWORD})
    return c


def service_id(c: Client, slug: str, code: str) -> int:
    return next(s["id"] for s in c.ok("get", f"/api/s/{slug}/catalog")["services"] if s["code"] == code)


def set_price(c: Client, slug: str, code: str, price, **kw):
    cat = c.ok("get", f"/api/s/{slug}/catalog")
    s = next(s for s in cat["services"] if s["code"] == code)
    body = {k: s[k] for k in ("category_id", "code", "name", "description", "unit", "min_qty", "is_addon", "taxable",
                              "tax_rate_id", "is_public", "is_active", "sort")}
    body.update(price=price, **kw)
    return c.ok("put", f"/api/s/{slug}/services/{s['id']}", json=body)


def branch_id(c: Client, slug: str) -> int:
    return c.ok("get", f"/api/s/{slug}/branches")[0]["id"]


def customer(c: Client, slug: str, name="Cora Customer", phone="0917 555 0101", **kw) -> dict:
    return c.ok("post", f"/api/s/{slug}/customers", json={"name": name, "phone": phone, **kw})


def order(c: Client, slug: str, cust_id: int, lines, **kw) -> dict:
    body = {"branch_id": kw.pop("branch_id", None) or branch_id(c, slug), "customer_id": cust_id,
            "lines": [{"service_id": service_id(c, slug, code), "qty": q} for code, q in lines]}
    body.update(kw)
    return c.ok("post", f"/api/s/{slug}/orders", json=body)


@pytest.fixture
def shop():
    return signup()
