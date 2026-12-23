"""Opening hours: {"mon": [["08:00", "20:00"]], ...} in the branch's own time zone.

A day may have up to three periods. "24:00" closes at midnight, and a period whose close is earlier than its
open runs past midnight (for example 18:00 to 02:00).
"""

import re
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException

from everydaywash.locale_data import zone

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$|^24:00$")


def clean_hours(raw) -> dict:
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise HTTPException(422, "Opening hours are not in the right format.")
    out = {}
    for day in DAYS:
        periods = raw.get(day) or []
        if not isinstance(periods, list) or len(periods) > 3:
            raise HTTPException(422, f"{day.title()}: use at most three opening periods.")
        clean = []
        for p in periods:
            if not (isinstance(p, (list, tuple)) and len(p) == 2 and all(isinstance(x, str) and _TIME.match(x) for x in p)):
                raise HTTPException(422, f"{day.title()}: write times as HH:MM, for example 08:00.")
            if p[0] == p[1] or p[0] == "24:00":
                raise HTTPException(422, f"{day.title()}: the opening and closing times can't be the same.")
            clean.append([p[0], p[1]])
        out[day] = sorted(clean)
    return out


def _minutes(t: str) -> int:
    h, m = t.split(":")
    return int(h) * 60 + int(m)


def intervals(hours: dict, tz: str, around: datetime, days_before: int = 1, days_after: int = 8):
    """Opening periods as aware datetimes from a day before `around` to about a week after it."""
    z = zone(tz)
    local = around.astimezone(z)
    start_day = local.date() - timedelta(days=days_before)
    out = []
    for i in range(days_before + days_after):
        d = start_day + timedelta(days=i)
        for o, c in hours.get(DAYS[d.weekday()], []) or []:
            base = datetime(d.year, d.month, d.day, tzinfo=z)
            a = base + timedelta(minutes=_minutes(o))
            b = base + timedelta(minutes=_minutes(c))
            if b <= a:
                b += timedelta(days=1)
            out.append((a, b))
    out.sort()
    merged = []
    for a, b in out:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def status(hours: dict, tz: str, at: datetime | None = None) -> dict:
    """{"known": bool, "open": bool, "closes_at": iso|None, "opens_at": iso|None}"""
    at = at or datetime.now(UTC)
    if not any(hours.get(d) for d in DAYS):
        return {"known": False, "open": False, "closes_at": None, "opens_at": None}
    spans = intervals(hours, tz, at)
    for a, b in spans:
        if a <= at < b:
            always = b - a >= timedelta(days=7)
            return {"known": True, "open": True, "closes_at": None if always else b.isoformat(), "opens_at": None}
    nxt = next((a for a, _ in spans if a > at), None)
    return {"known": True, "open": False, "closes_at": None, "opens_at": nxt.isoformat() if nxt else None}


def ready_by(start: datetime, hours_needed: int, hours: dict, tz: str) -> datetime:
    """When an order is due: start + turnaround, moved to the next opening time if the shop is closed then."""
    due = start + timedelta(hours=hours_needed)
    if not any(hours.get(d) for d in DAYS):
        return due
    for a, b in intervals(hours, tz, due, days_before=1, days_after=8):
        if a <= due < b:
            return due
        if a > due:
            return a
    return due
