from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


# tables are created by alembic migrations, these classes only map them
class Base(DeclarativeBase):
    pass


class StaffAccount(Base):
    __tablename__ = "staff_accounts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    issuer_type: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Challenge(Base):
    __tablename__ = "challenges"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    nonce: Mapped[str] = mapped_column(Text)
    lab_id: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StaffSession(Base):
    __tablename__ = "staff_sessions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    token_hash: Mapped[str] = mapped_column(Text)
    staff_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("staff_accounts.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AccessAttempt(Base):
    __tablename__ = "access_attempts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    lab_id: Mapped[str | None] = mapped_column(Text)
    student_id: Mapped[str | None] = mapped_column(Text)
    identity_verified: Mapped[bool] = mapped_column(Boolean, server_default="false")
    wallet_address: Mapped[str | None] = mapped_column(Text)
    challenge_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("challenges.id"))
    decision: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    audit_hash: Mapped[str | None] = mapped_column(Text)
    audit_salt: Mapped[str | None] = mapped_column(Text)
    audit_status: Mapped[str] = mapped_column(Text, server_default="pending")
    audit_tx_hash: Mapped[str | None] = mapped_column(Text)
    # the backend's final authorization result, not covered by the audit hash
    door_result: Mapped[str | None] = mapped_column(Text)
