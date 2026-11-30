import copy
import json
import os
import re
import time
from pathlib import Path

from eth_account import Account
from eth_account.messages import encode_typed_data
from eth_account.signers.local import LocalAccount
from eth_utils import keccak
from web3 import Web3

from issuer_tool.files import ensure_private_dir, write_new_private_file
from issuer_tool.issuers import BY_CREDENTIAL_TYPE, BY_PRIMARY_TYPE

FORMAT = "campus-lab-credential/1"
DOMAIN_NAME = "CampusLabAccess"
DOMAIN_VERSION = "1"

COMMON_FIELDS = [
    {"name": "credentialId", "type": "bytes32"},
    {"name": "credentialType", "type": "uint8"},
    {"name": "issuer", "type": "address"},
    {"name": "holder", "type": "address"},
    {"name": "studentId", "type": "string"},
    {"name": "validFrom", "type": "uint64"},
    {"name": "validUntil", "type": "uint64"},
]

# one eip-712 struct per credential type, the same objects ethers takes as types
TYPES = {
    "EnrollmentCredential": COMMON_FIELDS + [{"name": "department", "type": "string"}],
    "SafetyTrainingCredential": COMMON_FIELDS + [{"name": "trainingId", "type": "string"}],
    "LabPermissionCredential": COMMON_FIELDS
    + [{"name": "labId", "type": "string"}, {"name": "accessRole", "type": "string"}],
}

SPECIFIC_FIELDS = {
    "EnrollmentCredential": ("department",),
    "SafetyTrainingCredential": ("trainingId",),
    "LabPermissionCredential": ("labId", "accessRole"),
}

PATTERNS = {
    # fictional ids only, so a real bearcard number cannot be typed in by mistake
    "studentId": re.compile(r"TEST-[0-9]{4,8}"),
    "department": re.compile(r"[A-Za-z][A-Za-z &-]{1,59}"),
    "trainingId": re.compile(r"[a-z0-9][a-z0-9-]{2,47}"),
    "labId": re.compile(r"[a-z0-9][a-z0-9-]{0,31}"),
    "accessRole": re.compile(r"[a-z][a-z_]{1,31}"),
}

# patterns are always applied with fullmatch, so a trailing newline never passes
BYTES32 = re.compile(r"0x[0-9a-f]{64}")
SIGNATURE = re.compile(r"0x[0-9a-fA-F]{130}")
# secp256k1 group order, ethers only accepts signatures with s in the lower half
CURVE_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
DAY = 24 * 60 * 60
MAX_VALIDITY = 366 * DAY
MAX_START_AHEAD = 30 * DAY
UINT64_MAX = 2**64 - 1


class CredentialError(Exception):
    pass


def make_domain(chain_id: int, verifying_contract: str, salt: str) -> dict:
    """the eip-712 domain for one deployment, the salt is that deployment's public random id."""
    if not isinstance(chain_id, int) or isinstance(chain_id, bool) or chain_id <= 0:
        raise CredentialError("chain id must be a positive integer")
    if not isinstance(salt, str) or not BYTES32.fullmatch(salt) or int(salt, 16) == 0:
        raise CredentialError("domain salt must be a non-zero 32-byte lower-case hex value")
    return {
        "name": DOMAIN_NAME,
        "version": DOMAIN_VERSION,
        "chainId": chain_id,
        "verifyingContract": _address(verifying_contract, "verifyingContract"),
        "salt": salt,
    }


def _address(value, field: str) -> str:
    if not isinstance(value, str) or not Web3.is_address(value):
        raise CredentialError(f"{field} is not a valid address")
    checksummed = Web3.to_checksum_address(value)
    if int(checksummed, 16) == 0:
        raise CredentialError(f"{field} cannot be the zero address")
    return checksummed


def _uint64(value, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= UINT64_MAX:
        raise CredentialError(f"{field} must be a whole number of seconds")
    return value


def _check_fields(primary_type: str, message: dict) -> None:
    """structure and format rules that hold for any credential, issued now or verified later."""
    issuer = BY_PRIMARY_TYPE.get(primary_type)
    if issuer is None:
        raise CredentialError(f"unknown credential type {primary_type!r}")
    expected = {field["name"] for field in TYPES[primary_type]}
    if set(message) != expected:
        missing = sorted(expected - set(message))
        extra = sorted(set(message) - expected)
        raise CredentialError(f"credential fields do not match {primary_type}: missing {missing}, unexpected {extra}")
    if not isinstance(message["credentialId"], str) or not BYTES32.fullmatch(message["credentialId"]):
        raise CredentialError("credentialId must be 32 bytes of lower-case hex")
    if message["credentialType"] != issuer.type_id:
        raise CredentialError(f"credentialType {message['credentialType']!r} does not match {primary_type}")
    if message["issuer"] != _address(message["issuer"], "issuer"):
        raise CredentialError("issuer must be a checksummed address")
    if message["holder"] != _address(message["holder"], "holder"):
        raise CredentialError("holder must be a checksummed address")
    if message["holder"] == message["issuer"]:
        raise CredentialError("holder and issuer must be different wallets")
    for field in ("studentId",) + SPECIFIC_FIELDS[primary_type]:
        value = message[field]
        if not isinstance(value, str) or not PATTERNS[field].fullmatch(value):
            raise CredentialError(f"{field} has an invalid format")
    valid_from = _uint64(message["validFrom"], "validFrom")
    valid_until = _uint64(message["validUntil"], "validUntil")
    if valid_until <= valid_from:
        raise CredentialError("validUntil must be after validFrom")
    if valid_until - valid_from > MAX_VALIDITY:
        raise CredentialError("a credential can be valid for at most 366 days")


def build_message(
    credential_type: str,
    *,
    issuer: str,
    holder: str,
    student_id: str,
    valid_from: int,
    valid_until: int,
    fields: dict,
    now: int | None = None,
    credential_id: str | None = None,
) -> tuple[str, dict]:
    """validate issuance inputs and return the eip-712 primary type and message."""
    issuer_info = BY_CREDENTIAL_TYPE.get(credential_type)
    if issuer_info is None:
        raise CredentialError(f"unknown credential type {credential_type!r}")
    primary_type = issuer_info.primary_type
    now = int(time.time()) if now is None else now
    message = {
        "credentialId": credential_id or "0x" + os.urandom(32).hex(),
        "credentialType": issuer_info.type_id,
        "issuer": _address(issuer, "issuer"),
        "holder": _address(holder, "holder"),
        "studentId": student_id,
        "validFrom": valid_from,
        "validUntil": valid_until,
    }
    unexpected = set(fields) - set(SPECIFIC_FIELDS[primary_type])
    if unexpected:
        raise CredentialError(f"{credential_type} credentials do not take {sorted(unexpected)}")
    for name in SPECIFIC_FIELDS[primary_type]:
        message[name] = fields.get(name)
    _check_fields(primary_type, message)
    # issuance-time rules on top of the format rules
    if valid_until <= now:
        raise CredentialError("validUntil is already in the past")
    if valid_from > now + MAX_START_AHEAD:
        raise CredentialError("validFrom can be at most 30 days ahead")
    return primary_type, message


def _signable(domain: dict, primary_type: str, message: dict):
    return encode_typed_data(domain, {primary_type: copy.deepcopy(TYPES[primary_type])}, message)


def credential_hash(domain: dict, primary_type: str, message: dict) -> str:
    """the eip-712 digest, used on chain to revoke this exact credential."""
    signable = _signable(domain, primary_type, message)
    return "0x" + keccak(b"\x19" + signable.version + signable.header + signable.body).hex()


def sign_credential(account: LocalAccount, domain: dict, primary_type: str, message: dict) -> dict:
    _check_fields(primary_type, message)
    if account.address != message["issuer"]:
        raise CredentialError("the signing key does not belong to the credential's issuer")
    signed = account.sign_message(_signable(domain, primary_type, message))
    # copies, so editing a document can never change the shared definitions
    return {
        "format": FORMAT,
        "domain": copy.deepcopy(domain),
        "primaryType": primary_type,
        "types": {primary_type: copy.deepcopy(TYPES[primary_type])},
        "message": copy.deepcopy(message),
        "signature": "0x" + bytes(signed.signature).hex(),
        "credentialHash": credential_hash(domain, primary_type, message),
    }


def _canonical_signature(signature) -> str:
    if not isinstance(signature, str) or not SIGNATURE.fullmatch(signature):
        raise CredentialError("credential signature is malformed")
    raw = bytes.fromhex(signature[2:])
    r = int.from_bytes(raw[:32], "big")
    s = int.from_bytes(raw[32:64], "big")
    if raw[64] not in (27, 28) or not 0 < r < CURVE_ORDER or not 0 < s <= CURVE_ORDER // 2:
        raise CredentialError("credential signature is not in canonical form")
    return signature


def verify_signature(document: dict, *, expected_domain: dict) -> str:
    """check the format and signature and return the address that signed it.

    this proves only that message.issuer signed the credential. whether that issuer is
    trusted, active and has not revoked it is a separate on-chain check. the expected domain is
    required and must come from the deployed contract, never from the credential.
    """
    if not isinstance(expected_domain, dict):
        raise CredentialError("an expected domain from the deployed contract is required")
    try:
        return _verify_signature(document, expected_domain)
    except CredentialError:
        raise
    except Exception:
        # anything unexpected in a document is a refusal, never a crash
        raise CredentialError("credential could not be checked") from None


def _verify_signature(document: dict, expected_domain: dict) -> str:
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise CredentialError(f"not a {FORMAT} document")
    primary_type = document.get("primaryType")
    if not isinstance(primary_type, str) or primary_type not in TYPES:
        raise CredentialError(f"unknown credential type {primary_type!r}")
    # only the built-in types are trusted, a file cannot redefine them
    if document.get("types") != {primary_type: TYPES[primary_type]}:
        raise CredentialError("credential types do not match the published format")
    domain = document.get("domain")
    # the salt is required, a credential without one is never accepted
    if not isinstance(domain, dict) or set(domain) != {"name", "version", "chainId", "verifyingContract", "salt"}:
        raise CredentialError("credential domain is malformed")
    if domain["name"] != DOMAIN_NAME or domain["version"] != DOMAIN_VERSION:
        raise CredentialError("credential was signed for a different application")
    if make_domain(domain["chainId"], domain["verifyingContract"], domain["salt"]) != domain:
        raise CredentialError("credential domain is malformed")
    if domain != expected_domain:
        raise CredentialError("credential was signed for a different chain or contract")
    message = document.get("message")
    if not isinstance(message, dict):
        raise CredentialError("credential message is malformed")
    _check_fields(primary_type, message)

    signature = _canonical_signature(document.get("signature"))
    try:
        recovered = Account.recover_message(_signable(domain, primary_type, message), signature=signature)
    except Exception:
        raise CredentialError("credential signature is malformed") from None
    if recovered != message["issuer"]:
        raise CredentialError("credential signature does not match its issuer")
    if document.get("credentialHash") != credential_hash(domain, primary_type, message):
        raise CredentialError("credentialHash does not match the credential")
    return recovered


def export_credential(document: dict, out_dir: Path) -> Path:
    """save a signed credential as a new file that only the current account can read."""
    ensure_private_dir(out_dir)
    message = document["message"]
    credential_type = BY_PRIMARY_TYPE[document["primaryType"]].credential_type
    # the file name leaves out the student id so listings do not reveal it
    path = out_dir / f"{credential_type}-{message['credentialId'][2:10]}.json"
    try:
        write_new_private_file(path, json.dumps(document, indent=2) + "\n")
    except FileExistsError:
        raise CredentialError(f"refusing to overwrite {path.name}") from None
    return path


def load_credential(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise CredentialError(f"could not read a credential from {Path(path).name}") from None
