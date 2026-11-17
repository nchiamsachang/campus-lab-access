"""Create an admin or issuer account. Prompts for the password, never prints it."""

import argparse
import getpass
import sys
from pathlib import Path

# lets the script import the app package when run as scripts\create_staff.py
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.db import get_engine  # noqa: E402
from app.models import StaffAccount  # noqa: E402
from app.passwords import hash_password  # noqa: E402

MIN_PASSWORD_LENGTH = 12
ISSUER_TYPES = ["enrollment", "safety_training", "lab_permission"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username")
    parser.add_argument("--role", choices=["admin", "issuer"], required=True)
    parser.add_argument("--issuer-type", choices=ISSUER_TYPES)
    args = parser.parse_args()

    if (args.role == "issuer") != (args.issuer_type is not None):
        parser.error("issuers need --issuer-type and admins must not have one")

    password = getpass.getpass("New password: ")
    if len(password) < MIN_PASSWORD_LENGTH:
        print(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
        return 1
    if getpass.getpass("Repeat password: ") != password:
        print("Passwords do not match.")
        return 1

    username = args.username.strip().lower()
    account = StaffAccount(
        username=username,
        password_hash=hash_password(password),
        role=args.role,
        issuer_type=args.issuer_type,
    )
    with Session(get_engine()) as session:
        session.add(account)
        try:
            session.commit()
        except IntegrityError:
            print(f"Could not create {username}: the username is taken or invalid.")
            return 1
    print(f"Created {args.role} account {username}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
