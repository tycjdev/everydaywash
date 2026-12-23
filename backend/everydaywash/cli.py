"""Container start-up and admin commands.

    python -m everydaywash.cli web             migrate, add the platform admin and demo data if asked, then serve
    python -m everydaywash.cli migrate         only run the migrations
    python -m everydaywash.cli demo            load the demo shops into an empty database
    python -m everydaywash.cli create-admin EMAIL NAME   add a platform admin (asks for the password)
    python -m everydaywash.cli worker          send messages, reminders and repeating pickups (runs until stopped)
"""

import getpass
import os
import subprocess
import sys

from sqlalchemy import func, select


def migrate() -> None:
    subprocess.run(["alembic", "upgrade", "head"], check=True)


def ensure_admin(email: str, name: str, password: str) -> bool:
    from everydaywash.common import clean_email
    from everydaywash.db import platform_session
    from everydaywash.models import PlatformUser
    from everydaywash.security import hash_password, password_problem

    if p := password_problem(password):
        raise SystemExit(f"Platform admin password: {p}")
    email = clean_email(email)
    with platform_session() as db:
        if db.scalar(select(func.count(PlatformUser.id)).where(PlatformUser.email == email)):
            return False
        db.add(PlatformUser(email=email, name=name, password_hash=hash_password(password)))
        db.commit()
    return True


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "web"
    if cmd == "create-admin":
        if len(sys.argv) < 4:
            raise SystemExit("Usage: python -m everydaywash.cli create-admin EMAIL NAME")
        pw = os.environ.get("EVERYDAYWASH_NEW_ADMIN_PASSWORD") or getpass.getpass("Password: ")
        print("Added." if ensure_admin(sys.argv[2], " ".join(sys.argv[3:]), pw) else "That admin already exists.")
        return
    if cmd == "worker":
        from everydaywash.worker import run_forever
        run_forever()
        return
    migrate()
    if cmd == "migrate":
        return
    from everydaywash.config import get_settings
    s = get_settings()
    if s.admin_email and s.admin_password:
        ensure_admin(s.admin_email, "Platform admin", s.admin_password)
    if cmd == "demo" or os.environ.get("EVERYDAYWASH_DEMO", "").lower() in ("1", "true", "yes"):
        subprocess.run([sys.executable, "-m", "everydaywash.demo"], check=True)
        if cmd == "demo":
            return
    os.execvp("uvicorn", ["uvicorn", "everydaywash.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers",
                          "--forwarded-allow-ips", os.environ.get("EVERYDAYWASH_TRUSTED_PROXIES", "127.0.0.1"),
                          "--workers", os.environ.get("EVERYDAYWASH_WORKERS", "2")])


if __name__ == "__main__":
    main()
