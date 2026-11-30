import secrets
from dataclasses import dataclass
from datetime import datetime

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Challenge

CHALLENGE_LIFETIME = text("interval '30 seconds'")
LAB_ID_PATTERN = r"^[a-z0-9][a-z0-9-]{0,31}$"

router = APIRouter()


class ChallengeRequest(BaseModel):
    lab_id: str = Field(pattern=LAB_ID_PATTERN)


class ChallengeOut(BaseModel):
    nonce: str
    lab_id: str
    expires_at: datetime


@dataclass(frozen=True)
class ConsumeResult:
    ok: bool
    reason: str
    challenge_id: int | None = None


def new_nonce() -> str:
    # 32 random bytes, hex encoded so it fits a bytes32 field when signed later
    return "0x" + secrets.token_bytes(32).hex()


def create_challenge(db: Session, lab_id: str) -> Challenge:
    # times come from the database clock so app and database never disagree
    challenge_id = db.scalar(
        insert(Challenge)
        .values(nonce=new_nonce(), lab_id=lab_id, expires_at=func.now() + CHALLENGE_LIFETIME)
        .returning(Challenge.id)
    )
    db.commit()
    return db.get_one(Challenge, challenge_id)


def consume_challenge(db: Session, nonce: str, lab_id: str) -> ConsumeResult:
    # one atomic update, so of several simultaneous requests only one can match
    challenge_id = db.scalar(
        update(Challenge)
        .where(
            Challenge.nonce == nonce,
            Challenge.lab_id == lab_id,
            Challenge.used_at.is_(None),
            Challenge.expires_at > func.now(),
        )
        .values(used_at=func.now())
        .returning(Challenge.id)
    )
    if challenge_id is not None:
        return ConsumeResult(ok=True, reason="challenge accepted", challenge_id=challenge_id)

    # the update matched nothing, look up why for the attempt log
    row = db.execute(
        select(
            Challenge.id,
            Challenge.lab_id,
            Challenge.used_at,
            (Challenge.expires_at <= func.now()).label("expired"),
        ).where(Challenge.nonce == nonce)
    ).first()
    if row is None:
        return ConsumeResult(ok=False, reason="unknown challenge")
    if row.used_at is not None:
        reason = "challenge already used"
    elif row.expired:
        reason = "challenge expired"
    elif row.lab_id != lab_id:
        reason = "challenge is for another lab"
    else:
        reason = "challenge rejected"
    return ConsumeResult(ok=False, reason=reason, challenge_id=row.id)


def challenge_still_valid(db: Session, challenge_id: int) -> bool:
    """true only if the challenge has not expired by the database's current clock."""
    # clock_timestamp is the real time now, not the start of the transaction like now()
    still_valid = db.scalar(
        select(Challenge.expires_at > func.clock_timestamp()).where(Challenge.id == challenge_id)
    )
    return still_valid is True


@router.post("/challenges", status_code=status.HTTP_201_CREATED)
def issue_challenge(body: ChallengeRequest, db: Session = Depends(get_db)) -> ChallengeOut:
    challenge = create_challenge(db, body.lab_id)
    return ChallengeOut(
        nonce=challenge.nonce, lab_id=challenge.lab_id, expires_at=challenge.expires_at
    )
