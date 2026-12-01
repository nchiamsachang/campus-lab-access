"""Create the backend's encrypted recorder key. Prompts for the password, never prints it."""

import argparse
import getpass
import json
import sys
from pathlib import Path

# lets the script import the app package when run as scripts\create_recorder_key.py
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from eth_account import Account  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.private_files import ensure_private_dir, write_new_private_file  # noqa: E402

MIN_PASSWORD_LENGTH = 12
ADDRESS_FILE = BACKEND / "recorder-address.json"


def shown(path: Path) -> str:
    # relative to backend/ when it lives there, otherwise the full path
    return str(path.relative_to(BACKEND)) if path.is_relative_to(BACKEND) else str(path)


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    keystore = get_settings().recorder_keystore
    if keystore.exists():
        print(f"Refusing to overwrite the existing recorder key at {shown(keystore)}.")
        return 1

    password = getpass.getpass("New recorder password: ")
    if len(password) < MIN_PASSWORD_LENGTH:
        print(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
        return 1
    if getpass.getpass("Repeat recorder password: ") != password:
        print("Passwords do not match.")
        return 1

    account = Account.create()
    ensure_private_dir(keystore.parent)
    try:
        write_new_private_file(keystore, json.dumps(Account.encrypt(account.key, password, kdf="scrypt")))
    except FileExistsError:
        print("Refusing to overwrite the existing recorder key.")
        return 1
    # public address only, for npm run register-recorder:local
    ADDRESS_FILE.write_text(json.dumps({"address": account.address}, indent=2) + "\n", encoding="utf-8")
    print(f"Created recorder key {account.address}.")
    print(f"Public address saved to {shown(ADDRESS_FILE)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
