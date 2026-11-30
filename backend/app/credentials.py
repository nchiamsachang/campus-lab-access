"""verify-only copy of the credential format from issuer-tool/issuer_tool/credentials.py.

the backend never signs credentials and never imports the issuer tool. tests check that this
module accepts credentials the issuer tool signs, so the two copies cannot drift apart.
"""

import re

from eth_account import Account
from eth_account.messages import encode_typed_data
from eth_utils import keccak
from web3 import Web3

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
# credential type ids as on chain
TYPE_IDS = {"EnrollmentCredential": 0, "SafetyTrainingCredential": 1, "LabPermissionCredential": 2}

# what the student's wallet signs at the door
DOOR_CHALLENGE_TYPES = {
    "DoorChallenge": [
        {"name": "nonce", "type": "bytes32"},
        {"name": "labId", "type": "string"},
        {"name": "studentId", "type": "string"},
        {"name": "holder", "type": "address"},
    ]
}

PATTERNS = {
    "studentId": re.compile(r"TEST-[0-9]{4,8}"),
    "department": re.compile(r"[A-Za-z][A-Za-z &-]{1,59}"),
    "trainingId": re.compile(r"[a-z0-9][a-z0-9-]{2,47}"),
    "labId": re.compile(r"[a-z0-9][a-z0-9-]{0,31}"),
    "accessRole": re.compile(r"[a-z][a-z_]{1,31}"),
}
# patterns are always applied with fullmatch, so a trailing newline never passes
BYTES32 = re.compile(r"0x[0-9a-f]{64}")
SIGNATURE = re.compile(r"0x[0-9a-fA-F]{130}")
CURVE_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
UINT64_MAX = 2**64 - 1
MAX_VALIDITY = 366 * 24 * 60 * 60


class CredentialError(Exception):
    pass


def make_domain(chain_id: int, verifying_contract: str, salt: str) -> dict:
    if not isinstance(chain_id, int) or isinstance(chain_id, bool) or chain_id <= 0:
        raise CredentialError("chain id must be a positive integer")
    if not isinstance(salt, str) or not BYTES32.fullmatch(salt) or int(salt, 16) == 0:
        raise CredentialError("domain salt must be a non-zero 32-byte lower-case hex value")
    return {
        "name": DOMAIN_NAME,
        "version": DOMAIN_VERSION,
        "chainId": chain_id,
        "verifyingContract": address(verifying_contract, "verifyingContract"),
        "salt": salt,
    }


def address(value, field: str) -> str:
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
    expected = {field["name"] for field in TYPES[primary_type]}
    if set(message) != expected:
        raise CredentialError(f"credential fields do not match {primary_type}")
    if not isinstance(message["credentialId"], str) or not BYTES32.fullmatch(message["credentialId"]):
        raise CredentialError("credentialId must be 32 bytes of lower-case hex")
    if message["credentialType"] != TYPE_IDS[primary_type]:
        raise CredentialError(f"credentialType does not match {primary_type}")
    if message["issuer"] != address(message["issuer"], "issuer"):
        raise CredentialError("issuer must be a checksummed address")
    if message["holder"] != address(message["holder"], "holder"):
        raise CredentialError("holder must be a checksummed address")
    if message["holder"] == message["issuer"]:
        raise CredentialError("holder and issuer must be different wallets")
    for field in ("studentId",) + SPECIFIC_FIELDS[primary_type]:
        value = message[field]
        if not isinstance(value, str) or not PATTERNS[field].fullmatch(value):
            raise CredentialError(f"{field} has an invalid format")
    valid_from = _uint64(message["validFrom"], "validFrom")
    valid_until = _uint64(message["validUntil"], "validUntil")
    if valid_until <= valid_from or valid_until - valid_from > MAX_VALIDITY:
        raise CredentialError("credential validity period is invalid")


def _canonical_signature(signature) -> str:
    if not isinstance(signature, str) or not SIGNATURE.fullmatch(signature):
        raise CredentialError("signature is malformed")
    raw = bytes.fromhex(signature[2:])
    r = int.from_bytes(raw[:32], "big")
    s = int.from_bytes(raw[32:64], "big")
    if raw[64] not in (27, 28) or not 0 < r < CURVE_ORDER or not 0 < s <= CURVE_ORDER // 2:
        raise CredentialError("signature is not in canonical form")
    return signature


def _recover(domain: dict, types: dict, message: dict, signature) -> str:
    signable = encode_typed_data(domain, types, message)
    return Account.recover_message(signable, signature=_canonical_signature(signature))


def credential_hash(domain: dict, primary_type: str, message: dict) -> str:
    signable = encode_typed_data(domain, {primary_type: TYPES[primary_type]}, message)
    return "0x" + keccak(b"\x19" + signable.version + signable.header + signable.body).hex()


def verify_signature(document, *, expected_domain: dict) -> str:
    """check format and signature against the deployment's domain, return the signer.

    this proves only who signed. issuer authority and revocation are separate chain checks.
    """
    try:
        return _verify_signature(document, expected_domain)
    except CredentialError:
        raise
    except Exception:
        raise CredentialError("credential could not be checked") from None


def _verify_signature(document, expected_domain: dict) -> str:
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise CredentialError(f"not a {FORMAT} document")
    primary_type = document.get("primaryType")
    if not isinstance(primary_type, str) or primary_type not in TYPES:
        raise CredentialError("unknown credential type")
    # only the built-in types are trusted, a file cannot redefine them
    if document.get("types") != {primary_type: TYPES[primary_type]}:
        raise CredentialError("credential types do not match the published format")
    if document.get("domain") != expected_domain:
        raise CredentialError("credential was signed for a different deployment")
    message = document.get("message")
    if not isinstance(message, dict):
        raise CredentialError("credential message is malformed")
    _check_fields(primary_type, message)
    try:
        recovered = _recover(expected_domain, {primary_type: TYPES[primary_type]}, message, document.get("signature"))
    except CredentialError:
        raise
    except Exception:
        raise CredentialError("credential signature is malformed") from None
    if recovered != message["issuer"]:
        raise CredentialError("credential signature does not match its issuer")
    if document.get("credentialHash") != credential_hash(expected_domain, primary_type, message):
        raise CredentialError("credentialHash does not match the credential")
    return recovered


def recover_door_challenge(domain: dict, nonce: str, lab_id: str, student_id: str, holder: str, signature) -> str:
    """the address that signed this door challenge for this lab, test id and wallet."""
    message = {"nonce": nonce, "labId": lab_id, "studentId": student_id, "holder": holder}
    try:
        return _recover(domain, DOOR_CHALLENGE_TYPES, message, signature)
    except CredentialError:
        raise
    except Exception:
        raise CredentialError("challenge signature is malformed") from None
