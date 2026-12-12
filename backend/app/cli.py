"""Admin commands for the server shell.

  docker compose exec backend python -m app.cli reset-superadmin-password
  docker compose exec backend python -m app.cli unlock you@example.com
  docker compose exec backend python -m app.cli list-users
"""

from __future__ import annotations

import argparse
import getpass
import sys

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.user import User
from app.services.auth_service import (
    AuthError,
    create_user,
    get_superadmin,
    normalize_login_email,
    revoke_user_sessions,
    set_password,
)


def _ask_password() -> str:
    first = getpass.getpass("New password: ")
    if first != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match.")
    return first


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    create = sub.add_parser("create-superadmin", help="Create the superadmin if none exists")
    create.add_argument("email")
    create.add_argument("--name", default="Super Admin")
    sub.add_parser("reset-superadmin-password", help="Set a new superadmin password and sign out everywhere")
    unlock = sub.add_parser("unlock", help="Clear a lockout after too many wrong passwords")
    unlock.add_argument("email")
    sub.add_parser("list-users")
    args = parser.parse_args(argv)

    with SessionLocal() as db:
        try:
            if args.cmd == "create-superadmin":
                if get_superadmin(db) is not None:
                    sys.exit("A superadmin already exists. Use reset-superadmin-password instead.")
                create_user(db, email=args.email, name=args.name, password=_ask_password(),
                            role="superadmin", must_change_password=False)
                db.commit()
                print("Superadmin created.")
            elif args.cmd == "reset-superadmin-password":
                admin = get_superadmin(db)
                if admin is None:
                    sys.exit("No superadmin yet. Use create-superadmin.")
                set_password(db, admin, _ask_password(), must_change=False)
                admin.is_active = True
                revoke_user_sessions(db, admin.id)
                db.commit()
                print(f"Password changed for {admin.email}. All sessions signed out.")
            elif args.cmd == "unlock":
                user = db.execute(select(User).where(User.email == normalize_login_email(args.email))).scalar_one_or_none()
                if user is None:
                    sys.exit("No user with that email.")
                user.locked_until = None
                user.failed_login_count = 0
                db.commit()
                print(f"Unlocked {user.email}.")
            elif args.cmd == "list-users":
                for u in db.execute(select(User).order_by(User.created_at)).scalars():
                    print(f"{u.role:<10} {'active' if u.is_active else 'disabled':<8} {u.email}  {u.name}")
        except AuthError as exc:
            sys.exit(str(exc))


if __name__ == "__main__":
    main()
