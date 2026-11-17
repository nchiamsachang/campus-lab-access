import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import StaffAccount, StaffSession
from app.passwords import verify_password

SESSION_COOKIE = "staff_session"
SESSION_LIFETIME = timedelta(hours=8)
LOGIN_FAILED = "invalid username or password"

router = APIRouter()


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class StaffOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    username: str
    role: str
    issuer_type: str | None


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def current_staff(
    staff_session: str | None = Cookie(default=None),
    db: Session = Depends(get_db),
) -> StaffAccount:
    not_signed_in = HTTPException(status.HTTP_401_UNAUTHORIZED, "not signed in")
    if not staff_session:
        raise not_signed_in
    staff = db.scalar(
        select(StaffAccount)
        .join(StaffSession, StaffSession.staff_id == StaffAccount.id)
        .where(
            StaffSession.token_hash == token_hash(staff_session),
            StaffSession.expires_at > datetime.now(UTC),
            StaffAccount.is_active.is_(True),
        )
    )
    if staff is None:
        raise not_signed_in
    return staff


def require_admin(staff: StaffAccount = Depends(current_staff)) -> StaffAccount:
    if staff.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "admins only")
    return staff


@router.post("/auth/login")
def login(body: LoginRequest, response: Response, db: Session = Depends(get_db)) -> StaffOut:
    staff = db.scalar(
        select(StaffAccount).where(StaffAccount.username == body.username.strip().lower())
    )
    password_ok = verify_password(staff.password_hash if staff else None, body.password)
    # same answer for unknown user, wrong password and disabled account
    if not password_ok or not staff.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, LOGIN_FAILED)

    now = datetime.now(UTC)
    token = secrets.token_urlsafe(32)
    db.execute(delete(StaffSession).where(StaffSession.expires_at <= now))
    db.add(
        StaffSession(
            token_hash=token_hash(token),
            staff_id=staff.id,
            created_at=now,
            expires_at=now + SESSION_LIFETIME,
        )
    )
    db.commit()

    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(SESSION_LIFETIME.total_seconds()),
        httponly=True,
        samesite="strict",
        # local demo runs over plain http
        secure=False,
    )
    return StaffOut.model_validate(staff)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    response: Response,
    staff_session: str | None = Cookie(default=None),
    db: Session = Depends(get_db),
) -> None:
    if staff_session:
        db.execute(delete(StaffSession).where(StaffSession.token_hash == token_hash(staff_session)))
        db.commit()
    response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="strict")


@router.get("/auth/me")
def me(staff: StaffAccount = Depends(current_staff)) -> StaffOut:
    return StaffOut.model_validate(staff)


@router.get("/admin/staff")
def list_staff(
    _admin: StaffAccount = Depends(require_admin), db: Session = Depends(get_db)
) -> list[StaffOut]:
    rows = db.scalars(select(StaffAccount).order_by(StaffAccount.username))
    return [StaffOut.model_validate(row) for row in rows]
