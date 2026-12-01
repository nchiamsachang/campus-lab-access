"""audit salt, status and transaction on access attempts

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # random per-attempt salt, so the public hash cannot be guessed from the row's values
    op.add_column("access_attempts", sa.Column("audit_salt", sa.Text))
    op.add_column("access_attempts", sa.Column("audit_status", sa.Text, nullable=False, server_default="pending"))
    op.add_column("access_attempts", sa.Column("audit_tx_hash", sa.Text))
    # rows logged before audits existed were never on chain
    op.execute("UPDATE access_attempts SET audit_status = 'failed' WHERE audit_salt IS NULL")
    op.create_check_constraint(
        "ck_attempt_audit_salt_present", "access_attempts", "audit_salt IS NOT NULL OR audit_status = 'failed'"
    )
    op.create_check_constraint("ck_attempt_audit_salt", "access_attempts", "audit_salt ~ '^0x[0-9a-f]{64}$'")
    op.create_check_constraint(
        "ck_attempt_audit_status", "access_attempts", "audit_status IN ('pending', 'confirmed', 'failed')"
    )
    op.create_check_constraint("ck_attempt_audit_tx", "access_attempts", "audit_tx_hash ~ '^0x[0-9a-f]{64}$'")


def downgrade() -> None:
    op.drop_constraint("ck_attempt_audit_salt_present", "access_attempts", type_="check")
    op.drop_constraint("ck_attempt_audit_tx", "access_attempts", type_="check")
    op.drop_constraint("ck_attempt_audit_status", "access_attempts", type_="check")
    op.drop_constraint("ck_attempt_audit_salt", "access_attempts", type_="check")
    op.drop_column("access_attempts", "audit_tx_hash")
    op.drop_column("access_attempts", "audit_status")
    op.drop_column("access_attempts", "audit_salt")
