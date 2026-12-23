"""Small helpers shared by the routes: input cleaning, JSON output, sign-in throttling."""

import re
import secrets
import time
from collections import defaultdict, deque
from decimal import Decimal

from fastapi import HTTPException

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])$")
RESERVED_SLUGS = {"admin", "api", "app", "static", "www", "signup", "login", "s", "l", "t", "help", "support",
                  "about", "mail", "status", "docs", "blog", "platform", "everydaywash", "assets", "health"}


def iso(dt):
    return dt.isoformat() if dt else None


def num(v):
    """Decimal -> float for JSON. Money is rounded to its currency first, so this shows exactly."""
    if v is None:
        return None
    return float(v) if isinstance(v, Decimal) else v


def clean_email(v: str | None, required: bool = True) -> str | None:
    v = (v or "").strip().lower()
    if not v and not required:
        return None
    if not EMAIL_RE.match(v) or len(v) > 254:
        raise HTTPException(422, "Enter a valid email address.")
    return v


def clean_text(v: str | None, max_len: int, field: str, required: bool = False) -> str | None:
    v = (v or "").strip()
    if required and not v:
        raise HTTPException(422, f"{field} is required.")
    if len(v) > max_len:
        raise HTTPException(422, f"{field} can be at most {max_len} characters.")
    return v or None


def clean_slug(v: str | None, field: str = "Web address") -> str:
    v = (v or "").strip().lower()
    if not SLUG_RE.match(v) or "--" in v:
        raise HTTPException(422, f"{field}: use 3 to 40 lowercase letters, numbers and single hyphens.")
    if v in RESERVED_SLUGS:
        raise HTTPException(422, f"{field}: “{v}” is reserved. Try another.")
    return v


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return re.sub(r"-{2,}", "-", s)[:40].strip("-")


def clean_color(v: str | None) -> str:
    v = (v or "").strip()
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        raise HTTPException(422, "Brand colour must look like #7d2450.")
    return v.lower()


def clean_latlng(lat, lng) -> tuple[float | None, float | None]:
    if lat is None and lng is None:
        return None, None
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        raise HTTPException(422, "The map pin is not a valid position.") from None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise HTTPException(422, "The map pin is not a valid position.")
    return round(lat, 6), round(lng, 6)


class Throttle:
    """In-memory limit: N events per key per window (per server process)."""

    def __init__(self, limit: int = 8, window: float = 900):
        self.limit, self.window = limit, window
        self.fails: dict[str, deque] = defaultdict(deque)

    def blocked(self, key: str) -> bool:
        q = self.fails[key]
        cutoff = time.monotonic() - self.window
        while q and q[0] < cutoff:
            q.popleft()
        return len(q) >= self.limit

    def fail(self, key: str) -> None:
        self.fails[key].append(time.monotonic())

    def clear(self, key: str) -> None:
        self.fails.pop(key, None)

    def reset(self) -> None:
        self.fails.clear()


login_throttle = Throttle(8, 900)
signup_throttle = Throttle(5, 3600)
track_throttle = Throttle(20, 600)


def new_unsubscribe_token() -> str:
    return secrets.token_urlsafe(18)[:24]


def csv_safe(v):
    """Spreadsheets run cells that start with these characters as formulas, so text like that gets a leading quote.
    Plain phone numbers (+15125550100) are harmless and stay as they are."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") and not (v[0] == "+" and v[1:].isdigit()):
        return "'" + v
    return v
