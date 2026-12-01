"""the backend's final authorization result for each attempt

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # written once, after the audit, in the same commit as the audit status. empty means the
    # backend never saved a final result, for example after a crash, and is reported as unknown
    op.add_column("access_attempts", sa.Column("door_result", sa.Text))
    op.create_check_constraint("ck_attempt_door_result", "access_attempts", "door_result IN ('unlocked', 'denied')")


def downgrade() -> None:
    op.drop_constraint("ck_attempt_door_result", "access_attempts", type_="check")
    op.drop_column("access_attempts", "door_result")
