"""What a new shop starts with: common categories, services and turnaround options. Prices start at zero
so the owner sets their own; services without a price stay off the public page until then."""

from decimal import Decimal

from sqlalchemy.orm import Session

from everydaywash.models import Service, ServiceCategory, Tenant, TurnaroundOption

CATEGORIES = [
    ("Wash & fold", "wash_fold"), ("Dry cleaning", "dry_clean"), ("Ironing & pressing", "ironing"),
    ("Bedding & bulky items", "bedding"), ("Self-service", "self_service"), ("Add-ons", "addon"),
]


def services(weight_unit: str):
    w = weight_unit
    return [
        ("Wash & fold", "WF", "Wash & fold", w, "Washed, dried and folded. Sorted by colour.", None, False),
        ("Wash & fold", "WFX", "Wash, dry & press", w, "Washed, dried and pressed on hangers.", None, False),
        ("Wash & fold", "DEL", "Delicates (hand wash)", w, None, None, False),
        ("Dry cleaning", "DC-SH", "Shirt", "item", None, None, False),
        ("Dry cleaning", "DC-TR", "Trousers", "item", None, None, False),
        ("Dry cleaning", "DC-SU", "Suit (2 piece)", "set", None, None, False),
        ("Dry cleaning", "DC-DR", "Dress", "item", None, None, False),
        ("Ironing & pressing", "IR", "Ironing", "item", None, None, False),
        ("Bedding & bulky items", "BD-CO", "Comforter / duvet", "item", None, None, False),
        ("Bedding & bulky items", "BD-SH", "Bed sheet set", "set", None, None, False),
        ("Bedding & bulky items", "SHOE", "Sneaker cleaning", "pair", None, None, False),
        ("Self-service", "SS-W", "Self-service wash", "load", None, None, False),
        ("Self-service", "SS-D", "Self-service dry", "load", None, None, False),
        ("Add-ons", "AO-SOFT", "Fabric softener", "load", None, None, True),
        ("Add-ons", "AO-STAIN", "Stain treatment", "item", None, None, True),
        ("Add-ons", "AO-HANG", "Hangers", "item", None, None, True),
    ]


def add_starter_catalog(db: Session, tenant: Tenant, prices: dict[str, Decimal] | None = None) -> None:
    prices = prices or {}
    cats = {}
    for i, (name, kind) in enumerate(CATEGORIES):
        c = ServiceCategory(tenant_id=tenant.id, name=name, kind=kind, sort=i)
        db.add(c)
        cats[name] = c
    db.flush()
    for i, (cat, code, name, unit, desc, min_qty, addon) in enumerate(services(tenant.weight_unit)):
        db.add(Service(tenant_id=tenant.id, category_id=cats[cat].id, code=code, name=name, unit=unit,
                       description=desc, price=prices.get(code, Decimal(0)), min_qty=min_qty, is_addon=addon,
                       sort=i))
    for i, (name, hours, pct, default) in enumerate([("Standard (2 days)", 48, 0, True), ("Next day", 24, 25, False),
                                                     ("Same day", 8, 50, False)]):
        db.add(TurnaroundOption(tenant_id=tenant.id, name=name, hours=hours, surcharge_percent=Decimal(pct),
                                is_default=default, sort=i))
