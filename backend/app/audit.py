import json
import os
import threading
from datetime import UTC
from pathlib import Path
from urllib.parse import urlsplit

from eth_account import Account
from eth_account.signers.local import LocalAccount
from eth_utils import keccak
from web3 import Web3

from app.chain import LOCAL_CHAIN_ID, LOCAL_HOST, Deployment

# the calls the recorder and the tamper check need from CampusLabAccess
ABI = [
    {"type": "function", "name": "recordAudit", "stateMutability": "nonpayable",
     "inputs": [{"name": "attemptId", "type": "uint256"}, {"name": "auditHash", "type": "bytes32"}], "outputs": []},
    {"type": "function", "name": "auditHashOf", "stateMutability": "view",
     "inputs": [{"name": "attemptId", "type": "uint256"}], "outputs": [{"name": "", "type": "bytes32"}]},
    {"type": "function", "name": "recorder", "stateMutability": "view", "inputs": [],
     "outputs": [{"name": "", "type": "address"}]},
    {"type": "function", "name": "deploymentSalt", "stateMutability": "view", "inputs": [],
     "outputs": [{"name": "", "type": "bytes32"}]},
    {"type": "event", "name": "AuditRecorded", "anonymous": False,
     "inputs": [{"name": "attemptId", "type": "uint256", "indexed": True},
                {"name": "auditHash", "type": "bytes32", "indexed": False}]},
]
RECORD_VERSION = 1


class AuditUnavailable(Exception):
    """the audit hash could not be written and confirmed, so the door stays locked."""


class RecorderKeyError(Exception):
    pass


def new_audit_salt() -> str:
    return "0x" + os.urandom(32).hex()


def audit_key(salt: str) -> int:
    """the on-chain id of an attempt, derived from its private salt.

    unlike the database id it never repeats after a database reset, and it does not reveal the salt.
    """
    return int.from_bytes(keccak(bytes.fromhex(salt[2:])), "big")


def canonical_record(row) -> bytes:
    """the exact bytes that are hashed for an attempt row, salt included."""
    if row.attempted_at.tzinfo is None or row.attempted_at.utcoffset() is None:
        # a time without a zone would be read in the computer's local zone
        raise ValueError("attempted_at must carry a time zone")
    record = {
        "version": RECORD_VERSION,
        "id": row.id,
        "attemptedAt": row.attempted_at.astimezone(UTC).isoformat(timespec="microseconds"),
        "labId": row.lab_id,
        "studentId": row.student_id,
        "wallet": row.wallet_address,
        "identityVerified": row.identity_verified,
        "challengeId": row.challenge_id,
        "decision": row.decision,
        "reason": row.reason,
        "salt": row.audit_salt,
    }
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode()


def audit_hash(row) -> str:
    return "0x" + keccak(canonical_record(row)).hex()


def unlock_recorder(path: Path, password: str) -> LocalAccount:
    try:
        keyfile = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RecorderKeyError("the recorder keystore could not be read") from None
    try:
        key = Account.decrypt(keyfile, password)
    except ValueError:
        raise RecorderKeyError("wrong recorder password") from None
    return Account.from_key(key)


def _contract(rpc_url: str, deployment: Deployment, timeout: float):
    parts = urlsplit(rpc_url)
    if parts.scheme != "http" or parts.hostname != LOCAL_HOST:
        raise AuditUnavailable("only a local chain on http://127.0.0.1 is accepted")
    if deployment.chain_id != LOCAL_CHAIN_ID:
        raise AuditUnavailable("only the local development chain is accepted")
    w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": timeout}, exception_retry_configuration=None))
    if w3.eth.chain_id != deployment.chain_id:
        raise AuditUnavailable("connected to a different chain than the deployment")
    contract = w3.eth.contract(address=deployment.address, abi=ABI)
    if "0x" + bytes(contract.functions.deploymentSalt().call()).hex() != deployment.salt:
        raise AuditUnavailable("the deployment file does not match the contract on chain")
    return w3, contract


def read_recorded(rpc_url: str, deployment: Deployment, timeout: float = 5.0) -> dict[int, str]:
    """every audit entry this contract holds, as on-chain key to hash, read from its events."""
    try:
        _, contract = _contract(rpc_url, deployment, timeout)
        logs = contract.events.AuditRecorded().get_logs(from_block=0)
    except AuditUnavailable:
        raise
    except Exception as error:
        raise AuditUnavailable(f"chain read failed ({type(error).__name__})") from None
    return {log["args"]["attemptId"]: "0x" + bytes(log["args"]["auditHash"]).hex() for log in logs}


def read_audit_hash(rpc_url: str, deployment: Deployment, key: int, timeout: float = 2.0) -> str | None:
    """the hash stored on chain for an attempt key, or None when nothing was recorded."""
    try:
        _, contract = _contract(rpc_url, deployment, timeout)
        value = "0x" + bytes(contract.functions.auditHashOf(key).call()).hex()
    except AuditUnavailable:
        raise
    except Exception as error:
        raise AuditUnavailable(f"chain read failed ({type(error).__name__})") from None
    return None if int(value, 16) == 0 else value


class Recorder:
    """writes attempt hashes with the backend's own recorder key, which can only append them."""

    # one key means one transaction nonce sequence, so sends never overlap in this process
    _lock = threading.Lock()

    def __init__(self, rpc_url: str, deployment: Deployment, account: LocalAccount, *, timeout: float = 2.0, wait: float = 10.0):
        self.rpc_url = rpc_url
        self.deployment = deployment
        self.account = account
        self.timeout = timeout
        self.wait = wait

    def record(self, key: int, hash_hex: str) -> str:
        """send the hash, wait for the receipt, read it back, and return the transaction hash."""
        # a queue of slow writes must not hold taps for ever
        if not self._lock.acquire(timeout=self.wait):
            raise AuditUnavailable("another audit write is still running")
        try:
            return self._record(key, hash_hex)
        except AuditUnavailable:
            raise
        except Exception as error:
            # fail closed: anything short of a confirmed hash keeps the door locked
            raise AuditUnavailable(f"audit write failed ({type(error).__name__})") from None
        finally:
            self._lock.release()

    def _record(self, key: int, hash_hex: str) -> str:
        w3, contract = _contract(self.rpc_url, self.deployment, self.timeout)
        if contract.functions.recorder().call() != self.account.address:
            raise AuditUnavailable("this backend's key is not the registered recorder")
        tx = contract.functions.recordAudit(key, hash_hex).build_transaction({
            "from": self.account.address,
            "nonce": w3.eth.get_transaction_count(self.account.address, "pending"),
            "chainId": self.deployment.chain_id,
        })
        tx_hash = w3.eth.send_raw_transaction(self.account.sign_transaction(tx).raw_transaction)
        receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=self.wait)
        if receipt.status != 1:
            raise AuditUnavailable("the audit transaction reverted")
        stored = "0x" + bytes(contract.functions.auditHashOf(key).call()).hex()
        if stored != hash_hex:
            raise AuditUnavailable("the hash on chain does not match the attempt")
        return "0x" + bytes(tx_hash).hex()
