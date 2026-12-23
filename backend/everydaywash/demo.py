"""Demo data: two working shops, TYCJdev Laundry and Rinse & Repeat, more laundromats on the map, and a platform admin.

Run with `python -m everydaywash.cli demo` (or EVERYDAYWASH_DEMO=true). It does nothing if the demo shops exist.
Every name, address and phone number here is made up.
"""

import random
import secrets
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from everydaywash import pricing
from everydaywash.db import platform_session
from everydaywash.hours import DAYS, ready_by
from everydaywash.locale_data import money, zone
from everydaywash.models import (
    Branch,
    BranchPhoto,
    Campaign,
    Counter,
    Customer,
    CustomerAddress,
    Machine,
    Order,
    OrderEvent,
    OrderLine,
    OrderTag,
    Package,
    Partner,
    Payment,
    Pickup,
    Plan,
    PlatformUser,
    PriceList,
    PriceListItem,
    PromoCode,
    RecurringPickup,
    Review,
    Route,
    Service,
    Supply,
    Tenant,
    TimeEntry,
    TurnaroundOption,
    User,
)
from everydaywash.security import hash_password
from everydaywash.starter import add_starter_catalog

PASSWORD = "Demo-laundry-1"
ADMIN_EMAIL = "admin@everydaywash.demo"
PHOTOS = Path(__file__).parent / "demo_photos"
D = Decimal


def every_day(o, c):
    return {d: [[o, c]] for d in DAYS}


def week(o, c, sat=None, sun=None):
    h = {d: [[o, c]] for d in DAYS[:5]}
    if sat:
        h["sat"] = [sat]
    if sun:
        h["sun"] = [sun]
    return h


# slug, name, country, currency, locale, tz, unit, tax name, rate, incl, colour, photo set, prices, branches
SHOPS = [
    dict(slug="tycjdev", name="TYCJdev Laundry", country="US", currency="USD", locale="en-US",
         tz="America/Los_Angeles", unit="lb", tax=("Sales tax", D("10.35"), False), color="#0b7285", photos=1, prefix="TY-",
         prices={"WF": D("2.00"), "WFX": D("2.75"), "DEL": D("3.75"), "DC-SH": D("4.50"), "DC-TR": D("8.50"),
                 "DC-SU": D("18.00"), "DC-DR": D("14.00"), "IR": D("3.00"), "BD-CO": D("32.00"), "BD-SH": D("14.00"),
                 "SHOE": D("20.00"), "SS-W": D("5.00"), "SS-D": D("3.50"), "AO-SOFT": D("1.50"), "AO-STAIN": D("2.50"),
                 "AO-HANG": D("0.25")}, min_wf=10,
         branches=[
             dict(name="Capitol Hill", code="CAP", city="Seattle", region="WA", postal="98122",
                  line1="1420 E Pine St", lat=47.6150, lng=-122.3130, phone="+1 206 555 0101",
                  hours=every_day("07:00", "21:00"), self_service=True, pickup_delivery=True,
                  delivery_note="Free pickup and delivery on Capitol Hill for orders over $40.",
                  desc="Drop-off wash & fold, dry cleaning and self-service machines. Same-day service when you drop off before 10 am."),
             dict(name="Ballard", code="BAL", city="Seattle", region="WA", postal="98107",
                  line1="5300 Ballard Ave NW", lat=47.6665, lng=-122.3845, phone="+1 206 555 0102",
                  hours=every_day("08:00", "20:00"), self_service=False, pickup_delivery=True,
                  desc="Wash & fold and dry cleaning, a short walk from the Sunday market."),
             dict(name="Fremont", code="FRE", city="Seattle", region="WA", postal="98103",
                  line1="3500 Fremont Ave N", lat=47.6510, lng=-122.3500, phone="+1 206 555 0103",
                  hours=week("07:00", "22:00", ["08:00", "22:00"], ["09:00", "18:00"]), self_service=True,
                  pickup_delivery=False, desc="Open late, with self-service washers and dryers."),
         ],
         staff=[("owner", "Olivia Reyes", "owner@tycjdev.demo", None), ("manager", "Marco Santos", "manager@tycjdev.demo", None),
                ("staff", "Carla Dixon", "counter@tycjdev.demo", ["CAP"]), ("driver", "Dan Villanueva", "driver@tycjdev.demo", None)],
         customers=["Maria Santos", "Joe Mercer", "Andrea Lim", "Paul Garcia", "Beth Alvarez", "Miguel Tan", "Patricia Ramos",
                    "Kevin Young", "Angela Bishop", "Rafael Mendoza", "Joy Whitaker", "Carl Nguyen", "Nina Fernandez",
                    "Gabriel Torres", "Sofia Novak", "Luis Moreno", "Hannah Gomez", "Enzo Pascal", "Dana Lopez", "Rick Sanders"],
         phone=lambda i: f"+1206555{120 + i:04d}", business_list="Hotels & gyms"),
    dict(slug="rinse-repeat", name="Rinse & Repeat Laundromat", country="US", currency="USD", locale="en-US",
         tz="America/Chicago", unit="lb", tax=("Sales tax", D("8.25"), False), color="#c2410c", photos=2, prefix="RR-",
         prices={"WF": D("1.89"), "WFX": D("2.49"), "DEL": D("3.50"), "DC-SH": D("3.99"), "DC-TR": D("7.50"),
                 "DC-SU": D("16.99"), "DC-DR": D("12.99"), "IR": D("2.50"), "BD-CO": D("29.00"), "BD-SH": D("12.00"),
                 "SHOE": D("19.00"), "SS-W": D("4.50"), "SS-D": D("3.00"), "AO-SOFT": D("1.00"), "AO-STAIN": D("2.00"),
                 "AO-HANG": D("0.25")}, min_wf=10,
         branches=[
             dict(name="South Congress", code="SOCO", city="Austin", region="TX", postal="78704",
                  line1="1801 S Congress Ave", lat=30.2470, lng=-97.7505, phone="+1 512 555 0141",
                  hours=every_day("06:00", "23:00"), self_service=True, pickup_delivery=True,
                  delivery_note="Pickup and delivery in 78704 and 78701, $5 per trip.",
                  desc="Big self-service laundromat with 40 washers, free Wi-Fi and wash & fold by the pound."),
             dict(name="Hyde Park", code="HP", city="Austin", region="TX", postal="78751",
                  line1="4300 Duval St", lat=30.3069, lng=-97.7183, phone="+1 512 555 0142",
                  hours=week("07:00", "21:00", ["08:00", "20:00"], ["09:00", "18:00"]), self_service=False,
                  pickup_delivery=False, desc="Drop-off wash & fold and dry cleaning, ready next day."),
         ],
         staff=[("owner", "Rachel Kim", "owner@rinserepeat.demo", None), ("manager", "Diego Alvarez", "manager@rinserepeat.demo", None),
                ("staff", "Tyler Brooks", "counter@rinserepeat.demo", None), ("driver", "Jamal Carter", "driver@rinserepeat.demo", None)],
         customers=["Emily Johnson", "Michael Brown", "Sarah Davis", "Chris Martinez", "Ashley Wilson", "Daniel Lee",
                    "Jessica Taylor", "Matthew Anderson", "Lauren Thomas", "Andrew Jackson", "Megan White",
                    "Joshua Harris", "Brittany Martin", "Ryan Thompson", "Samantha Garcia", "Kyle Robinson"],
         phone=lambda i: f"+1512555{100 + i:04d}", business_list="Hotels & gyms"),
]

# More laundromats around the world, on the map only (their owners have random passwords).
LISTED = [
    ("bubble-lane", "Bubble Lane Laundry", "PH", "PHP", "en-PH", "Asia/Manila", "kg", ("VAT", 12, True), "#0e7490", 1,
     dict(city="Makati", region="Metro Manila", postal="1210", line1="88 Kalayaan Avenue", lat=14.5657, lng=121.0302,
          phone="+63 2 8555 0101", hours=every_day("07:00", "21:00"), self_service=True, pickup_delivery=True), {}),
    ("alfama-lavandaria", "Lavandaria Alfama", "PT", "EUR", "pt-PT", "Europe/Lisbon", "kg", ("IVA", 23, True), "#1d4ed8", 3,
     dict(city="Lisboa", postal="1100-341", line1="Rua dos Remédios 54", lat=38.7121, lng=-9.1281,
          phone="+351 21 555 0101", hours=week("08:00", "20:00", ["09:00", "14:00"]), self_service=True),
     {"WF": D("2.50"), "SS-W": D("4.00"), "SS-D": D("2.00"), "IR": D("1.50"), "DC-SH": D("3.50")}),
    ("the-fold-room", "The Fold Room", "GB", "GBP", "en-GB", "Europe/London", "kg", ("VAT", 20, True), "#0f766e", 6,
     dict(city="London", postal="NW1 8AH", line1="23 Chalk Farm Road, Camden", lat=51.5432, lng=-0.1498,
          phone="+44 20 7946 0101", hours=week("07:30", "20:00", ["08:00", "18:00"], ["10:00", "16:00"]),
          pickup_delivery=True), {"WF": D("3.20"), "DC-SH": D("3.50"), "DC-SU": D("15.00"), "BD-CO": D("22.00")}),
    ("kilimani-express", "Kilimani Express Laundry", "KE", "KES", "en-KE", "Africa/Nairobi", "kg", ("VAT", 16, True), "#15803d", 4,
     dict(city="Nairobi", line1="Argwings Kodhek Road, Kilimani", lat=-1.2925, lng=36.7856, phone="+254 20 555 0101",
          hours=week("07:00", "19:00", ["08:00", "17:00"]), pickup_delivery=True),
     {"WF": 150, "DC-SH": 200, "DC-SU": 800, "BD-CO": 900}),
    ("sakura-coin-laundry", "Coin Laundry Sakura", "JP", "JPY", "ja-JP", "Asia/Tokyo", "kg", ("消費税", 10, True), "#be185d", 5,
     dict(city="渋谷区", region="東京都", postal="150-0013", line1="恵比寿 1-12-3", lat=35.6467, lng=139.7101,
          phone="+81 3 5555 0101", hours=every_day("00:00", "24:00"), self_service=True, drop_off=False),
     {"SS-W": 500, "SS-D": 100, "BD-CO": 1500}),
    ("la-burbuja", "Lavandería La Burbuja", "MX", "MXN", "es-MX", "America/Mexico_City", "kg", ("IVA", 16, True), "#7c3aed", 2,
     dict(city="Ciudad de México", region="CDMX", postal="06700", line1="Calle Colima 210, Roma Norte", lat=19.4170,
          lng=-99.1615, phone="+52 55 5555 0101", hours=week("08:00", "20:00", ["09:00", "18:00"])),
     {"WF": 28, "DC-SH": 45, "BD-CO": 180, "IR": 15}),
    ("wash-club-fitzroy", "Wash Club Fitzroy", "AU", "AUD", "en-AU", "Australia/Melbourne", "kg", ("GST", 10, True), "#0369a1", 1,
     dict(city="Fitzroy", region="VIC", postal="3065", line1="210 Brunswick Street", lat=-37.7990, lng=144.9786,
          phone="+61 3 5550 0101", hours=every_day("06:00", "22:00"), self_service=True, pickup_delivery=True),
     {"WF": D("4.00"), "SS-W": D("6.00"), "SS-D": D("4.00"), "DC-SH": D("6.50")}),
    ("kensington-laundry-lounge", "Laundry Lounge Kensington", "CA", "CAD", "en-CA", "America/Toronto", "lb", ("HST", 13, False), "#b45309", 3,
     dict(city="Toronto", region="ON", postal="M5T 2K2", line1="215 Augusta Ave", lat=43.6549, lng=-79.4005,
          phone="+1 416 555 0101", hours=week("07:00", "22:00", ["08:00", "22:00"], ["08:00", "20:00"]), self_service=True),
     {"WF": D("2.25"), "SS-W": D("4.75"), "SS-D": D("3.25")}),
    ("spin-cycle-kreuzberg", "Spin Cycle Kreuzberg", "DE", "EUR", "de-DE", "Europe/Berlin", "kg", ("MwSt.", 19, True), "#4338ca", 6,
     dict(city="Berlin", postal="10999", line1="Wiener Straße 18", lat=52.4983, lng=13.4290, phone="+49 30 5555 0101",
          hours=week("06:00", "23:00", ["06:00", "23:00"], ["10:00", "20:00"]), self_service=True),
     {"SS-W": D("4.50"), "SS-D": D("1.00"), "WF": D("3.90")}),
]
PENDING = ("fresh-folds-dubai", "Fresh Folds", "AE", "AED", "en-AE", "Asia/Dubai", "kg", ("VAT", 5, True), "#0e7490", 4,
           dict(city="Dubai", line1="Al Wasl Road, Jumeirah 1", lat=25.2048, lng=55.2575, phone="+971 4 555 0101",
                hours=every_day("08:00", "22:00"), pickup_delivery=True), {"WF": 12})


def _photos(db, t, b, n):
    for i in (1, 2):
        f = PHOTOS / f"shop{n}-{i}.jpg"
        if f.exists():
            db.add(BranchPhoto(tenant_id=t.id, branch_id=b.id, content_type="image/jpeg", data=f.read_bytes(),
                               caption="Inside the shop" if i == 1 else "Our machines", sort=i))


def _branch(t, slug, b, country, tz):
    from everydaywash.common import slugify
    from everydaywash.locale_data import normalize_phone
    return Branch(tenant_id=t.id, slug=slug or slugify(b.get("name") or b["city"]) or "main",
                  name=b.get("name") or t.name, code=b.get("code", "M"), address_line1=b.get("line1"),
                  city=b.get("city"), region=b.get("region"), postal_code=b.get("postal"), country=country,
                  lat=b["lat"], lng=b["lng"], timezone=tz, phone=normalize_phone(b.get("phone"), country),
                  hours=b.get("hours", {}), description=b.get("desc"), self_service=b.get("self_service", False),
                  drop_off=b.get("drop_off", True), pickup_delivery=b.get("pickup_delivery", False),
                  delivery_note=b.get("delivery_note"), is_public=True)


def _prices(db, t, prices, min_wf=None):
    for s in db.scalars(select(Service).where(Service.tenant_id == t.id)):
        if s.code in prices:
            s.price = money(prices[s.code], t.currency)
        if s.code == "WF" and min_wf:
            s.min_qty = D(min_wf)


def _listed_shop(db, spec, approved=True):
    slug, name, country, currency, locale, tz, unit, (tax_name, rate, incl), color, photo, b, prices = spec
    t = Tenant(slug=slug, name=name, country=country, currency=currency, locale=locale, timezone=tz, weight_unit=unit,
               tax_name=tax_name, tax_rate=D(str(rate)), prices_include_tax=incl, brand_color=color,
               listing_status="approved" if approved else "pending",
               verified_at=datetime.now(UTC) if approved else None, ticket_prefix="")
    db.add(t)
    db.flush()
    br = _branch(t, None, {**b, "name": name}, country, tz)
    db.add(br)
    db.add(User(tenant_id=t.id, email=f"owner@{slug}.demo", name="Shop owner", role="owner",
                password_hash=hash_password(secrets.token_urlsafe(24))))
    db.flush()
    add_starter_catalog(db, t)
    db.flush()
    _prices(db, t, prices)
    _photos(db, t, br, photo)


def _orders(db, t, spec, branches, staff, customers, rnd):
    services = {s.code: s for s in db.scalars(select(Service).where(Service.tenant_id == t.id))}
    turns = db.scalars(select(TurnaroundOption).where(TurnaroundOption.tenant_id == t.id)).all()
    std = next(o for o in turns if o.is_default)
    now = datetime.now(UTC)
    number = 1000
    flow = ["received", "washing", "drying", "folding", "ready"]
    counter = next(u for u in staff if u.role == "staff")
    for day in range(20, -1, -1):
        for _ in range(rnd.randint(3, 6) if day else 9):
            number += 1
            b = rnd.choice(branches if day else branches[:1] * 3 + branches)
            c = rnd.choice(customers)
            when = (now - timedelta(days=day)).replace(minute=rnd.randint(0, 59))
            when -= timedelta(hours=rnd.randint(0, 8) if day else rnd.randint(0, 5))
            turn = rnd.choice([std, std, std] + list(turns))
            picks = [("WF", D(rnd.choice([3, 4, 5.5, 6.2, 7, 8.4, 12])) * (D("2.2") if t.weight_unit == "lb" else 1))]
            if rnd.random() < 0.3:
                picks.append((rnd.choice(["DC-SH", "DC-TR", "DC-DR"]), D(rnd.randint(1, 4))))
            if rnd.random() < 0.25:
                picks.append(("BD-CO", D(1)))
            if rnd.random() < 0.4:
                picks.append(("AO-SOFT", D(1)))
            lines = [pricing.Line(name=services[k].name, unit=services[k].unit, qty=q.quantize(D("0.1")),
                                  unit_price=services[k].price, min_qty=services[k].min_qty, tax_rate=t.tax_rate) for k, q in picks]
            tot = pricing.compute(lines, t.currency, surcharge_percent=turn.surcharge_percent,
                                  prices_include_tax=t.prices_include_tax)
            delivery = b.pickup_delivery and rnd.random() < 0.25
            o = Order(tenant_id=t.id, branch_id=b.id, number=number, customer_id=c.id, received_at=when,
                      fulfilment="delivery" if delivery else "collect",
                      delivery_address=", ".join(x for x in [c.address_line1, c.city] if x) if delivery else None,
                      turnaround_id=turn.id, turnaround_name=turn.name,
                      due_at=ready_by(when, turn.hours, b.hours, b.timezone), subtotal=tot.subtotal,
                      surcharge=tot.surcharge, tax=tot.tax, total=tot.total, tax_rate=t.tax_rate,
                      prices_include_tax=t.prices_include_tax, track_token=secrets.token_urlsafe(12),
                      bag_count=rnd.choice([1, 1, 1, 2, 2, 3]), created_by=counter.id,
                      notes=rnd.choice([None, None, None, "Separate whites please", "No fabric softener", "Fold shirts, don't hang"]))
            db.add(o)
            db.flush()
            for i, (ln, (code, _q)) in enumerate(zip(tot.lines, picks, strict=True)):
                db.add(OrderLine(tenant_id=t.id, order_id=o.id, position=i, service_id=services[code].id, name=ln.name,
                                 unit=ln.unit, qty=ln.qty, charged_qty=ln.charged_qty, unit_price=ln.unit_price,
                                 amount=ln.amount, taxable=True, tax_rate=t.tax_rate, is_addon=services[code].is_addon,
                                 note="Coffee stain on left sleeve" if code.startswith("DC") and rnd.random() < 0.3 else None))
            for p in range(1, o.bag_count + 1):
                db.add(OrderTag(tenant_id=t.id, order_id=o.id, position=p, code=f"{number}-{p}"))
            # how far it got
            if day >= 3:
                target = "cancelled" if rnd.random() < 0.05 else "completed"
            elif day >= 1:
                target = rnd.choice(["completed", "completed", "ready", "ready", "folding"])
            else:
                target = rnd.choice(flow + (["out_for_delivery"] if delivery else []))
            if target == "out_for_delivery" and not delivery:
                target = "ready"
            steps = ["received"]
            if target == "cancelled":
                steps.append("cancelled")
            else:
                full = flow + (["out_for_delivery"] if delivery else []) + ["completed"]
                steps = full[: full.index(target) + 1]
            at = when
            prev = None
            hours_per_step = 1.5 if day == 0 else 5
            for s in steps:
                db.add(OrderEvent(tenant_id=t.id, order_id=o.id, at=at, from_status=prev, to_status=s,
                                  user_id=counter.id, user_name=counter.name,
                                  note="Customer changed plans" if s == "cancelled" else None))
                prev = s
                if s == "ready":
                    o.ready_at = at
                    o.rack = f"{rnd.choice('ABC')}-{rnd.randint(1, 20)}"
                if s == "completed":
                    o.completed_at = at
                if s == "cancelled":
                    o.cancelled_at, o.cancel_reason = at, "Customer changed plans"
                at = min(at + timedelta(hours=hours_per_step * rnd.uniform(0.6, 1.4)), now - timedelta(minutes=5))
            o.status = steps[-1]
            # money: deposits at drop-off, the rest at pickup
            pays = []
            if c.is_business and o.status != "cancelled":
                o.on_account = True  # business customers are billed on a monthly invoice
            elif o.status == "completed":
                if rnd.random() < 0.3:
                    pays.append((when, money(o.total / 2, t.currency)))
                pays.append((o.completed_at, o.total - sum((a for _, a in pays), D(0))))
            elif o.status != "cancelled" and rnd.random() < 0.45:
                pays.append((when, o.total if rnd.random() < 0.5 else money(o.total / 2, t.currency)))
            for at_, amount in pays:
                if amount > 0:
                    db.add(Payment(tenant_id=t.id, branch_id=b.id, order_id=o.id, customer_id=c.id, kind="payment",
                                   method=rnd.choice(["card", "card", "cash", "ewallet"]),
                                   amount=amount, at=at_, user_id=counter.id, user_name=counter.name))
                    o.paid += amount
    db.add(Counter(tenant_id=t.id, name="order", value=number))


def _main_shop(db, spec, rnd):
    tax_name, rate, incl = spec["tax"]
    t = Tenant(slug=spec["slug"], name=spec["name"], country=spec["country"], currency=spec["currency"],
               locale=spec["locale"], timezone=spec["tz"], weight_unit=spec["unit"], tax_name=tax_name,
               tax_rate=D(str(rate)), prices_include_tax=incl, brand_color=spec["color"], ticket_prefix=spec["prefix"],
               listing_status="approved", verified_at=datetime.now(UTC),
               contact_email=spec["staff"][0][2], receipt_footer="Thank you! Items left over 30 days may be donated.",
               website=None)
    db.add(t)
    db.flush()
    branches = []
    for i, b in enumerate(spec["branches"]):
        br = _branch(t, None, b, t.country, t.timezone)
        db.add(br)
        db.flush()
        _photos(db, t, br, spec["photos"] if i == 0 else (spec["photos"] % 6) + 1)
        branches.append(br)
    by_code = {b.code: b.id for b in branches}
    staff = []
    for role, name, email, limit in spec["staff"]:
        u = User(tenant_id=t.id, email=email, name=name, role=role, password_hash=hash_password(PASSWORD),
                 branch_ids=[by_code[c] for c in limit] if limit else None)
        db.add(u)
        staff.append(u)
    db.flush()
    add_starter_catalog(db, t)
    db.flush()
    _prices(db, t, spec["prices"], spec["min_wf"])
    services = {s.code: s for s in db.scalars(select(Service).where(Service.tenant_id == t.id))}
    pl = PriceList(tenant_id=t.id, name=spec["business_list"])
    db.add(pl)
    db.flush()
    for code in ("WF", "WFX", "BD-SH"):
        db.add(PriceListItem(tenant_id=t.id, price_list_id=pl.id, service_id=services[code].id,
                             price=money(services[code].price * D("0.85"), t.currency)))
    customers = []
    streets = (["Bellevue Ave E", "E Olive Way", "12th Ave", "Summit Ave E", "E John St"] if t.slug == "tycjdev"
               else ["Elizabeth St", "Duval St", "Avenue B", "W Mary St", "Speedway"])
    prefs = [{}, {"detergent": "Hypoallergenic", "fold": "Shirts on hangers"}, {"softener": "No softener"},
             {"water": "Cold wash only"}, {}]
    for i, name in enumerate(spec["customers"]):
        c = Customer(tenant_id=t.id, code=f"C{i + 1:05d}", name=name, phone=spec["phone"](i),
                     email=f"{name.split()[0].lower()}.{i}@example.com", address_line1=f"{rnd.randint(10, 999)} {rnd.choice(streets)}",
                     city=branches[0].city, preferences=rnd.choice(prefs), price_list_id=pl.id if i in (3, 11) else None,
                     is_business=i in (3, 11), notes="Prefers text messages" if i % 7 == 0 else None,
                     marketing_sms=i % 3 != 0, marketing_email=i % 4 == 0, unsubscribe_token=secrets.token_urlsafe(18))
        db.add(c)
        customers.append(c)
    db.flush()
    db.add(Counter(tenant_id=t.id, name="customer", value=len(customers)))
    _orders(db, t, spec, branches, staff, customers, rnd)
    db.flush()
    _extras(db, t, branches, staff, customers, rnd)


def _extras(db, t, branches, staff, customers, rnd):
    """The second wave of features, so every screen has something in it."""
    now = datetime.now(UTC)
    z = zone(t.timezone)
    today = now.astimezone(z).date()
    owner, manager, counter, driver = staff
    t.notify_sms = t.notify_email = True
    t.notify_events = ["received", "ready", "out_for_delivery", "completed", "reminder", "booking"]
    t.loyalty_enabled = True
    t.loyalty_spend_per_point, t.loyalty_point_value = D(1), D("0.05")
    t.email_verified_at = now
    db.add_all([
        PromoCode(tenant_id=t.id, code="WELCOME10", description="10% off a first order", kind="percent", value=D(10),
                  once_per_customer=True, max_uses=500),
        PromoCode(tenant_id=t.id, code="SPRING5", description="Weekday treat", kind="amount",
                  value=D(5), min_total=D(25), ends_on=today + timedelta(days=60)),
    ])
    db.add_all([
        Package(tenant_id=t.id, name="50 lb wash & fold bundle",
                price=D(70), quota_qty=D(50), quota_unit=t.weight_unit, valid_days=90),
        Package(tenant_id=t.id, name="Prepaid $100 credit", price=D(90),
                credit_amount=D(100), valid_days=None),
    ])
    db.add_all([
        Partner(tenant_id=t.id, name="Capital Cleaners Plant", kind="plant",
                phone=None, notes="Collects Tuesdays and Fridays"),
        Partner(tenant_id=t.id, name="Stitch & Mend", kind="tailor", notes="Hems and zips, 3 days"),
    ])
    for b in branches:
        for i in range(1, 5):
            db.add(Machine(tenant_id=t.id, branch_id=b.id, code=f"W{i}", kind="washer", make_model="Speed Queen SC40",
                           capacity_kg=D(18), status="out_of_order" if (b is branches[0] and i == 4) else "available",
                           notes="Door seal leaking, technician booked" if (b is branches[0] and i == 4) else None))
        for i in range(1, 4):
            db.add(Machine(tenant_id=t.id, branch_id=b.id, code=f"D{i}", kind="dryer", make_model="Huebsch 30 lb stack",
                           capacity_kg=D(14), status="available"))
        for name, unit, on_hand, reorder, cost in (("Detergent", "L", 42, 20, D(4)),
                                                   ("Fabric softener", "L", 8, 10, D(3.5)),
                                                   ("Laundry bags", "pcs", 160, 50, D("0.2")),
                                                   ("Hangers", "pcs", 300, 100, D("0.1"))):
            db.add(Supply(tenant_id=t.id, branch_id=b.id, name=name, unit=unit, on_hand=D(on_hand), reorder_at=D(reorder),
                          unit_cost=cost))
    db.flush()
    # reviews from a few finished orders
    done = db.scalars(select(Order).where(Order.tenant_id == t.id, Order.status == "completed").order_by(Order.id)).all()
    comments = ["Clothes came back soft and neatly folded.", "Fast and friendly, ready the same afternoon.",
                "Good service, but the queue on Saturday was long.", "They got a wine stain out that I'd given up on!",
                None, "Always on time with pickup and delivery."]
    for i, o in enumerate(done[3:30:4]):
        r = Review(tenant_id=t.id, branch_id=o.branch_id, order_id=o.id, rating=[5, 5, 4, 5, 4, 3, 5][i % 7],
                   comment=comments[i % len(comments)], author=o.customer.name.split(" ")[0],
                   created_at=(o.completed_at or now) + timedelta(hours=3))
        if r.rating <= 4 and r.comment:
            r.reply, r.replied_at = "Thank you! We've added a second counter on Saturdays.", r.created_at + timedelta(hours=5)
        db.add(r)
    # deliveries: a route for today, a new online request and a weekly business pickup
    main = branches[0]
    if main.pickup_delivery:
        route = Route(tenant_id=t.id, branch_id=main.id, day=today, driver_id=driver.id, name="Morning run", status="planned")
        db.add(route)
        db.flush()
        bz = zone(main.timezone)
        for i, c in enumerate(customers[:4]):
            start = datetime.combine(today, time(9 + i, 0), bz)
            db.add(Pickup(tenant_id=t.id, branch_id=main.id, customer_id=c.id, route_id=route.id, sequence=i + 1,
                          kind="pickup" if i % 2 == 0 else "delivery", address=f"{c.address_line1}, {c.city}",
                          lat=(main.lat or 0) + rnd.uniform(-0.02, 0.02), lng=(main.lng or 0) + rnd.uniform(-0.02, 0.02),
                          window_start=start, window_end=start + timedelta(hours=2), status="scheduled", source="staff"))
        c = customers[6]
        start = datetime.combine(today + timedelta(days=1), time(14, 0), bz)
        db.add(Pickup(tenant_id=t.id, branch_id=main.id, customer_id=c.id, kind="pickup", address=f"{c.address_line1}, {c.city}",
                      window_start=start, window_end=start + timedelta(hours=2), status="requested", source="online",
                      contact_name=c.name, contact_phone=c.phone, notes="Two bags, gate code at the door"))
        biz = next(c for c in customers if c.is_business)
        db.add(RecurringPickup(tenant_id=t.id, branch_id=main.id, customer_id=biz.id, address=f"{biz.address_line1}, {biz.city}",
                               weekday=0, every_weeks=1, window_start=time(8, 0), window_end=time(10, 0),
                               starts_on=today - timedelta(days=today.weekday()), notes="Linen and staff uniforms"))
    for c in customers[:3]:
        db.add(CustomerAddress(tenant_id=t.id, customer_id=c.id, label="Office", address_line1=f"{rnd.randint(1, 90)} Business Park",
                               city=main.city, is_default=False))
    # people on the clock today
    for u in (counter, driver):
        db.add(TimeEntry(tenant_id=t.id, user_id=u.id, branch_id=main.id, clock_in=now - timedelta(hours=rnd.randint(2, 5))))
    db.add(TimeEntry(tenant_id=t.id, user_id=counter.id, branch_id=main.id, clock_in=now - timedelta(days=1, hours=9),
                     clock_out=now - timedelta(days=1, hours=1)))
    db.add(Campaign(tenant_id=t.id, name="Comforter cleaning week", channel="sms",
                    body="Hi {first_name}, comforters and blankets are 20% off at {shop} this week.", audience="all",
                    user_name=manager.name))
    for u in staff:
        if u.role in ("staff", "manager"):
            u.pin_hash = hash_password("2468" if u.role == "staff" else "1357")


def _plans(db):
    free = Plan(name="Free", price=D(0), currency="USD", max_branches=1, max_staff=3, trial_days=0)
    starter = Plan(name="Starter", price=D(29), currency="USD", max_branches=2, max_staff=10, trial_days=30, is_default=True)
    pro = Plan(name="Pro", price=D(79), currency="USD", max_branches=None, max_staff=None, trial_days=30)
    db.add_all([free, starter, pro])
    db.flush()
    return free, starter, pro


def load() -> None:
    rnd = random.Random(42)
    with platform_session() as db:
        if db.scalar(select(Tenant.id).where(Tenant.slug == SHOPS[0]["slug"])):
            print("Demo data is already loaded.")
            return
        if not db.scalar(select(PlatformUser.id).where(PlatformUser.email == ADMIN_EMAIL)):
            db.add(PlatformUser(email=ADMIN_EMAIL, name="Platform admin", password_hash=hash_password(PASSWORD)))
        free, starter, pro = _plans(db)
        for spec in SHOPS:
            _main_shop(db, spec, rnd)
        for spec in LISTED:
            _listed_shop(db, spec)
        _listed_shop(db, PENDING, approved=False)
        db.flush()
        now = datetime.now(UTC)
        for t in db.scalars(select(Tenant)):
            if t.slug == "rinse-repeat":  # a trial about to end, to try subscribing
                t.plan_id, t.trial_ends_at = starter.id, now + timedelta(days=5, hours=1)
            elif t.slug == SHOPS[0]["slug"]:
                t.plan_id, t.paid_until = pro.id, (now + timedelta(days=200)).date()
            else:
                t.plan_id, t.trial_ends_at = starter.id, now + timedelta(days=21)
        db.commit()
    print("Demo shops loaded.")


if __name__ == "__main__":
    load()
