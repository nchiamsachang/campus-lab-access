from collections.abc import Callable
from pathlib import Path

from issuer_tool import chain
from issuer_tool.chain import Deployment, Revocation
from issuer_tool.credentials import CredentialError, make_domain, verify_signature
from issuer_tool.issuers import BY_PRIMARY_TYPE
from issuer_tool.keystore import keystore_address, unlock


def revoke(
    *,
    keys_dir: Path,
    document: dict,
    get_password: Callable[[], str],
    deployment: Deployment,
    rpc_url: str,
    wait: float = 30.0,
) -> tuple[str, Revocation]:
    """revoke a credential this machine's issuer signed, returning once the chain confirms it."""
    if not isinstance(document, dict) or document.get("primaryType") not in BY_PRIMARY_TYPE:
        raise CredentialError("not a credential this tool can revoke")
    issuer = BY_PRIMARY_TYPE[document["primaryType"]]

    # the credential must belong to this deployment, with the salt read from the contract
    salt = chain.confirm_deployment(rpc_url, deployment)
    signer = verify_signature(document, expected_domain=make_domain(deployment.chain_id, deployment.address, salt))
    own_address = keystore_address(keys_dir, issuer.name)
    if signer != own_address:
        # revocations are per issuer, so another key's revoke would change nothing
        raise CredentialError(f"this credential was signed by {signer}, not by this machine's {issuer.name} key")

    credential_hash = document["credentialHash"]
    chain.revocation_preflight(rpc_url, deployment, own_address, issuer.type_id, credential_hash)

    account = unlock(keys_dir, issuer.name, get_password())
    try:
        # the key file is read again after the prompt, so its key must still be the signer
        return issuer.credential_type, chain.send_revocation(rpc_url, deployment, account, signer, credential_hash, wait)
    finally:
        del account
