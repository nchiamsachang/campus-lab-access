import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from web3 import Web3

# only the read calls the access check needs from CampusLabAccess
ABI = [
    {"type": "function", "name": "isAuthorizedIssuer", "stateMutability": "view",
     "inputs": [{"name": "issuer", "type": "address"}, {"name": "credentialType", "type": "uint8"}],
     "outputs": [{"name": "", "type": "bool"}]},
    {"type": "function", "name": "isRevoked", "stateMutability": "view",
     "inputs": [{"name": "issuer", "type": "address"}, {"name": "credentialHash", "type": "bytes32"}],
     "outputs": [{"name": "", "type": "bool"}]},
    {"type": "function", "name": "isWithinHours", "stateMutability": "view",
     "inputs": [{"name": "labId", "type": "bytes32"}, {"name": "role", "type": "bytes32"},
                {"name": "weekday", "type": "uint8"}, {"name": "minuteOfDay", "type": "uint16"}],
     "outputs": [{"name": "", "type": "bool"}]},
    {"type": "function", "name": "getSchedule", "stateMutability": "view",
     "inputs": [{"name": "labId", "type": "bytes32"}, {"name": "role", "type": "bytes32"}],
     "outputs": [{"name": "", "type": "tuple", "components": [
         {"name": "active", "type": "bool"}, {"name": "daysMask", "type": "uint8"},
         {"name": "openMinute", "type": "uint16"}, {"name": "closeMinute", "type": "uint16"}]}]},
    {"type": "function", "name": "deploymentSalt", "stateMutability": "view", "inputs": [],
     "outputs": [{"name": "", "type": "bytes32"}]},
    {"type": "function", "name": "TIMEZONE", "stateMutability": "view", "inputs": [],
     "outputs": [{"name": "", "type": "string"}]},
]

LOCAL_HOST = "127.0.0.1"
LOCAL_CHAIN_ID = 31337
EXPECTED_TIMEZONE = "America/Chicago"
SALT = re.compile(r"0x[0-9a-f]{64}")


class ChainUnavailable(Exception):
    """the chain could not give a trustworthy answer, so the caller must deny."""


@dataclass(frozen=True)
class Deployment:
    address: str
    chain_id: int
    salt: str


@dataclass(frozen=True)
class Schedule:
    active: bool
    # bit 0 monday through bit 6 sunday, as in the contract
    days_mask: int
    open_minute: int
    close_minute: int


def load_deployment(path: Path) -> Deployment:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        deployment = Deployment(
            address=Web3.to_checksum_address(data["address"]),
            chain_id=int(data["chainId"]),
            salt=str(data["deploymentSalt"]).lower(),
        )
    except (OSError, ValueError, KeyError, TypeError):
        raise ChainUnavailable("no usable deployment file, deploy the contracts first") from None
    if not SALT.fullmatch(deployment.salt):
        raise ChainUnavailable("deployment file has an invalid salt")
    return deployment


class ChainView:
    """reads from CampusLabAccess pinned to one block, for one access check.

    the constructor proves the contract is CampusLabAccess with the deployment's salt.
    every read uses the same block number and confirm_unchanged checks that block still has
    the same hash, so a chain reset in the middle of a check is caught.
    """

    def __init__(self, rpc_url: str, deployment: Deployment, *, timeout: float = 2.0, budget: float = 8.0):
        # one deadline for the whole check, so a hanging node cannot hold a challenge open
        self._deadline = time.monotonic() + budget
        self._timeout = timeout
        parts = urlsplit(rpc_url)
        if parts.scheme != "http" or parts.hostname != LOCAL_HOST:
            raise ChainUnavailable("only a local chain on http://127.0.0.1 is accepted")
        if deployment.chain_id != LOCAL_CHAIN_ID:
            raise ChainUnavailable("only the local development chain is accepted")
        self.deployment = deployment
        self._call(self._connect, rpc_url)

    def _connect(self, rpc_url: str) -> None:
        # no automatic retries, each call gets one short try
        provider = Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": self._timeout}, exception_retry_configuration=None)
        w3 = Web3(provider)
        if w3.eth.chain_id != self.deployment.chain_id:
            raise ChainUnavailable("connected to a different chain than the deployment")
        latest = w3.eth.get_block("latest")
        self._block = latest["number"]
        self._hash = bytes(latest["hash"])
        if not w3.eth.get_code(self.deployment.address, block_identifier=self._block):
            raise ChainUnavailable("no contract at the deployment address")
        self.contract = w3.eth.contract(address=self.deployment.address, abi=ABI)
        if self._read("TIMEZONE") != EXPECTED_TIMEZONE:
            raise ChainUnavailable("the contract at the deployment address is not CampusLabAccess")
        if "0x" + bytes(self._read("deploymentSalt")).hex() != self.deployment.salt:
            raise ChainUnavailable("the deployment file does not match the contract on chain")

    def _read(self, name: str, *args):
        return getattr(self.contract.functions, name)(*args).call(block_identifier=self._block)

    def _call(self, action, *args):
        if time.monotonic() > self._deadline:
            raise ChainUnavailable("the chain took too long to answer")
        try:
            return action(*args)
        except ChainUnavailable:
            raise
        except Exception as error:
            # fail closed: any error talking to the chain is a refusal
            raise ChainUnavailable(f"chain read failed ({type(error).__name__})") from None

    @property
    def block(self) -> int:
        """the block every read of this view is pinned to."""
        return self._block

    def is_authorized_issuer(self, issuer: str, type_id: int) -> bool:
        return self._call(self._read, "isAuthorizedIssuer", issuer, type_id) is True

    def is_revoked(self, issuer: str, credential_hash: str) -> bool:
        # anything but a clear false counts as revoked
        return self._call(self._read, "isRevoked", issuer, credential_hash) is not False

    def is_within_hours(self, lab_id: str, role: str, weekday: int, minute: int) -> bool:
        lab_key = Web3.keccak(text=lab_id)
        role_key = Web3.keccak(text=role)
        return self._call(self._read, "isWithinHours", lab_key, role_key, weekday, minute) is True

    def schedule(self, lab_id: str, role: str) -> "Schedule":
        """the stored hours for a lab and role, for display; the door itself decides with is_within_hours."""
        raw = self._call(self._read, "getSchedule", Web3.keccak(text=lab_id), Web3.keccak(text=role))
        try:
            active, days, open_minute, close_minute = raw
            return Schedule(bool(active), int(days), int(open_minute), int(close_minute))
        except (TypeError, ValueError):
            raise ChainUnavailable("the schedule read gave an unexpected answer") from None

    def confirm_unchanged(self) -> None:
        def check():
            if bytes(self.contract.w3.eth.get_block(self._block)["hash"]) != self._hash:
                raise ChainUnavailable("the chain changed during the check")

        self._call(check)
