import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.audit import AuditUnavailable, Recorder, audit_hash, audit_key, new_audit_salt
from app.chain import ChainUnavailable, ChainView, load_deployment
from app.challenges import LAB_ID_PATTERN, challenge_still_valid, consume_challenge
from app.config import get_settings
from app.credentials import (
    BYTES32,
    DOOR_CHALLENGE_TYPES,
    PATTERNS,
    TYPE_IDS,
    TYPES,
    CredentialError,
    address,
    make_domain,
    recover_door_challenge,
    verify_signature,
)
from app.db import get_db
from app.hours import lab_weekday_minute
from app.models import AccessAttempt

router = APIRouter()

LAB_ID = re.compile(LAB_ID_PATTERN)
# three credentials plus the rest of a tap fit easily in this
MAX_BODY_BYTES = 64 * 1024
LABELS = {
    "EnrollmentCredential": "enrollment",
    "SafetyTrainingCredential": "safety training",
    "LabPermissionCredential": "lab permission",
}


class Denied(Exception):
    pass


@dataclass
class Attempt:
    """what goes into the attempt row, filled in as the checks go."""

    lab_id: str | None = None
    student_id: str | None = None
    wallet: str | None = None
    identity_verified: bool = False
    challenge_id: int | None = None


def utc_now() -> datetime:
    """the backend's own clock, the only time the hours check uses."""
    return datetime.now(UTC)


def chain_opener() -> Callable[[], ChainView]:
    settings = get_settings()
    return lambda: ChainView(settings.chain_rpc_url, load_deployment(settings.deployment_file))


def get_recorder(request: Request) -> Recorder | None:
    """the recorder unlocked at startup, or None, in which case every tap is denied."""
    account = getattr(request.app.state, "recorder_account", None)
    if account is None:
        return None
    settings = get_settings()
    try:
        return Recorder(settings.chain_rpc_url, load_deployment(settings.deployment_file), account)
    except ChainUnavailable:
        return None


def _text(data: dict, key: str) -> str | None:
    value = data.get(key)
    return value if isinstance(value, str) else None


def run_checks(raw: bytes, attempt: Attempt, db: Session, now: datetime, open_chain) -> None:
    """raise Denied with the first reason entry must be refused, return only when every check passes."""
    if len(raw) > MAX_BODY_BYTES:
        raise Denied("request too large")
    try:
        data = json.loads(raw)
    except ValueError:
        raise Denied("malformed request") from None
    if not isinstance(data, dict):
        raise Denied("malformed request")

    # unknown fields, such as a time sent by the client, are ignored
    lab_id = _text(data, "lab_id")
    if lab_id is None or not LAB_ID.fullmatch(lab_id):
        raise Denied("missing or invalid lab id")
    attempt.lab_id = lab_id
    student_id = _text(data, "student_id")
    if student_id is None or not PATTERNS["studentId"].fullmatch(student_id):
        raise Denied("missing or invalid test id")
    attempt.student_id = student_id
    try:
        holder = address(data.get("holder"), "wallet")
    except CredentialError:
        raise Denied("missing or invalid wallet address") from None
    attempt.wallet = holder
    signature = _text(data, "signature")
    if not signature:
        raise Denied("no challenge signature, a test id alone never opens the door")
    nonce = _text(data, "nonce")
    if nonce is None or not BYTES32.fullmatch(nonce):
        raise Denied("missing or invalid challenge")
    documents = data.get("credentials")
    if not isinstance(documents, list) or len(documents) != 3:
        raise Denied("all three credentials are required: enrollment, safety training and lab permission")

    try:
        chain = open_chain()
    except ChainUnavailable:
        raise Denied("chain unavailable") from None
    domain = make_domain(chain.deployment.chain_id, chain.deployment.address, chain.deployment.salt)

    try:
        signer = recover_door_challenge(domain, nonce, lab_id, student_id, holder, signature)
    except CredentialError:
        raise Denied("challenge signature is invalid") from None
    if signer != holder:
        raise Denied("challenge was not signed by this wallet")
    attempt.identity_verified = True

    # one atomic update, committed together with the attempt row
    result = consume_challenge(db, nonce, lab_id)
    attempt.challenge_id = result.challenge_id if result.ok else None
    if not result.ok:
        raise Denied(result.reason)

    by_type = {}
    for document in documents:
        kind = document.get("primaryType") if isinstance(document, dict) else None
        if kind in TYPE_IDS:
            if kind in by_type:
                raise Denied(f"more than one {LABELS[kind]} credential")
            by_type[kind] = document
    if set(by_type) != set(TYPE_IDS):
        raise Denied("all three credentials are required: enrollment, safety training and lab permission")

    timestamp = int(now.timestamp())
    for kind, document in by_type.items():
        label = LABELS[kind]
        try:
            issuer = verify_signature(document, expected_domain=domain)
        except CredentialError:
            raise Denied(f"{label} credential is not valid for this deployment") from None
        message = document["message"]
        if message["holder"] != holder:
            raise Denied(f"{label} credential belongs to another wallet")
        if message["studentId"] != student_id:
            raise Denied(f"{label} credential is for another test id")
        if not message["validFrom"] <= timestamp < message["validUntil"]:
            raise Denied(f"{label} credential is expired or not yet valid")
        try:
            if not chain.is_authorized_issuer(issuer, TYPE_IDS[kind]):
                raise Denied(f"{label} credential issuer is not an active {label} issuer")
            if chain.is_revoked(issuer, document["credentialHash"]):
                raise Denied(f"{label} credential has been revoked")
        except ChainUnavailable:
            raise Denied("chain unavailable") from None

    permission = by_type["LabPermissionCredential"]["message"]
    if permission["labId"] != lab_id:
        raise Denied("lab permission is for another lab")
    weekday, minute = lab_weekday_minute(now)
    try:
        if not chain.is_within_hours(lab_id, permission["accessRole"], weekday, minute):
            raise Denied(f"outside lab hours for the {permission['accessRole']} role")
        chain.confirm_unchanged()
    except ChainUnavailable:
        raise Denied("chain unavailable") from None
    # a slow check must not outlive its 30 second challenge
    if not challenge_still_valid(db, attempt.challenge_id):
        raise Denied("challenge expired during the check")


def handle_tap(raw: bytes, db: Session, now: datetime, open_chain, recorder: Recorder | None) -> JSONResponse:
    attempt = Attempt()
    try:
        run_checks(raw, attempt, db, now, open_chain)
        decision, reason = "allow", "all checks passed"
    except Denied as denied:
        decision, reason = "deny", str(denied)
    except Exception:
        # fail closed on anything unexpected
        decision, reason = "deny", "the check could not complete"

    try:
        row = AccessAttempt(
            lab_id=attempt.lab_id,
            student_id=attempt.student_id,
            wallet_address=attempt.wallet,
            identity_verified=attempt.identity_verified,
            challenge_id=attempt.challenge_id,
            decision=decision,
            reason=reason,
            attempted_at=now,
            audit_salt=new_audit_salt(),
            audit_status="pending",
        )
        db.add(row)
        # take the id before commit, so the answer never needs the database again afterwards
        db.flush()
        attempt_id = row.id
        row.audit_hash = audit_hash(row)
        hash_hex = row.audit_hash
        chain_key = audit_key(row.audit_salt)
        db.commit()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        # an attempt that cannot be logged never opens the door
        return JSONResponse(status_code=503, content={"decision": "deny", "reason": "attempt could not be logged"})

    # every attempt, allowed or not, gets its hash on chain
    tx_hash = None
    if recorder is None:
        audit_status = "failed"
    else:
        try:
            tx_hash = recorder.record(chain_key, hash_hex)
            audit_status = "confirmed"
        except AuditUnavailable:
            audit_status = "failed"

    # the final authorization: checks passed, audit confirmed, and the challenge still valid
    if decision == "allow" and audit_status != "confirmed":
        decision, reason = "deny", "audit hash could not be recorded on chain, the door stays locked"
    elif decision == "allow":
        # a slow audit write must not outlive the 30 second challenge either
        try:
            still_valid = challenge_still_valid(db, attempt.challenge_id)
        except Exception:
            still_valid = False
        if not still_valid:
            decision, reason = "deny", "challenge expired while the audit was recorded, the door stays locked"

    # the result is saved before it is answered; if it cannot be saved the door stays locked
    try:
        row.audit_status = audit_status
        row.audit_tx_hash = tx_hash
        row.door_result = "unlocked" if decision == "allow" else "denied"
        db.commit()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        decision, reason = "deny", "the final result could not be saved, the door stays locked"
    return JSONResponse(content={"decision": decision, "reason": reason, "attempt_id": attempt_id, "audit": audit_status})


@router.get("/deployment")
def deployment_domain(open_chain: Callable[[], ChainView] = Depends(chain_opener)):
    """the eip-712 domain and type definitions wallets use, checked against the contract first. all public."""
    try:
        view = open_chain()
        view.confirm_unchanged()
        deployment = view.deployment
        domain = make_domain(deployment.chain_id, deployment.address, deployment.salt)
    except (ChainUnavailable, CredentialError):
        return JSONResponse(status_code=503, content={"detail": "chain unavailable"})
    # the browser verifies imports with these, never with types read from a credential file
    return {"domain": domain, "credential_types": TYPES, "type_ids": TYPE_IDS, "door_challenge_types": DOOR_CHALLENGE_TYPES}


@router.post("/access/check")
async def access_check(
    request: Request,
    db: Session = Depends(get_db),
    now: datetime = Depends(utc_now),
    open_chain: Callable[[], ChainView] = Depends(chain_opener),
    recorder: Recorder | None = Depends(get_recorder),
):
    # the raw body is read here, so even a malformed tap gets an attempt row instead of a 422
    raw = await request.body()
    return await run_in_threadpool(handle_tap, raw, db, now, open_chain, recorder)
