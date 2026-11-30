from collections.abc import Callable
from pathlib import Path

from issuer_tool import chain
from issuer_tool.chain import ChainCheckError, Deployment
from issuer_tool.credentials import (
    build_message,
    export_credential,
    make_domain,
    sign_credential,
    verify_signature,
)
from issuer_tool.issuers import ISSUERS
from issuer_tool.keystore import keystore_address, unlock


def issue(
    *,
    keys_dir: Path,
    issuer_name: str,
    get_password: Callable[[], str],
    holder: str,
    student_id: str,
    valid_from: int,
    valid_until: int,
    fields: dict,
    deployment: Deployment,
    rpc_url: str,
    out_dir: Path,
    now: int | None = None,
    confirm: Callable[[str, Deployment, str, int], str] | None = None,
) -> tuple[Path, dict]:
    """validate, confirm the issuer on chain, then unlock the key, sign and save."""
    issuer = ISSUERS[issuer_name]
    issuer_address = keystore_address(keys_dir, issuer_name)
    primary_type, message = build_message(
        issuer.credential_type,
        issuer=issuer_address,
        holder=holder,
        student_id=student_id,
        valid_from=valid_from,
        valid_until=valid_until,
        fields=fields,
        now=now,
    )
    # the chain must confirm the deployment and issuer before the password is even asked for
    salt = (confirm or chain.confirm_issuer_authorized)(rpc_url, deployment, issuer_address, issuer.type_id)
    domain = make_domain(deployment.chain_id, deployment.address, salt)

    account = unlock(keys_dir, issuer_name, get_password())
    try:
        document = sign_credential(account, domain, primary_type, message)
    finally:
        del account
    verify_signature(document, expected_domain=domain)
    # the password prompt can take a while, so the chain must still agree before saving
    if (confirm or chain.confirm_issuer_authorized)(rpc_url, deployment, issuer_address, issuer.type_id) != salt:
        raise ChainCheckError("the deployment changed while signing, nothing was saved")
    return export_credential(document, out_dir), document
