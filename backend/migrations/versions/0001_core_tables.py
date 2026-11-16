"""staff accounts, door challenges and access attempts

Revision ID: 0001
Revises:
Create Date: 2026-11-16
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "staff_accounts",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("username", sa.Text, nullable=False, unique=True),
        sa.Column("password_hash", sa.Text, nullable=False),
        sa.Column("role", sa.Text, nullable=False),
        sa.Column("issuer_type", sa.Text),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("role IN ('admin', 'issuer')", name="ck_staff_role"),
        sa.CheckConstraint(
            "issuer_type IN ('enrollment', 'safety_training', 'lab_permission')",
            name="ck_staff_issuer_type",
        ),
        # issuers need a credential type and admins must not have one
        sa.CheckConstraint(
            "(role = 'issuer') = (issuer_type IS NOT NULL)", name="ck_staff_issuer_has_type"
        ),
        # lower case only so usernames are unique regardless of case
        sa.CheckConstraint("username = lower(username)", name="ck_staff_username_lower"),
    )

    op.create_table(
        "challenges",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("nonce", sa.Text, nullable=False, unique=True),
        sa.Column("lab_id", sa.Text, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "expires_at > created_at AND expires_at <= created_at + interval '30 seconds'",
            name="ck_challenge_lifetime",
        ),
        sa.CheckConstraint(
            "used_at IS NULL OR used_at <= expires_at", name="ck_challenge_used_in_time"
        ),
    )

    op.create_table(
        "access_attempts",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "attempted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("lab_id", sa.Text, nullable=False),
        sa.Column("wallet_address", sa.Text),
        sa.Column("challenge_id", sa.BigInteger, sa.ForeignKey("challenges.id")),
        sa.Column("decision", sa.Text, nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("audit_hash", sa.Text),
        sa.CheckConstraint("decision IN ('allow', 'deny')", name="ck_attempt_decision"),
        sa.CheckConstraint(
            "wallet_address ~ '^0x[0-9a-fA-F]{40}$'", name="ck_attempt_wallet_address"
        ),
        sa.CheckConstraint("audit_hash ~ '^0x[0-9a-f]{64}$'", name="ck_attempt_audit_hash"),
    )
    op.create_index(
        "ix_access_attempts_lab_time", "access_attempts", ["lab_id", "attempted_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_access_attempts_lab_time", table_name="access_attempts")
    op.drop_table("access_attempts")
    op.drop_table("challenges")
    op.drop_table("staff_accounts")
