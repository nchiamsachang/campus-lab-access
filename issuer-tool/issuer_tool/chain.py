import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from web3 import Web3

# only the read calls the issuer tool needs from CampusLabAccess
ABI = [
    {
        "type": "function",
        "name": "isAuthorizedIssuer",
        "stateMutability": "view",
        "inputs": [{"name": "issuer", "type": "address"}, {"name": "credentialType", "type": "uint8"}],
        "outputs": [{"name": "", "type": "bool"}],
    },
    {
        "type": "function",
        "name": "isRevoked",
        "stateMutability": "view",
        "inputs": [{"name": "issuer", "type": "address"}, {"name": "credentialHash", "type": "bytes32"}],
        "outputs": [{"name": "", "type": "bool"}],
    },
    {
        "type": "function",
        "name": "deploymentSalt",
        "stateMutability": "view",
        "inputs": [],
        "outputs": [{"name": "", "type": "bytes32"}],
    },
    {
        "type": "function",
        "name": "TIMEZONE",
        "stateMutability": "view",
        "inputs": [],
        "outputs": [{"name": "", "type": "string"}],
    },
    {
        "type": "function",
        "name": "revoke",
        "stateMutability": "nonpayable",
        "inputs": [{"name": "credentialHash", "type": "bytes32"}],
        "outputs": [],
    },
    {
        "type": "event",
        "name": "CredentialRevoked",
        "anonymous": False,
        "inputs": [
            {"name": "issuer", "type": "address", "indexed": True},
            {"name": "credentialType", "type": "uint8", "indexed": False},
            {"name": "credentialHash", "type": "bytes32", "indexed": True},
        ],
    },
]

LOCAL_HOST = "127.0.0.1"
# hardhat's local development chain, the only chain this demo tool signs for
LOCAL_CHAIN_ID = 31337
EXPECTED_TIMEZONE = "America/Chicago"
SALT = re.compile(r"0x[0-9a-f]{64}")


class ChainCheckError(Exception):
    pass


@dataclass(frozen=True)
class Deployment:
    address: str
    chain_id: int
    # public random id of this deployment, also the eip-712 domain salt
    salt: str


def load_deployment(path: Path) -> Deployment:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        address = Web3.to_checksum_address(data["address"])
        chain_id = int(data["chainId"])
        salt = str(data["deploymentSalt"]).lower()
    except FileNotFoundError:
        raise ChainCheckError(
            f"no deployment file at {Path(path).name}, deploy the contracts first (npm run deploy:local)"
        ) from None
    except (OSError, ValueError, KeyError, TypeError):
        raise ChainCheckError(f"deployment file {Path(path).name} is malformed or has no deploymentSalt, deploy again") from None
    if not SALT.fullmatch(salt):
        raise ChainCheckError(f"deployment file {Path(path).name} has an invalid deploymentSalt")
    return Deployment(address=address, chain_id=chain_id, salt=salt)


def check_local_rpc(rpc_url: str) -> None:
    parts = urlsplit(rpc_url)
    if parts.scheme != "http" or parts.hostname != LOCAL_HOST:
        raise ChainCheckError("the issuer tool only talks to a local chain on http://127.0.0.1")


def _contract(rpc_url: str, deployment: Deployment):
    """prove the address holds CampusLabAccess with the file's salt, as of one fixed block.

    returns the contract and a snapshot (block number and hash). every read in the same check
    uses that block number, and _same_chain confirms afterwards that the block still has the same
    hash, so a chain reset between reads is caught and the check fails closed.
    """
    check_local_rpc(rpc_url)
    if deployment.chain_id != LOCAL_CHAIN_ID:
        raise ChainCheckError(f"the deployment is for chain {deployment.chain_id}, the issuer tool only works with the local chain {LOCAL_CHAIN_ID}")
    w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 5}))
    chain_id = w3.eth.chain_id
    if chain_id != deployment.chain_id:
        raise ChainCheckError(f"the chain at {rpc_url} has id {chain_id}, the deployment expects {deployment.chain_id}")
    latest = w3.eth.get_block("latest")
    snapshot = (latest["number"], bytes(latest["hash"]))
    at = snapshot[0]
    if not w3.eth.get_code(deployment.address, block_identifier=at):
        raise ChainCheckError("there is no CampusLabAccess contract at the deployment address on this chain")
    contract = w3.eth.contract(address=deployment.address, abi=ABI)
    try:
        timezone = contract.functions.TIMEZONE().call(block_identifier=at)
    except Exception:
        timezone = None
    if timezone != EXPECTED_TIMEZONE:
        raise ChainCheckError("the contract at the deployment address is not CampusLabAccess")
    # the salt comes from the contract, the file must agree with it
    on_chain_salt = "0x" + bytes(contract.functions.deploymentSalt().call(block_identifier=at)).hex()
    if on_chain_salt != deployment.salt:
        raise ChainCheckError("the deployment file does not match the contract on chain, it is from an earlier deployment")
    return contract, snapshot


def _checked(rpc_url: str, action):
    try:
        return action()
    except ChainCheckError:
        raise
    except Exception as error:
        # fail closed: no answer from the chain means no
        raise ChainCheckError(
            f"could not confirm issuer permissions on the local chain at {rpc_url} ({type(error).__name__})"
        ) from None


def _same_chain(contract, snapshot) -> None:
    number, block_hash = snapshot
    if bytes(contract.w3.eth.get_block(number)["hash"]) != block_hash:
        raise ChainCheckError("the local chain changed during the check, try again")


def confirm_deployment(rpc_url: str, deployment: Deployment) -> str:
    """check the deployment against the chain and return the salt read from the contract."""

    def read():
        contract, snapshot = _contract(rpc_url, deployment)
        _same_chain(contract, snapshot)

    _checked(rpc_url, read)
    return deployment.salt


def confirm_issuer_authorized(rpc_url: str, deployment: Deployment, issuer: str, type_id: int) -> str:
    """fail unless the chain confirms this issuer, return the contract's salt for signing."""

    def read():
        contract, snapshot = _contract(rpc_url, deployment)
        authorized = contract.functions.isAuthorizedIssuer(issuer, type_id).call(block_identifier=snapshot[0])
        _same_chain(contract, snapshot)
        return authorized

    if _checked(rpc_url, read) is not True:
        raise ChainCheckError(f"{issuer} is not an active issuer for this credential type on chain, nothing was signed")
    return deployment.salt


def confirm_credential_status(rpc_url: str, deployment: Deployment, issuer: str, type_id: int, credential_hash: str) -> None:
    """fail unless, in one block, the salt matches, the issuer is active and nothing is revoked."""

    def read():
        contract, snapshot = _contract(rpc_url, deployment)
        answers = (
            contract.functions.isAuthorizedIssuer(issuer, type_id).call(block_identifier=snapshot[0]),
            contract.functions.isRevoked(issuer, credential_hash).call(block_identifier=snapshot[0]),
        )
        _same_chain(contract, snapshot)
        return answers

    authorized, revoked = _checked(rpc_url, read)
    if authorized is not True:
        raise ChainCheckError(f"{issuer} is not an active issuer for this credential type on chain")
    if revoked is not False:
        raise ChainCheckError("this credential has been revoked by its issuer")


@dataclass(frozen=True)
class Revocation:
    tx_hash: str
    block: int


def revocation_preflight(rpc_url: str, deployment: Deployment, issuer: str, type_id: int, credential_hash: str) -> None:
    """everything that must hold before a password is asked for or a transaction is sent."""
    confirm_issuer_authorized(rpc_url, deployment, issuer, type_id)

    def read():
        contract, snapshot = _contract(rpc_url, deployment)
        w3 = contract.w3
        revoked = contract.functions.isRevoked(issuer, credential_hash).call(block_identifier=snapshot[0])
        balance = w3.eth.get_balance(issuer, block_identifier=snapshot[0])
        waiting = w3.eth.get_transaction_count(issuer, "pending") - w3.eth.get_transaction_count(issuer, "latest")
        _same_chain(contract, snapshot)
        return revoked, balance, waiting

    revoked, balance, waiting = _checked(rpc_url, read)
    if revoked is not False:
        raise ChainCheckError("this credential is already revoked")
    if waiting > 0:
        # a second send would only fail once both are mined
        raise ChainCheckError("an earlier transaction from this issuer key is still waiting to be mined, check again later")
    if balance == 0:
        raise ChainCheckError("the issuer key has no local ETH for gas, run npm run register-issuers:local in contracts/")


def send_revocation(rpc_url: str, deployment: Deployment, account, issuer: str, credential_hash: str, wait: float = 30.0) -> Revocation:
    """send revoke from the credential's own issuer key and return only once the chain confirms it."""
    from web3.exceptions import TimeExhausted
    from web3.logs import DISCARD

    if account.address != issuer:
        # the unlocked key must be the credential's issuer, or the revoke would change nothing for it
        raise ChainCheckError(f"the unlocked key is {account.address}, not the credential's issuer {issuer}, nothing was sent")
    contract, _ = _checked(rpc_url, lambda: _contract(rpc_url, deployment))
    w3 = contract.w3
    try:
        tx = contract.functions.revoke(credential_hash).build_transaction({
            "from": account.address,
            "nonce": w3.eth.get_transaction_count(account.address, "pending"),
            "chainId": deployment.chain_id,
        })
        tx_hash = w3.eth.send_raw_transaction(account.sign_transaction(tx).raw_transaction)
    except Exception as error:
        raise ChainCheckError(f"the revocation could not be sent ({type(error).__name__}), nothing was revoked") from None
    shown = "0x" + bytes(tx_hash).hex()

    def confirm():
        try:
            receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=wait)
        except TimeExhausted:
            # sent but not mined yet, so nothing is claimed
            raise ChainCheckError(f"revocation sent as {shown} but not confirmed yet, check again later") from None
        if receipt.status != 1:
            raise ChainCheckError(f"revocation transaction {shown} failed")
        events = contract.events.CredentialRevoked().process_receipt(receipt, errors=DISCARD)
        matching = [
            e for e in events
            if e["address"] == deployment.address
            and e["args"]["issuer"] == issuer
            and "0x" + bytes(e["args"]["credentialHash"]).hex() == credential_hash
        ]
        if not matching:
            raise ChainCheckError(f"revocation transaction {shown} did not emit the expected event")
        # read the state in the block that mined it, and make sure that block is still the same one
        if contract.functions.isRevoked(issuer, credential_hash).call(block_identifier=receipt.blockNumber) is not True:
            raise ChainCheckError(f"revocation transaction {shown} did not change the state")
        if bytes(w3.eth.get_block(receipt.blockNumber)["hash"]) != bytes(receipt.blockHash):
            raise ChainCheckError(f"the chain changed while confirming {shown}, check again later")
        return Revocation(tx_hash=shown, block=receipt.blockNumber)

    try:
        return confirm()
    except ChainCheckError:
        raise
    except Exception as error:
        raise ChainCheckError(f"revocation {shown} was sent but could not be confirmed ({type(error).__name__}), check again later") from None
