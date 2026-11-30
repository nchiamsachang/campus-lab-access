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
