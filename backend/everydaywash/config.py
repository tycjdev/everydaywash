from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EVERYDAYWASH_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://everydaywash:everydaywash@localhost:5432/everydaywash"
    # The database role the app works as. It is created by the migrations, cannot bypass row-level security,
    # and the connecting user switches to it on every connection.
    app_db_role: str = "everydaywash_app"
    static_dir: Path | None = None  # the web pages, served at /
    public_url: str = "http://localhost:8080"  # used in QR codes on tickets
    base_domain: str = ""  # e.g. everydaywash.example: then <shop>.everydaywash.example opens that shop's app
    cookie_secure: bool = False  # set true when served over HTTPS
    session_days: int = 14
    auto_approve: bool = False  # list new shops on the map without a platform admin approving them
    signups_open: bool = True
    # Map tiles and place search. OpenStreetMap's own servers are fine for light use only (see README).
    tile_url: str = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
    tile_attribution: str = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    tile_max_zoom: int = 19
    geocoder_url: str = "https://nominatim.openstreetmap.org/search"  # empty turns place search off
    # Email (password resets, email checks, customer messages): smtp://user:pass@host:587 (STARTTLS) or smtps://…:465.
    # log:// writes messages to the server log instead. Empty: no email is sent.
    smtp_url: str = ""
    mail_from: str = "EverydayWash <no-reply@localhost>"
    # Customer text messages: none, log, twilio or webhook (a JSON POST to your own SMS gateway).
    sms_provider: str = "none"
    sms_from: str = ""
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    sms_webhook_url: str = ""
    sms_webhook_token: str = ""
    # Online card payments through Stripe Connect: each shop is paid into its own connected Stripe account.
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    # Shops paying for their plan: off, test (a pretend checkout, no money), sandbox or live (Paddle). See the README.
    billing: str = "off"
    paddle_api_key: str = ""
    paddle_client_token: str = ""  # public; Paddle's checkout needs it in the browser
    paddle_webhook_secret: str = ""
    admin_email: str = ""  # with admin_password: create this platform admin at start-up if missing
    admin_password: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
