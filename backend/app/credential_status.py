from collections.abc import Callable
from datetime import datetime

from fastapi import APIRouter, Body, Depends
from fastapi.responses import JSONResponse

from app.access import chain_opener, utc_now
from app.auth import current_staff
from app.chain import ChainUnavailable, ChainView
from app.credentials import TYPE_IDS, CredentialError, make_domain, verify_signature
from app.models import StaffAccount

router = APIRouter()

LABELS = {"EnrollmentCredential": "enrollment", "SafetyTrainingCredential": "safety_training", "LabPermissionCredential": "lab_permission"}


def _unknown(reason: str) -> JSONResponse:
    # no answer from the chain is never reported as valid or revoked
    return JSONResponse(status_code=503, content={"status": "unknown", "reason": reason})


def evaluate(view: ChainView, document: dict, now: datetime) -> dict:
    """one credential's state at the view's pinned block, shared by the staff and door status routes.

    raises ChainUnavailable when the chain cannot answer; callers then report the state as unknown.
    """
    domain = make_domain(view.deployment.chain_id, view.deployment.address, view.deployment.salt)
    try:
        issuer = verify_signature(document, expected_domain=domain)
    except CredentialError:
        return {"status": "invalid", "reason": "not a valid credential for this deployment"}

    kind = document["primaryType"]
    message = document["message"]
    issuer_active = view.is_authorized_issuer(issuer, TYPE_IDS[kind])
    revoked = view.is_revoked(issuer, document["credentialHash"])

    timestamp = int(now.timestamp())
    if revoked:
        state = "revoked"
    elif not issuer_active:
        state = "issuer inactive"
    elif timestamp < message["validFrom"]:
        state = "not yet valid"
    elif timestamp >= message["validUntil"]:
        state = "expired"
    else:
        state = "valid"
    return {
        "status": state,
        "credential_type": LABELS[kind],
        "issuer": issuer,
        "issuer_active": issuer_active,
        "revoked": revoked,
        "valid_from": message["validFrom"],
        "valid_until": message["validUntil"],
    }


@router.post("/credentials/status")
def credential_status(
    document: dict = Body(...),
    _staff: StaffAccount = Depends(current_staff),
    now: datetime = Depends(utc_now),
    open_chain: Callable[[], ChainView] = Depends(chain_opener),
):
    """a credential's state as of the latest confirmed block, for the issuer and admin portal.

    a revocation that is sent but not yet mined is not in any block, so it shows only once confirmed.
    """
    try:
        view = open_chain()
        result = evaluate(view, document, now)
        if result["status"] != "invalid":
            view.confirm_unchanged()
    except ChainUnavailable:
        return _unknown("chain unavailable")
    if result["status"] == "invalid":
        return result
    return {**result, "as_of_block": view.block}
