"""JSON shapes shared by several routes."""

from everydaywash import hours as hrs
from everydaywash.auth import PERMISSIONS
from everydaywash.common import iso, num
from everydaywash.config import get_settings
from everydaywash.locale_data import decimals, format_phone
from everydaywash.models import Branch, Tenant, User


def tenant_settings(t: Tenant) -> dict:
    return {
        "id": t.id, "slug": t.slug, "name": t.name, "status": t.status, "listing_status": t.listing_status,
        "listing_note": t.listing_note, "country": t.country, "currency": t.currency,
        "currency_decimals": decimals(t.currency), "locale": t.locale, "timezone": t.timezone,
        "weight_unit": t.weight_unit, "tax_name": t.tax_name, "tax_rate": num(t.tax_rate),
        "prices_include_tax": t.prices_include_tax, "tax_number": t.tax_number, "ticket_prefix": t.ticket_prefix,
        "receipt_footer": t.receipt_footer, "contact_email": t.contact_email, "contact_phone": t.contact_phone,
        "contact_phone_display": format_phone(t.contact_phone, t.country), "website": t.website,
        "show_prices_public": t.show_prices_public, "brand_color": t.brand_color, "created_at": iso(t.created_at),
        "custom_domain": t.custom_domain, "email_verified": bool(t.email_verified_at),
        "loyalty_enabled": t.loyalty_enabled, "loyalty_spend_per_point": num(t.loyalty_spend_per_point),
        "loyalty_point_value": num(t.loyalty_point_value), "invoice_terms_days": t.invoice_terms_days,
        "stripe_account_id": t.stripe_account_id, "online_payments_ready": bool(get_settings().stripe_secret_key),
        "listed": t.listing_status == "approved",
    }


def user_out(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "phone": u.phone, "role": u.role,
            "branch_ids": u.branch_ids or [], "is_active": u.is_active,
            "must_change_password": u.must_change_password, "permissions": sorted(PERMISSIONS.get(u.role, set())),
            "created_at": iso(u.created_at), "last_login_at": iso(u.last_login_at)}


def address_line(b: Branch) -> str:
    parts = [b.address_line1, b.address_line2, b.city, b.region, b.postal_code]
    return ", ".join(p for p in parts if p)


def branch_out(b: Branch, tenant: Tenant) -> dict:
    return {
        "id": b.id, "slug": b.slug, "name": b.name, "code": b.code, "address_line1": b.address_line1,
        "address_line2": b.address_line2, "city": b.city, "region": b.region, "postal_code": b.postal_code,
        "country": b.country, "address": address_line(b), "lat": b.lat, "lng": b.lng, "timezone": b.timezone,
        "phone": b.phone, "phone_display": format_phone(b.phone, tenant.country), "email": b.email,
        "hours": b.hours or {}, "open": hrs.status(b.hours or {}, b.timezone), "description": b.description,
        "self_service": b.self_service, "drop_off": b.drop_off, "pickup_delivery": b.pickup_delivery,
        "delivery_note": b.delivery_note, "is_public": b.is_public, "show_phone": b.show_phone,
        "show_email": b.show_email, "is_active": b.is_active,
    }
