import json
from pathlib import Path

from eth_account import Account
from eth_account.signers.local import LocalAccount
from web3 import Web3

from issuer_tool.files import ensure_private_dir, write_new_private_file
from issuer_tool.issuers import ISSUERS

MIN_PASSWORD_LENGTH = 12
# none keeps eth-account's default scrypt cost, tests lower it for speed
KDF_ITERATIONS: int | None = None


class KeystoreError(Exception):
    pass


def keystore_path(keys_dir: Path, issuer_name: str) -> Path:
    if issuer_name not in ISSUERS:
        raise KeystoreError(f"unknown issuer {issuer_name!r}, expected one of {', '.join(ISSUERS)}")
    return keys_dir / f"{issuer_name}.json"


def _read_keyfile(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise KeystoreError(f"no keystore at {path.name}, run init-keys first") from None
    except (OSError, ValueError):
        raise KeystoreError(f"keystore {path.name} could not be read") from None


def _opens_with(path: Path, password: str) -> bool:
    try:
        Account.decrypt(_read_keyfile(path), password)
    except ValueError:
        return False
    return True


def create_keystore(keys_dir: Path, issuer_name: str, password: str) -> str:
    """generate a new issuer key, save it encrypted, and return its address."""
    path = keystore_path(keys_dir, issuer_name)
    if len(password) < MIN_PASSWORD_LENGTH:
        raise KeystoreError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if path.exists():
        raise KeystoreError(f"refusing to overwrite the existing keystore for {issuer_name}")
    ensure_private_dir(keys_dir)

    # each issuer needs its own password, so a reused one is refused
    for other in ISSUERS:
        other_path = keystore_path(keys_dir, other)
        if other != issuer_name and other_path.exists() and _opens_with(other_path, password):
            raise KeystoreError(f"that password already unlocks the {other} keystore, use a different one")

    account = Account.create()
    keyfile = Account.encrypt(account.key, password, kdf="scrypt", iterations=KDF_ITERATIONS)
    try:
        write_new_private_file(path, json.dumps(keyfile))
    except FileExistsError:
        raise KeystoreError(f"refusing to overwrite the existing keystore for {issuer_name}") from None
    return account.address


def keystore_address(keys_dir: Path, issuer_name: str) -> str:
    """public address stored in the keystore, read without decrypting it."""
    keyfile = _read_keyfile(keystore_path(keys_dir, issuer_name))
    try:
        return Web3.to_checksum_address("0x" + keyfile["address"].removeprefix("0x"))
    except (KeyError, ValueError, AttributeError):
        raise KeystoreError(f"keystore for {issuer_name} has no valid address") from None


def unlock(keys_dir: Path, issuer_name: str, password: str) -> LocalAccount:
    path = keystore_path(keys_dir, issuer_name)
    keyfile = _read_keyfile(path)
    try:
        key = Account.decrypt(keyfile, password)
    except ValueError:
        raise KeystoreError(f"wrong password for the {issuer_name} keystore") from None
    account = Account.from_key(key)
    if account.address != keystore_address(keys_dir, issuer_name):
        raise KeystoreError(f"keystore for {issuer_name} does not match its stored address")
    return account


def write_addresses_file(keys_dir: Path, out_path: Path) -> dict:
    """write the public issuer addresses that the contracts setup reads."""
    addresses = {}
    for name, issuer in ISSUERS.items():
        if keystore_path(keys_dir, name).exists():
            addresses[name] = {
                "address": keystore_address(keys_dir, name),
                "credentialType": issuer.credential_type,
                "typeId": issuer.type_id,
            }
    out_path.write_text(json.dumps(addresses, indent=2) + "\n", encoding="utf-8")
    return addresses
