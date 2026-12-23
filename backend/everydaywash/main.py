import time
from html import escape
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from everydaywash import __version__, online_payments, platform_billing
from everydaywash.config import get_settings
from everydaywash.db import SessionLocal
from everydaywash.models import Tenant
from everydaywash.routes import (
    account,
    catalog,
    customers,
    delivery,
    messages,
    money,
    ops,
    order_extras,
    orders,
    platform,
    public,
    public_extras,
    reports,
    shop,
)

FIELD_NAMES = {"qty": "Quantity", "lines": "Services", "amount": "Amount", "bag_count": "Bags", "price": "Price",
               "customer_id": "Customer", "branch_id": "Branch", "tax_rate": "Tax rate", "hours": "Hours"}


def _csp() -> str:
    s = get_settings()
    # Leaflet's {s} placeholder means several subdomains (a., b., c.), so allow them all
    tiles = urlparse(s.tile_url.replace("{s}", "a"))
    host = tiles.hostname or ""
    if "{s}" in s.tile_url:
        host = host.replace("a.", "*.", 1)
    tile_src = f"{tiles.scheme}://{host}" if host else ""
    geo = urlparse(s.geocoder_url) if s.geocoder_url else None
    geo_src = f"{geo.scheme}://{geo.hostname}" if geo and geo.hostname else ""
    # Paddle's checkout opens in a frame from its own site, only when shops can pay through it
    paddle = platform_billing.mode() in ("sandbox", "live")
    js, frame, api = ((" https://cdn.paddle.com", "frame-src https://buy.paddle.com https://sandbox-buy.paddle.com; ",
                       " https://*.paddle.com") if paddle else ("", "", ""))
    return (f"default-src 'self'; script-src 'self'{js}; style-src 'self' 'unsafe-inline'{js}; {frame}"
            f"img-src 'self' data: blob: {tile_src}{api}; connect-src 'self' {geo_src}{api}; font-src 'self'; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'")


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="EverydayWash", version=__version__, docs_url="/api/docs", openapi_url="/api/openapi.json",
                  description="Laundry shop management and a public map of laundromats. Shop staff sign in at "
                              "/api/s/{shop}/auth/login and send the csrf value as the X-CSRF-Token header on changes.")
    for r in (public.router, public_extras.router, platform.router, account.router, shop.router, catalog.router,
              customers.router, orders.router, order_extras.router, money.router, delivery.router, ops.router,
              messages.router, reports.router, online_payments.router, platform_billing.router):
        app.include_router(r)

    @app.exception_handler(RequestValidationError)
    async def friendly_validation(request: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        loc = [str(x) for x in first.get("loc", []) if x != "body"]
        field = FIELD_NAMES.get(loc[-1], loc[-1].replace("_", " ").capitalize()) if loc else "A value"
        line = next((int(x) for x in loc if x.isdigit()), None)
        where = f"Line {line + 1}: " if line is not None and "lines" in loc else ""
        msg = first.get("msg", "is not valid").replace("Input should be", "should be").replace("Value error, ", "")
        return JSONResponse({"detail": f"{where}{field} {msg[0].lower() + msg[1:] if msg else ''}.".replace("..", "."),
                             "errors": jsonable_encoder(exc.errors(), custom_encoder={ValueError: str})}, status_code=422)

    @app.get("/health")
    def health():
        return {"ok": True, "version": __version__}

    csp = _csp()

    @app.middleware("http")
    async def security_headers(request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Content-Security-Policy", csp)
        resp.headers.setdefault("Permissions-Policy", "geolocation=(self), camera=(), microphone=()")
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        elif request.url.path.endswith((".js", ".css", ".html", "/")):
            resp.headers.setdefault("Cache-Control", "no-cache")
        return resp

    static = s.static_dir
    if static and Path(static).exists():
        root = Path(static).resolve()
        app.mount("/static", StaticFiles(directory=root), name="static")
        app_html = (root / "app.html").read_text(encoding="utf-8")

        def shop_page(slug: str) -> HTMLResponse:
            with SessionLocal() as db:
                t = db.scalar(select(Tenant).where(Tenant.slug == slug.lower()))
            if not t:
                return FileResponse(root / "index.html", status_code=404)
            html = app_html.replace("{{SHOP_SLUG}}", escape(t.slug)).replace("{{SHOP_NAME}}", escape(t.name))
            return HTMLResponse(html)

        domains: dict[str, tuple[float, str | None]] = {}

        def subdomain_slug(request: Request) -> str | None:
            """A shop's own address: <shop>.<base domain>, or a custom domain the shop registered."""
            base = s.base_domain.lower().strip(".")
            host = (request.headers.get("host") or "").split(":")[0].lower()
            if base and host.endswith("." + base):
                sub = host[: -len(base) - 1]
                if sub and "." not in sub and sub != "www":
                    return sub
                return None
            if not host or host == base or host in ("localhost", "127.0.0.1") or host == urlparse(s.public_url).hostname:
                return None
            hit = domains.get(host)
            if hit and time.monotonic() - hit[0] < 60:
                return hit[1]
            with SessionLocal() as db:
                slug = db.scalar(select(Tenant.slug).where(Tenant.custom_domain == host, Tenant.status == "active"))
            if len(domains) > 5000:
                domains.clear()
            domains[host] = (time.monotonic(), slug)
            return slug

        @app.api_route("/s/{slug}", methods=["GET", "HEAD"], include_in_schema=False)
        @app.api_route("/s/{slug}/", methods=["GET", "HEAD"], include_in_schema=False)
        def shop_app(slug: str):
            return shop_page(slug)

        @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
        def spa(path: str, request: Request):
            if path.startswith("api/"):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            sub = subdomain_slug(request)
            if sub:
                return shop_page(sub)
            f = (root / path).resolve()
            if path and f.is_file() and root in f.parents and f.name != "app.html":
                return FileResponse(f)
            return FileResponse(root / "index.html")

    return app


app = create_app()
