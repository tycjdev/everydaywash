"""Shops paying for their plan: the trial, the pause, the test checkout, and Paddle's side with a stand-in for its API."""

import hashlib
import hmac
import json
import time
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from everydaywash import main, notify, platform_billing
from everydaywash.config import get_settings
from everydaywash.db import platform_session
from everydaywash.models import Tenant
from everydaywash.worker import hourly
from tests.conftest import Client, add_user, branch_id, customer, order, service_id, set_price, signup
from tests.test_v2 import _admin

S = "/api/s/suds"
B = f"{S}/billing"
PRICE = {"Starter": "pri_01aaaaaaaaaaaaaaaaaaaaaaaa", "Pro": "pri_01bbbbbbbbbbbbbbbbbbbbbbbb"}
SECRET = "test-webhook-secret"


@pytest.fixture
def plans():
    admin = _admin()
    rows = [{"name": "Free", "price": 0, "max_branches": 1, "max_staff": 3, "trial_days": 0},
            {"name": "Starter", "price": 29, "max_branches": 2, "max_staff": 10, "trial_days": 30, "is_default": True, "paddle_price_id": PRICE["Starter"]},
            {"name": "Pro", "price": 79, "trial_days": 30, "paddle_price_id": PRICE["Pro"]}]
    return {r["name"]: admin.ok("post", "/api/platform/plans", json=r)["id"] for r in rows}


def tenant(**change):
    with platform_session() as db:
        t = db.scalar(select(Tenant).where(Tenant.slug == "suds"))
        for k, v in change.items():
            setattr(t, k, v)
        db.commit()
        return t.id


def ago(days):
    return datetime.now(UTC) - timedelta(days=days)


def try_order(c, cust):
    return c.post(f"{S}/orders", json={"branch_id": branch_id(c, "suds"), "customer_id": cust["id"],
                                       "lines": [{"service_id": service_id(c, "suds", "WF"), "qty": 5}]})


def subscribe(shop, plan_id):
    txn = shop.ok("post", f"{B}/checkout", json={"plan_id": plan_id})["transaction_id"]
    return shop.ok("post", f"{B}/confirm", json={"transaction_id": txn})


def test_public_plans_and_choosing_one_at_signup(plans):
    r = Client().ok("get", "/api/public/plans")
    assert [p["name"] for p in r["plans"]] == ["Free", "Starter", "Pro"] and r["grace_days"] == 7
    assert "paddle" not in json.dumps(r)
    assert signup(plan_id=plans["Pro"]).ok("get", B)["plan"]["name"] == "Pro"
    free = signup("bubbles", plan_id=plans["Free"]).ok("get", "/api/s/bubbles/billing")
    assert free["state"] == "free" and free["trial_ends_at"] is None
    assert signup("foam", plan_id=9999).ok("get", "/api/s/foam/billing")["plan"]["name"] == "Starter"  # unknown: the default


def test_trial_then_reminders_then_pause_then_free(plans):
    shop = signup()
    cust = customer(shop, "suds")
    set_price(shop, "suds", "WF", 10)
    o = order(shop, "suds", cust["id"], [("WF", 5)])
    r = shop.post(f"{S}/orders/{o['id']}/payments", json={"kind": "payment", "amount": 0, "method": "cash"})
    assert r.status_code == 422 and "greater than 0" in r.json()["detail"]  # a clear answer, not a crash
    tenant(trial_ends_at=datetime.now(UTC) + timedelta(days=2))
    notify.SENT.clear()
    assert hourly()["payment_reminders"] == 1 and hourly()["payment_reminders"] == 0  # once, not every hour
    tenant(trial_ends_at=ago(1))
    b = shop.ok("get", B)
    assert b["state"] == "overdue" and not b["orders_paused"]
    assert hourly()["payment_reminders"] == 1
    mails = [m for m in notify.SENT if "owner@suds.test" in str(m)]
    assert len(mails) == 2
    assert try_order(shop, cust).status_code == 200  # still inside the 7 days
    tenant(trial_ends_at=ago(8))
    assert shop.ok("get", B)["orders_paused"]
    r = try_order(shop, cust)
    assert r.status_code == 402 and "Billing" in r.json()["detail"]
    # what is already there can be finished, and nothing is gone
    shop.ok("post", f"{S}/orders/{o['id']}/status", json={"status": "washing"})
    shop.ok("post", f"{S}/orders/{o['id']}/payments", json={"kind": "payment", "amount": o["balance"], "method": "cash"})
    assert shop.ok("get", f"{S}/orders/{o['id']}")["status"] == "washing"
    # a second trial isn't on offer, a free plan is
    assert shop.put(f"{B}/plan", json={"plan_id": plans["Pro"]}).status_code == 402
    assert shop.ok("put", f"{B}/plan", json={"plan_id": plans["Free"]})["state"] == "free"
    assert try_order(shop, cust).status_code == 200


def test_free_shop_gets_one_trial_only(plans):
    shop = signup(plan_id=plans["Free"])
    assert shop.ok("put", f"{B}/plan", json={"plan_id": plans["Starter"]})["state"] == "trial"
    end = shop.ok("put", f"{B}/plan", json={"plan_id": plans["Pro"]})["trial_ends_at"]
    shop.ok("put", f"{B}/plan", json={"plan_id": plans["Free"]})
    assert shop.ok("put", f"{B}/plan", json={"plan_id": plans["Starter"]})["trial_ends_at"] == end  # doesn't start again


def test_plan_must_fit_the_shop(plans):
    shop = signup()
    for i in range(3):
        add_user(shop, "suds", "staff", email=f"s{i}@suds.test")
    r = shop.put(f"{B}/plan", json={"plan_id": plans["Free"]})
    assert r.status_code == 409 and "3 staff accounts" in r.json()["detail"] and "you have 4" in r.json()["detail"]


def test_test_mode_checkout_change_cancel_keep(plans):
    get_settings().billing = "test"
    shop = signup()
    tenant(trial_ends_at=ago(20))
    b = subscribe(shop, plans["Starter"])
    assert b["state"] == "paid" and b["subscription"]["status"] == "active" and not b["orders_paused"]
    assert shop.post(f"{B}/checkout", json={"plan_id": plans["Pro"]}).status_code == 409  # never two subscriptions
    assert shop.put(f"{B}/plan", json={"plan_id": plans["Free"]}).status_code == 409
    assert shop.ok("post", f"{B}/change/preview", json={"plan_id": plans["Pro"]})["due_now"] == 50
    assert shop.ok("post", f"{B}/change", json={"plan_id": plans["Pro"]})["plan"]["name"] == "Pro"
    assert shop.ok("post", f"{B}/change/preview", json={"plan_id": plans["Starter"]})["due_now"] == 0
    b = shop.ok("post", f"{B}/cancel")
    assert b["state"] == "paid" and b["subscription"]["ends_at"] and not b["subscription"]["renews_at"]
    assert shop.post(f"{B}/change", json={"plan_id": plans["Starter"]}).status_code == 409
    b = shop.ok("post", f"{B}/keep")
    assert b["subscription"]["renews_at"] and not b["subscription"]["ends_at"]


def test_only_the_owner_and_only_their_own_shop(plans):
    get_settings().billing = "test"
    shop, other = signup(), signup("bubbles")
    staff = add_user(shop, "suds", "staff")
    assert staff.get(B).status_code == 403
    assert staff.post(f"{B}/checkout", json={"plan_id": plans["Pro"]}).status_code == 403
    assert other.get(B).status_code in (401, 403)
    txn = other.ok("post", "/api/s/bubbles/billing/checkout", json={"plan_id": plans["Pro"]})["transaction_id"]
    assert shop.post(f"{B}/confirm", json={"transaction_id": txn}).status_code == 404


def test_off_by_default(plans):
    shop = signup()
    assert not any(p["can_pay"] for p in shop.ok("get", B)["plans"])
    assert shop.post(f"{B}/checkout", json={"plan_id": plans["Pro"]}).status_code == 409
    assert Client().c.post("/api/webhooks/paddle", content=b"{}").status_code == 404
    assert "paddle" not in Client().c.get("/pricing").headers["content-security-policy"]


class FakePaddle:
    def __init__(self):
        self.calls, self.subs, self.txns = [], {}, {}

    def sub(self, sid, price, status="active", **kw):
        self.subs[sid] = {"id": sid, "status": status, "customer_id": "ctm_1", "updated_at": datetime.now(UTC).isoformat(),
                          "current_billing_period": {"ends_at": (datetime.now(UTC) + timedelta(days=30)).isoformat()},
                          "items": [{"price": {"id": price}, "quantity": 1}], "scheduled_change": None, "canceled_at": None, **kw}
        return self.subs[sid]

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        p = path.strip("/").split("/")
        if (method, path) == ("POST", "/transactions"):
            tid = f"txn_{len(self.txns) + 1}"
            self.txns[tid] = {"id": tid, "status": "ready", "subscription_id": None}
            return self.txns[tid]
        if p[0] == "transactions":
            return self.txns[p[1]]
        if p[0] == "customers":
            return {"urls": {"general": {"overview": "https://customer-portal.paddle.test/1"}}}
        s = self.subs[p[1]]
        if p[-1] == "preview":
            return {"currency_code": "USD", "immediate_transaction": {"details": {"totals": {"grand_total": "4217", "currency_code": "USD"}}}}
        s["updated_at"] = datetime.now(UTC).isoformat()
        if p[-1] == "cancel":
            s["scheduled_change"] = {"action": "cancel", "effective_at": s["current_billing_period"]["ends_at"]}
        elif method == "PATCH":
            if "scheduled_change" in body:
                s["scheduled_change"] = body["scheduled_change"]
            if "items" in body:
                s["items"] = [{"price": {"id": body["items"][0]["price_id"]}, "quantity": 1}]
        return s


@pytest.fixture
def paddle(monkeypatch):
    s = get_settings()
    s.billing, s.paddle_api_key, s.paddle_client_token, s.paddle_webhook_secret = "sandbox", "test-key", "test-token", SECRET
    fake = FakePaddle()
    monkeypatch.setattr(platform_billing, "paddle_call", fake)
    return fake


def hook(kind, data, secret=SECRET, ts=None, occurred=None):
    ts = ts or int(time.time())
    body = json.dumps({"event_id": "evt_1", "event_type": kind, "occurred_at": (occurred or datetime.now(UTC)).isoformat(), "data": data}).encode()
    sig = hmac.new(secret.encode(), f"{ts}:".encode() + body, hashlib.sha256).hexdigest()
    return Client().c.post("/api/webhooks/paddle", content=body, headers={"paddle-signature": f"ts={ts};h1={sig}"})


def test_paddle_checkout_is_confirmed_by_paddle(plans, paddle):
    shop = signup()
    c = shop.ok("post", f"{B}/checkout", json={"plan_id": plans["Starter"]})
    assert paddle.calls[0][2]["items"] == [{"price_id": PRICE["Starter"], "quantity": 1}]
    # the browser says it paid, Paddle doesn't agree yet
    assert shop.ok("post", f"{B}/confirm", json={"transaction_id": c["transaction_id"]})["subscription"] is None
    paddle.sub("sub_1", PRICE["Starter"])
    paddle.txns[c["transaction_id"]].update(status="completed", subscription_id="sub_1")
    assert shop.ok("post", f"{B}/confirm", json={"transaction_id": c["transaction_id"]})["state"] == "paid"
    assert shop.ok("post", f"{B}/change/preview", json={"plan_id": plans["Pro"]}) == {"due_now": 42.17, "currency": "USD"}
    assert shop.ok("post", f"{B}/change", json={"plan_id": plans["Pro"]})["plan"]["name"] == "Pro"
    assert paddle.calls[-1][2]["proration_billing_mode"] == "prorated_immediately"
    shop.ok("post", f"{B}/change", json={"plan_id": plans["Starter"]})
    assert paddle.calls[-1][2]["proration_billing_mode"] == "prorated_next_billing_period"
    assert shop.ok("post", f"{B}/cancel")["subscription"]["ends_at"]
    assert shop.ok("post", f"{B}/keep")["subscription"]["renews_at"]
    assert shop.ok("post", f"{B}/portal")["url"].startswith("https://customer-portal")
    csp = main._csp()  # built once when the server starts
    assert "https://cdn.paddle.com" in csp and "https://sandbox-buy.paddle.com" in csp


def test_paddle_webhooks(plans, paddle):
    shop = signup()
    tenant(trial_ends_at=ago(30))
    txn = shop.ok("post", f"{B}/checkout", json={"plan_id": plans["Pro"]})["transaction_id"]
    sub = paddle.sub("sub_9", PRICE["Pro"])
    assert hook("subscription.created", sub | {"transaction_id": txn}, secret="wrong").status_code == 401
    assert hook("subscription.created", sub | {"transaction_id": txn}, ts=int(time.time()) - 4000).status_code == 401
    assert shop.ok("get", B)["orders_paused"]
    assert hook("subscription.updated", sub).status_code == 200  # arrives first: no shop known yet
    assert shop.ok("get", B)["subscription"] is None
    assert hook("subscription.created", sub | {"transaction_id": txn}).status_code == 200
    b = shop.ok("get", B)
    assert b["state"] == "paid" and b["plan"]["name"] == "Pro" and not b["orders_paused"]
    # a failed renewal: still working while Paddle retries
    late = datetime.now(UTC) + timedelta(seconds=5)
    hook("subscription.past_due", sub | {"status": "past_due", "updated_at": late.isoformat()})
    b = shop.ok("get", B)
    assert b["state"] == "past_due" and not b["orders_paused"]
    # an older message turning up late changes nothing
    hook("subscription.updated", sub | {"status": "active", "updated_at": ago(1).isoformat()})
    assert shop.ok("get", B)["state"] == "past_due"
    # Paddle gives up: seven days, then the pause
    end = late + timedelta(seconds=5)
    gone = sub | {"status": "canceled", "updated_at": end.isoformat(), "canceled_at": end.isoformat(), "current_billing_period": None}
    hook("subscription.canceled", gone)
    b = shop.ok("get", B)
    assert b["state"] == "overdue" and not b["orders_paused"] and b["pauses_on"][:10] == (end + timedelta(days=7)).date().isoformat()
    # someone else's product on the same Paddle account
    assert hook("subscription.created", sub | {"id": "sub_other", "transaction_id": "txn_other"}).status_code == 200
    # subscribing again replaces the old one, and late news about the old one is ignored
    txn = shop.ok("post", f"{B}/checkout", json={"plan_id": plans["Starter"]})["transaction_id"]
    hook("subscription.created", paddle.sub("sub_10", PRICE["Starter"]) | {"transaction_id": txn})
    hook("subscription.canceled", gone | {"updated_at": (end + timedelta(days=1)).isoformat()})
    b = shop.ok("get", B)
    assert b["state"] == "paid" and b["plan"]["name"] == "Starter"


def test_admin_price_ids_and_paid_by_hand(plans):
    admin = _admin()
    bad = admin.post("/api/platform/plans", json={"name": "X", "price": 5, "paddle_price_id": "price_123"})
    assert bad.status_code == 422 and "pri_" in bad.json()["detail"]
    assert admin.post("/api/platform/plans", json={"name": "X", "price": 5, "paddle_price_id": PRICE["Pro"]}).status_code == 409
    shop = signup()
    tid = tenant(trial_ends_at=ago(30))
    assert shop.ok("get", B)["orders_paused"]
    admin.ok("put", f"/api/platform/tenants/{tid}/plan", json={"plan_id": plans["Pro"], "paid_until": (date.today() + timedelta(days=30)).isoformat()})
    assert shop.ok("get", B)["state"] == "paid"
