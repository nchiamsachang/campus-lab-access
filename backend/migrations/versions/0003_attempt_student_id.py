"""fictional test id, verified flag and optional lab on access attempts

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # off-chain only, and only the fictional test- format is accepted
    op.add_column("access_attempts", sa.Column("student_id", sa.Text))
    op.create_check_constraint(
        "ck_attempt_student_id", "access_attempts", "student_id ~ '^TEST-[0-9]{4,8}$'"
    )
    # true only once the wallet's challenge signature checked out, so claimed ids stand apart
    op.add_column(
        "access_attempts",
        sa.Column("identity_verified", sa.Boolean, nullable=False, server_default=sa.false()),
    )
    # an unreadable request still gets a row, without a lab
    op.alter_column("access_attempts", "lab_id", nullable=True)


def downgrade() -> None:
    op.execute("DELETE FROM access_attempts WHERE lab_id IS NULL")
    op.alter_column("access_attempts", "lab_id", nullable=False)
    op.drop_column("access_attempts", "identity_verified")
    op.drop_constraint("ck_attempt_student_id", "access_attempts", type_="check")
    op.drop_column("access_attempts", "student_id")
