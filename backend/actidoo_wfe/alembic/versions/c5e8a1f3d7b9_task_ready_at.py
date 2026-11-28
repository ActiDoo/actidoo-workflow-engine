# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""task ready at

Revision ID: c5e8a1f3d7b9
Revises: b7d2f4a6c8e0
Create Date: 2026-11-13 12:00:00.000000

"""

from alembic import op
import sqlalchemy as sa
import actidoo_wfe.database

# revision identifiers, used by Alembic.
revision = "c5e8a1f3d7b9"
down_revision = "b7d2f4a6c8e0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workflow_instance_tasks",
        sa.Column("ready_at", actidoo_wfe.database.UTCDateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("workflow_instance_tasks", "ready_at")
