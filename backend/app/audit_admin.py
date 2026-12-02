from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import AuditUnavailable, audit_hash, audit_key, read_audit_hash, read_recorded
from app.auth import current_staff, require_admin
from app.chain import ChainUnavailable, load_deployment
from app.config import get_settings
from app.db import get_db
from app.models import AccessAttempt, StaffAccount

router = APIRouter()


def _recomputed(row: AccessAttempt) -> str | None:
    try:
        return audit_hash(row) if row.audit_salt else None
    except ValueError:
        return None


def verdict_for(row: AccessAttempt, on_chain: str | None) -> str:
    """compare the row, its stored hash and what the chain holds for it."""
    recomputed = _recomputed(row)
    if recomputed is None or recomputed != row.audit_hash:
        # the row no longer matches the hash written when it was logged
        return "tampered"
    if on_chain is None:
        # a row claiming a confirmed audit must have one on chain
        return "tampered" if row.audit_status == "confirmed" else "not on chain"
    if on_chain != row.audit_hash:
        # the stored hash itself was changed, or the chain holds a different one
        return "tampered"
    return "intact"


def outcome(row: AccessAttempt, verdict: str) -> str:
    """the simulated authorization outcome, from the stored final result checked against the hashed fields.

    unlocked: the backend saved unlocked and the protected evidence agrees.
    denied: the backend saved denied.
    unknown: no final result was saved, for example after a crash, so nothing is claimed.
    inconsistent: the saved result says unlocked but the protected evidence does not support it.
    unverified: the saved result says unlocked but the chain could not be read to check it.
    """
    if row.door_result is None:
        return "unknown"
    if row.door_result == "denied":
        return "denied"
    if verdict == "chain unavailable":
        return "unverified"
    # an unlock needs an allowed check whose hash is intact and confirmed on chain
    if row.decision == "allow" and row.audit_status == "confirmed" and verdict == "intact":
        return "unlocked"
    return "inconsistent"


def door_opened(result: str) -> bool | None:
    """true or false for a known result, none when the outcome is unknown or unverified."""
    return {"unlocked": True, "denied": False, "inconsistent": False}.get(result)


@router.get("/admin/audit/{attempt_id}")
def check_attempt(
    attempt_id: int,
    _admin: StaffAccount = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """recompute an attempt's hash from its row and compare it with the stored and on-chain hash."""
    row = db.get(AccessAttempt, attempt_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such attempt, use GET /admin/audit to find deleted rows")
    settings = get_settings()
    try:
        on_chain = read_audit_hash(settings.chain_rpc_url, load_deployment(settings.deployment_file), audit_key(row.audit_salt)) if row.audit_salt else None
        verdict = verdict_for(row, on_chain)
    except (AuditUnavailable, ChainUnavailable):
        on_chain, verdict = None, "chain unavailable"
    note = None
    if verdict == "intact" and row.audit_status != "confirmed":
        # the hash reached the chain but the final save did not
        note = f"on chain while the row says {row.audit_status}"
    result = outcome(row, verdict)
    return {
        "attempt_id": attempt_id,
        "verdict": verdict,
        "audit_status": row.audit_status,
        "outcome": result,
        "door_opened": door_opened(result),
        "note": note,
        "recomputed_hash": _recomputed(row),
        "stored_hash": row.audit_hash,
        "on_chain_hash": on_chain,
    }


@router.get("/admin/audit")
def sweep(
    _admin: StaffAccount = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """check every row against the chain, and every chain entry against the rows."""
    settings = get_settings()
    try:
        recorded = read_recorded(settings.chain_rpc_url, load_deployment(settings.deployment_file))
    except (AuditUnavailable, ChainUnavailable):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "chain unavailable") from None

    report = {"intact": [], "tampered": [], "not_on_chain": [], "chain_entries_without_a_row": [],
              "unlocked": [], "outcome_unknown": [], "outcome_inconsistent": []}
    seen = set()
    for row in db.scalars(select(AccessAttempt).order_by(AccessAttempt.id)):
        key = audit_key(row.audit_salt) if row.audit_salt else None
        seen.add(key)
        verdict = verdict_for(row, recorded.get(key))
        report[verdict.replace(" ", "_")].append(row.id)
        result = outcome(row, verdict)
        if result in ("unlocked", "unknown", "inconsistent"):
            report["unlocked" if result == "unlocked" else f"outcome_{result}"].append(row.id)
    # an entry on chain with no row means a logged attempt was deleted
    report["chain_entries_without_a_row"] = [hex(key) for key in recorded if key not in seen]
    report["clean"] = not (report["tampered"] or report["chain_entries_without_a_row"] or report["outcome_inconsistent"])
    return report


@router.get("/staff/attempts")
def activity_log(
    limit: int = Query(50, ge=1, le=200),
    _staff: StaffAccount = Depends(current_staff),
    db: Session = Depends(get_db),
) -> dict:
    """the newest attempts for the staff portal, each with its outcome checked against the chain."""
    settings = get_settings()
    try:
        # one read of all audit events, not one chain call per row
        recorded = read_recorded(settings.chain_rpc_url, load_deployment(settings.deployment_file))
        chain_checked = True
    except (AuditUnavailable, ChainUnavailable):
        recorded, chain_checked = {}, False

    attempts = []
    for row in db.scalars(select(AccessAttempt).order_by(AccessAttempt.id.desc()).limit(limit)):
        key = audit_key(row.audit_salt) if row.audit_salt else None
        verdict = verdict_for(row, recorded.get(key)) if chain_checked else "chain unavailable"
        result = outcome(row, verdict)
        attempts.append({
            "id": row.id,
            "attempted_at": row.attempted_at.isoformat(),
            "lab_id": row.lab_id,
            "student_id": row.student_id,
            "wallet": row.wallet_address,
            "identity_verified": row.identity_verified,
            "decision": row.decision,
            "reason": row.reason,
            "audit_status": row.audit_status,
            "verdict": verdict,
            "outcome": result,
            "door_opened": door_opened(result),
        })
    return {"chain_checked": chain_checked, "attempts": attempts}
