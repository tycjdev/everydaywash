"""Countries, currencies, time zones and phone numbers, for any country.

Country names and time zones come from the IANA tz database (tzdata), calling codes and phone rules from
libphonenumber (phonenumbers), currencies and their decimals from CLDR (babel).
"""

import os
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from zoneinfo import ZoneInfo, available_timezones

import phonenumbers
import tzdata
from babel import Locale, UnknownLocaleError
from babel.numbers import get_currency_name, get_currency_precision, get_territory_currencies, list_currencies
from fastapi import HTTPException

_TZDIR = os.path.join(os.path.dirname(tzdata.__file__), "zoneinfo")


def _tab(name: str) -> list[list[str]]:
    with open(os.path.join(_TZDIR, name), encoding="utf-8") as f:
        return [line.rstrip("\n").split("\t") for line in f if line.strip() and not line.startswith("#")]


@lru_cache
def countries() -> list[dict]:
    english = Locale("en").territories
    names = {row[0]: english.get(row[0], row[1]) for row in _tab("iso3166.tab")}
    zones: dict[str, list[str]] = {}
    for row in _tab("zone.tab"):
        zones.setdefault(row[0], []).append(row[2])
    out = []
    for code, name in names.items():
        cur = get_territory_currencies(code)
        out.append({
            "code": code, "name": name, "calling_code": phonenumbers.country_code_for_region(code) or None,
            "currency": cur[0] if cur else "USD", "timezones": zones.get(code, []), "locale": default_locale(code),
        })
    return sorted(out, key=lambda c: c["name"])


@lru_cache
def country_codes() -> set[str]:
    return {c["code"] for c in countries()}


def default_locale(country: str) -> str:
    """English with the country's conventions where CLDR has them (en-PH, en-GB, en-US), else the main language."""
    try:
        Locale.parse(f"en_{country}")
        return f"en-{country}"
    except (UnknownLocaleError, ValueError):
        pass
    from babel.core import get_global
    langs = get_global("territory_languages").get(country, {})
    official = [(k, v) for k, v in langs.items() if v.get("official_status")] or list(langs.items())
    if official:
        lang = max(official, key=lambda kv: kv[1].get("population_percent", 0))[0]
        try:
            Locale.parse(f"{lang}_{country}")
            return f"{lang}-{country}".replace("_", "-")
        except (UnknownLocaleError, ValueError):
            pass
    return "en"


@lru_cache
def currency_codes() -> set[str]:
    return set(list_currencies())


def currency_list() -> list[dict]:
    return sorted(({"code": c, "name": get_currency_name(c, locale="en"), "decimals": decimals(c)}
                   for c in currency_codes()), key=lambda c: c["code"])


@lru_cache(maxsize=512)
def decimals(currency: str) -> int:
    try:
        return get_currency_precision(currency)
    except Exception:
        return 2


def money(value, currency: str) -> Decimal:
    """Round to the currency's minor unit (0 for JPY, 2 for EUR, 3 for KWD)."""
    q = Decimal(1).scaleb(-decimals(currency))
    return Decimal(str(value)).quantize(q, rounding=ROUND_HALF_UP)


@lru_cache
def timezones() -> set[str]:
    return available_timezones()


def check_timezone(tz: str) -> str:
    if tz not in timezones():
        raise HTTPException(422, "Choose a time zone from the list.")
    return tz


def zone(tz: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz)
    except Exception:
        return ZoneInfo("UTC")


def check_locale(loc: str) -> str:
    loc = (loc or "").strip()
    try:
        Locale.parse(loc.replace("-", "_"))
    except (UnknownLocaleError, ValueError):
        raise HTTPException(422, "Choose a language and region from the list.") from None
    return loc


def normalize_phone(raw: str | None, country: str) -> str | None:
    """Parse a phone number typed the local way or with +, and store it as E.164 (+639171234567)."""
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        n = phonenumbers.parse(raw, country)
    except phonenumbers.NumberParseException:
        raise HTTPException(422, "That phone number doesn't look right. Include the area code.") from None
    if not phonenumbers.is_possible_number(n):
        raise HTTPException(422, "That phone number doesn't look right. Check the number of digits.")
    return phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164)


def format_phone(e164: str | None, country: str) -> str | None:
    """National format for numbers in the shop's own country, international format for the rest."""
    if not e164:
        return None
    try:
        n = phonenumbers.parse(e164, None)
    except phonenumbers.NumberParseException:
        return e164
    fmt = (phonenumbers.PhoneNumberFormat.NATIONAL if phonenumbers.region_code_for_number(n) == country
           else phonenumbers.PhoneNumberFormat.INTERNATIONAL)
    return phonenumbers.format_number(n, fmt)
