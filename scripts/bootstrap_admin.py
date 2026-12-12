"""Phase 4.7 bootstrap: create the FIRST Super Admin (explicit operator action).

    $env:ADMIN_BOOTSTRAP_EMAIL = "you@example.org"
    $env:ADMIN_BOOTSTRAP_PASSWORD = "<strong password, >=12 chars>"
    python scripts/bootstrap_admin.py --confirm-create-super-admin

Rules:
- Requires DATABASE_URL (same variable the backend uses).
- Refuses to run when any active Super Admin already exists.
- Never creates a default/guessed password; the password comes only from
  ADMIN_BOOTSTRAP_PASSWORD in the operator's environment.
- Never runs automatically at application startup; this CLI is the only
  entry point, and it additionally requires the explicit confirmation flag.
- Prints only the new administrator id — never the password.

Exit codes: 0 created, 2 usage/configuration/refusal.
"""

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - pydantic-settings normally provides it
    def load_dotenv(*_args, **_kwargs):  # type: ignore
        return False

from app.admin.service import AdminAuthService, Conflict, ValidationFailed  # noqa: E402
from app.config import get_settings  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Create the first Super Admin (one-time bootstrap)")
    parser.add_argument("--confirm-create-super-admin", action="store_true",
                        help="required explicit confirmation that this is the intended bootstrap")
    parser.add_argument("--display-name", default=None)
    args = parser.parse_args(argv)

    if not args.confirm_create_super_admin:
        print("error: refusing to run without --confirm-create-super-admin", file=sys.stderr)
        return 2

    load_dotenv(ROOT / ".env")
    load_dotenv(ROOT / "backend" / ".env")
    email = (os.environ.get("ADMIN_BOOTSTRAP_EMAIL") or "").strip()
    password = os.environ.get("ADMIN_BOOTSTRAP_PASSWORD") or ""
    if not email or "@" not in email:
        print("error: ADMIN_BOOTSTRAP_EMAIL (valid address) is required", file=sys.stderr)
        return 2
    if not password:
        print("error: ADMIN_BOOTSTRAP_PASSWORD is required (no default will be created)", file=sys.stderr)
        return 2

    settings = get_settings()
    if not settings.database_url:
        print("error: DATABASE_URL is not configured", file=sys.stderr)
        return 2

    service = AdminAuthService(settings.database_url)
    try:
        user_id = service.bootstrap_first_super_admin(
            email, password, args.display_name or email.split("@", 1)[0],
        )
    except (Conflict, ValidationFailed) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"created Super Admin id={user_id} email={email.lower()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
