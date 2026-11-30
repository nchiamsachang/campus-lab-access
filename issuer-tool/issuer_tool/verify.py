import time

from issuer_tool import chain
from issuer_tool.chain import Deployment
from issuer_tool.credentials import CredentialError, make_domain, verify_signature
from issuer_tool.issuers import BY_PRIMARY_TYPE


def verify_credential(document: dict, deployment: Deployment, rpc_url: str, now: int | None = None) -> str:
    """full check against the live deployment, returns the issuer address.

    the expected domain, salt included, comes from the deployed contract, never from the
    credential. then the signature, the validity window, the issuer's current authority for
    this type and its revocations are checked. any failure raises.
    """
    salt = chain.confirm_deployment(rpc_url, deployment)
    issuer = verify_signature(document, expected_domain=make_domain(deployment.chain_id, deployment.address, salt))
    message = document["message"]
    now = int(time.time()) if now is None else now
    if not message["validFrom"] <= now < message["validUntil"]:
        raise CredentialError("credential is not valid now")
    type_id = BY_PRIMARY_TYPE[document["primaryType"]].type_id
    chain.confirm_credential_status(rpc_url, deployment, issuer, type_id, document["credentialHash"])
    return issuer
